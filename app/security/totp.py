"""RFC 6238 TOTP and one-time recovery codes for the admin console.

The implementation is dependency-free so the gateway keeps its small runtime
footprint; secrets are base32 encoded exactly as authenticator apps expect.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from urllib.parse import quote, urlencode

TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_SECRET_BYTES = 20
# Accept one adjacent step on either side so small device clock drift still works.
TOTP_DEFAULT_WINDOW = 1
TOTP_ISSUER = "BaseWard"

RECOVERY_CODE_COUNT = 8
RECOVERY_CODE_LENGTH = 10
_RECOVERY_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
_RECOVERY_STRIP = re.compile(r"[^A-Z2-7]")


def generate_secret() -> str:
    """A fresh base32 secret without padding, as authenticator apps expect."""
    raw = secrets.token_bytes(TOTP_SECRET_BYTES)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    padded = secret.strip().upper()
    padded += "=" * (-len(padded) % 8)
    return base64.b32decode(padded, casefold=True)


def _hotp(secret: str, counter: int) -> int:
    digest = hmac.new(_decode_secret(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return value % (10**TOTP_DIGITS)


def totp_at(secret: str, timestamp: float | None = None) -> str:
    """The code for one instant; used by tests and the setup preview."""
    moment = time.time() if timestamp is None else timestamp
    return f"{_hotp(secret, int(moment // TOTP_PERIOD)):0{TOTP_DIGITS}d}"


def verify_totp(
    secret: str,
    code: str,
    timestamp: float | None = None,
    window: int = TOTP_DEFAULT_WINDOW,
) -> int | None:
    """Return the matched time-step counter, or None when the code is invalid.

    Callers persist the counter so the same code cannot be replayed inside its window.
    """
    cleaned = (code or "").strip().replace(" ", "")
    if len(cleaned) != TOTP_DIGITS or not cleaned.isdigit():
        return None
    moment = time.time() if timestamp is None else timestamp
    current = int(moment // TOTP_PERIOD)
    for offset in range(-window, window + 1):
        counter = current + offset
        if counter < 0:
            continue
        if hmac.compare_digest(f"{_hotp(secret, counter):0{TOTP_DIGITS}d}", cleaned):
            return counter
    return None


def provisioning_uri(secret: str, account_name: str, issuer: str = TOTP_ISSUER) -> str:
    """otpauth:// URI for manual entry into an authenticator app."""
    label = quote(f"{issuer}:{account_name}", safe="")
    params = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": TOTP_DIGITS,
            "period": TOTP_PERIOD,
        }
    )
    return f"otpauth://totp/{label}?{params}"


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Human-readable one-time codes, formatted as XXXXX-XXXXX."""
    codes: list[str] = []
    for _ in range(count):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def normalize_recovery_code(code: str) -> str:
    return _RECOVERY_STRIP.sub("", (code or "").upper())


def hash_recovery_code(code: str) -> str:
    """Recovery codes carry enough entropy to be stored as a plain SHA-256 digest."""
    return hashlib.sha256(normalize_recovery_code(code).encode("ascii")).hexdigest()
