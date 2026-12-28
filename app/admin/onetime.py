"""One-time admin display payloads carried across a POST→GET redirect.

Token plaintext and credential passwords may be shown only once. After a
successful POST the route redirects (PRG) and hands the payload to the
following GET in a short-lived, encrypted, HttpOnly cookie that the GET
consumes and clears.
"""

from __future__ import annotations

import json

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from starlette.requests import Request
from starlette.responses import Response

from app.errors import CryptoError
from app.security.crypto import decrypt_secret, derive_key, encrypt_secret

ONETIME_MAX_AGE = 180
ONETIME_SALT = "dbgw-admin-onetime"
_ONETIME_KEY_INFO = b"dbgw-admin-onetime"

TOKEN_ONCE_COOKIE = "gw_admin_token_once"
CREDENTIAL_ONCE_COOKIE = "gw_admin_credential_once"


def _serializer(services) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(services.session_key, salt=ONETIME_SALT)


def _key(services) -> bytes:
    return derive_key(services.mfa_key, _ONETIME_KEY_INFO)


def set_once_cookie(response: Response, name: str, payload: dict, services) -> None:
    cipher = encrypt_secret(json.dumps(payload), _key(services))
    token = _serializer(services).dumps(cipher)
    response.set_cookie(
        name,
        token,
        max_age=ONETIME_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/admin",
        secure=services.settings.cookie_secure,
    )


def take_once_cookie(request: Request, name: str, services) -> dict | None:
    token = request.cookies.get(name)
    if not token:
        return None
    try:
        cipher = _serializer(services).loads(token, max_age=ONETIME_MAX_AGE)
        payload = json.loads(decrypt_secret(cipher, _key(services)))
    except (BadSignature, SignatureExpired, CryptoError, ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def clear_once_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, path="/admin")
