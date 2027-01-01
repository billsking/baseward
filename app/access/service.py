"""Transactional ordinary-user access lifecycle, isolated from admin token issuance."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.audit.service import AuditService
from app.clock import utcnow
from app.db.models import (
    AccessCatalog,
    AccessGrant,
    AccessRequest,
    AccessUser,
    AdminUser,
    ApiToken,
    DataSource,
    TokenScopeRow,
    UserAccessToken,
)
from app.errors import AdminForbidden, NotFound, ValidationError
from app.security.crypto import (
    generate_token,
    hash_password,
    hash_token,
    token_prefix,
    verify_password,
)
from app.tokens.scope import TokenScope

MAX_DAYS = 30
# This valid bcrypt digest is used to reduce username-existence timing differences.
_DUMMY_HASH = "$2b$12$LQv3c1yqBWEsQGm2QzCJ9eP3v9a6sCk8F3eHcXkSz9R9ZpYsuO4aK"


def _text(value: str, length: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= length:
        raise ValidationError("Required text is missing or too long.")
    return value.strip()


def _username(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.@-]{3,64}", value):
        raise ValidationError("Use a username of 3-64 letters, numbers, or ._@-.")
    return value.lower()


def _password(value: str) -> str:
    if not isinstance(value, str) or len(value) < 12 or len(value.encode("utf-8")) > 72:
        raise ValidationError(
            "Password must contain at least 12 characters and at most 72 UTF-8 bytes."
        )
    return value


def _source_version(source: DataSource) -> str:
    # No upstream secrets in the snapshot; URL changes and datasource recreation invalidate grants.
    data = [
        source.id,
        source.created_at.isoformat(),
        source.updated_at.isoformat(),
        source.host,
        source.port,
        source.username,
        source.default_database,
        source.name,
        source.enabled,
        source.is_read_only,
        source.tls_mode,
    ]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def _validate_scope(scope: TokenScope, datasource_id: int) -> TokenScope:
    # Explicit table allowlist only; no wildcard, implicit legacy scope or empty grants.
    if (
        not isinstance(scope, TokenScope)
        or not scope.restricted
        or scope.datasources != frozenset({datasource_id})
        or not scope.tables
        or scope.unrestricted_tables != frozenset()
        or scope.unrestricted_databases != frozenset()
    ):
        raise ValidationError(
            "Select one datasource and explicit tables; no wildcard scope."
        )
    try:
        raw = scope.to_json()
        if len(raw.encode("utf-8")) > 60000:
            raise ValidationError("Access scope is too large.")
        return TokenScope.from_json(raw)
    except (ValueError, ValidationError) as exc:
        raise ValidationError("Invalid access scope.") from exc


def _narrower(candidate: TokenScope, requested: TokenScope) -> bool:
    if not candidate.tables <= requested.tables:
        return False
    for table in candidate.tables:
        prior = requested.allowed_columns(
            table.datasource_id, table.database, table.table
        )
        current = candidate.allowed_columns(
            table.datasource_id, table.database, table.table
        )
        if prior is not None and (current is None or not current <= prior):
            return False
    return True


async def _lock(session, model, key, value):
    """SQLite does not support FOR UPDATE; acquire the write lock first."""
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(update(model).where(key == value).values({key.key: key}))
    return await session.scalar(
        select(model)
        .where(key == value)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _require_admin(session, actor_id):
    row = await _lock(session, AdminUser, AdminUser.id, actor_id)
    # Unknown/missing role never inherits the legacy admin normalization.
    if row is None or not row.enabled or row.role != "super_admin":
        raise AdminForbidden("A current super administrator is required.")
    return row


async def _require_user(session, user_id):
    user = await _lock(session, AccessUser, AccessUser.id, user_id)
    if user is None or not user.enabled or user.must_change_password:
        raise NotFound("User is unavailable.")
    return user


def _audit(session, action, target, actor, *, admin=False, detail=""):
    row = AuditService.setting_change_row(action, target, detail or action, actor, "")
    row.actor_provider = "admin" if admin else "access_user"
    row.actor_id = str(actor)
    session.add(row)


async def is_user_bound(session, token_id: int) -> bool:
    return await session.get(UserAccessToken, token_id) is not None


async def _active_scope(session, grant, now):
    if grant is None or grant.revoked_at is not None or grant.expires_at <= now:
        return None
    user = await session.get(AccessUser, grant.user_id)
    source = await session.get(DataSource, grant.datasource_id)
    if (
        user is None
        or not user.enabled
        or user.must_change_password
        or source is None
        or not source.enabled
        or _source_version(source) != grant.source_version
    ):
        return None
    try:
        return _validate_scope(
            TokenScope.from_json(grant.scope_json), grant.datasource_id
        )
    except (ValueError, ValidationError):
        return None


async def bound_scope(
    session, token_id: int, now: datetime
) -> tuple[bool, TokenScope | None]:
    """Distinguish legacy credentials from deny-only invalid bound credentials."""
    binding = await session.get(UserAccessToken, token_id)
    if binding is None:
        return False, None
    token = await session.get(ApiToken, token_id)
    grant = await session.get(AccessGrant, binding.grant_id)
    if (
        token is None
        or grant is None
        or grant.user_id != binding.user_id
        or token.user_name != "user:" + binding.user_id
        or not token.enabled
        or token.expires_at is None
        or token.expires_at <= now
        or token.expires_at > grant.expires_at
        or token.token_kind != "access"
        or token.actor_policy != "ignore"
        or token.allow_unmasked_export
    ):
        return True, None
    scope = await _active_scope(session, grant, now)
    stored = await session.get(TokenScopeRow, token_id)
    try:
        if (
            scope is None
            or stored is None
            or TokenScope.from_json(stored.scope_json) != scope
        ):
            return True, None
    except (ValueError, ValidationError):
        return True, None
    return True, scope


class AccessService:
    def __init__(self, session_factory):
        self._session_factory = session_factory

    async def create_user(self, username, password, actor_id):
        username = _username(username)
        digest = await asyncio.to_thread(hash_password, _password(password))
        row = AccessUser(
            id=str(uuid4()),
            username=username,
            password_hash=digest,
            enabled=1,
            session_version=0,
            must_change_password=1,
            created_at=utcnow(),
        )
        try:
            async with self._session_factory.begin() as session:
                await _require_admin(session, actor_id)
                session.add(row)
                _audit(session, "access_user_create", row.id, str(actor_id), admin=True)
                await session.flush()
        except IntegrityError as exc:
            raise ValidationError("Username is already in use.") from exc
        return row

    async def list_users(self):
        async with self._session_factory() as session:
            return list(
                (
                    await session.scalars(
                        select(AccessUser).order_by(AccessUser.username)
                    )
                ).all()
            )

    async def get_user(self, user_id):
        async with self._session_factory() as session:
            return await session.get(AccessUser, user_id)

    async def authenticate_user(self, username, password):
        try:
            username = _username(username)
            if not isinstance(password, str) or len(password.encode("utf-8")) > 72:
                return None
        except ValidationError:
            return None
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AccessUser).where(AccessUser.username == username)
            )
        verified = await asyncio.to_thread(
            verify_password, password, row.password_hash if row else _DUMMY_HASH
        )
        return row if verified and row and row.enabled else None

    async def change_password(self, user_id, old_password, new_password):
        digest = await asyncio.to_thread(hash_password, _password(new_password))
        async with self._session_factory.begin() as session:
            row = await _lock(session, AccessUser, AccessUser.id, user_id)
            if (
                row is None
                or not row.enabled
                or not await asyncio.to_thread(
                    verify_password, old_password, row.password_hash
                )
            ):
                raise ValidationError("Incorrect current password.")
            row.password_hash = digest
            row.must_change_password = 0
            row.session_version += 1
            _audit(session, "access_password_change", row.id, row.id)
        return row

    async def revoke_user_sessions(self, user_id, expected_version):
        """A logout revokes all current sessions, without revoking personal MCP tokens."""
        async with self._session_factory.begin() as session:
            row = await _lock(session, AccessUser, AccessUser.id, user_id)
            if (
                row is None
                or not row.enabled
                or row.session_version != expected_version
            ):
                return False
            row.session_version += 1
            _audit(session, "access_sessions_revoke", row.id, row.id)
        return True

    async def reset_user_password(self, user_id, password, actor_id):
        """An administrator provides a new one-time initial password; revoke prior access."""
        digest = await asyncio.to_thread(hash_password, _password(password))
        async with self._session_factory.begin() as session:
            await _require_admin(session, actor_id)
            row = await _lock(session, AccessUser, AccessUser.id, user_id)
            if row is None or not row.enabled:
                raise NotFound("User is unavailable.")
            row.password_hash = digest
            row.must_change_password = 1
            row.session_version += 1
            await self._disable_tokens(session, UserAccessToken.user_id == user_id)
            _audit(session, "access_password_reset", row.id, str(actor_id), admin=True)

    async def set_user_enabled(self, user_id, enabled, actor_id):
        async with self._session_factory.begin() as session:
            await _require_admin(session, actor_id)
            row = await _lock(session, AccessUser, AccessUser.id, user_id)
            if row is None:
                raise NotFound("User is unavailable.")
            if bool(row.enabled) == bool(enabled):
                return
            row.enabled = int(bool(enabled))
            row.session_version += 1
            if not enabled:
                await session.execute(
                    update(AccessGrant)
                    .where(
                        AccessGrant.user_id == user_id, AccessGrant.revoked_at.is_(None)
                    )
                    .values(revoked_at=utcnow())
                )
                await self._disable_tokens(session, UserAccessToken.user_id == user_id)
                await session.execute(
                    update(AccessRequest)
                    .where(
                        AccessRequest.user_id == user_id,
                        AccessRequest.status == "pending",
                    )
                    .values(
                        status="rejected",
                        reason="Account disabled.",
                        decided_at=utcnow(),
                        decided_by=actor_id,
                    )
                )
            _audit(
                session,
                "access_user_enabled",
                row.id,
                str(actor_id),
                admin=True,
                detail=str(bool(enabled)),
            )

    async def configure_catalog(
        self, datasource_id, title, summary, scope, enabled, actor_id
    ):
        title, summary = _text(title, 128), _text(summary, 512)
        scope = _validate_scope(scope, datasource_id)
        async with self._session_factory.begin() as session:
            await _require_admin(session, actor_id)
            source = await _lock(session, DataSource, DataSource.id, datasource_id)
            if source is None or (enabled and not source.enabled):
                raise NotFound("Datasource is unavailable.")
            row = await _lock(
                session, AccessCatalog, AccessCatalog.datasource_id, datasource_id
            )
            if row is None:
                row = AccessCatalog(datasource_id=datasource_id)
                session.add(row)
            row.title, row.summary, row.scope_json = title, summary, scope.to_json()
            row.enabled, row.revision = int(bool(enabled)), str(uuid4())
            row.source_version = _source_version(source)
            _audit(
                session,
                "access_catalog_change",
                str(datasource_id),
                str(actor_id),
                admin=True,
            )
        return row

    async def list_catalog(self):
        async with self._session_factory() as session:
            pairs = (
                await session.execute(
                    select(AccessCatalog, DataSource)
                    .join(DataSource, DataSource.id == AccessCatalog.datasource_id)
                    .where(AccessCatalog.enabled == 1, DataSource.enabled == 1)
                    .order_by(AccessCatalog.title)
                )
            ).all()
            return [
                {
                    "id": catalog.datasource_id,
                    "title": catalog.title,
                    "summary": catalog.summary,
                }
                for catalog, source in pairs
                if catalog.source_version == _source_version(source)
            ]

    async def list_catalog_admin(self):
        async with self._session_factory() as session:
            return list(
                (
                    await session.scalars(
                        select(AccessCatalog).order_by(AccessCatalog.title)
                    )
                ).all()
            )

    async def request_access(self, user_id, datasource_id, purpose, days):
        purpose = _text(purpose, 512)
        if (
            isinstance(days, bool)
            or not isinstance(days, int)
            or not 1 <= days <= MAX_DAYS
        ):
            raise ValidationError("Select 1-30 days.")
        async with self._session_factory.begin() as session:
            await _require_user(session, user_id)
            source = await _lock(session, DataSource, DataSource.id, datasource_id)
            catalog = await _lock(
                session, AccessCatalog, AccessCatalog.datasource_id, datasource_id
            )
            if (
                source is None
                or not source.enabled
                or catalog is None
                or not catalog.enabled
                or catalog.source_version != _source_version(source)
            ):
                raise NotFound("Datasource is unavailable.")
            scope = _validate_scope(
                TokenScope.from_json(catalog.scope_json), datasource_id
            )
            prior = await session.scalar(
                select(AccessRequest.id).where(
                    AccessRequest.user_id == user_id,
                    AccessRequest.datasource_id == datasource_id,
                    AccessRequest.status == "pending",
                )
            )
            if prior is not None:
                raise ValidationError("A pending request already exists.")
            row = AccessRequest(
                id=str(uuid4()),
                user_id=user_id,
                datasource_id=datasource_id,
                title=catalog.title,
                purpose=purpose,
                scope_json=scope.to_json(),
                days=days,
                status="pending",
                catalog_revision=catalog.revision,
                source_version=catalog.source_version,
                created_at=utcnow(),
            )
            session.add(row)
            _audit(session, "access_request_create", row.id, user_id)
        return row

    async def list_requests(self, user_id=None):
        query = select(AccessRequest).order_by(AccessRequest.created_at.desc())
        if user_id is not None:
            query = query.where(AccessRequest.user_id == user_id)
        async with self._session_factory() as session:
            return list((await session.scalars(query)).all())

    async def decide_request(self, request_id, actor_id, approve, reason, scope=None):
        reason = _text(reason, 512)
        async with self._session_factory.begin() as session:
            await _require_admin(session, actor_id)
            observed = await session.get(AccessRequest, request_id)
            if observed is None:
                raise NotFound("Request is unavailable.")
            # Lock identity first, matching account-disable and token-issue ordering.
            user = await _lock(session, AccessUser, AccessUser.id, observed.user_id)
            row = await _lock(session, AccessRequest, AccessRequest.id, request_id)
            if row is None or row.status != "pending":
                raise ValidationError("Request has already been decided.")
            now = utcnow()
            if approve:
                if user is None or not user.enabled or user.must_change_password:
                    raise ValidationError("User is no longer active.")
                source = await _lock(
                    session, DataSource, DataSource.id, row.datasource_id
                )
                catalog = await _lock(
                    session,
                    AccessCatalog,
                    AccessCatalog.datasource_id,
                    row.datasource_id,
                )
                if (
                    source is None
                    or not source.enabled
                    or catalog is None
                    or not catalog.enabled
                    or catalog.revision != row.catalog_revision
                    or _source_version(source) != row.source_version
                ):
                    raise ValidationError(
                        "Datasource or catalog changed; request a fresh authorization."
                    )
                requested = _validate_scope(
                    TokenScope.from_json(row.scope_json), row.datasource_id
                )
                approved = _validate_scope(
                    scope if scope is not None else requested, row.datasource_id
                )
                if not _narrower(approved, requested):
                    raise ValidationError("Approval cannot expand the requested scope.")
                session.add(
                    AccessGrant(
                        id=str(uuid4()),
                        request_id=row.id,
                        user_id=row.user_id,
                        datasource_id=row.datasource_id,
                        title=row.title,
                        scope_json=approved.to_json(),
                        source_version=row.source_version,
                        approved_by=actor_id,
                        created_at=now,
                        expires_at=now + timedelta(days=row.days),
                    )
                )
            row.status = "approved" if approve else "rejected"
            row.reason, row.decided_at, row.decided_by = reason, now, actor_id
            _audit(
                session,
                "access_request_decide",
                row.id,
                str(actor_id),
                admin=True,
                detail=row.status,
            )
        return row

    async def list_grants(self, user_id=None):
        query = select(AccessGrant).order_by(AccessGrant.created_at.desc())
        if user_id is not None:
            query = query.where(AccessGrant.user_id == user_id)
        async with self._session_factory() as session:
            rows = list((await session.scalars(query)).all())
            now = utcnow()
            for row in rows:
                row.currently_active = (
                    await _active_scope(session, row, now) is not None
                )
            return rows

    async def list_tokens(self, user_id):
        async with self._session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(ApiToken)
                        .join(UserAccessToken, UserAccessToken.token_id == ApiToken.id)
                        .where(UserAccessToken.user_id == user_id)
                        .order_by(ApiToken.created_at.desc())
                    )
                ).all()
            )
            now = utcnow()
            for row in rows:
                bound, scope = await bound_scope(session, row.id, now)
                row.currently_active = bound and scope is not None
            return rows

    async def issue_token(self, user_id, grant_id):
        async with self._session_factory.begin() as session:
            await _require_user(session, user_id)
            grant = await _lock(session, AccessGrant, AccessGrant.id, grant_id)
            now = utcnow()
            if grant is None or grant.user_id != user_id:
                raise NotFound("Grant is unavailable.")
            scope = await _active_scope(session, grant, now)
            if scope is None:
                raise ValidationError("Grant is no longer active.")
            prior = await session.scalar(
                select(ApiToken.id)
                .join(UserAccessToken, UserAccessToken.token_id == ApiToken.id)
                .where(
                    UserAccessToken.grant_id == grant_id,
                    ApiToken.enabled == 1,
                    ApiToken.expires_at > now,
                )
            )
            if prior is not None:
                raise ValidationError(
                    "Revoke the existing personal token before issuing another."
                )
            plaintext = generate_token()
            token = ApiToken(
                user_name="user:" + user_id,
                token_hash=hash_token(plaintext),
                token_prefix=token_prefix(plaintext),
                actor_policy="ignore",
                token_kind="access",
                allow_unmasked_export=0,
                enabled=1,
                created_at=now,
                expires_at=grant.expires_at,
            )
            session.add(token)
            await session.flush()
            session.add(
                TokenScopeRow(
                    token_id=token.id,
                    scope_json=scope.to_json(),
                    created_at=now,
                    updated_at=now,
                )
            )
            session.add(
                UserAccessToken(token_id=token.id, user_id=user_id, grant_id=grant_id)
            )
            _audit(session, "access_token_issue", str(token.id), user_id)
        return plaintext, token

    async def revoke_token(self, user_id, token_id):
        async with self._session_factory.begin() as session:
            await _require_user(session, user_id)
            binding = await session.get(UserAccessToken, token_id)
            if binding is None or binding.user_id != user_id:
                raise NotFound("Token is unavailable.")
            await self._disable_tokens(session, UserAccessToken.token_id == token_id)
            _audit(session, "access_token_revoke", str(token_id), user_id)

    async def revoke_grant(self, grant_id, actor_id):
        async with self._session_factory.begin() as session:
            await _require_admin(session, actor_id)
            observed = await session.get(AccessGrant, grant_id)
            if observed is None:
                raise NotFound("Grant is unavailable.")
            await _lock(session, AccessUser, AccessUser.id, observed.user_id)
            grant = await _lock(session, AccessGrant, AccessGrant.id, grant_id)
            if grant.revoked_at is None:
                grant.revoked_at = utcnow()
                await self._disable_tokens(
                    session, UserAccessToken.grant_id == grant_id
                )
                _audit(
                    session, "access_grant_revoke", grant_id, str(actor_id), admin=True
                )

    @staticmethod
    async def _disable_tokens(session, predicate):
        ids = select(UserAccessToken.token_id).where(predicate)
        await session.execute(
            update(ApiToken)
            .where(ApiToken.id.in_(ids), ApiToken.enabled == 1)
            .values(enabled=0, disabled_at=utcnow())
        )
