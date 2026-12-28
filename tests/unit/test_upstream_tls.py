"""Upstream TLS configuration, SSLContext options, and fail-closed handshake verification."""

from __future__ import annotations

import ssl
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import create_engine

from app.datasources import pool as pool_module
from app.datasources.tls import (
    TLS_MODES,
    aiomysql_ssl_active,
    assert_aiomysql_tls,
    build_ssl_context,
    requires_verified_tls,
    tls_connect_args,
    validate_tls_settings,
)
from app.errors import DataSourceConnectionError, ValidationError


def _self_signed_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "baseward-test-ca")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def test_mode_catalog_and_strict_flags() -> None:
    assert set(TLS_MODES) == {"disable", "preferred", "require", "verify_ca", "verify_identity"}
    assert not requires_verified_tls("disable")
    assert not requires_verified_tls("preferred")
    assert requires_verified_tls("require")
    assert requires_verified_tls("verify_ca")
    assert requires_verified_tls("verify_identity")
    assert requires_verified_tls(None) is False
    with pytest.raises(ValidationError):
        normalize_bad = "bogus"
        from app.datasources.tls import normalize_tls_mode

        normalize_tls_mode(normalize_bad)


def test_ssl_context_flags_per_mode() -> None:
    assert build_ssl_context("disable") is None

    preferred = build_ssl_context("preferred")
    assert preferred is not None and preferred.check_hostname is False
    assert preferred.verify_mode == ssl.CERT_NONE
    assert preferred.minimum_version >= ssl.TLSVersion.TLSv1_2

    require = build_ssl_context("require")
    assert require is not None and require.check_hostname is False
    assert require.verify_mode == ssl.CERT_NONE

    verify_ca = build_ssl_context("verify_ca", _self_signed_pem())
    assert verify_ca is not None and verify_ca.check_hostname is False
    assert verify_ca.verify_mode == ssl.CERT_REQUIRED

    verify_id = build_ssl_context("verify_identity", _self_signed_pem())
    assert verify_id is not None and verify_id.check_hostname is True
    assert verify_id.verify_mode == ssl.CERT_REQUIRED


def test_ca_validation_rules() -> None:
    with pytest.raises(ValidationError):
        build_ssl_context("verify_ca", "not a pem certificate")
    with pytest.raises(ValidationError):
        validate_tls_settings("require", _self_signed_pem())
    with pytest.raises(ValidationError):
        validate_tls_settings("disable", _self_signed_pem())
    mode, ca = validate_tls_settings("verify_ca", "  " + _self_signed_pem() + "  ")
    assert mode == "verify_ca" and ca.startswith("-----BEGIN CERTIFICATE-----")
    mode, ca = validate_tls_settings("disable", "")
    assert mode == "disable" and ca is None


def test_tls_connect_args() -> None:
    assert tls_connect_args("disable") == {}
    assert isinstance(tls_connect_args("require")["ssl"], ssl.SSLContext)


def test_ssl_active_unwraps_adapters() -> None:
    raw = SimpleNamespace(_secure=True)
    wrapped = SimpleNamespace(driver_connection=SimpleNamespace(_connection=raw))
    assert aiomysql_ssl_active(wrapped) is True
    wrapped.driver_connection._connection = SimpleNamespace(_secure=False)
    assert aiomysql_ssl_active(wrapped) is False

    assert_aiomysql_tls(SimpleNamespace(_secure=False), "preferred")  # no raise
    assert_aiomysql_tls(SimpleNamespace(_secure=True), "verify_identity")  # no raise
    with pytest.raises(DataSourceConnectionError):
        assert_aiomysql_tls(SimpleNamespace(_secure=False), "require")


async def test_pool_get_passes_ssl_connect_args_and_signature(monkeypatch) -> None:
    captured: list[dict] = []
    real_sqlite = create_engine("sqlite://")

    class _FakeEngine:
        sync_engine = real_sqlite

        async def dispose(self):
            return None

    def fake_create(url, **kwargs):
        captured.append(kwargs)
        return _FakeEngine()

    monkeypatch.setattr(pool_module, "create_async_engine", fake_create)
    monkeypatch.setattr(pool_module, "decrypt_secret", lambda c, k: "pw")
    pool = pool_module.DataSourcePool(
        SimpleNamespace(
            master_key_bytes=b"k" * 32,
            datasource_pool_size=5,
            datasource_pool_max_overflow=5,
            datasource_pool_recycle_seconds=3600,
        )
    )
    ds_plain = SimpleNamespace(
        id=1, host="db", port=3306, username="u", password_cipher="c",
        default_database="d", tls_mode="disable", tls_ca=None,
    )
    ds = SimpleNamespace(**{**ds_plain.__dict__, "tls_mode": "verify_ca", "tls_ca": _self_signed_pem()})
    assert pool._signature(ds_plain) != pool._signature(ds)

    await pool.get(ds)
    ssl_ctx = captured[0]["connect_args"].get("ssl")
    assert isinstance(ssl_ctx, ssl.SSLContext)
    assert ssl_ctx.verify_mode == ssl.CERT_REQUIRED

    # Disabling TLS builds a different signature and drops ssl from connect_args.
    await pool.get(ds_plain)
    assert "ssl" not in captured[1]["connect_args"]


async def test_test_connection_refuses_to_run_sql_when_tls_not_established(monkeypatch) -> None:
    executed: list[str] = []

    class _FakeConn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def run_sync(self, fn):
            # Simulate aiomysql falling back to plaintext because server lacks CLIENT.SSL.
            return False

        async def exec_driver_sql(self, sql):
            executed.append(sql)

    class _FakeEngine:
        def connect(self):
            return _FakeConn()

        async def dispose(self):
            return None

    monkeypatch.setattr(pool_module, "create_async_engine", lambda *a, **k: _FakeEngine())

    with pytest.raises(DataSourceConnectionError):
        await pool_module.test_connection(
            "db", 3306, "u", "p", "d", tls_mode="require"
        )
    assert executed == [], "no SQL may run on an unencrypted connection in strict TLS mode"

    # In preferred mode a plaintext fallback is allowed and SELECT 1 runs.
    orig_run_sync = _FakeConn.run_sync

    async def fake_run_sync_true(self, fn):
        return True

    monkeypatch.setattr(_FakeConn, "run_sync", fake_run_sync_true)
    ms = await pool_module.test_connection("db", 3306, "u", "p", "d", tls_mode="preferred")
    assert ms >= 0 and executed == ["SELECT 1"]
    monkeypatch.setattr(_FakeConn, "run_sync", orig_run_sync)
