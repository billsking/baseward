"""End-to-end service acceptance on a dedicated synthetic SQLite management store."""
import asyncio
import base64
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.access.service import AccessService
from app.clock import utcnow
from app.config import Settings
from app.db.models import AccessGrant, AdminUser, AuditLog, DataSource, TokenScopeRow
from app.db.schema import create_management_engine, create_session_factory, ensure_schema
from app.errors import AdminForbidden, NotFound, ValidationError
from app.security.crypto import hash_password
from app.tokens.scope import TokenScope, UNRESTRICTED
from app.tokens.service import TokenService


def scope(source, table="orders", columns=("id",)):
    return TokenScope.from_dict({
        "datasources": [source],
        "tables": [[source, "fake_db", table]],
        "columns": [[source, "fake_db", table, name] for name in columns],
        "unrestricted_tables": [], "unrestricted_databases": [],
    })


@pytest.fixture
async def env(tmp_path):
    settings = Settings(_env_file=None, master_key=base64.b64encode(b"k" * 32).decode(),
        db_url=None, db_host=None, db_user=None, db_password=None,
        db_path=str(tmp_path / "access.db"), admin_password="synthetic-admin-123")
    engine = create_management_engine(settings)
    try:
        await ensure_schema(engine)
        factory = create_session_factory(engine)
        async with factory.begin() as session:
            now = utcnow()
            root = AdminUser(username="root", password_hash=hash_password("synthetic-admin-123"),
                role="super_admin", enabled=1, session_version=0, created_at=now, updated_at=now)
            auditor = AdminUser(username="operator", password_hash=root.password_hash,
                role="operator", enabled=1, session_version=0, created_at=now, updated_at=now)
            source = DataSource(name="internal-name", host="secret-host.invalid",
                username="synthetic", password_cipher="not-a-credential", default_database="fake_db",
                enabled=1, is_read_only=0, created_at=now, updated_at=now)
            hidden = DataSource(name="hidden", host="hidden.invalid", username="synthetic",
                password_cipher="not-a-credential", default_database="hidden_db", enabled=1,
                is_read_only=1, created_at=now, updated_at=now)
            session.add_all([root, auditor, source, hidden])
            await session.flush()
        access = AccessService(factory)
        u1 = await access.create_user("alice", "temporary-pass-123", root.id)
        u2 = await access.create_user("bob", "temporary-pass-456", root.id)
        assert await access.authenticate_user("alice", "wrong") is None
        assert (await access.authenticate_user("alice", "temporary-pass-123")).id == u1.id
        with pytest.raises(NotFound):
            await access.request_access(u1.id, source.id, "purpose", 1)
        await access.change_password(u1.id, "temporary-pass-123", "new-secure-pass-123")
        await access.change_password(u2.id, "temporary-pass-456", "new-secure-pass-456")
        yield factory, access, TokenService(factory), root.id, auditor.id, source.id, hidden.id, u1.id, u2.id
    finally:
        await engine.dispose()


async def approved(env):
    _, access, _, admin, _, ds, _, user, _ = env
    await access.configure_catalog(ds, "Public sales", "Approved read-only template", scope(ds), True, admin)
    req = await access.request_access(user, ds, "Quarterly report", 7)
    await access.decide_request(req.id, admin, True, "Business approval")
    return (await access.list_grants(user))[0]


@pytest.mark.asyncio
async def test_lifecycle_and_identity_isolation(env):
    factory, access, tokens, admin, operator, ds, hidden, alice, bob = env
    legacy_plain, _ = await tokens.create("alice")
    assert await access.list_catalog() == []
    with pytest.raises(AdminForbidden):
        await access.configure_catalog(ds, "bad", "bad", scope(ds), True, operator)
    with pytest.raises(ValidationError):
        await access.configure_catalog(ds, "bad", "bad", UNRESTRICTED, True, admin)
    grant = await approved(env)
    assert await access.list_catalog() == [{"id": ds, "title": "Public sales", "summary": "Approved read-only template"}]
    with pytest.raises(NotFound):
        await access.request_access(alice, hidden, "hidden", 1)
    assert await access.list_grants(bob) == []
    assert await access.list_requests(bob) == []
    with pytest.raises(NotFound):
        await access.issue_token(bob, grant.id)
    plain, token = await access.issue_token(alice, grant.id)
    principal = await tokens.authenticate(plain)
    assert principal and principal.scope == scope(ds)
    assert not principal.scope.allows_datasource(hidden)
    assert await access.list_tokens(bob) == []
    with pytest.raises(ValidationError):
        await access.issue_token(alice, grant.id)
    with pytest.raises(NotFound):
        await access.revoke_token(bob, token.id)
    with pytest.raises(ValidationError):
        await tokens.update_scope(token.id, UNRESTRICTED)
    await access.revoke_grant(grant.id, admin)
    assert await tokens.authenticate(plain) is None
    assert await tokens.authenticate(legacy_plain) is not None
    async with factory() as session:
        events = (await session.scalars(select(AuditLog))).all()
        assert any(row.actor_id == alice for row in events)
        assert all(plain not in str(row.__dict__) for row in events)


@pytest.mark.asyncio
async def test_expiry_disabled_source_and_corrupt_scope(env):
    factory, access, tokens, admin, _, ds, _, alice, _ = env
    grant = await approved(env)
    plain, token = await access.issue_token(alice, grant.id)
    assert await tokens.authenticate(plain) is not None
    async with factory.begin() as session:
        row = await session.get(TokenScopeRow, token.id)
        row.scope_json = UNRESTRICTED.to_json()
    assert await tokens.authenticate(plain) is None
    async with factory.begin() as session:
        row = await session.get(TokenScopeRow, token.id)
        row.scope_json = scope(ds).to_json()
        g = await session.get(AccessGrant, grant.id)
        g.expires_at = utcnow() - timedelta(seconds=1)
    assert await tokens.authenticate(plain) is None
    async with factory.begin() as session:
        g = await session.get(AccessGrant, grant.id)
        g.expires_at = token.expires_at
        source = await session.get(DataSource, ds)
        source.enabled = 0
    assert await access.list_catalog() == []
    assert await tokens.authenticate(plain) is None
    await access.set_user_enabled(alice, False, admin)
    assert await access.authenticate_user("alice", "new-secure-pass-123") is None
    await access.set_user_enabled(alice, True, admin)
    assert await tokens.authenticate(plain) is None


@pytest.mark.asyncio
async def test_approval_narrowing_concurrency_and_stale_catalog(env):
    factory, access, _, admin, _, ds, _, alice, bob = env
    await access.configure_catalog(ds, "Public sales", "Safe", scope(ds, columns=("id", "status")), True, admin)
    req = await access.request_access(alice, ds, "purpose", 3)
    with pytest.raises(ValidationError):
        await access.request_access(alice, ds, "duplicate", 3)
    with pytest.raises(ValidationError):
        await access.decide_request(req.id, admin, True, "expand", scope(ds, columns=()))
    results = await asyncio.gather(*[
        access.decide_request(req.id, admin, True, "approve", scope(ds)) for _ in range(2)
    ], return_exceptions=True)
    assert sum(not isinstance(x, BaseException) for x in results) == 1
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(AccessGrant)) == 1
    stale = await access.request_access(bob, ds, "purpose", 3)
    await access.configure_catalog(ds, "Public sales", "Updated", scope(ds), True, admin)
    with pytest.raises(ValidationError):
        await access.decide_request(stale.id, admin, True, "stale")
    rejected = await access.decide_request(stale.id, admin, False, "Rejected")
    assert rejected.status == "rejected"

@pytest.mark.asyncio
async def test_additive_schema_upgrade_preserves_legacy_token(tmp_path):
    from app.db.models import Base
    from sqlalchemy import inspect

    settings = Settings(_env_file=None, master_key=base64.b64encode(b"k" * 32).decode(),
        db_url=None, db_host=None, db_user=None, db_password=None,
        db_path=str(tmp_path / "upgrade.db"), admin_password="synthetic-admin-123")
    engine = create_management_engine(settings)
    try:
        # Reconstruct pre-025 SQLite schema without the additional tables.
        old = [t for t in Base.metadata.sorted_tables
               if not t.name.startswith("access_") and t.name != "user_access_token"]
        async with engine.begin() as conn:
            await conn.run_sync(lambda connection: Base.metadata.create_all(connection, tables=old))
            assert "access_user" not in await conn.run_sync(lambda connection: inspect(connection).get_table_names())
        # Seed a legacy token and audit without going through the new online binding read.
        from app.db.models import ApiToken
        from app.security.crypto import generate_token, hash_token, token_prefix
        factory = create_session_factory(engine)
        plaintext = generate_token()
        async with factory.begin() as db:
            db.add(ApiToken(user_name="legacy", token_hash=hash_token(plaintext),
                token_prefix=token_prefix(plaintext), token_kind="access", actor_policy="ignore",
                enabled=1, created_at=utcnow(), expires_at=None))
        await ensure_schema(engine)
        await ensure_schema(engine)
        principal = await TokenService(factory).authenticate(plaintext)
        assert principal and not principal.user_bound and not principal.scope.restricted
        async with engine.begin() as conn:
            assert "access_user" in await conn.run_sync(lambda connection: inspect(connection).get_table_names())
    finally:
        await engine.dispose()


async def test_fail_closed_decision_audit_and_disable(env):
    from sqlalchemy import event
    from app.db.models import AccessRequest

    factory, access, tokens, admin, operator, ds, _, alice, bob = env
    for bad in [scope(ds, "*"), scope(ds, columns=("*",)), scope(ds, "  *  ")]:
        with pytest.raises(ValidationError):
            await access.configure_catalog(ds, "Title", "Summary", bad, True, admin)
    entry = await access.configure_catalog(
        ds,
        "Sales",
        "Summary",
        {"Counts": scope(ds), "Amounts": scope(ds, columns=("amount",))},
        True,
        admin,
    )
    req = await access.request_access(
        alice, ds, "Reports", 3, revision=entry.revision, choice=0
    )
    with pytest.raises(AdminForbidden):
        await access.decide_request(req.id, operator, True, "OK")
    with pytest.raises(ValidationError):
        await access.decide_request(
            req.id, admin, True, "Wrong choice", scope(ds, columns=("amount",))
        )

    def fail(mapper, connection, target):
        if target.tool == "access_request_decide":
            raise RuntimeError("audit unavailable")

    event.listen(AuditLog, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            await access.decide_request(req.id, admin, True, "Approve")
    finally:
        event.remove(AuditLog, "before_insert", fail)
    assert await access.list_grants(alice) == []
    async with factory() as db:
        assert (await db.get(AccessRequest, req.id)).status == "pending"
    with pytest.raises(ValidationError):
        await access.decide_request(req.id, admin, True, "Too long", days=4)
    await access.decide_request(req.id, admin, True, "Approved", days=2)
    (grant,) = await access.list_grants(alice)
    assert grant.expires_at - grant.created_at == timedelta(days=2)
    current = await access.get_user(alice)
    old_session = AccessService(factory, session_version=current.session_version)
    assert await access.revoke_user_sessions(alice, current.session_version)
    with pytest.raises(NotFound):
        await old_session.issue_token(alice, grant.id)
    plain, _ = await access.issue_token(alice, grant.id)
    pending = await access.request_access(
        alice, ds, "Another", 2, revision=entry.revision, choice=1
    )
    await access.set_user_enabled(alice, False, admin)
    with pytest.raises(ValidationError):
        await access.decide_request(pending.id, admin, True, "Too late")
    await access.set_user_enabled(alice, True, admin)
    assert not await tokens.authenticate(plain)
    assert not (await access.list_grants(alice))[0].currently_active
    assert not await access.list_requests(bob)


async def test_source_removal_and_binding_loss_never_fall_back(env):
    from app.db.models import UserAccessToken
    from app.query.pipeline import GatewayError, require_current_user_grant
    from types import SimpleNamespace

    factory, access, tokens, admin, _, ds, _, alice, bob = env
    grant = await approved(env)
    plain, token = await access.issue_token(alice, grant.id)
    principal = await tokens.authenticate(plain)
    request = await access.request_access(bob, ds, "Other report", 2)
    await access.decide_request(request.id, admin, True, "OK")
    (other,) = await access.list_grants(bob)
    bob_plain, bob_token = await access.issue_token(bob, other.id)
    with pytest.raises(NotFound):
        await access.revoke_token(alice, bob_token.id)
    with pytest.raises(NotFound):
        await access.issue_token(alice, other.id)
    async with factory.begin() as db:
        await db.delete(await db.get(UserAccessToken, token.id))
    assert not await tokens.authenticate(plain)
    with pytest.raises(ValidationError):
        await tokens.update_unmasked_export(token.id, True)
    bob_principal = await tokens.authenticate(bob_plain)
    assert principal and bob_principal
    async with factory.begin() as db:
        source = await db.get(DataSource, ds)
        await db.delete(source)
    assert not await tokens.authenticate(bob_plain)
    assert not await access.list_catalog()
    with pytest.raises(GatewayError):
        await require_current_user_grant(
            SimpleNamespace(session_factory=factory), bob_principal, source
        )


async def test_metadata_dispatch_rechecks_grant_and_suppresses_comments(env):
    from types import SimpleNamespace
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from app.audit.service import AuditService
    from app.mcp import pipeline
    from mcp.server.fastmcp.exceptions import ToolError

    factory, access, tokens, admin, _, ds, _, alice, _ = env
    grant = await approved(env)
    plain, _ = await access.issue_token(alice, grant.id)
    principal = await tokens.authenticate(plain)
    async with factory() as db:
        source = await db.get(DataSource, ds)
    queries = []

    async def dispatch(sql, params):
        queries.append(sql)
        assert "_comment" not in sql
        await access.revoke_grant(grant.id, admin)
        return SimpleNamespace(fetchall=lambda: [("fake_db", "orders", "private-note")])

    @asynccontextmanager
    async def connect():
        yield SimpleNamespace(exec_driver_sql=dispatch)

    services = SimpleNamespace(
        session_factory=factory,
        audit=AuditService(factory),
        datasources=SimpleNamespace(get_by_name=AsyncMock(return_value=source)),
        pool=SimpleNamespace(
            get=AsyncMock(return_value=SimpleNamespace(connect=connect))
        ),
        settings=SimpleNamespace(),
    )
    for unmask in [True, False]:
        with pytest.raises(ToolError, match="CREDENTIAL_ISSUE_DENIED"):
            await pipeline.issue_export_credential(
                services,
                principal,
                "",
                "internal-name",
                "SELECT 1",
                "QA",
                unmask=unmask,
            )
    with pytest.raises(ToolError, match="USER_GRANT_CHANGED"):
        await pipeline.describe_datasource(
            services, principal, "", "internal-name", pattern="orders"
        )
    assert len(queries) == 1


@pytest.mark.asyncio
async def test_audit_failure_rolls_back_approval_and_issue(env, monkeypatch):
    from app.audit.service import AuditService
    from sqlalchemy.exc import IntegrityError

    factory, access, _, admin, _, ds, _, alice, _ = env
    await access.configure_catalog(ds, "Sales", "Summary", scope(ds), True, admin)
    req = await access.request_access(alice, ds, "purpose", 2)
    async with factory() as session:
        existing = await session.scalar(select(AuditLog.request_id).limit(1))
    original = AuditService.setting_change_row

    def duplicate(*args, **kwargs):
        row = original(*args, **kwargs)
        row.request_id = existing
        return row

    with monkeypatch.context() as patch:
        patch.setattr(AuditService, "setting_change_row", staticmethod(duplicate))
        with pytest.raises(IntegrityError):
            await access.decide_request(req.id, admin, True, "approved")
    assert (await access.list_requests(alice))[0].status == "pending"
    assert not await access.list_grants(alice)
    await access.decide_request(req.id, admin, True, "approved")
    grant = (await access.list_grants(alice))[0]
    with monkeypatch.context() as patch:
        patch.setattr(AuditService, "setting_change_row", staticmethod(duplicate))
        with pytest.raises(IntegrityError):
            await access.issue_token(alice, grant.id)
    assert not await access.list_tokens(alice)
    assert (await access.issue_token(alice, grant.id))[0].startswith("gw_p.")
