"""The credential boundary is enforced independently from the portal forms."""
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.access import service as access
from app.clock import utcnow
from app.db.models import ApiToken, Base, DataSource
from app.errors import ValidationError
from app.tokens.scope import TokenScope
from app.tokens.service import TokenService


@pytest.fixture
async def tokens():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        now = utcnow()
        session.add(DataSource(
            id=1, name="test", host="localhost", port=3306, username="reader",
            password_cipher="fake", default_database="demo", enabled=1,
            is_read_only=0, created_at=now, updated_at=now,
        ))
    yield TokenService(sessions)
    await engine.dispose()


async def test_bound_auth_fails_closed_and_legacy_stays_unchanged(tokens, monkeypatch):
    scope = TokenScope(datasources=frozenset({1}), unrestricted_tables=frozenset({1}))
    plaintext, row = await tokens.create(
        "portal-user", scope, expires_at=utcnow() + timedelta(hours=1),
    )
    legacy, _ = await tokens.create("legacy")

    async def check(session, token_id, now):
        if token_id == row.id:
            return True, scope
        return False, None

    monkeypatch.setattr(access, "bound_scope", check)
    principal = await tokens.authenticate(plaintext)
    assert principal is not None and principal.user_bound
    assert principal.scope == scope
    assert not (await tokens.authenticate(legacy)).user_bound

    async def deny(session, token_id, now):
        return True, None

    monkeypatch.setattr(access, "bound_scope", deny)
    assert await tokens.authenticate(plaintext) is None


async def test_bound_token_legacy_mutation_rejected(tokens, monkeypatch):
    scope = TokenScope(datasources=frozenset({1}), unrestricted_tables=frozenset({1}))
    _, row = await tokens.create("portal-user", scope)
    async def bound(session, token_id):
        return token_id == row.id
    monkeypatch.setattr(access, "is_user_bound", bound)
    operations = [
        lambda: tokens.update_policy(row.id, "ignore", True, "admin", ""),
        lambda: tokens.update_actor_policy(row.id, "require"),
        lambda: tokens.update_unmasked_export(row.id, True),
        lambda: tokens.update_scope(row.id, TokenScope()),
        lambda: tokens.enable(row.id),
        lambda: tokens.disable(row.id),
        lambda: tokens.delete(row.id),
    ]
    for operation in operations:
        with pytest.raises(ValidationError):
            await operation()
    async with tokens._session_factory() as session:
        stored = await session.get(ApiToken, row.id)
        assert stored.enabled == 1 and stored.allow_unmasked_export == 0
    assert (await tokens.scope_for(row.id)) == scope


async def test_bound_token_denied_export_and_exchange_credential_paths(tokens, monkeypatch):
    import base64
    from types import SimpleNamespace

    from app.audit.service import AuditService
    from app.config import Settings
    from app.credentials.service import CredentialAuthError, CredentialService
    from app.db.models import ShortCredential
    from app.exchange.service import ShortCredentialError, ShortCredentialService
    from app.security.actor import Actor
    from app.security.crypto import generate_short_credential, hash_token, token_prefix
    from app.security.principal import Principal

    _, row = await tokens.create("portal-user")
    now = utcnow()
    settings = Settings(
        _env_file=None, master_key=base64.b64encode(b"k" * 32).decode("ascii"),
        admin_user="admin", admin_password="admin-test-123",
    )
    audit = AuditService(tokens._session_factory)
    credentials = CredentialService(tokens._session_factory, settings, tokens, None, audit)
    short = ShortCredentialService(tokens._session_factory, settings, audit)

    async def bound(session, token_id):
        return token_id == row.id
    monkeypatch.setattr(access, "is_user_bound", bound)

    with pytest.raises(ValidationError):
        await credentials.issue(
            token_id=row.id, datasource_id=1, database="demo",
            admin_username="admin", client_ip="127.0.0.1",
        )
    principal = Principal(user_name="portal-user", token_id=row.id, token_prefix=row.token_prefix)
    with pytest.raises(ValidationError):
        await short.issue(
            parent=principal, actor=Actor(provider="test", actor_id="actor", name=None),
            client_ip="127.0.0.1",
        )

    # Even a pre-existing credential with non-expired status must not authenticate.
    exported = SimpleNamespace(token_id=row.id, datasource_id=1)
    with pytest.raises(CredentialAuthError):
        await credentials.resolve_principal(exported)
    plaintext = generate_short_credential()
    async with tokens._session_factory.begin() as session:
        session.add(ShortCredential(
            credential_hash=hash_token(plaintext), credential_prefix=token_prefix(plaintext),
            parent_token_id=row.id, actor_provider="test", actor_id="actor",
            source_ip="127.0.0.1", expires_at=now+timedelta(minutes=15), created_at=now,
        ))
    with pytest.raises(ShortCredentialError):
        await short.authenticate(plaintext, "127.0.0.1")


async def test_online_binding_rechecks_resolved_source_snapshot(tokens, monkeypatch):
    from types import SimpleNamespace

    from app.db.models import AccessGrant, AccessRequest, AccessUser, UserAccessToken
    from app.query.pipeline import GatewayError, require_current_user_grant
    from app.security.principal import Principal

    scope = TokenScope(datasources=frozenset({1}), unrestricted_tables=frozenset({1}))
    _, token = await tokens.create(
        "user:test", scope, expires_at=utcnow() + timedelta(hours=1),
    )
    now = utcnow()
    async with tokens._session_factory.begin() as session:
        source = await session.get(DataSource, 1)
        version = access._source_version(source)
        session.add(AccessUser(
            id="u", username="test", password_hash="fake", enabled=1,
            session_version=0, must_change_password=0, created_at=now,
        ))
        await session.flush()
        session.add(AccessRequest(
            id="r", user_id="u", datasource_id=1, title="Demo", purpose="test",
            scope_json=scope.to_json(), days=1, status="approved", catalog_revision="rev",
            source_version=version, created_at=now,
        ))
        await session.flush()
        session.add(AccessGrant(
            id="g", request_id="r", user_id="u", datasource_id=1, title="Demo",
            scope_json=scope.to_json(), source_version=version, approved_by=1,
            created_at=now, expires_at=now+timedelta(hours=2),
        ))
        await session.flush()
        session.add(UserAccessToken(token_id=token.id, user_id="u", grant_id="g"))

    async def binding(session, token_id, now):
        return True, scope  # separate helper validated in service tests; isolate target check here
    monkeypatch.setattr(access, "bound_scope", binding)
    services = SimpleNamespace(session_factory=tokens._session_factory)
    principal = Principal("user:test", token.id, token.token_prefix, scope=scope, user_bound=True)
    await require_current_user_grant(services, principal, source)
    source.host = "different-target"  # request resolved a replacement after authentication
    with pytest.raises(GatewayError, match="has changed"):
        await require_current_user_grant(services, principal, source)
