#!/usr/bin/env bash
# Remove exactly ONE controlled synthetic email-verification customer.
# ROOT Bitvise only; NEVER alters Caddy, brokers, live trade or payments.
set -Eeuo pipefail
umask 077
test "$(id -u)" -eq 0 || { echo ROOT_BITVISE_REQUIRED; exit 1; }
systemctl is-active --quiet postgresql
systemctl is-active --quiet abutron-v7-api.service
STATE=/home/dcagent/abutron-recovery/validation/.v7_billing_owned_mail_test_20261022.json
test "$(stat -c '%a %U:%G' "$STATE")" = '600 dcagent:dcagent'
CUSTOMER_ID="$(python3 - "$STATE" <<'PY'
import json,sys,uuid
s=json.load(open(sys.argv[1]))
assert s["purpose"]=="V7_CONTROLLED_TEST_REGISTER_REAL_MAIL"
assert s["email"]=="<email>"
assert s["native_registration_status"]==201
assert s["real_inbox_proven"] is True
assert s["email_token_redeemed"] is True
assert s["private_login_tested"] is True
assert s["test_customer_cleanup_required"] is True
assert "password" not in s
print(str(uuid.UUID(s["customer_id"])))
PY
)"
test -n "$CUSTOMER_ID"
runuser -u postgres -- /usr/bin/psql -X -q -v ON_ERROR_STOP=1 -d abutron_v7_release_store <<SQL
BEGIN;
SET LOCAL statement_timeout = '12s';
SET LOCAL lock_timeout = '3s';
DO \$guard\$
DECLARE
  matches integer;
  linked_rows bigint;
  foreign_record record;
BEGIN
  SELECT count(*) INTO matches FROM public.customers
  WHERE id = '$CUSTOMER_ID'::uuid
    AND email = '<email>'
    AND full_name = 'Abutron V7 Controlled Mailbox Test'
    AND role = 'CUSTOMER'
    AND is_active = TRUE
    AND created_at > now() - interval '12 hours';
  IF matches <> 1 THEN RAISE EXCEPTION 'TEST_CUSTOMER_IDENTITY_MISMATCH'; END IF;
  FOR foreign_record IN
    SELECT conrelid::regclass AS tablename, a.attname AS columnname
    FROM pg_constraint c JOIN pg_attribute a
      ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
    WHERE c.contype = 'f'
      AND c.confrelid='public.customers'::regclass
      AND array_length(c.conkey,1)=1
  LOOP
    EXECUTE format('SELECT count(*) FROM %s WHERE %I = $1',
       foreign_record.tablename,foreign_record.columnname)
    INTO linked_rows USING '$CUSTOMER_ID'::uuid;
    IF linked_rows <> 0 THEN
       RAISE EXCEPTION 'TEST_CUSTOMER_HAS_DEPENDENT_ROWS';
    END IF;
  END LOOP;
END
\$guard\$;
DELETE FROM public.customers
WHERE id='$CUSTOMER_ID'::uuid
  AND email='<email>'
  AND full_name='Abutron V7 Controlled Mailbox Test'
  AND role='CUSTOMER'
  AND is_active=TRUE;
COMMIT;
SQL
COUNT="$(runuser -u postgres -- /usr/bin/psql -X -A -t -v ON_ERROR_STOP=1 -d abutron_v7_release_store -c "SELECT count(*) FROM public.customers WHERE id='$CUSTOMER_ID'::uuid")"
test "$COUNT" = 0 || { echo QA_TEST_RECORD_STILL_PRESENT; exit 1; }
runuser -u dcagent -- python3 - "$STATE" <<'PY'
import json,os,sys
from datetime import datetime,timezone
p=sys.argv[1]
s=json.load(open(p))
s["test_customer_cleanup_required"]=False
s["cleanup_verified"]=True
s["cleanup_at_utc"]=datetime.now(timezone.utc).isoformat()
tmp=p+".verified_tmp"
with open(tmp,"x") as f: json.dump(s,f,indent=2)
os.chmod(tmp,0o600)
os.replace(tmp,p)
PY
echo V7_REAL_MAILBOX_TEST_CLEANUP_PASS
echo 'TEST_CUSTOMER_REMOVED; MAIL_E2E_EVIDENCE_RETAINED; PUBLIC_API_UNCHANGED'
