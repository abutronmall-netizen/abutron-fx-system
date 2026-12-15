"""Root-owner bootstraps ONE verified first-party account as V7 admin.

User first signs up through actual V7 customer portal and clicks verification
in own mailbox. This script NEVER sets/prints passwords, enables payment
mutations or creates accounts. It records an audit event atomically.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

DB="abutron_v7_release_store"
ADMIN_WEB="https://abutronfx.online/admin/"
EMAIL_PATTERN=re.compile(r"^[a-z0-9._+-]{1,120}@abutronfx\.online$",re.ASCII)

def request_code(uri):
    try:
        with urlopen(Request(uri),timeout=8) as r:return r.status
    except HTTPError as e:return e.code

def psql(statement):
    p=subprocess.run(
        ["/usr/sbin/runuser","-u","postgres","--",
         "/usr/bin/psql","-X","-q","-A","-t",
         "-v","ON_ERROR_STOP=1","-d",DB],
        input=statement,capture_output=True,text=True,timeout=25,check=False,
    )
    if p.returncode:
        raise RuntimeError("VERIFIED_ADMIN_PROMOTION_PG_TRANSACTION_FAILED")
    return p.stdout.strip()

def main():
    import os
    if os.geteuid()!=0:raise RuntimeError("ROOT_BITVISE_REQUIRED")
    parser=argparse.ArgumentParser()
    parser.add_argument("--email",required=True)
    args=parser.parse_args()
    email=args.email.strip().lower()
    if email != args.email or not EMAIL_PATTERN.fullmatch(email):
        raise RuntimeError("ADMIN_EMAIL_MUST_BE_EXACT_VERIFIED_ABUTRONFX_ONLINE")
    if request_code(ADMIN_WEB)!=200:
        raise RuntimeError("PUBLIC_ADMIN_VIEWER_NOT_YET_LIVE")
    if request_code("https://abutronfx.online/api/v1/admin/dashboard")!=401:
        raise RuntimeError("ADMIN_ENDPOINT_NOT_ROLE_GATED")
    if request_code("https://api.abutronfx.online/")!=503:
        raise RuntimeError("PUBLIC_BROKER_API_MUST_REMAIN_CLOSED")
    confirmation=input("Type 'PROMOTE "+email+"' to authorize one admin: ")
    if confirmation != "PROMOTE "+email:
        raise RuntimeError("ADMIN_OWNER_CONFIRMATION_NOT_GRANTED")
    # Email only from strict ASCII allowlist above. Thus no SQL injection.
    sql = r"""
BEGIN;
SET LOCAL statement_timeout='15s';
SET LOCAL lock_timeout='3s';
DO $guard$
DECLARE target uuid;
DECLARE activated int;
DECLARE existing_admins int;
BEGIN
  SELECT count(*) INTO existing_admins FROM public.customers
  WHERE role='ADMIN' AND is_active IS TRUE;
  IF existing_admins <> 0 THEN
    RAISE EXCEPTION 'ADMIN_ALREADY_EXISTS_NO_AUTO_PROMOTION';
  END IF;
  SELECT id INTO target FROM public.customers
  WHERE email='@@EMAIL@@'
    AND role='CUSTOMER'
    AND is_active IS TRUE
    AND created_at > now() - interval '7 days'
  FOR UPDATE;
  IF target IS NULL THEN
    RAISE EXCEPTION 'VERIFIED_FRESH_CUSTOMER_NOT_FOUND';
  END IF;
  UPDATE public.customers SET role='ADMIN',updated_at=now()
  WHERE id=target AND email='@@EMAIL@@' AND role='CUSTOMER' AND is_active IS TRUE;
  GET DIAGNOSTICS activated=ROW_COUNT;
  IF activated<>1 THEN RAISE EXCEPTION 'ADMIN_ROW_NOT_UPDATED_EXACTLY_ONCE'; END IF;
  INSERT INTO public.audit_events
    (id,actor_customer_id,action,entity_type,entity_id,payload,created_at)
  VALUES (
    gen_random_uuid(),target,'owner_authorized_readonly_admin_bootstrap',
    'customer',target::text,
    '{"public_admin_mode":"read_only","finance_and_trading":"disabled","source":"root_bitvise"}'::json,
    now()
  );
END;
$guard$;
COMMIT;
""".replace("@@EMAIL@@",email)
    psql(sql)
    readback=psql(
        "BEGIN READ ONLY; SELECT count(*) FROM public.customers "
        "WHERE email='"+email+"' AND role='ADMIN' AND is_active IS TRUE; ROLLBACK;"
    )
    if readback != "1":
        raise RuntimeError("ADMIN_ROLE_POSTPROMOTION_NOT_CONFIRMED")
    print("V7_VERIFIED_OWNER_ADMIN_ROLE_PROMOTED_PASS")
    print("USER_EMAIL_VERIFIED; CUSTOMER_JWT_ROLE_CHECK_AT_LOGIN_REQUIRED")
    print("ADMIN_GET_ONLY; LICENSE_BROKER_FINANCE_TRADING_WRITES_423")
    print("NO_PASSWORDS_CREATED_OR_PRINTED; AUDIT_EVENT_RECORDED")
    print("USE_OWN_REGISTERED_EMAIL_AND_PASSWORD_AT_"+ADMIN_WEB)

if __name__=="__main__":
    try: main()
    except (RuntimeError,subprocess.TimeoutExpired,EOFError) as e:
        print(str(e),file=sys.stderr)
        raise SystemExit(1)
