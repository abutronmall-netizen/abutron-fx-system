#!/usr/bin/env python3
"""One-time removal of exactly one consented synthetic V7 email test record.

Run ONLY as root from verified local Bitvise handoff; this command will not
change public routing, services, emails, brokers, payments or trading.
All SQL sent via subprocess stdin: no shell interpolation of PL/pgSQL $1.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

STATE = Path(
    "/home/dcagent/abutron-recovery/validation/.v7_billing_owned_mail_test_20261022.json"
)
DB = "abutron_v7_release_store"
EXPECTED_EMAIL = "<email>"
EXPECTED_NAME = "Abutron V7 Controlled Mailbox Test"


def pg(sql: str) -> str:
    p = subprocess.run(
        [
            "/usr/sbin/runuser", "-u", "postgres", "--",
            "/usr/bin/psql", "-X", "-q", "-A", "-t",
            "-v", "ON_ERROR_STOP=1", "-d", DB,
        ],
        input=sql,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if p.returncode != 0:
        # Do not echo SQL, credentials or unexpected DB diagnostics.
        raise RuntimeError("SAFE_QA_CLEANUP_SQL_FAILED_TRANSACTION_ROLLED_BACK")
    return p.stdout.strip()


def main() -> None:
    if os.geteuid() != 0:
        raise RuntimeError("ROOT_BITVISE_REQUIRED")
    st = STATE.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != 1000 or stat.S_IMODE(st.st_mode) != 0o600:
        raise RuntimeError("QA_STATE_OWNER_OR_MODE_CHANGED")
    s = json.loads(STATE.read_text())
    assert s.get("purpose") == "V7_CONTROLLED_TEST_REGISTER_REAL_MAIL"
    assert s.get("email") == EXPECTED_EMAIL
    assert s.get("native_registration_status") == 201
    assert s.get("real_inbox_proven") is True
    assert s.get("email_token_redeemed") is True
    assert s.get("private_login_tested") is True
    assert s.get("test_customer_cleanup_required") is True
    assert not s.get("cleanup_verified", False)
    assert "password" not in s
    unique_id = str(uuid.UUID(s["customer_id"]))
    for unit in ("postgresql", "abutron-v7-api.service"):
        r = subprocess.run(
            ["/usr/bin/systemctl", "is-active", "--quiet", unit],
            check=False,
            timeout=5,
        )
        if r.returncode != 0:
            raise RuntimeError("REQUIRED_PRIVATE_SERVICE_DOWN")
    # The canonical UUID is the ONLY substituted value. It cannot inject SQL.
    # The DO block and its dynamic $1 placeholders are sent unexpanded via stdin.
    sql = r"""
BEGIN;
SET LOCAL statement_timeout = '12s';
SET LOCAL lock_timeout = '3s';
DO $guard$
DECLARE
  matches integer;
  linked_rows bigint;
  removed integer;
  foreign_record record;
BEGIN
  SELECT count(*) INTO matches
  FROM public.customers
  WHERE id = '@@UUID@@'::uuid
    AND email = '<email>'
    AND full_name = 'Abutron V7 Controlled Mailbox Test'
    AND role = 'CUSTOMER'
    AND is_active IS TRUE
    AND created_at > now() - interval '12 hours';
  IF matches <> 1 THEN
    RAISE EXCEPTION 'TEST_CUSTOMER_IDENTITY_MISMATCH';
  END IF;
  FOR foreign_record IN
    SELECT c.conrelid::regclass AS tablename, a.attname AS columnname
    FROM pg_constraint AS c
    JOIN pg_attribute AS a
      ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
    WHERE c.contype = 'f'
      AND c.confrelid = 'public.customers'::regclass
      AND array_length(c.conkey, 1) = 1
  LOOP
    EXECUTE format('SELECT count(*) FROM %s WHERE %I = $1',
                   foreign_record.tablename, foreign_record.columnname)
      INTO linked_rows USING '@@UUID@@'::uuid;
    IF linked_rows <> 0 THEN
      RAISE EXCEPTION 'TEST_CUSTOMER_HAS_DEPENDENT_RECORDS';
    END IF;
  END LOOP;
  DELETE FROM public.customers
  WHERE id = '@@UUID@@'::uuid
    AND email = '<email>'
    AND full_name = 'Abutron V7 Controlled Mailbox Test'
    AND role = 'CUSTOMER'
    AND is_active IS TRUE
    AND created_at > now() - interval '12 hours';
  GET DIAGNOSTICS removed = ROW_COUNT;
  IF removed <> 1 THEN
    RAISE EXCEPTION 'TEST_CUSTOMER_DELETE_COUNT_NOT_ONE';
  END IF;
END;
$guard$;
COMMIT;
""".replace("@@UUID@@", unique_id)
    pg(sql)
    post = pg(
        "SELECT count(*) FROM public.customers WHERE id = '"
        + unique_id + "'::uuid;"
    )
    if post != "0":
        raise RuntimeError("TEST_CUSTOMER_STILL_PRESENT_AFTER_COMMIT")
    s["test_customer_cleanup_required"] = False
    s["cleanup_verified"] = True
    s["cleanup_at_utc"] = datetime.now(timezone.utc).isoformat()
    temp = STATE.with_name(STATE.name + ".verified_pending")
    if temp.exists():
        raise RuntimeError("TEST_EVIDENCE_TEMP_ALREADY_EXISTS")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(s, f, indent=2)
        f.write("\n")
    os.chown(temp, st.st_uid, st.st_gid)
    os.replace(temp, STATE)
    print("V7_REAL_MAILBOX_TEST_CLEANUP_PASS")
    print("EXACT_SYNTHETIC_CUSTOMER_REMOVED; MAIL_EVIDENCE_PRESERVED")
    print("NO_PUBLIC_ROUTING_OR_TRADING_OR_PAYMENT_CHANGES")


if __name__ == "__main__":
    main()
