"""Long-term export credentials: source-IP rebinding and renewal reusing the configured lifetime."""

from __future__ import annotations

import base64
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.audit.service import AuditService
from app.clock import utcnow
from app.config import Settings
from app.credentials.service import CredentialService
from app.db.models import ApiToken, Base, DataSource, ExportCredential
from app.errors import NotFound, ValidationError
from app.tokens.service import TokenService


@pytest.fixture
async def env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        master_key=base64.b64encode(b"k" * 32).decode("ascii"),
        admin_user="admin",
        admin_password="admin-test-123",
    )
    yield SimpleNamespace(
        credentials=CredentialService(
            factory, settings, TokenService(factory), None, AuditService(factory)
        ),
        factory=factory,
        audit=AuditService(factory),
    )
    await engine.dispose()


async def _seed_credential(
    env,
    *,
    kind: str = "long",
    days: int = 7,
    source_ip: str | None = "10.0.0.1",
    revoked: bool = False,
) -> int:
    now = utcnow()
    async with env.factory() as session:
        token = ApiToken(
            user_name="alice",
            token_hash="h" * 64,
            token_prefix="gw_test",
            created_at=now,
        )
        datasource = DataSource(
            name="ds",
            host="db.example",
            port=3306,
            username="reader",
            password_cipher="cipher",
            default_database="demo",
            created_at=now,
            updated_at=now,
        )
        session.add_all([token, datasource])
        await session.flush()
        row = ExportCredential(
            account_name="report_reader",
            auth_string="x" * 40,
            kind=kind,
            lifetime_days=days if kind == "long" else None,
            token_id=token.id,
            datasource_id=datasource.id,
            default_database="demo",
            issued_by="admin",
            source_ip=source_ip,
            expires_at=(
                now + timedelta(days=days)
                if kind == "long"
                else now + timedelta(minutes=30)
            ),
            revoked_at=now if revoked else None,
            created_at=now,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row.id


async def _reload(env, credential_id: int) -> ExportCredential:
    async with env.factory() as session:
        row = await session.get(ExportCredential, credential_id)
        assert row is not None
        return row


async def test_renew_restarts_expiry_from_now(env) -> None:
    credential_id = await _seed_credential(env, days=7)
    before = utcnow()
    expires_at = await env.credentials.renew(credential_id, "admin", "127.0.0.1")
    row = await _reload(env, credential_id)
    assert row.lifetime_days == 7
    assert abs((expires_at - (before + timedelta(days=7))).total_seconds()) < 60
    assert abs((row.expires_at - expires_at).total_seconds()) < 1

    rows, total = await env.audit.query({})
    assert total == 1
    assert rows[0].event_type == "credential_lifecycle"
    assert rows[0].tool == "renew"
    assert rows[0].credential_account == "report_reader"


async def test_repeated_renewal_keeps_the_configured_days(env) -> None:
    credential_id = await _seed_credential(env, days=3)
    await env.credentials.renew(credential_id, "admin", "127.0.0.1")
    first = await _reload(env, credential_id)
    assert first.lifetime_days == 3

    await env.credentials.renew(credential_id, "admin", "127.0.0.1")
    second = await _reload(env, credential_id)
    assert second.lifetime_days == 3
    # The lifetime must not compound across renewals.
    assert second.expires_at - second.created_at < timedelta(days=4)


async def test_legacy_row_without_lifetime_derives_days(env) -> None:
    credential_id = await _seed_credential(env, days=5)
    async with env.factory() as session:
        row = await session.get(ExportCredential, credential_id)
        row.lifetime_days = None
        await session.commit()

    await env.credentials.renew(credential_id, "admin", "127.0.0.1")
    row = await _reload(env, credential_id)
    assert row.lifetime_days == 5


async def test_renew_rejects_short_term_credential(env) -> None:
    credential_id = await _seed_credential(env, kind="short")
    with pytest.raises(ValidationError):
        await env.credentials.renew(credential_id, "admin", "127.0.0.1")


async def test_renew_rejects_revoked_credential(env) -> None:
    credential_id = await _seed_credential(env, revoked=True)
    with pytest.raises(ValidationError):
        await env.credentials.renew(credential_id, "admin", "127.0.0.1")


async def test_renew_missing_credential_raises_not_found(env) -> None:
    with pytest.raises(NotFound):
        await env.credentials.renew(9999, "admin", "127.0.0.1")


async def test_update_source_ip_normalizes_and_audits(env) -> None:
    credential_id = await _seed_credential(env)
    await env.credentials.update_source_ip(
        credential_id,
        "::ffff:172.16.0.9, 10.0.0.2\n10.0.0.2",
        "admin",
        "127.0.0.1",
    )
    row = await _reload(env, credential_id)
    assert row.source_ip == "172.16.0.9,10.0.0.2"

    rows, total = await env.audit.query({})
    assert total == 1
    assert rows[0].tool == "update_source_ip"
    assert rows[0].credential_account == "report_reader"


@pytest.mark.parametrize("source_ip", ["", "not-an-ip", "192.0.2.9/32", "10.0.0.1,junk"])
async def test_update_source_ip_rejects_invalid_input(env, source_ip) -> None:
    credential_id = await _seed_credential(env)
    with pytest.raises(ValidationError):
        await env.credentials.update_source_ip(
            credential_id, source_ip, "admin", "127.0.0.1"
        )
    row = await _reload(env, credential_id)
    assert row.source_ip == "10.0.0.1"


async def test_update_source_ip_rejects_short_term_credential(env) -> None:
    credential_id = await _seed_credential(env, kind="short")
    with pytest.raises(ValidationError):
        await env.credentials.update_source_ip(
            credential_id, "10.0.0.2", "admin", "127.0.0.1"
        )


async def test_effective_status_and_database_pagination(env):
    key = await _seed_credential(env)
    rows, total, page = await env.credentials.list_page(5, 1)
    assert (rows[0].status, total, page) == ("active", 1, 1)
    async with env.factory() as db:
        cred = await db.get(ExportCredential, key)
        ds = await db.get(DataSource, cred.datasource_id)
        token = await db.get(ApiToken, cred.token_id)
        ds.enabled = 0
        await db.commit()
        assert (await env.credentials.get_view(key)).status == "datasource_disabled"
        token.expires_at = utcnow() - timedelta(seconds=1)
        await db.commit()
        assert (await env.credentials.list_all())[0].status == "token_expired"
        token.enabled = 0
        await db.commit()
        assert (await env.credentials.get_view(key)).status == "token_disabled"
    rows, total, page = await env.credentials.list_page(
        2, 1, search=rows[0].account_name, status="token_disabled"
    )
    assert (total, page, rows[0].id) == (1, 1, key)
    assert await env.credentials.list_page(1, 1, status="active") == ([], 0, 1)
    assert await env.credentials.list_page(1, 1, search="%") == ([], 0, 1)
