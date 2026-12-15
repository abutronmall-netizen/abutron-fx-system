"""Root-only V7 PostgreSQL ACL repair: revoke the default PUBLIC CONNECT.

The native V7 app role has an explicit CONNECT grant from original provisioning.
Do NOT restart PostgreSQL or touch any user tables, brokers, Caddy, or trading.
Abort before changing ACL if exact baseline and explicit role grant mismatch.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

DB = "abutron_v7_release_store"
APP = "abutron_v7_release_app"
AUDIT = Path("/home/dcagent/abutron-recovery/infra/v7-release/audit_native_v7_release_db_readonly_20261022.py")
AUDIT_SHA = "49b3f44341eda7b81cf9e50cb74b048437ebc9241ed441fb8d888c488dbaf272"
MAIN = Path("/opt/abutron/v7/backend/app/main.py")
MAIN_SHA = "59bb4ba67fad43b832f18b060ef9a0631f33bcd036cfdfdbf1e9fe5f986f7169"
CONFIG = Path("/opt/abutron/v7/backend/app/config.py")
CONFIG_SHA = "fff3a<num>a10a13ee989036314900fdae<num>eda8ca8421d17a6be62"
PSQL = "/usr/bin/psql"
RUNUSER = "/usr/sbin/runuser"

# Only ACL REVOKE is a changing statement. The surrounding SQL is for guards.
ACL_TRANSACTION = r"""
BEGIN;
SET LOCAL statement_timeout='15s';
SET LOCAL lock_timeout='3s';
DO $guard$
DECLARE
  app_oid oid;
  db_oid oid;
  pub_count bigint;
  own_grant bigint;
  nonempty bigint;
BEGIN
  SELECT oid INTO app_oid
    FROM pg_roles WHERE rolname='abutron_v7_release_app'
      AND rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole;
  IF app_oid IS NULL THEN
    RAISE EXCEPTION 'APP_ROLE_NOT_VERIFIED';
  END IF;
  SELECT oid INTO db_oid FROM pg_database
    WHERE datname='abutron_v7_release_store' AND datallowconn;
  IF db_oid IS NULL OR current_database() <> 'abutron_v7_release_store' THEN
    RAISE EXCEPTION 'WRONG_RELEASE_DATABASE';
  END IF;
  SELECT count(*) INTO own_grant
  FROM pg_database AS d
  CROSS JOIN LATERAL aclexplode(
      COALESCE(d.datacl,acldefault('d',d.datdba))
  ) AS a
  WHERE d.oid=db_oid AND a.grantee=app_oid AND a.privilege_type='CONNECT';
  IF own_grant <> 1 THEN
    RAISE EXCEPTION 'APP_EXPLICIT_CONNECT_GRANT_MISSING';
  END IF;
  SELECT count(*) INTO pub_count
  FROM pg_database AS d
  CROSS JOIN LATERAL aclexplode(
      COALESCE(d.datacl,acldefault('d',d.datdba))
  ) AS a
  WHERE d.oid=db_oid AND a.grantee=0 AND a.privilege_type='CONNECT';
  IF pub_count <> 1 THEN
    RAISE EXCEPTION 'PUBLIC_CONNECT_NOT_IN_EXPECTED_PRE_REPAIR_STATE';
  END IF;
  SELECT (
    (SELECT count(*) FROM public.customers)
    + (SELECT count(*) FROM public.trading_accounts)
    + (SELECT count(*) FROM public.licenses)
    + (SELECT count(*) FROM public.payments)
    + (SELECT count(*) FROM public.subscriptions)
    + (SELECT count(*) FROM public.brokers)
  ) INTO nonempty;
  IF nonempty<>0 THEN
    RAISE EXCEPTION 'CLEAN_V7_BASELINE_HAS_CUSTOMER_OR_FINANCIAL_ROWS';
  END IF;
END
$guard$;
REVOKE CONNECT ON DATABASE abutron_v7_release_store FROM PUBLIC;
DO $guard$
DECLARE
  pub_count bigint;
  own_grant bigint;
BEGIN
  SELECT count(*) INTO pub_count
  FROM pg_database AS d
  CROSS JOIN LATERAL aclexplode(
    COALESCE(d.datacl,acldefault('d',d.datdba))
  ) AS a
  WHERE d.datname='abutron_v7_release_store'
    AND a.grantee=0 AND a.privilege_type='CONNECT';
  IF pub_count <> 0 THEN
    RAISE EXCEPTION 'PUBLIC_CONNECT_STILL_ENABLED';
  END IF;
  SELECT count(*) INTO own_grant
  FROM pg_database AS d
  CROSS JOIN LATERAL aclexplode(
    COALESCE(d.datacl,acldefault('d',d.datdba))
  ) AS a
  WHERE d.datname='abutron_v7_release_store'
    AND a.grantee='abutron_v7_release_app'::regrole
    AND a.privilege_type='CONNECT';
  IF own_grant <> 1 THEN
    RAISE EXCEPTION 'APP_CONNECT_REMOVED_UNEXPECTEDLY';
  END IF;
END
$guard$;
COMMIT;
"""


def cmd(argv: list[str], payload: str | None = None) -> str:
    p = subprocess.run(
        argv, input=payload, capture_output=True,
        text=True, check=False, timeout=30,
    )
    if p.returncode != 0:
        raise RuntimeError("NATIVE_ACL_REPAIR_COMMAND_FAILED: " + argv[0])
    return p.stdout.strip()


def code(path: str, method: str = "GET") -> int:
    try:
        with urlopen(
            Request(path, method=method), timeout=7
        ) as response:
            return response.status
    except HTTPError as error:
        return error.code


def main() -> None:
    if os.geteuid() != 0:
        raise SystemExit("ROOT_BITVISE_REQUIRED")
    if hashlib.sha256(AUDIT.read_bytes()).hexdigest() != AUDIT_SHA:
        raise SystemExit("REVIEWED_NATIVE_AUDIT_HASH_CHANGED")
    if hashlib.sha256(MAIN.read_bytes()).hexdigest() != MAIN_SHA:
        raise SystemExit("REVIEWED_LIVE_V7_MAIN_CHANGED")
    if hashlib.sha256(CONFIG.read_bytes()).hexdigest() != CONFIG_SHA:
        raise SystemExit("REVIEWED_LIVE_V7_CONFIG_CHANGED")
    for unit in (
        "postgresql.service", "redis-server.service", "caddy.service",
        "abutron-v7-api.service", "abutron-v7-backup.timer",
    ):
        cmd(["/usr/bin/systemctl", "is-active", "--quiet", unit])
    if code("https://api.abutronfx.online/") != 503:
        raise SystemExit("PUBLIC_API_NOT_SAFELY_LOCKED")
    if code("http://127.0.0.1:18110/health/ready") != 200:
        raise SystemExit("PRIVATE_API_NOT_READY_BEFORE_REPAIR")
    # Verify a fresh peer-auth connection as the ACTUAL restricted app role.
    peer_query = "SELECT current_user || ':' || current_database()"
    who = cmd([
        RUNUSER, "-u", APP, "--", PSQL,
        "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1",
        "-h", "/var/run/postgresql", "-p", "5432", "-U", APP,
        "-d", DB, "-c", peer_query,
    ])
    if who != APP + ":" + DB:
        raise SystemExit("APP_PEER_CONNECTION_NOT_VERIFIED")
    # Single transaction; guard checks precede REVOKE. Any PostgreSQL
    # exception aborts the transaction with no partial ACL mutation.
    cmd([
        RUNUSER, "-u", "postgres", "--", PSQL,
        "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1",
        "-d", DB,
    ], ACL_TRANSACTION)
    # Audit checks 12 approved tables, empty V7 finance/customer baseline,
    # restricted app role and no PUBLIC CONNECT. Never prints individual data.
    audit = cmd(["/usr/bin/python3", str(AUDIT)])
    if "V7_NATIVE_PG16_RELEASE_BASELINE_READONLY_PASS" not in audit:
        raise SystemExit("NATIVE_POST_REPAIR_AUDIT_NOT_CERTIFIED")
    fresh = cmd([
        RUNUSER, "-u", APP, "--", PSQL,
        "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1",
        "-h", "/var/run/postgresql", "-p", "5432", "-U", APP,
        "-d", DB, "-c", peer_query,
    ])
    if fresh != APP + ":" + DB:
        raise SystemExit("APP_PEER_CONNECT_LOST_AFTER_REVOKE")
    if code("http://127.0.0.1:18110/health/ready") != 200:
        raise SystemExit("PRIVATE_API_NOT_READY_AFTER_REPAIR")
    if code("http://127.0.0.1:18110/api/v1/me") != 401:
        raise SystemExit("PRIVATE_AUTH_GUARD_FAILED_AFTER_REPAIR")
    if code("http://127.0.0.1:18110/api/v1/devices", "PUT") != 423:
        raise SystemExit("PRIVATE_MUTATION_GUARD_FAILED_AFTER_REPAIR")
    if code("https://api.abutronfx.online/") != 503:
        raise SystemExit("PUBLIC_API_EXPOSED_AFTER_REPAIR")
    print("V7_NATIVE_PUBLIC_DATABASE_CONNECT_REVOKED_PASS")
    print("EXPLICIT_APP_CONNECT_PRESERVED; NATIVE_APP_PEER_AUTH_PASS")
    print("V7_NATIVE_PG16_RELEASE_BASELINE_READONLY_PASS")
    print("PUBLIC_API_STILL_503; PRIVATE_READY_200; MUTATIONS_423")
    print("NO_DB_TABLE_UPDATES; NO_CADDY_OR_SERVER_RESTART")
    print("HISTORICAL_CUSTOMER_RESTORE_AND_SECURITY_APPROVAL_STILL_PENDING")


if __name__ == "__main__":
    main()
