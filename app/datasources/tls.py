"""Upstream MySQL TLS settings shared by pools, connection tests, health probes and metadata reads.

Modes mirror the MySQL client SSL modes:
- ``disable``: never request TLS (default; preserves pre-0.1.0 behavior).
- ``preferred``: request TLS when the server supports it, fall back to plaintext otherwise.
- ``require``: require an encrypted session, but do not verify the server certificate chain.
- ``verify_ca``: require TLS and verify the server certificate against CA (or system roots).
- ``verify_identity``: ``verify_ca`` plus hostname verification against the certificate SAN/CN.

Important aiomysql detail: passing an SSLContext alone is not enough. aiomysql checks
``server_capabilities & CLIENT.SSL`` and silently proceeds unencrypted if the server does
not advertise SSL. Strict modes therefore assert ``conn._secure`` after handshaking.
"""

from __future__ import annotations

import ssl

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from app.errors import DataSourceConnectionError, ValidationError
from app.i18n import t

TLS_MODE_DISABLE = "disable"
TLS_MODE_PREFERRED = "preferred"
TLS_MODE_REQUIRE = "require"
TLS_MODE_VERIFY_CA = "verify_ca"
TLS_MODE_VERIFY_IDENTITY = "verify_identity"
TLS_MODES = (
    TLS_MODE_DISABLE,
    TLS_MODE_PREFERRED,
    TLS_MODE_REQUIRE,
    TLS_MODE_VERIFY_CA,
    TLS_MODE_VERIFY_IDENTITY,
)

_STRICT_MODES = frozenset({TLS_MODE_REQUIRE, TLS_MODE_VERIFY_CA, TLS_MODE_VERIFY_IDENTITY})
_CA_MODES = frozenset({TLS_MODE_VERIFY_CA, TLS_MODE_VERIFY_IDENTITY})


def normalize_tls_mode(value: str | None) -> str:
    mode = (value or TLS_MODE_DISABLE).strip().lower()
    if mode not in TLS_MODES:
        raise ValidationError(t("error.datasource.tls_mode_invalid"))
    return mode


def requires_verified_tls(tls_mode: str | None) -> bool:
    return normalize_tls_mode(tls_mode) in _STRICT_MODES


def build_ssl_context(tls_mode: str | None, tls_ca: str | None = None) -> ssl.SSLContext | None:
    mode = normalize_tls_mode(tls_mode)
    if mode == TLS_MODE_DISABLE:
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if mode in (TLS_MODE_PREFERRED, TLS_MODE_REQUIRE):
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = mode == TLS_MODE_VERIFY_IDENTITY
    ca = (tls_ca or "").strip()
    if ca:
        try:
            ctx.load_verify_locations(cadata=ca)
        except (ssl.SSLError, ValueError) as exc:
            raise ValidationError(t("error.datasource.tls_ca_invalid")) from exc
    else:
        ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)
    return ctx


def validate_tls_settings(tls_mode: str | None, tls_ca: str | None) -> tuple[str, str | None]:
    """Validate mode/CA combination and PEM parseability; return normalized (mode, ca)."""
    mode = normalize_tls_mode(tls_mode)
    ca = (tls_ca or "").strip() or None
    if ca and mode not in _CA_MODES:
        raise ValidationError(t("error.datasource.tls_ca_mode_mismatch"))
    build_ssl_context(mode, ca)
    return mode, ca


def tls_connect_args(tls_mode: str | None, tls_ca: str | None = None) -> dict:
    ctx = build_ssl_context(tls_mode, tls_ca)
    return {"ssl": ctx} if ctx is not None else {}


def aiomysql_ssl_active(dbapi_connection) -> bool:
    """Unwrap SQLAlchemy's aiomysql adapter to the raw driver connection and read _secure."""
    current = dbapi_connection
    for _ in range(4):
        if current is None:
            return False
        if hasattr(current, "_secure"):
            return bool(current._secure)
        inner = getattr(current, "driver_connection", None) or getattr(current, "_connection", None)
        if inner is current:
            break
        current = inner
    return bool(getattr(current, "_secure", False))


def assert_aiomysql_tls(conn, tls_mode: str | None) -> None:
    """Assert a raw aiomysql connection is encrypted when tls_mode forbids plaintext."""
    if requires_verified_tls(tls_mode) and not getattr(conn, "_secure", False):
        raise DataSourceConnectionError(t("error.datasource.tls_not_established"))


async def verify_async_connection_tls(conn, tls_mode: str | None) -> None:
    """Verify an open SQLAlchemy AsyncConnection actually negotiated TLS in strict modes."""
    if not requires_verified_tls(tls_mode):
        return

    def _secure(sync_conn) -> bool:
        proxy = getattr(sync_conn, "connection", None)
        dbapi_conn = getattr(proxy, "dbapi_connection", None) or proxy or sync_conn
        return aiomysql_ssl_active(dbapi_conn)

    if not await conn.run_sync(_secure):
        raise DataSourceConnectionError(t("error.datasource.tls_not_established"))


def attach_checkout_tls_guard(engine: AsyncEngine, tls_mode: str | None) -> None:
    """Reject any pooled connection that was not TLS-upgraded on checkout (covers pool reconnects)."""
    if not requires_verified_tls(tls_mode):
        return
    sync_engine = getattr(engine, "sync_engine", None)
    if sync_engine is None:
        return

    def _guard(dbapi_connection, _connection_record, _connection_proxy) -> None:
        if not aiomysql_ssl_active(dbapi_connection):
            raise DataSourceConnectionError(t("error.datasource.tls_not_established"))

    event.listen(sync_engine, "checkout", _guard)
