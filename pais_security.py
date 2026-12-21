"""Password hashing, PII protection (masking + keyed hashing) and role checks."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets

import pais_config as config

# ----------------------------------------------------------------------------------------
# Password hashing (scrypt, per-user random salt, constant-time comparison)
# ----------------------------------------------------------------------------------------
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N, _SCRYPT_R, _SCRYPT_P, base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < config.MIN_PASSWORD_LENGTH:
        problems.append(f"at least {config.MIN_PASSWORD_LENGTH} characters")
    if not re.search(r"[A-Z]", password):
        problems.append("an uppercase letter")
    if not re.search(r"[a-z]", password):
        problems.append("a lowercase letter")
    if not re.search(r"\d", password):
        problems.append("a digit")
    return problems


def generate_password(length: int = 14) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if not password_problems(pw):
            return pw


# ----------------------------------------------------------------------------------------
# Role checks
# ----------------------------------------------------------------------------------------
def can(role: str | None, permission: str) -> bool:
    return bool(role) and role in config.PERMISSIONS.get(permission, set())


# ----------------------------------------------------------------------------------------
# PII protection: plaintext PAN / bank numbers are never persisted.
# They are replaced with a masked display value and a keyed hash (HMAC-SHA256) that still
# allows duplicate detection across employees.
# ----------------------------------------------------------------------------------------
_PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def _secret() -> bytes:
    env = os.environ.get("PAIS_SECRET_KEY")
    if env:
        return env.encode("utf-8")
    f = config.secret_key_file()
    if not f.exists():
        f.write_text(base64.b64encode(os.urandom(32)).decode())
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
    return f.read_text().strip().encode("utf-8")


def normalise_pan(v) -> str | None:
    if v is None:
        return None
    s = re.sub(r"\s+", "", str(v)).upper()
    return s or None


def normalise_bank(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if re.fullmatch(r"\d+\.0", s):          # Excel stored the number as a float
        s = s[:-2]
    s = re.sub(r"[\s\-]", "", s)
    return s or None


def is_valid_pan(pan: str | None) -> bool:
    return bool(pan) and bool(_PAN_RE.match(pan))


def is_valid_bank(acct: str | None) -> bool:
    return bool(acct) and acct.isdigit() and 9 <= len(acct) <= 18


def keyed_hash(value: str | None, namespace: str) -> str | None:
    if not value:
        return None
    return hmac.new(_secret(), f"{namespace}|{value}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]


def mask_value(value: str | None, keep_last: int = 4) -> str | None:
    if not value:
        return None
    if len(value) <= keep_last:
        return "*" * len(value)
    return "*" * (len(value) - keep_last) + value[-keep_last:]
