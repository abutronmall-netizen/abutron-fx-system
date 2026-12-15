"""Root-only V7 first REAL Resend provider-email + local registration QA.

Uses Resend's documented <email> SIMULATED delivery target.
No real customer email, no public Caddy release, no trading/orders/billing.
All credentials, tokens and PII stay local and are never logged.
A single synthetic customer in native PostgreSQL is deleted in finally.
"""
from __future__ import annotations

import json
import os
import secrets
import stat
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if os.geteuid() != 0:
    raise SystemExit("DIRECT_ROOT_BITVISE_REQUIRED")
if sys.version_info < (3,12):
    raise SystemExit("PYTHON_3_12_REQUIRED")

MAIL = Path("/etc/abutron/v7-email.env")
API = Path("/etc/abutron/v7-api.env")
ROOT = "http://127.0.0.1:18110"
TEST_EMAIL = "<email>"   # official Resend simulated delivered event
DB = "abutron_v7_release_store"
PY = "/opt/abutron/v7/venv/bin/python"

def read_root_env(path: Path) -> dict[str,str]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or (info.st_mode & 0o777) != 0o600:
        raise RuntimeError("ROOT_ENV_METADATA_INSECURE")
    env: dict[str,str] = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise RuntimeError("ENV_FORMAT_REJECTED")
        name, value = line.split("=",1)
        if not name.startswith("ABUTRON_") or not value or name in env:
            raise RuntimeError("ENV_NAME_OR_VALUE_INVALID")
        env[name] = value
    return env

def pg(sql: str) -> str:
    proc = subprocess.run(
        ["/usr/sbin/runuser","-u","postgres","--",
         "/usr/bin/psql","-X","-A","-t","-v","ON_ERROR_STOP=1",
         "-d",DB,"-c",sql],
        capture_output=True, text=True, timeout=10, check=False
    )
    if proc.returncode:
        raise RuntimeError("NATIVE_PG_ACCESS_FAILED")
    return proc.stdout.strip()

def http(path: str, method: str="GET", payload=None, token: str|None=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept":"application/json"}
    if payload is not None:
        headers["Content-Type"]="application/json"
    if token is not None:
        headers["Authorization"]="Bearer "+token
    req = Request(ROOT+path,data=data,headers=headers,method=method)
    try:
        with urlopen(req,timeout=8) as r:
            raw = r.read(100_000)
            return r.status, (json.loads(raw) if raw else {})
    except HTTPError as exc:
        # No sensitive body or headers are printed.
        return exc.code, {}

def ensure(condition: bool, code: str):
    if not condition:
        raise RuntimeError(code)

def public_api_locked() -> bool:
    # Verified HTTPS only; never bypass certificate verification.
    try:
        with urlopen("https://api.abutronfx.online/", timeout=7) as r:
            return r.status == 503
    except HTTPError as exc:
        return exc.code == 503

def service_ready():
    proc = subprocess.run(
        ["/usr/bin/systemctl","is-active","abutron-v7-api.service"],
        capture_output=True,text=True,timeout=5,check=False
    )
    ensure(proc.stdout.strip()=="active","NATIVE_API_SERVICE_NOT_ACTIVE")
    s,data=http("/health/ready")
    ensure(s==200 and data.get("status")=="ready","NATIVE_DB_REDIS_NOT_READY")
    ensure(http("/api/v1/me")[0]==401,"AUTH_GUARD_NOT_401")
    ensure(http("/docs")[0]==404,"API_DOCS_NOT_DISABLED")
    ensure(http("/api/v1/internal/billing/payment-confirmed","POST",{})[0]==423,
           "FINANCIAL_MUTATION_NOT_LOCKED")
    ensure(public_api_locked(),"PUBLIC_API_NOT_LOCKED")

def main():
    # Avoid ever displaying the key, token, password, or real customer metadata.
    os.umask(0o077)
    mail=read_root_env(MAIL)
    service=read_root_env(API)
    ensure(mail.get("ABUTRON_RESEND_API_KEY","").startswith("re_"),
           "RESEND_KEY_MISSING")
    ensure(mail.get("ABUTRON_VERIFICATION_FROM_EMAIL")==
           "<email>", "RESEND_FROM_MISMATCH")
    ensure(mail.get("ABUTRON_PUBLIC_BASE_URL")=="https://abutronfx.online",
           "VERIFICATION_BASE_MISMATCH")
    ensure(service.get("ABUTRON_ENV")=="production" and
           "abutron_v7_release_store" in service.get("ABUTRON_DATABASE_URL",""),
           "PROD_DB_CONFIG_MISMATCH")

    service_ready()
    ensure(pg("SELECT count(*) FROM public.customers WHERE email='<email>'")=="0",
           "TEST_RECIPIENT_ALREADY_PRESENT_DO_NOT_OVERWRITE")
    email_sent=False
    created_id=None
    try:
        pwd=secrets.token_urlsafe(32)
        status,response=http("/api/v1/auth/register","POST",{
            "email":TEST_EMAIL,
            "full_name":"Isolated Verification Test",
            "password":pwd
        })
        # The database transaction happens before provider delivery, so clean
        # the synthetic row even if the API returns provider-failure HTTP503.
        maybe_id=pg("SELECT id FROM public.customers WHERE email='<email>'")
        if maybe_id:
            created_id=uuid.UUID(maybe_id)
        ensure(status==201, f"PROVIDER_REGISTRATION_STATUS_{status}")
        ensure(created_id is not None,"NO_TEST_CUSTOMER_INSERTED")
        ensure(str(created_id)==str(response["id"]),"REGISTRATION_ID_MISMATCH")
        ensure(response["is_active"] is False, "UNVERIFIED_ACCOUNT_AUTO_ACTIVATED")
        email_sent=True
        print("NATIVE_V7_REAL_RESEND_SEND_ACCEPTED via register201")
        ensure(http("/api/v1/auth/login","POST",{
            "email":TEST_EMAIL,"password":pwd})[0]==401, "PREVERIFY_LOGIN_ALLOWED")

        # Synthetic proof is generated locally, not extracted from the email.
        # This tests token validation but NOT a human mailbox click.
        import jwt
        now=datetime.now(UTC)
        proof=jwt.encode({
            "sub":str(created_id), "email":TEST_EMAIL,
            "purpose":"abutron_email_verification_v1",
            "iat":now, "exp":now+timedelta(minutes=10)
        },service["ABUTRON_JWT_SECRET"],algorithm="HS256")
        ensure(http("/api/v1/auth/verify-email","POST",{"token":proof})[0]==200,
               "EMAIL_PROOF_REJECTED")
        ensure(http("/api/v1/auth/verify-email","POST",{"token":proof})[0]==400,
               "EMAIL_PROOF_REPLAY_ALLOWED")
        status,login=http("/api/v1/auth/login","POST",{
            "email":TEST_EMAIL,"password":pwd})
        ensure(status==200 and login.get("access_token"),"VERIFIED_LOGIN_FAILURE")
        bearer=login["access_token"]
        own_status,own=http("/api/v1/me",token=bearer)
        ensure(own_status==200 and own["id"]==str(created_id),
               "VERIFIED_CUSTOMER_OWNERSHIP_ERROR")
        ensure(http("/api/v1/admin/dashboard",token=bearer)[0]==403,
               "ADMIN_NOT_PROTECTED")
        ensure(http("/api/v1/accounts","POST",{
            "broker_id":str(uuid.uuid4()),"broker_login":"unverified-test",
            "server_name":"NeverLive"
        },token=bearer)[0]==423, "BROKER_UNVERIFIED_LINK_ALLOWED")
        ensure(http("/api/v1/internal/billing/payment-confirmed","POST",{})[0]==423,
               "PAYMENT_NOT_LOCKED")
        print("NATIVE_V7_REAL_PG_REDIS_E2E_PASS proof200 replay400 login200 own200 admin403 broker423 finance423")
        print("Mailbox click and independent deliverability remain NOT_CERTIFIED")
    finally:
        # Always clean newly generated test customer (including a send-failure
        # rollback path), without deleting any other customer.
        if created_id is None:
            maybe_id=pg("SELECT id FROM public.customers WHERE email='<email>'")
            if maybe_id:
                created_id=uuid.UUID(maybe_id)
        if created_id is not None:
            escaped=str(created_id)
            pg("DELETE FROM public.customers WHERE id='"+escaped+"' AND email='<email>'")
            ensure(pg("SELECT count(*) FROM public.customers WHERE id='"+escaped+"'")=="0",
                   "SYNTHETIC_CUSTOMER_CLEANUP_FAILED")
            print("SYNTHETIC_TEST_CUSTOMER_CLEANED")
        if email_sent:
            print("RESEND_SIMULATED_DELIVERY_CHECK_NEEDS_PROVIDER_EVENT_CONFIRMATION")

if __name__=="__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - suppress any sensitive traceback
        # Never emit exception details that might contain request credentials.
        msg=str(error)
        if not (msg.isupper() or msg.startswith("PROVIDER_REGISTRATION_STATUS_")):
            msg=type(error).__name__
        print("V7_E2E_FAIL_CLOSED",msg,file=sys.stderr)
        sys.exit(1)
