"""First-login TOTP enrolment for APEX / Research OS operators.

Enrolled secrets live in AUTH_DIR/totp-enrolled.json (0600, service user). Pending (unconfirmed)
secrets live in AUTH_DIR/totp-pending.json for 15 minutes. A secret is only enforced after the
operator confirms a valid code. Secrets never go to logs, audit lines or anything except the
operator's own enrolment response.
"""
from __future__ import annotations

import base64
import io
import json
import os
import time
from pathlib import Path

from apex_ui import operator_auth as opa

ENROLLED = opa.AUTH_DIR / "totp-enrolled.json"
PENDING = opa.AUTH_DIR / "totp-pending.json"
PENDING_TTL = 15 * 60
ISSUER = "ABUTRON Research OS"


def _read(path: Path) -> dict:
    try:
        if path.is_symlink():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    opa.ensure_dirs()
    tmp = path.with_name("." + path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def enrolled_secret(username: str) -> str | None:
    row = _read(ENROLLED).get(str(username or "").strip().casefold())
    if isinstance(row, dict) and str(row.get("secret") or "").strip():
        return str(row["secret"])
    return None


def merge_user(row: dict | None) -> dict | None:
    """Return the user row with an enrolled TOTP secret applied (enforced)."""
    if not isinstance(row, dict):
        return row
    secret = enrolled_secret(str(row.get("username") or ""))
    if not secret:
        return row
    merged = dict(row)
    merged["totp_secret"] = secret
    merged["totp_required"] = True
    return merged


def start_enrolment(username: str) -> dict:
    """Create a pending secret and return what the login screen needs to show."""
    key = str(username or "").strip().casefold()
    secret = opa.random_totp_secret()
    pending = {k: v for k, v in _read(PENDING).items()
               if isinstance(v, dict) and time.time() - float(v.get("created", 0)) < PENDING_TTL}
    pending[key] = {"secret": secret, "created": time.time()}
    _write(PENDING, pending)
    uri = opa.otpauth_url(str(username), secret, issuer=ISSUER)
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    svg = base64.b64encode(buf.getvalue()).decode("ascii")
    grouped = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
    return {"qr_svg_base64": svg, "manual_key": grouped, "issuer": ISSUER, "expires_in_s": PENDING_TTL}


def confirm_enrolment(username: str, code: str) -> tuple[bool, str]:
    key = str(username or "").strip().casefold()
    pending = _read(PENDING)
    row = pending.get(key)
    if not isinstance(row, dict) or time.time() - float(row.get("created", 0)) >= PENDING_TTL:
        return False, "ENROLMENT_EXPIRED"
    if not opa.verify_totp(str(row.get("secret") or ""), str(code or "")):
        return False, "INVALID_CODE"
    enrolled = _read(ENROLLED)
    enrolled[key] = {"secret": row["secret"], "enrolled_at": time.time()}
    _write(ENROLLED, enrolled)
    pending.pop(key, None)
    _write(PENDING, pending)
    return True, "OK"
