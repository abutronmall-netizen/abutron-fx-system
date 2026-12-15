"""Operator session authentication for the APEX portal.

Read-only dashboard access only. No broker or order authority.
Secrets never go to logs or API responses.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import struct
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import bcrypt

AUTH_DIR = Path(os.environ.get("APEX_OPERATOR_AUTH_DIR", "/home/apexagent/apex-operator-auth"))
USERS_FILE = Path(os.environ.get("APEX_OPERATOR_USERS_FILE", "/var/lib/apex/operator-auth/users.json"))
SESSION_DIR = AUTH_DIR / "sessions"
AUDIT_FILE = AUTH_DIR / "audit.jsonl"
COOKIE_NAME = "apex_ops_session"
CSRF_COOKIE = "apex_ops_csrf"
SESSION_HOURS = 8
IDLE_SECONDS = 3600
LOGIN_WINDOW = 15 * 60
LOGIN_MAX_FAILURES = 10
USERNAME_RE = re.compile(
    r"^(?:[a-z][a-z0-9._-]{1,31}|[a-z0-9._%+\-]{1,64}@[a-z0-9.\-]+\.[a-z]{2,24})$"
)


def normalize_username(username: str) -> str:
    return (username or "").strip()


def totp_is_required(user: dict) -> bool:
    """TOTP is optional per user. totp_required=false skips the code, including a blank one."""
    if not isinstance(user, dict):
        return True
    if "totp_required" in user and user.get("totp_required") is not None:
        return bool(user.get("totp_required"))
    return bool(str(user.get("totp_secret") or "").strip())
_failures: dict[str, list[float]] = {}


def _now() -> float:
    return time.time()


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_dirs() -> None:
    AUTH_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    SESSION_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(AUTH_DIR, 0o700)
        os.chmod(SESSION_DIR, 0o700)
    except OSError:
        pass


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    try:
        if not isinstance(password, str) or not isinstance(hashed, str) or not hashed:
            return False
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
    except (ValueError, TypeError, OSError):
        return False


def random_totp_secret() -> str:
    # 160-bit secret, base32 without padding
    return _b32(secrets.token_bytes(20))


def _b32(raw: bytes) -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    out = []
    bits = 0
    acc = 0
    for b in raw:
        acc = (acc << 8) | b
        bits += 8
        while bits >= 5:
            bits -= 5
            out.append(alphabet[(acc >> bits) & 31])
    if bits:
        out.append(alphabet[(acc << (5 - bits)) & 31])
    return "".join(out)


def _b32decode(secret: str) -> bytes:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    idx = {c: i for i, c in enumerate(alphabet)}
    s = re.sub(r"[^A-Z2-7]", "", secret.upper())
    bits = 0
    acc = 0
    out = bytearray()
    for ch in s:
        acc = (acc << 5) | idx[ch]
        bits += 5
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xFF)
    return bytes(out)


def totp_code(secret: str, now: Optional[float] = None, step: int = 30, digits: int = 6) -> str:
    key = _b32decode(secret)
    counter = int((now if now is not None else _now()) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    packed = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{packed % (10 ** digits):0{digits}d}"


def verify_totp(secret: str, code: str, now: Optional[float] = None) -> bool:
    if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code.strip()):
        return False
    offered = code.strip()
    instant = now if now is not None else _now()
    for skew in (-1, 0, 1):
        if hmac.compare_digest(offered, totp_code(secret, instant + (skew * 30))):
            return True
    return False


def otpauth_url(username: str, secret: str, issuer: str = "ABUTRON APEX") -> str:
    from urllib.parse import quote
    label = quote(f"{issuer}:{username}")
    iss = quote(issuer)
    return f"otpauth://totp/{label}?secret={secret}&issuer={iss}&algorithm=SHA1&digits=6&period=30"


def load_users() -> dict:
    path = USERS_FILE
    try:
        if path.is_symlink():
            return {}
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > 100_000 or st.st_mode & 0o007:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("users"), list):
            return {}
        return data
    except (OSError, ValueError, TypeError):
        return {}


def get_user(username: str) -> Optional[dict]:
    wanted = normalize_username(username).casefold()
    if not wanted:
        return None
    data = load_users()
    for row in data.get("users", []):
        if not isinstance(row, dict) or row.get("enabled") is not True:
            continue
        if str(row.get("username") or "").strip().casefold() == wanted:
            try:
                from apex_ui.operator_totp import merge_user
                return merge_user(row)
            except Exception:
                return row
    return None


def _session_path(token: str) -> Path:
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    return SESSION_DIR / digest


def create_session(username: str, ip: str = "") -> str:
    ensure_dirs()
    token = secrets.token_urlsafe(32)
    now = _now()
    payload = {
        "user": username,
        "created": now,
        "expires": now + SESSION_HOURS * 3600,
        "last_seen": now,
        "ip": ip[:64],
    }
    path = _session_path(token)
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return token


def _read_session(token: str) -> Optional[dict]:
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", token):
        return None
    path = _session_path(token)
    try:
        if path.is_symlink() or not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        now = _now()
        if now > float(data.get("expires", 0)):
            path.unlink(missing_ok=True)
            return None
        if now - float(data.get("last_seen", 0)) > IDLE_SECONDS:
            path.unlink(missing_ok=True)
            return None
        return data
    except (OSError, ValueError, TypeError):
        return None


def touch_session(token: str) -> Optional[dict]:
    data = _read_session(token)
    if not data:
        return None
    data["last_seen"] = _now()
    path = _session_path(token)
    try:
        tmp = path.with_name("." + path.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        pass
    return data


def destroy_session(token: str) -> None:
    if not isinstance(token, str):
        return
    try:
        _session_path(token).unlink(missing_ok=True)
    except OSError:
        pass


def new_csrf() -> str:
    return secrets.token_urlsafe(32)


def valid_csrf(cookie_value: str, offered: str) -> bool:
    if not isinstance(cookie_value, str) or not isinstance(offered, str):
        return False
    if not cookie_value or not offered or len(cookie_value) > 128 or len(offered) > 128:
        return False
    return hmac.compare_digest(cookie_value, offered)


def rate_limited(key: str) -> bool:
    now = _now()
    hits = [t for t in _failures.get(key, []) if now - t < LOGIN_WINDOW]
    _failures[key] = hits
    return len(hits) >= LOGIN_MAX_FAILURES


def register_failure(key: str) -> None:
    _failures.setdefault(key, []).append(_now())


def clear_failures(key: str) -> None:
    _failures.pop(key, None)


def audit(event: str, *, user: str = "", path: str = "", ip: str = "", ok: bool = True, detail: str = "") -> None:
    ensure_dirs()
    row = {
        "ts": _utc(),
        "event": str(event)[:80],
        "user": str(user)[:80],
        "path": str(path)[:200],
        "ip": str(ip)[:64],
        "ok": bool(ok),
        "detail": str(detail)[:120],
    }
    try:
        line = json.dumps(row, separators=(",", ":")) + "\n"
        with AUDIT_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line)
        try:
            os.chmod(AUDIT_FILE, 0o600)
        except OSError:
            pass
    except OSError:
        pass


def authenticate(username: str, password: str, totp: str, ip: str = "") -> tuple[bool, str]:
    """Return (ok, reason_code). reason_code is safe to log; never includes secrets."""
    username = normalize_username(username)
    password = (password or "").strip()
    totp = (totp or "").strip().replace(" ", "")
    limit_user = username.casefold()
    if rate_limited("ip:" + ip) or rate_limited("user:" + limit_user):
        return False, "RATE_LIMITED"
    if not USERNAME_RE.fullmatch(username.casefold()):
        register_failure("ip:" + ip)
        return False, "INVALID_CREDENTIALS"
    user = get_user(username)
    if not user:
        register_failure("ip:" + ip)
        register_failure("user:" + limit_user)
        return False, "INVALID_CREDENTIALS"
    pw_ok = verify_password(password, str(user.get("password_hash") or ""))
    if totp_is_required(user):
        totp_ok = verify_totp(str(user.get("totp_secret") or ""), totp)
    else:
        totp_ok = True
    if not pw_ok or not totp_ok:
        register_failure("ip:" + ip)
        register_failure("user:" + limit_user)
        return False, "INVALID_CREDENTIALS"
    clear_failures("ip:" + ip)
    clear_failures("user:" + limit_user)
    return True, "OK"
