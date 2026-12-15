"""Root-only read-only inspection of NATIVE PG16 release baseline.

No DB modifications, secrets, external services or account information shown.
Do not confuse this baseline inspection with historical customer DR recovery.
"""
from __future__ import annotations

import json
import os
import subprocess

EXPECTED = (
    "audit_events", "billing_plans", "brokers", "customers", "devices",
    "licenses", "notification_attempts", "notifications", "outbox_events",
    "payments", "subscriptions", "trading_accounts",
)
SQL = """
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '15s';
SELECT json_build_object(
  'database', current_database(),
  'version', current_setting('server_version_num')::integer,
  'tables', (SELECT json_agg(table_name ORDER BY table_name)
    FROM information_schema.tables
    WHERE table_schema='public' AND table_type='BASE TABLE'),
  'customers', (SELECT count(*) FROM public.customers),
  'trading_accounts', (SELECT count(*) FROM public.trading_accounts),
  'licenses', (SELECT count(*) FROM public.licenses),
  'payments', (SELECT count(*) FROM public.payments),
  'subscriptions', (SELECT count(*) FROM public.subscriptions),
  'brokers', (SELECT count(*) FROM public.brokers),
  'app_role', (SELECT json_build_object(
     'exists', true,
     'superuser', rolsuper, 'createdb', rolcreatedb,
     'createrole', rolcreaterole, 'canlogin', rolcanlogin)
    FROM pg_roles WHERE rolname='abutron_v7_release_app'),
  'public_can_connect',
    (SELECT EXISTS (
      SELECT 1
      FROM pg_database AS db
      CROSS JOIN LATERAL aclexplode(
        COALESCE(db.datacl,acldefault('d',db.datdba))
      ) AS acl
      WHERE db.datname=current_database()
        AND acl.grantee=0
        AND acl.privilege_type='CONNECT'
    ))
);
ROLLBACK;
"""


def main():
    if os.geteuid() != 0:
        raise SystemExit("ROOT_BITVISE_REQUIRED")
    p = subprocess.run(
        ["/usr/bin/systemctl","is-active","--quiet","postgresql.service"],
        check=False,
        timeout=5,
    )
    if p.returncode != 0:
        raise SystemExit("NATIVE_POSTGRES_UNAVAILABLE")
    role_script = [
        "/usr/sbin/runuser", "-u", "postgres", "--",
        "/usr/bin/psql", "-X", "-A", "-t", "-q",
        "-v", "ON_ERROR_STOP=1", "-d", "abutron_v7_release_store",
    ]
    p = subprocess.run(
        role_script, input=SQL,
        capture_output=True, text=True, check=False, timeout=25,
    )
    if p.returncode != 0:
        raise SystemExit("READONLY_NATIVE_POSTGRES_AUDIT_SQL_FAILED")
    lines = [line.strip() for line in p.stdout.splitlines() if line.strip()]
    if len(lines) != 1:
        raise SystemExit("UNEXPECTED_POSTGRES_RESPONSE")
    info = json.loads(lines[0])
    if info["database"] != "abutron_v7_release_store":
        raise SystemExit("WRONG_DATABASE")
    if not 160000 <= info["version"] < 170000:
        raise SystemExit("WRONG_POSTGRES_MAJOR_VERSION")
    if tuple(info["tables"]) != EXPECTED:
        raise SystemExit("NATIVE_RELEASE_SCHEMA_MISMATCH")
    for name in ("customers","trading_accounts","licenses","payments",
                 "subscriptions","brokers"):
        if info[name] != 0:
            raise SystemExit("NONEMPTY_NATIVE_RELEASE_BASELINE_"+name.upper())
    role = info["app_role"]
    if not role or role["superuser"] or role["createdb"] or role["createrole"]:
        raise SystemExit("NATIVE_RELEASE_ROLE_PRIVILEGE_RISK")
    if info["public_can_connect"] is not False:
        raise SystemExit("PUBLIC_DATABASE_CONNECT_NOT_REVOKED")
    print("V7_NATIVE_PG16_RELEASE_BASELINE_READONLY_PASS")
    print("POSTGRES16 tables=12 baseline_customer_finance_rows=0")
    print("APP_ROLE_NON_SUPERUSER; PUBLIC_DATABASE_CONNECT_REVOKED")
    print("NO_HISTORICAL_CUSTOMER_DATA_RECOVERY_CERTIFIED")
    print("READONLY_SQL; NO_DATABASE_MUTATIONS")


if __name__ == "__main__":
    main()
