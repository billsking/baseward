"""User token lifecycle management."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.audit.service import AuditService
from app.clock import utcnow
from app.db.pagination import page_rows
from app.db.models import ApiToken, AuditLog, DataSource, TokenScopeHistory, TokenScopeRow
from app.errors import NotFound, ScopeConflictError, ValidationError
from app.i18n import t
from app.security.crypto import (
    generate_route_subject_id,
    generate_token,
    hash_token,
    token_prefix,
)
from app.security.principal import Principal
from app.tokens.history import record_scope
from app.tokens.scope import BROKEN_SCOPE, UNRESTRICTED, TokenScope

logger = logging.getLogger(__name__)

USERNAME_LIMIT = 64
TOKEN_MIN_LENGTH = 20
ACTOR_POLICIES = frozenset({"ignore", "require"})
TOKEN_KINDS = frozenset({"access", "exchange"})
LAST_USED_WRITE_INTERVAL = timedelta(seconds=60)


async def lock_token(session: AsyncSession, token_id: int) -> ApiToken | None:
    """Serialize changes and issuance per parent, including first-time issuance."""
    if session.get_bind().dialect.name == "sqlite":
        # SQLite ignores FOR UPDATE. Acquire its write lock before reading any state.
        await session.execute(
            update(ApiToken).where(ApiToken.id == token_id).values(enabled=ApiToken.enabled)
        )
    return await session.scalar(select(ApiToken).where(ApiToken.id == token_id).with_for_update())


async def reject_user_bound(session: AsyncSession, token_id: int) -> None:
    """User-issued credentials are immutable outside the portal's lifecycle."""
    from app.access.service import is_user_bound

    if await is_user_bound(session, token_id):
        raise ValidationError("User-issued tokens cannot be modified through the legacy workflow")


async def read_token_scope(session: AsyncSession, token_id: int) -> TokenScope:
    """Read the current scope within the caller's transaction."""
    raw = await session.scalar(
        select(TokenScopeRow.scope_json).where(TokenScopeRow.token_id == token_id)
    )
    return UNRESTRICTED if raw is None else TokenScope.from_json(raw)


class TokenService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        # Process-local write coalescing avoids a first-request burst writing the same row repeatedly.
        self._last_used_writes: dict[int, datetime] = {}

    async def list_all(self) -> list[ApiToken]:
        async with self._session_factory() as session:
            rows = (
                await session.scalars(
                    select(ApiToken).order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
                )
            ).all()
        return list(rows)

    async def list_page(self, page, page_size, *, search="", status="", now=None):
        now = now or utcnow()
        query = select(ApiToken).order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
        if search:
            query = query.where(or_(
                ApiToken.user_name.icontains(search, autoescape=True),
                ApiToken.token_prefix.icontains(search, autoescape=True),
            ))
        if status == "enabled":
            query = query.where(ApiToken.enabled == 1, or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now))
        elif status == "expired":
            query = query.where(ApiToken.enabled == 1, ApiToken.expires_at <= now)
        elif status == "disabled":
            query = query.where(ApiToken.enabled == 0)
        from app.db.models import UserAccessToken

        async with self._session_factory() as session:
            rows, total, page = await page_rows(session, query, page, page_size)
            items = list(rows.scalars())
            bound_ids = set(await session.scalars(
                select(UserAccessToken.token_id).where(UserAccessToken.token_id.in_([row.id for row in items]))
            )) if items else set()
            for row in items:
                row.portal_owned = row.id in bound_ids
            return items, total, page

    async def export_options(self):
        from app.db.models import UserAccessToken

        async with self._session_factory() as session:
            return (await session.execute(
                select(ApiToken.id, ApiToken.user_name).where(
                    ApiToken.enabled == 1, ApiToken.actor_policy == "ignore",
                    ApiToken.token_kind == "access",
                    ~select(UserAccessToken.token_id).where(UserAccessToken.token_id == ApiToken.id).exists(),
                    or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > utcnow()),
                ).order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
            )).all()

    async def enabled_count(self) -> int:
        now = utcnow()
        async with self._session_factory() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(ApiToken)
                .where(
                    ApiToken.enabled == 1,
                    or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now),
                )
            )
        return int(count or 0)

    async def get(self, token_id: int) -> ApiToken:
        from app.access.service import is_user_bound

        async with self._session_factory() as session:
            row = await session.get(ApiToken, token_id)
            if row is not None:
                row.portal_owned = await is_user_bound(session, token_id)
        if row is None:
            raise NotFound("Token 不存在")
        return row

    async def create(
        self,
        user_name: str,
        scope: TokenScope | None = None,
        actor_policy: str = "ignore",
        token_kind: str = "access",
        expires_at: datetime | None = None,
        allow_unmasked_export: bool = False,
        *, admin_username: str = "system", client_ip: str = "", reason: str = "",
    ) -> tuple[str, ApiToken]:
        user_name = (user_name or "").strip()
        if not 1 <= len(user_name) <= USERNAME_LIMIT:
            raise ValidationError(
                t("error.token.username_required", limit=USERNAME_LIMIT)
            )
        now = utcnow()
        if expires_at is not None:
            if expires_at.tzinfo is not None:
                expires_at = expires_at.astimezone(timezone.utc).replace(tzinfo=None)
            if expires_at <= now:
                raise ValidationError(t("error.token.expiry_past"))
        if token_kind not in TOKEN_KINDS:
            raise ValidationError(t("error.token.kind_invalid"))
        if token_kind == "exchange":
            # An exchange token only mints actor-bound credentials, so it always requires an actor.
            actor_policy = "require"
        if actor_policy not in ACTOR_POLICIES:
            raise ValidationError(t("error.token.actor_policy_invalid"))
        resolved = scope or UNRESTRICTED
        async with self._session_factory() as session:
            await self._require_datasources(session, resolved)
            existing = await session.scalar(
                select(ApiToken.id).where(
                    ApiToken.user_name == user_name,
                    ApiToken.enabled == 1,
                    or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now),
                )
            )
            if existing is not None:
                raise ValidationError("该用户已有启用 Token，请先停用")
            plaintext = generate_token()
            row = ApiToken(
                user_name=user_name,
                token_hash=hash_token(plaintext),
                token_prefix=token_prefix(plaintext),
                route_subject_id=generate_route_subject_id(),
                actor_policy=actor_policy,
                token_kind=token_kind,
                allow_unmasked_export=1 if allow_unmasked_export else 0,
                enabled=1,
                created_at=now,
                expires_at=expires_at,
            )
            session.add(row)
            try:
                await session.flush()
                if resolved.restricted:
                    now = utcnow()
                    session.add(
                        TokenScopeRow(
                            token_id=row.id,
                            scope_json=resolved.to_json(),
                            created_at=now,
                            updated_at=now,
                        )
                    )
                await record_scope(
                    session, row.id, None, resolved, admin_username, client_ip, reason
                )
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValidationError("Token 创建冲突，请重试") from exc
            await session.refresh(row)
        return plaintext, row

    async def authenticate(self, plaintext: str) -> Principal | None:
        if not plaintext or not plaintext.startswith("gw_") or len(plaintext) < TOKEN_MIN_LENGTH:
            return None
        now = utcnow()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ApiToken).where(
                    ApiToken.token_hash == hash_token(plaintext),
                    ApiToken.enabled == 1,
                )
            )
            if row is None or (row.expires_at is not None and row.expires_at <= now):
                return None
            try:
                scope = await read_token_scope(session, row.id)
                from app.access.service import PERSONAL_PREFIX, bound_scope

                user_bound, grant_scope = await bound_scope(session, row.id, now)
                if plaintext.startswith(PERSONAL_PREFIX) and not user_bound:
                    return None
                if user_bound:
                    if (
                        grant_scope is None or not grant_scope.restricted
                        or scope != grant_scope or row.token_kind != "access"
                        or row.actor_policy != "ignore" or row.allow_unmasked_export
                        or row.expires_at is None
                    ):
                        return None
                    scope = grant_scope
            except (ValueError, ValidationError) as exc:
                logger.error("Token %s 授权范围无法解析，拒绝认证：%s", row.id, exc)
                return None
            principal = Principal(
                user_name=row.user_name,
                token_id=row.id,
                token_prefix=row.token_prefix,
                scope=scope,
                actor_policy=row.actor_policy,
                token_kind=row.token_kind,
                allow_unmasked_export=bool(row.allow_unmasked_export),
                scope_version=int(row.scope_version or 0),
                route_subject_id=row.route_subject_id,
                user_bound=user_bound,
            )
            await self._touch_last_used(session, row, now)
            return principal

    async def _touch_last_used(
        self, session: AsyncSession, row: ApiToken, now: datetime
    ) -> None:
        token_id = row.id
        last_write = self._last_used_writes.get(token_id) or row.last_used_at
        if last_write is not None and now - last_write < LAST_USED_WRITE_INTERVAL:
            return
        # Mark before awaiting so concurrent first requests coalesce even while the write is in flight.
        self._last_used_writes[token_id] = now
        row.last_used_at = now
        try:
            await session.commit()
        except Exception as exc:  # noqa: BLE001 - usage telemetry must never reject a valid token
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001
                logger.exception("Token %s 最近使用时间写入失败后回滚失败", token_id)
            logger.warning("Token %s 最近使用时间写入失败，认证继续：%s", token_id, exc)

    async def update_policy(
        self, token_id: int, actor_policy: str, allow_unmasked_export: bool,
        admin_username: str, client_ip: str,
    ) -> None:
        if actor_policy not in ACTOR_POLICIES:
            raise ValidationError(t("error.token.actor_policy_invalid"))
        async with self._session_factory.begin() as session:
            row = await lock_token(session, token_id)
            await reject_user_bound(session, token_id)
            if row is None:
                raise NotFound("Token 不存在")
            if row.token_kind == "exchange" and actor_policy != "require":
                raise ValidationError(t("error.token.exchange_policy_locked"))
            label = f"{row.id} {row.user_name}"
            for key, before, after in (
                ("token_actor_policy", row.actor_policy, actor_policy),
                ("token_allow_unmasked_export", bool(row.allow_unmasked_export), allow_unmasked_export),
            ):
                if before != after:
                    session.add(AuditService.setting_change_row(
                        key, f"{label}: {before}", f"{label}: {after}", admin_username, client_ip
                    ))
            row.actor_policy = actor_policy
            row.allow_unmasked_export = int(allow_unmasked_export)

    async def update_actor_policy(self, token_id: int, actor_policy: str) -> None:
        if actor_policy not in ACTOR_POLICIES:
            raise ValidationError(t("error.token.actor_policy_invalid"))
        async with self._session_factory() as session:
            row = await lock_token(session, token_id)
            await reject_user_bound(session, token_id)
            if row is None:
                raise NotFound("Token 不存在")
            if row.token_kind == "exchange" and actor_policy != "require":
                raise ValidationError(t("error.token.exchange_policy_locked"))
            row.actor_policy = actor_policy
            await session.commit()

    async def update_unmasked_export(self, token_id: int, allowed: bool) -> None:
        """Grant or revoke the plaintext-export capability; later statements re-read it immediately."""
        async with self._session_factory() as session:
            row = await lock_token(session, token_id)
            await reject_user_bound(session, token_id)
            if row is None:
                raise NotFound("Token 不存在")
            row.allow_unmasked_export = 1 if allowed else 0
            await session.commit()

    async def update_scope(
        self, token_id: int, scope: TokenScope, *, expected_version: int | None = None,
        admin_username: str = "system", client_ip: str = "", reason: str = "",
    ) -> None:
        if expected_version is not None and (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 0
        ):
            raise ValidationError(t("error.scope.version_invalid"))
        async with self._session_factory() as session:
            row = await lock_token(session, token_id)
            await reject_user_bound(session, token_id)
            if row is None:
                raise NotFound("Token 不存在")
            current_version = int(row.scope_version or 0)
            if expected_version is not None and current_version != expected_version:
                raise ScopeConflictError(t("error.scope.version_conflict"))
            await self._require_datasources(session, scope)
            existing = await session.get(TokenScopeRow, token_id)
            try:
                before = TokenScope.from_json(existing.scope_json) if existing else UNRESTRICTED
            except (ValueError, ValidationError):
                before = BROKEN_SCOPE
            if before == scope:
                return
            updated = await session.execute(
                update(ApiToken)
                .where(ApiToken.id == token_id, ApiToken.scope_version == current_version)
                .values(scope_version=current_version + 1)
                .execution_options(synchronize_session=False)
            )
            if updated.rowcount != 1:
                raise ScopeConflictError(t("error.scope.version_conflict"))
            now = utcnow()
            if scope.restricted:
                if existing is None:
                    session.add(
                        TokenScopeRow(
                            token_id=token_id,
                            scope_json=scope.to_json(),
                            created_at=now,
                            updated_at=now,
                        )
                    )
                else:
                    existing.scope_json = scope.to_json()
                    existing.updated_at = now
            elif existing is not None:
                await session.delete(existing)
            await record_scope(session, token_id, before, scope, admin_username, client_ip, reason)
            await session.commit()

    async def history_page(self, token_id: int, page: int, page_size: int = 20):
        # Project only summaries. A single before/after pair may span several megabytes.
        history = TokenScopeHistory
        query = (
            select(
                AuditLog.request_id, AuditLog.created_at, AuditLog.user_name, AuditLog.event_type,
                history.reason, history.added_count, history.removed_count, history.expanded,
                history.before_json.is_not(None).label("has_before"),
            )
            .select_from(history).join(AuditLog, AuditLog.id == history.audit_id)
            .where(history.token_id == token_id)
        )
        async with self._session_factory() as session:
            first = (await session.execute(
                query.order_by(history.audit_id).limit(1)
            )).first()
            rows, total, page = await page_rows(
                session, query.order_by(history.audit_id.desc()), page, page_size
            )
            return rows.all(), total, page, first

    async def scope_for(self, token_id: int) -> TokenScope:
        try:
            async with self._session_factory() as session:
                return await read_token_scope(session, token_id)
        except (ValueError, ValidationError) as exc:
            logger.error("Token %s 授权范围无法解析：%s", token_id, exc)
            return BROKEN_SCOPE

    async def scope_and_version(self, token_id: int) -> tuple[TokenScope, int]:
        """Read the saved scope and its optimistic-lock version in one transaction."""
        async with self._session_factory() as session:
            token = await session.get(ApiToken, token_id)
            if token is None:
                raise NotFound("Token 不存在")
            try:
                scope = await read_token_scope(session, token_id)
            except (ValueError, ValidationError) as exc:
                logger.error("Token %s 授权范围无法解析：%s", token_id, exc)
                scope = BROKEN_SCOPE
            return scope, int(token.scope_version or 0)

    async def scopes_for(self, token_ids: Sequence[int]) -> dict[int, TokenScope]:
        if not token_ids:
            return {}
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(TokenScopeRow.token_id, TokenScopeRow.scope_json).where(
                        TokenScopeRow.token_id.in_(token_ids)
                    )
                )
            ).all()
        scopes = {token_id: UNRESTRICTED for token_id in token_ids}
        for token_id, raw in rows:
            try:
                scopes[token_id] = TokenScope.from_json(raw)
            except (ValueError, ValidationError) as exc:
                logger.error("Token %s 授权范围无法解析：%s", token_id, exc)
                scopes[token_id] = BROKEN_SCOPE
        return scopes

    @staticmethod
    async def _require_datasources(session: AsyncSession, scope: TokenScope) -> None:
        if not scope.restricted:
            return
        wanted = scope.effective_datasource_ids
        known = set(
            (await session.scalars(select(DataSource.id).where(DataSource.id.in_(wanted)))).all()
        )
        missing = sorted(wanted - known)
        if missing:
            raise ValidationError(
                t(
                    "error.token.missing_datasources",
                    ids=t("common.list_separator").join(str(item) for item in missing),
                )
            )

    async def disable(self, token_id: int) -> None:
        async with self._session_factory() as session:
            row = await lock_token(session, token_id)
            await reject_user_bound(session, token_id)
            if row is None:
                raise NotFound("Token 不存在")
            if row.enabled:
                row.enabled = 0
                row.disabled_at = utcnow()
                await session.commit()

    async def enable(self, token_id: int) -> None:
        async with self._session_factory() as session:
            row = await lock_token(session, token_id)
            await reject_user_bound(session, token_id)
            if row is None:
                raise NotFound("Token 不存在")
            if row.enabled:
                return
            now = utcnow()
            if row.expires_at is not None and row.expires_at <= now:
                raise ValidationError("Token 已过期，无法重新启用，请新建 Token")
            existing = await session.scalar(
                select(ApiToken.id).where(
                    ApiToken.user_name == row.user_name,
                    ApiToken.enabled == 1,
                    ApiToken.id != token_id,
                    or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now),
                )
            )
            if existing is not None:
                raise ValidationError("该用户已有启用 Token，请先停用")
            row.enabled = 1
            row.disabled_at = None
            await session.commit()

    async def delete(self, token_id: int) -> None:
        async with self._session_factory() as session:
            row = await lock_token(session, token_id)
            await reject_user_bound(session, token_id)
            if row is None:
                raise NotFound("Token 不存在")
            await session.delete(row)
            await session.commit()
