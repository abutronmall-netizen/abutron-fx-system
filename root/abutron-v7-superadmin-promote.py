"""Root-only audit-trail promotion of a VERIFIED existing Gmail user to V7 SUPERADMIN.

No account/password creation, no email proof bypass. Must FIRST install the
reviewed superadmin backend/model and admin bundle. Trading/billing remains
read-only locked. Supports only the exact user-selected Gmail account.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

TARGET = "<email>"
DB = "abutron_v7_release_store"
BASE = Path("/opt/abutron/v7/backend/app")
MODEL_SHA = "1e202bf257aed07374923127eae35a0b3202f87c6c81875ce5b55551ce45eca1"
SEC_SHA = "fd226daff<num>ef161d9709cb165f60a31a56fe9952c14e487a9f26d7ccd8"
CADDY_SHA = "5ce495d0c20f03994c65d43555d7c97ec<num>f465182ebe8d9d9d5aeb2e42"
ADMIN_INDEX_SHA = "f6f2bc57b145f899a407bd7e026263b39e32df10a552a8957e5ac06dcddac74c"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def psql(sql: str) -> str:
    r = subprocess.run(
        [
            "/usr/sbin/runuser", "-u", "postgres", "--",
            "/usr/bin/psql", "-X", "-q", "-A", "-t",
            "-v", "ON_ERROR_STOP=1", "-d", DB,
        ],
        input=sql, text=True, capture_output=True,
        timeout=20, check=False,
    )
    if r.returncode:
        raise RuntimeError("DB_PROMOTION_TRANSACTION_NOT_COMPLETED_CHECK_PRIVILEGED_LOG")
    return r.stdout.strip()


def http(url: str, method="GET"):
    try:
        with urlopen(Request(url, method=method), timeout=7) as r:
            return r.status
    except HTTPError as e:
        return e.code


# Literal target email is hardcoded and not user-controlled SQL input.
PROMOTE_SQL = r"""
BEGIN;
SET LOCAL statement_timeout = '15s';
SET LOCAL lock_timeout = '4s';
DO $guard$
DECLARE
  target_id uuid;
  count_found integer;
  count_super integer;
  count_updated integer;
  current_width integer;
BEGIN
  SELECT character_maximum_length INTO current_width
  FROM information_schema.columns
  WHERE table_schema='public' AND table_name='customers' AND column_name='role';
  IF current_width<>16 THEN
    RAISE EXCEPTION 'SUPERADMIN_ROLE_SCHEMA_NOT_INSTALLED';
  END IF;
  SELECT count(*) INTO count_super
  FROM public.customers WHERE role='SUPERADMIN';
  IF count_super<>0 THEN
    RAISE EXCEPTION 'SUPERADMIN_ALREADY_PRESENT_REVIEW_MANUALLY';
  END IF;
  SELECT count(*) INTO count_found
  FROM public.customers
  WHERE email='<email>'
    AND is_active IS TRUE
    AND role IN ('CUSTOMER','ADMIN');
  IF count_found<>1 THEN
    RAISE EXCEPTION 'TARGET_CUSTOMER_NOT_REGISTERED_OR_EMAIL_NOT_VERIFIED';
  END IF;
  SELECT id INTO target_id
  FROM public.customers
  WHERE email='<email>'
    AND is_active IS TRUE
    AND role IN ('CUSTOMER','ADMIN')
  FOR UPDATE;
  IF target_id IS NULL THEN RAISE EXCEPTION 'TARGET_NOT_FOUND_FOR_UPDATE'; END IF;

  UPDATE public.customers
  SET role='SUPERADMIN', updated_at=now()
  WHERE id=target_id AND email='<email>'
    AND is_active IS TRUE AND role IN ('CUSTOMER','ADMIN');
  GET DIAGNOSTICS count_updated=ROW_COUNT;
  IF count_updated<>1 THEN
    RAISE EXCEPTION 'EXACTLY_ONE_TARGET_ROW_REQUIRED';
  END IF;
  INSERT INTO public.audit_events
      (id,actor_customer_id,action,entity_type,entity_id,payload,created_at)
  VALUES (
      gen_random_uuid(), target_id,
      'owner_root_authorized_superadmin_promotion',
      'customer', target_id::text,
      '{"role":"SUPERADMIN","read_only_public_release":true,"broker_order_enabled":false,"payments_enabled":false,"owner_confirmed":true}'::json,
      now()
  );
END;
$guard$;
COMMIT;
"""


def main():
    if os.geteuid() != 0:
        raise SystemExit("ROOT_BITVISE_REQUIRED")
    for file, expected in (
        (BASE / "models.py", MODEL_SHA),
        (BASE / "security.py", SEC_SHA),
        (Path("/etc/caddy/Caddyfile"), CADDY_SHA),
        (Path("/var/www/abutron-v7/admin/index.html"), ADMIN_INDEX_SHA),
    ):
        if sha(file) != expected:
            raise RuntimeError("NATIVE_REVIEWED_SUPERADMIN_BUILD_NOT_INSTALLED")
    if http("https://abutronfx.online/admin/") != 200:
        raise RuntimeError("PUBLIC_ADMIN_LOGIN_NOT_AVAILABLE")
    if http("https://abutronfx.online/api/v1/admin/dashboard") != 401:
        raise RuntimeError("ADMIN_AUTHENTICATION_NOT_ENFORCED")
    if http("https://api.abutronfx.online/") != 503:
        raise RuntimeError("BROKER_API_NOT_BLOCKED")
    if http("https://abutronfx.online/api/v1/admin/brokers", "POST") != 423:
        raise RuntimeError("ADMIN_WRITES_NOT_LOCKED")
    if http("http://127.0.0.1:18110/health/ready") != 200:
        raise RuntimeError("NATIVE_API_UNHEALTHY")

    # Avoid querying or printing any password hash. is_active is set only
    # by production verify-email endpoint after signed proof redemption.
    before = psql("""
BEGIN READ ONLY;
SELECT role || ':' || is_active
FROM public.customers WHERE email='<email>';
ROLLBACK;
""")
    if before not in ("CUSTOMER:true", "ADMIN:true"):
        raise RuntimeError("TARGET_ACCOUNT_MUST_EXIST_AND_BE_EMAIL_VERIFIED")
    answer = input(
        "Type exactly 'PROMOTE <email> TO SUPERADMIN' "
        "to authorize this privileged role change: "
    )
    if answer != "PROMOTE <email> TO SUPERADMIN":
        raise RuntimeError("SUPERADMIN_PROMOTION_NOT_CONFIRMED_BY_ROOT_OPERATOR")

    psql(PROMOTE_SQL)
    print("ABUTRONCLOUD_SUPERADMIN_TRANSACTION_COMMITTED")
    after = psql("""
BEGIN READ ONLY;
SELECT role || ':' || is_active
FROM public.customers WHERE email='<email>';
SELECT count(*) FROM public.audit_events
WHERE action='owner_root_authorized_superadmin_promotion'
AND actor_customer_id=(SELECT id FROM public.customers
   WHERE email='<email>');
ROLLBACK;
""")
    if after.splitlines() != ["SUPERADMIN:true", "1"]:
        raise RuntimeError("PROMOTION_COMMITTED_BUT_READBACK_NEEDS_MANUAL_REVIEW")
    if http("https://abutronfx.online/api/v1/admin/dashboard") != 401:
        raise RuntimeError("ADMIN_GATE_CHANGED_AFTER_PROMOTION")
    if http("https://api.abutronfx.online/") != 503:
        raise RuntimeError("BROKER_API_GATE_CHANGED_AFTER_PROMOTION")
    print("ABUTRONCLOUD_GMAIL_VERIFIED_SUPERADMIN_ACTIVE")
    print("ROLE_SUPERADMIN_READBACK_PASS; EXACT_AUDIT_EVENT_PASS")
    print("SIGN_OUT_AND_SIGN_IN_AT_HTTPS://ABUTRONFX.ONLINE/ADMIN/")
    print("LICENSE_TRADING_PAYMENT_MUTATIONS_STILL_423")


if __name__ == "__main__":
    main()
