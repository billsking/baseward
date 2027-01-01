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
    DataSourceDatabase,
    TokenScopeRow,
    UserAccessToken,
)
from app.errors import AdminForbidden, NotFound, ValidationError
from app.netip import normalize_ip
from app.security.crypto import (
    generate_token,
    hash_password,
    hash_token,
    token_prefix,
    verify_password,
)
from app.tokens.scope import TokenScope

MAX_DAYS = 30
# A dot cannot occur in legacy token_urlsafe output.
PERSONAL_PREFIX = "gw_p."
# This valid bcrypt digest is used to reduce username-existence timing differences.
_DUMMY_HASH = "$2b$12$LQv3c1yqBWEsQGm2QzCJ9eP3v9a6sCk8F3eHcXkSz9R9ZpYsuO4aK"


def _text(value: str, length: int) -> str:
    if (
        not isinstance(value, str)
        or "\x00" in value
        or not 1 <= len(value.strip()) <= length
    ):
        raise ValidationError("Required text is missing or too long.")
    return value.strip()


def _username(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.@-]{3,64}", value):
        raise ValidationError("Use a username of 3-64 letters, numbers, or ._@-.")
    return value.lower()


def _password(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) < 12
        or len(value.encode("utf-8")) > 72
    ):
        raise ValidationError(
            "Password must contain at least 12 characters and at most 72 UTF-8 bytes."
        )
    return value


def _source_version(source: DataSource) -> str:
    # Persist only the digest. Include encrypted credential and TLS changes even within one timestamp tick.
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
        source.tls_ca,
        source.password_cipher,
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
    for ref in (*scope.tables, *scope.columns):
        for name in (ref.database, ref.table, getattr(ref, "column", "")):
            if "*" in name or any(ord(c) < 32 for c in name):
                raise ValidationError("Invalid identifier in access scope.")
    try:
        raw = scope.to_json()
        if len(raw.encode("utf-8")) > 60000:
            raise ValidationError("Access scope is too large.")
        return TokenScope.from_json(raw)
    except (ValueError, ValidationError) as exc:
        raise ValidationError("Invalid access scope.") from exc


def catalog_choices(raw, datasource_id):
    """Decode only server-stored choices. Pre-choice catalogs hold one explicit scope."""
    data = json.loads(raw)
    if isinstance(data, dict) and set(data) == {"choices"}:
        choices = data["choices"]
        if not isinstance(choices, dict) or not choices:
            raise ValidationError("Empty catalog.")
        return {
            _text(label, 64): _validate_scope(
                TokenScope.from_dict(value), datasource_id
            )
            for label, value in choices.items()
        }
    return {"": _validate_scope(TokenScope.from_dict(data), datasource_id)}


async def _exposed(session, source, scopes):
    names = set(
        await session.scalars(
            select(DataSourceDatabase.name).where(
                DataSourceDatabase.datasource_id == source.id
            )
        )
    ) or {source.default_database}
    return all(ref.database in names for scope in scopes for ref in scope.tables)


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


async def _require_user(session, user_id, version):
    user = await _lock(session, AccessUser, AccessUser.id, user_id)
    if (
        user is None
        or not user.enabled
        or user.must_change_password
        or (version is not None and user.session_version != version)
    ):
        raise NotFound("User is unavailable.")
    return user


def _audit(session, action, target, actor, *, admin=False, detail="", client_ip=""):
    row = AuditService.setting_change_row(
        action, target, detail or action, actor, client_ip
    )
    row.actor_provider = "admin" if admin else "access_user"
    row.actor_id = str(actor)
    session.add(row)


async def is_user_bound(session, token_id: int) -> bool:
    if await session.get(UserAccessToken, token_id) is not None:
        return True
    token = await session.get(ApiToken, token_id)
    return bool(token and token.token_prefix.startswith(PERSONAL_PREFIX))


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
        scope = _validate_scope(
            TokenScope.from_json(grant.scope_json), grant.datasource_id
        )
        request = await session.get(AccessRequest, grant.request_id)
        if (
            not request
            or request.status != "approved"
            or request.user_id != grant.user_id
            or request.datasource_id != grant.datasource_id
            or request.source_version != grant.source_version
            or request.decided_by != grant.approved_by
            or request.decided_at is None
            or not 1 <= request.days <= MAX_DAYS
            or grant.expires_at - request.decided_at > timedelta(days=request.days)
            or not _narrower(
                scope,
                _validate_scope(
                    TokenScope.from_json(request.scope_json), grant.datasource_id
                ),
            )
        ):
            return None
        return scope if await _exposed(session, source, [scope]) else None
    except (ValueError, ValidationError):
        return None


async def bound_scope(
    session, token_id: int, now: datetime
) -> tuple[bool, TokenScope | None]:
    """Distinguish legacy credentials from deny-only invalid bound credentials."""
    binding = await session.get(UserAccessToken, token_id)
    token = await session.get(ApiToken, token_id)
    if binding is None:
        return bool(token and token.token_prefix.startswith(PERSONAL_PREFIX)), None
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
        or token.scope_version != 0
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
    def __init__(self, session_factory, *, session_version=None, client_ip=""):
        self._session_factory = session_factory
        self._version = session_version
        self._client_ip = normalize_ip(client_ip)

    def _audit(self, session, action, target, actor, **kwargs):
        _audit(session, action, target, actor, client_ip=self._client_ip, **kwargs)

    async def record_security_event(
        self, action, status, *, actor_id=None, admin=False
    ):
        """Persist only named server actions, verified actors and a normalized IP."""
        if action not in {
            "portal_login",
            "portal_login_lock",
            "portal_login_rate",
            "portal_password_denied",
            "portal_access_denied",
            "access_admin_denied",
            "portal_audit_limited",
        } or status not in {"success", "denied"}:
            raise ValueError("Unknown portal audit event")
        # Never retain supplied usernames, objects, form data, credentials or exception text.
        actor = str(actor_id) if actor_id is not None else "unknown"
        row = AuditService.setting_change_row(
            action, "", action, actor, self._client_ip
        )
        row.event_type = "portal_security"
        row.status = status
        row.deny_reason = action if status == "denied" else None
        row.actor_provider = (
            ("admin" if admin else "access_user") if actor_id is not None else None
        )
        row.actor_id = str(actor_id) if actor_id is not None else None
        async with self._session_factory.begin() as session:
            session.add(row)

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
                self._audit(
                    session, "access_user_create", row.id, str(actor_id), admin=True
                )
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
        if (
            old_password == new_password
            or not new_password.strip()
            or len(old_password.encode()) > 72
        ):
            raise ValidationError("Use a new password.")
        digest = await asyncio.to_thread(hash_password, _password(new_password))
        async with self._session_factory.begin() as session:
            row = await _lock(session, AccessUser, AccessUser.id, user_id)
            if (
                row is None
                or not row.enabled
                or (self._version is not None and row.session_version != self._version)
                or not await asyncio.to_thread(
                    verify_password, old_password, row.password_hash
                )
            ):
                raise ValidationError("Incorrect current password.")
            row.password_hash = digest
            row.must_change_password = 0
            row.session_version += 1
            self._audit(session, "access_password_change", row.id, row.id)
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
            self._audit(session, "access_sessions_revoke", row.id, row.id)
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
            self._audit(
                session, "access_password_reset", row.id, str(actor_id), admin=True
            )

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
            self._audit(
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
        if isinstance(scope, dict):
            if not scope or len(scope) > 50:
                raise ValidationError("Choose 1-50 public options.")
            choices = {}
            for name, item in scope.items():
                label = _text(name, 64)
                if label in choices or len(title + " / " + label) > 128:
                    raise ValidationError("Invalid public option.")
                choices[label] = _validate_scope(item, datasource_id).to_dict()
            raw = json.dumps(
                {"choices": choices}, ensure_ascii=False, separators=(",", ":")
            )
        else:
            raw = _validate_scope(scope, datasource_id).to_json()
        if len(raw.encode()) > 60000:
            raise ValidationError("Catalog is too large.")
        async with self._session_factory.begin() as session:
            await _require_admin(session, actor_id)
            source = await _lock(session, DataSource, DataSource.id, datasource_id)
            if source is None or (enabled and not source.enabled):
                raise NotFound("Datasource is unavailable.")
            if enabled and not await _exposed(
                session, source, catalog_choices(raw, datasource_id).values()
            ):
                raise ValidationError("Database is not exposed.")
            row = await _lock(
                session, AccessCatalog, AccessCatalog.datasource_id, datasource_id
            )
            if row is None:
                row = AccessCatalog(datasource_id=datasource_id)
                session.add(row)
            row.title, row.summary, row.scope_json = title, summary, raw
            row.enabled, row.revision = int(bool(enabled)), str(uuid4())
            row.source_version = _source_version(source)
            self._audit(
                session,
                "access_catalog_change",
                str(datasource_id),
                str(actor_id),
                admin=True,
            )
        return row

    async def list_catalog(self, *, with_choices=False):
        async with self._session_factory() as session:
            pairs = (
                await session.execute(
                    select(AccessCatalog, DataSource)
                    .join(DataSource, DataSource.id == AccessCatalog.datasource_id)
                    .where(AccessCatalog.enabled == 1, DataSource.enabled == 1)
                    .order_by(AccessCatalog.title)
                )
            ).all()
            result = []
            for catalog, source in pairs:
                if catalog.source_version != _source_version(source):
                    continue
                try:
                    choices = catalog_choices(catalog.scope_json, source.id)
                except (ValueError, ValidationError, RecursionError):
                    continue
                if not await _exposed(session, source, choices.values()):
                    continue
                item = dict(id=source.id, title=catalog.title, summary=catalog.summary)
                if with_choices:
                    item.update(revision=catalog.revision, choices=list(choices))
                result.append(item)
            return result

    async def list_catalog_admin(self):
        async with self._session_factory() as session:
            return list(
                (
                    await session.scalars(
                        select(AccessCatalog).order_by(AccessCatalog.title)
                    )
                ).all()
            )

    async def request_access(
        self, user_id, datasource_id, purpose, days, *, revision=None, choice=0
    ):
        purpose = _text(purpose, 512)
        if (
            isinstance(days, bool)
            or not isinstance(days, int)
            or not 1 <= days <= MAX_DAYS
        ):
            raise ValidationError("Select 1-30 days.")
        async with self._session_factory.begin() as session:
            await _require_user(session, user_id, self._version)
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
            if revision is not None and revision != catalog.revision:
                raise ValidationError("Catalog changed.")
            choices = catalog_choices(catalog.scope_json, datasource_id)
            if (
                type(choice) is not int
                or not 0 <= choice < len(choices)
                or (len(choices) > 1 and revision is None)
            ):
                raise ValidationError("Select a published option.")
            label, scope = list(choices.items())[choice]
            if not await _exposed(session, source, [scope]):
                raise NotFound("Datasource is unavailable.")
            prior = await session.scalar(
                select(AccessRequest.id).where(
                    AccessRequest.user_id == user_id,
                    AccessRequest.datasource_id == datasource_id,
                    AccessRequest.status == "pending",
                    AccessRequest.catalog_revision == catalog.revision,
                )
            )
            if prior is not None:
                raise ValidationError("A pending request already exists.")
            row = AccessRequest(
                id=str(uuid4()),
                user_id=user_id,
                datasource_id=datasource_id,
                title=catalog.title + (" / " + label if label else ""),
                purpose=purpose,
                scope_json=scope.to_json(),
                days=days,
                status="pending",
                catalog_revision=catalog.revision,
                source_version=catalog.source_version,
                created_at=utcnow(),
            )
            session.add(row)
            self._audit(session, "access_request_create", row.id, user_id)
        return row

    async def list_requests(self, user_id=None):
        query = select(AccessRequest).order_by(AccessRequest.created_at.desc())
        if user_id is not None:
            query = query.where(AccessRequest.user_id == user_id)
        async with self._session_factory() as session:
            rows = list((await session.scalars(query)).all())
            for row in rows:
                if row.status == "pending":
                    catalog = await session.get(AccessCatalog, row.datasource_id)
                    source = await session.get(DataSource, row.datasource_id)
                    row.stale = (
                        not catalog
                        or not catalog.enabled
                        or not source
                        or not source.enabled
                        or catalog.revision != row.catalog_revision
                        or _source_version(source) != row.source_version
                    )
            return rows

    async def request_datasource(self, request_id):
        async with self._session_factory() as session:
            source_id = await session.scalar(
                select(AccessRequest.datasource_id).where(
                    AccessRequest.id == request_id
                )
            )
            if source_id is None:
                raise NotFound("Request not found.")
            return source_id

    async def decide_request(
        self, request_id, actor_id, approve, reason, scope=None, *, days=None
    ):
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
                choices = catalog_choices(catalog.scope_json, row.datasource_id)
                days = row.days if days is None else days
                if (
                    requested not in choices.values()
                    or type(days) is not int
                    or not 1 <= days <= row.days <= MAX_DAYS
                    or not await _exposed(session, source, [requested])
                    or not _narrower(approved, requested)
                ):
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
                        expires_at=now + timedelta(days=days),
                    )
                )
            result = await session.execute(
                update(AccessRequest)
                .where(
                    AccessRequest.id == request_id, AccessRequest.status == "pending"
                )
                .values(
                    status="approved" if approve else "rejected",
                    reason=reason,
                    decided_at=now,
                    decided_by=actor_id,
                )
            )
            if result.rowcount != 1:
                raise ValidationError("Request has already been decided.")
            self._audit(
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
                request = await session.get(AccessRequest, row.request_id)
                row.scope_narrowed = False
                row.approval_reason = request.reason if request is not None else None
                row.approved_table_count = None
                row.approved_full_table_count = None
                row.approved_column_count = None
                if request is not None:
                    try:
                        approved = _validate_scope(
                            TokenScope.from_json(row.scope_json), row.datasource_id
                        )
                        row.scope_narrowed = approved != TokenScope.from_json(
                            request.scope_json
                        )
                        row.approved_table_count = len(approved.tables)
                        row.approved_full_table_count = sum(
                            approved.allowed_columns(
                                ref.datasource_id, ref.database, ref.table
                            )
                            is None
                            for ref in approved.tables
                        )
                        row.approved_column_count = len(approved.columns)
                    except (ValueError, ValidationError):
                        row.scope_narrowed = True
                row.duration_narrowed = bool(
                    request is not None
                    and request.decided_at is not None
                    and row.expires_at - request.decided_at
                    < timedelta(days=request.days)
                )
            return rows

    async def list_tokens(self, user_id):
        async with self._session_factory() as session:
            rows = list(
                (
                    await session.execute(
                        select(ApiToken, UserAccessToken.grant_id)
                        .join(UserAccessToken, UserAccessToken.token_id == ApiToken.id)
                        .where(UserAccessToken.user_id == user_id)
                        .order_by(ApiToken.created_at.desc())
                    )
                ).all()
            )
            now = utcnow()
            for row, grant_id in rows:
                row.grant_id = grant_id
                bound, scope = await bound_scope(session, row.id, now)
                row.currently_active = bound and scope is not None
            return [token for token, _ in rows]

    async def issue_token(self, user_id, grant_id):
        async with self._session_factory.begin() as session:
            await _require_user(session, user_id, self._version)
            grant = await _lock(session, AccessGrant, AccessGrant.id, grant_id)
            now = utcnow()
            if grant is None or grant.user_id != user_id:
                raise NotFound("Grant is unavailable.")
            await _lock(session, DataSource, DataSource.id, grant.datasource_id)
            scope = await _active_scope(session, grant, utcnow())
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
            plaintext = PERSONAL_PREFIX + generate_token().removeprefix("gw_")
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
            self._audit(session, "access_token_issue", str(token.id), user_id)
        return plaintext, token

    async def revoke_token(self, user_id, token_id):
        async with self._session_factory.begin() as session:
            await _require_user(session, user_id, self._version)
            binding = await session.get(UserAccessToken, token_id)
            if binding is None or binding.user_id != user_id:
                raise NotFound("Token is unavailable.")
            token = await _lock(session, ApiToken, ApiToken.id, token_id)
            if not token or not token.enabled:
                return
            await self._disable_tokens(session, UserAccessToken.token_id == token_id)
            self._audit(session, "access_token_revoke", str(token_id), user_id)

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
                self._audit(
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
