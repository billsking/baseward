"""Export credentials: issue, revoke, auth lookup, and expiry cleanup.

Two kinds share the MySQL export channel: short-term accounts have a fixed minute-level TTL
from configuration and a random account name, while long-term accounts let the admin pick a
custom account name and a day-level lifetime capped by configuration.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import case, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clock import utcnow
from app.db.pagination import page_rows
from app.config import Settings
from app.db.models import ApiToken, DataSource, ExportCredential
from app.errors import GatewayError, NotFound, ValidationError
from app.i18n import t
from app.masking.rules import MASK_MODE_INHERIT, MASK_MODE_OFF
from app.netip import (
    IP_MAX_LEN,
    SOURCE_IP_MAX_ENTRIES,
    normalize_ip,
    normalize_source_ips,
)
from app.security.crypto import (
    generate_export_account,
    generate_export_password,
    native_auth_string,
)
from app.security.principal import Principal
from app.tokens.service import TokenService, lock_token, reject_user_bound
from app.datasources import databases
from app.datasources.service import DataSourceService

logger = logging.getLogger(__name__)

ACCOUNT_RETRY_LIMIT = 5
CLEANUP_BATCH_SIZE = 1000

CREDENTIAL_NOT_FOUND = "CREDENTIAL_NOT_FOUND"
CREDENTIAL_REVOKED = "CREDENTIAL_REVOKED"
CREDENTIAL_EXPIRED = "CREDENTIAL_EXPIRED"
CREDENTIAL_PASSWORD_INVALID = "CREDENTIAL_PASSWORD_INVALID"
TOKEN_DISABLED = "TOKEN_DISABLED"
DATASOURCE_MISSING = "DATASOURCE_MISSING"
DATASOURCE_DISABLED = "DATASOURCE_DISABLED"
IP_NOT_ALLOWED = "IP_NOT_ALLOWED"
CREDENTIAL_IP_MISMATCH = "CREDENTIAL_IP_MISMATCH"
CREDENTIAL_ISSUE_DENIED = "CREDENTIAL_ISSUE_DENIED"

STATUS_ACTIVE = "active"
STATUS_EXPIRED = "expired"
STATUS_REVOKED = "revoked"

# Auto-issued credentials are identified by mcp:<token_prefix>; token_prefix always starts with gw_,
# so the gw_ prefix rules out collisions such as an admin username starting with "mcp:".
AUTO_ISSUER_PREFIX = "mcp:"
AUTO_ISSUER_LIKE = "mcp:gw\\_%"
# Token plaintexts start with gw_, so an admin username cannot produce this exact prefix by accident.
AUTO_ISSUER_MARKER = f"{AUTO_ISSUER_PREFIX}gw_"

CREDENTIAL_KIND_SHORT = "short"
CREDENTIAL_KIND_LONG = "long"
CREDENTIAL_KINDS = (CREDENTIAL_KIND_SHORT, CREDENTIAL_KIND_LONG)
# MySQL account names are capped at 32 characters; the allowed set keeps the name safe in URLs and shell snippets.
LONG_ACCOUNT_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,31}$")


def is_agent_issued(issued_by: str) -> bool:
    """Auto-issued (agent) credentials carry mcp:<token_prefix>; manual ones carry the admin username."""
    return (issued_by or "").startswith(AUTO_ISSUER_MARKER)


def _validate_kind(kind: str) -> str:
    normalized = (kind or "").strip().lower()
    if normalized not in CREDENTIAL_KINDS:
        raise ValidationError(t("error.credential.kind_invalid"))
    return normalized


def _validate_long_account(username: str | None) -> str:
    value = (username or "").strip()
    if not value:
        raise ValidationError(t("error.credential.username_required"))
    if not LONG_ACCOUNT_PATTERN.fullmatch(value):
        raise ValidationError(t("error.credential.username_invalid"))
    return value


def _resolve_mask_mode(
    unmask: bool, settings: Settings, token: ApiToken | None = None
) -> str:
    """Plaintext export requires the global switch; agent-issued credentials also need the token flag.

    ``token`` is None on the admin path: an administrator checking the box is the explicit grant.
    """
    if not unmask:
        return MASK_MODE_INHERIT
    if not settings.allow_unmasked_export:
        raise ValidationError(t("error.credential.unmask_disabled"))
    if token is not None and not token.allow_unmasked_export:
        raise ValidationError(t("error.credential.unmask_token_denied"))
    return MASK_MODE_OFF


def _validate_ttl_days(value: int | str | None, max_days: int) -> int:
    text = str(value).strip() if value is not None else ""
    if not text:
        raise ValidationError(t("error.credential.ttl_days_required"))
    try:
        days = int(text)
    except ValueError as exc:
        raise ValidationError(t("error.credential.ttl_days_invalid")) from exc
    if not 1 <= days <= max_days:
        raise ValidationError(t("error.credential.ttl_days_range", max=max_days))
    return days


class CredentialAuthError(GatewayError):
    """Rejected during authentication; the deny code goes to the audit only and clients always get 1045."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ExportCredentialView:
    id: int
    account_name: str
    kind: str
    lifetime_days: int | None
    user_name: str
    datasource_name: str
    default_database: str
    mask_mode: str
    issued_by: str
    source_ip: str | None
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    status: str


@dataclass(frozen=True)
class AutoIssuedCredential:
    """Auto-issue result for MCP handoff; the plaintext exists only in the return value."""

    account_name: str
    password: str
    expires_at: datetime
    datasource_id: int
    source_ip: str


def resolve_source_ip(client_ip: str, source_ip: str | None = None) -> str:
    """Resolve the source IP the credential is bound to.

    source_ip can only be set from the admin UI (credentials are often issued for scripts on
    another machine); it defaults to the requesting IP. Missing or invalid input refuses to issue:
    an unbound credential delegates revocation granularity to the TTL.
    """
    candidate = (source_ip or "").strip() or (client_ip or "").strip()
    if not candidate:
        raise ValidationError("无法确定申请来源 IP，拒绝签发未绑定来源的凭证")
    normalized = normalize_ip(candidate)
    if not normalized:
        raise ValidationError(
            t("error.credential.source_ip_invalid", value=candidate[:IP_MAX_LEN])
        )
    return normalized


def resolve_source_ips(client_ip: str, source_ip: str | None = None) -> str:
    """Resolve the source-IP set an admin-issued credential is bound to.

    The admin field accepts one address or several separated by commas/newlines (long-term
    credentials are often consumed by more than one host); it defaults to the requesting IP.
    Missing or invalid input refuses to issue, so a credential is never accidentally unbound.
    """
    candidate = (source_ip or "").strip() or (client_ip or "").strip()
    if not candidate:
        raise ValidationError("无法确定申请来源 IP，拒绝签发未绑定来源的凭证")
    joined, invalid = normalize_source_ips(candidate)
    if invalid:
        raise ValidationError(
            t(
                "error.credential.source_ip_invalid",
                value=t("common.list_separator").join(invalid),
            )
        )
    entries = [item for item in joined.split(",") if item]
    if not entries:
        raise ValidationError("无法确定申请来源 IP，拒绝签发未绑定来源的凭证")
    if len(entries) > SOURCE_IP_MAX_ENTRIES:
        raise ValidationError(
            t("error.credential.source_ip_too_many", max=SOURCE_IP_MAX_ENTRIES)
        )
    return joined


def credential_status_expr(model, now: datetime):
    """Use the same precedence for displayed status, filtering and page counts."""
    conditions = [
        (model.revoked_at.is_not(None), STATUS_REVOKED),
        (model.expires_at <= now, STATUS_EXPIRED),
        (ApiToken.enabled == 0, "token_disabled"),
        (ApiToken.expires_at <= now, "token_expired"),
    ]
    if model is ExportCredential:
        conditions.append((DataSource.enabled == 0, "datasource_disabled"))
    return case(*conditions, else_=STATUS_ACTIVE)


def _credential_lifetime_days(row: ExportCredential) -> int:
    """Day-level lifetime stored at issue time; legacy rows derive it from created/expires."""
    if row.lifetime_days is not None:
        return row.lifetime_days
    seconds = max(0.0, (row.expires_at - row.created_at).total_seconds())
    return max(1, round(seconds / 86400))


def _require_long_term(row: ExportCredential) -> None:
    if row.kind != CREDENTIAL_KIND_LONG:
        raise ValidationError(t("error.credential.long_only"))
    if row.revoked_at is not None:
        raise ValidationError(t("error.credential.revoked"))


def _normalize_source_ips(source_ip: str | None) -> str:
    candidate = (source_ip or "").strip()
    if not candidate:
        raise ValidationError(t("error.credential.source_ip_required"))
    joined, invalid = normalize_source_ips(candidate)
    if invalid:
        raise ValidationError(
            t(
                "error.credential.source_ip_invalid",
                value=t("common.list_separator").join(invalid),
            )
        )
    entries = [item for item in joined.split(",") if item]
    if not entries:
        raise ValidationError(t("error.credential.source_ip_required"))
    if len(entries) > SOURCE_IP_MAX_ENTRIES:
        raise ValidationError(
            t("error.credential.source_ip_too_many", max=SOURCE_IP_MAX_ENTRIES)
        )
    return joined


class CredentialService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        tokens: TokenService,
        datasources: DataSourceService,
        audit: Any,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._tokens = tokens
        self._datasources = datasources
        self._audit = audit

    async def issue(
        self,
        *,
        token_id: int,
        datasource_id: int,
        database: str,
        kind: str = CREDENTIAL_KIND_SHORT,
        username: str | None = None,
        ttl_days: int | str | None = None,
        admin_username: str,
        client_ip: str,
        source_ip: str | None = None,
        unmask: bool = False,
    ) -> tuple[str, str]:
        """Issue a credential and return (account name, plaintext password); the plaintext appears once.

        Short-term credentials get a random account and the configured minute-level TTL. Long-term
        credentials take the admin's custom account name and a required day-level lifetime capped by
        GATEWAY_LONG_CREDENTIAL_MAX_DAYS. database is the caller-selected target database and is fixed
        at issue time; source_ip lets an admin pin the actual consumer IP (credentials are often
        delivered to scripts elsewhere) and defaults to the requesting IP when empty; a comma or
        newline separated list binds several consumer IPs.
        """
        datasource: DataSource | None = None
        lifetime_days: int | None = None
        mask_mode = MASK_MODE_INHERIT
        try:
            kind = _validate_kind(kind)
            mask_mode = _resolve_mask_mode(unmask, self._settings)
            custom_account: str | None = None
            if kind == CREDENTIAL_KIND_LONG:
                custom_account = _validate_long_account(username)
                lifetime_days = _validate_ttl_days(
                    ttl_days, self._settings.long_credential_max_days
                )
                expires_at = utcnow() + timedelta(days=lifetime_days)
            else:
                expires_at = utcnow() + timedelta(
                    minutes=self._settings.short_credential_ttl_minutes
                )
            token = await self._token_for_issue(token_id)
            datasource = await self._datasource_for_issue(datasource_id)
            scope = await self._tokens.scope_for(token.id)
            if not scope.allows_datasource(datasource.id):
                raise ValidationError("数据源不在该 Token 授权范围内")
            await self._validate_database(datasource, scope, database)
            bound_ip = resolve_source_ips(client_ip, source_ip)
        except ValidationError as exc:
            await self._record_issue_denied(str(exc), datasource, client_ip)
            raise

        account_name, password = await self._create_credential(
            token=token,
            datasource=datasource,
            database=database,
            kind=kind,
            lifetime_days=lifetime_days,
            mask_mode=mask_mode,
            custom_account=custom_account,
            issued_by=admin_username,
            expires_at=expires_at,
            source_ip=bound_ip,
        )
        await self._audit.record_credential_event(
            account_name=account_name,
            user_name=token.user_name,
            datasource=datasource,
            action="issue",
            admin_username=admin_username,
            client_ip=client_ip,
            mask_mode=mask_mode,
        )
        return account_name, password

    async def issue_auto(
        self,
        *,
        token_id: int,
        datasource_id: int,
        database: str,
        principal: Principal,
        trigger_request_id: str,
        client_ip: str,
        reason: str | None = None,
        unmask: bool = False,
    ) -> AutoIssuedCredential:
        """Issue for MCP handoff or the explicit tool; the plaintext appears once and failures raise ValidationError only.

        database is the effective default database of this request, so re-running the same SQL
        lands in the same database. A non-empty reason means the Agent called
        issue_export_credential explicitly; the audit separates issue_explicit from the
        truncation fallback issue_auto.
        """
        action = "issue_explicit" if reason else "issue_auto"
        datasource: DataSource | None = None
        mask_mode = MASK_MODE_INHERIT
        try:
            token = await self._token_for_issue(token_id)
            mask_mode = _resolve_mask_mode(unmask, self._settings, token)
            datasource = await self._datasource_for_issue(datasource_id)
            scope = await self._tokens.scope_for(token.id)
            if not scope.allows_datasource(datasource.id):
                raise ValidationError("数据源不在该 Token 授权范围内")
            await self._validate_database(datasource, scope, database)
            bound_ip = resolve_source_ip(client_ip)
        except ValidationError as exc:
            await self._record_issue_denied(
                str(exc), datasource, client_ip, tool=action
            )
            raise

        issued_by = f"{AUTO_ISSUER_PREFIX}{principal.token_prefix}"
        # Serialize across processes, not just tasks, and commit quota revocations and
        # creation atomically. An insertion failure must not revoke existing credentials.
        try:
            async with self._session_factory() as session:
                token = self._validate_token_for_issue(await lock_token(session, token_id))
                await reject_user_bound(session, token_id)
                mask_mode = _resolve_mask_mode(unmask, self._settings, token)
                superseded = await self._supersede_auto_credentials(session, token.id, datasource.id)
                expires_at = utcnow() + timedelta(
                    minutes=self._settings.short_credential_ttl_minutes
                )
                account_name, password = await self._create_credential(
                    token=token,
                    datasource=datasource,
                    database=database,
                    kind=CREDENTIAL_KIND_SHORT,
                    mask_mode=mask_mode,
                    issued_by=issued_by,
                    expires_at=expires_at,
                    source_ip=bound_ip,
                    transaction=session,
                )
                user_name = token.user_name
                await session.commit()
        except ValidationError as exc:
            await self._record_issue_denied(str(exc), datasource, client_ip, tool=action)
            raise
        for superseded_name in superseded:
            await self._audit.record_credential_event(
                account_name=superseded_name,
                user_name=user_name,
                datasource=datasource,
                action="revoke",
                admin_username=f"auto_superseded req={trigger_request_id}",
                client_ip=client_ip,
            )
        await self._audit.record_credential_event(
            account_name=account_name,
            user_name=user_name,
            datasource=datasource,
            action=action,
            # audit_log.request_id is unique, so it cannot be shared with the triggering MCP request; record the link here instead.
            admin_username=f"{issued_by} req={trigger_request_id}"
            + (f" reason={reason}" if reason else ""),
            client_ip=client_ip,
            mask_mode=mask_mode,
        )
        return AutoIssuedCredential(
            account_name=account_name,
            password=password,
            expires_at=expires_at,
            datasource_id=datasource.id,
            source_ip=bound_ip,
        )

    async def revoke(self, credential_id: int, admin_username: str, client_ip: str) -> None:
        async with self._session_factory() as session:
            row = await session.get(ExportCredential, credential_id)
            if row is None:
                raise NotFound("凭证不存在")
            if row.revoked_at is None:
                row.revoked_at = utcnow()
                await session.commit()
            account_name = row.account_name
            token_id = row.token_id
            datasource_id = row.datasource_id
        user_name = await self._token_user_name(token_id)
        datasource = await self._datasource_or_none(datasource_id)
        await self._audit.record_credential_event(
            account_name=account_name,
            user_name=user_name,
            datasource=datasource,
            action="revoke",
            admin_username=admin_username,
            client_ip=client_ip,
        )

    async def update_source_ip(
        self,
        credential_id: int,
        source_ip: str | None,
        admin_username: str,
        client_ip: str,
    ) -> None:
        """Re-bind a long-term credential to a new set of source IPs; the account and password stay unchanged."""
        bound_ip = _normalize_source_ips(source_ip)
        async with self._session_factory() as session:
            row = await session.get(ExportCredential, credential_id)
            if row is None:
                raise NotFound("凭证不存在")
            _require_long_term(row)
            row.source_ip = bound_ip
            await session.commit()
            account_name = row.account_name
            token_id = row.token_id
            datasource_id = row.datasource_id
        await self._audit.record_credential_event(
            account_name=account_name,
            user_name=await self._token_user_name(token_id),
            datasource=await self._datasource_or_none(datasource_id),
            action="update_source_ip",
            admin_username=admin_username,
            client_ip=client_ip,
        )

    async def renew(
        self,
        credential_id: int,
        admin_username: str,
        client_ip: str,
    ) -> datetime:
        """Extend a long-term credential from now by the lifetime configured at issue (or last renewal)."""
        now = utcnow()
        async with self._session_factory() as session:
            row = await session.get(ExportCredential, credential_id)
            if row is None:
                raise NotFound("凭证不存在")
            _require_long_term(row)
            days = _credential_lifetime_days(row)
            row.lifetime_days = days
            row.expires_at = now + timedelta(days=days)
            await session.commit()
            account_name = row.account_name
            token_id = row.token_id
            datasource_id = row.datasource_id
            expires_at = row.expires_at
        await self._audit.record_credential_event(
            account_name=account_name,
            user_name=await self._token_user_name(token_id),
            datasource=await self._datasource_or_none(datasource_id),
            action="renew",
            admin_username=f"{admin_username} days={days}",
            client_ip=client_ip,
        )
        return expires_at

    async def get_active(self, account_name: str) -> ExportCredential | None:
        row = await self._get_by_account(account_name)
        if row is None or row.revoked_at is not None or row.expires_at <= utcnow():
            return None
        return row

    async def get_for_auth(self, account_name: str) -> tuple[ExportCredential | None, str | None]:
        row = await self._get_by_account(account_name)
        if row is None:
            return None, CREDENTIAL_NOT_FOUND
        if row.revoked_at is not None:
            return row, CREDENTIAL_REVOKED
        if row.expires_at <= utcnow():
            return row, CREDENTIAL_EXPIRED
        return row, None

    async def resolve_principal(
        self, credential: ExportCredential
    ) -> tuple[Principal, DataSource]:
        """Credential -> (Principal, datasource); raises CredentialAuthError when the token or datasource is unavailable."""
        from app.access.service import is_user_bound

        async with self._session_factory() as session:
            if await is_user_bound(session, credential.token_id):
                raise CredentialAuthError(TOKEN_DISABLED)
            token = await session.get(ApiToken, credential.token_id)
        if (
            token is None
            or not token.enabled
            or (token.expires_at is not None and token.expires_at <= utcnow())
        ):
            raise CredentialAuthError(TOKEN_DISABLED)
        datasource = await self.datasource_for(credential)
        scope = await self._tokens.scope_for(token.id)
        return Principal(
            user_name=token.user_name,
            token_id=token.id,
            token_prefix=token.token_prefix,
            scope=scope,
            allow_unmasked_export=bool(token.allow_unmasked_export),
            route_subject_id=token.route_subject_id,
        ), datasource

    async def datasource_for(self, credential: ExportCredential) -> DataSource:
        datasource = await self._datasource_or_none(credential.datasource_id)
        if datasource is None:
            raise CredentialAuthError(DATASOURCE_MISSING)
        if not datasource.enabled:
            raise CredentialAuthError(DATASOURCE_DISABLED)
        return datasource

    async def touch_last_used(self, credential_id: int) -> None:
        try:
            async with self._session_factory() as session:
                row = await session.get(ExportCredential, credential_id)
                if row is not None:
                    row.last_used_at = utcnow()
                    await session.commit()
        except Exception:  # noqa: BLE001 - the usage timestamp does not affect authentication
            logger.warning("更新凭证最后使用时间失败 credential_id=%s", credential_id)

    @staticmethod
    def _views(search="", status=""):
        effective = credential_status_expr(ExportCredential, utcnow())
        query = (
            select(ExportCredential, ApiToken.user_name, DataSource.name, effective)
            .join(ApiToken, ApiToken.id == ExportCredential.token_id)
            .join(DataSource, DataSource.id == ExportCredential.datasource_id)
            .order_by(ExportCredential.created_at.desc(), ExportCredential.id.desc())
        )

        if search:
            fields = (ExportCredential.account_name, ApiToken.user_name, DataSource.name,
                      ExportCredential.default_database)
            query = query.where(or_(*(col.icontains(search, autoescape=True) for col in fields)))
        return query.where(effective == status) if status else query

    async def list_all(self) -> list[ExportCredentialView]:
        return (await self.list_page(1, None))[0]

    async def list_page(self, page, page_size, *, search='', status=''):
        query = self._views(search, status)
        async with self._session_factory() as session:
            if page_size is None:
                rows = (await session.execute(query)).all()
                total = len(rows)
            else:
                rows, total, page = await page_rows(session, query, page, page_size)
        return [self._to_view(*row) for row in rows], total, page

    async def get_view(self, credential_id: int) -> ExportCredentialView:
        async with self._session_factory() as session:
            row = (await session.execute(
                self._views().where(ExportCredential.id == credential_id)
            )).first()
        if row is None:
            raise NotFound("凭证不存在")
        return self._to_view(*row)

    @staticmethod
    def _to_view(
        row: ExportCredential,
        user_name: str,
        datasource_name: str,
        status: str,
    ) -> ExportCredentialView:
        return ExportCredentialView(
            id=row.id,
            account_name=row.account_name,
            kind=row.kind,
            lifetime_days=(
                _credential_lifetime_days(row) if row.kind == CREDENTIAL_KIND_LONG else None
            ),
            user_name=user_name,
            datasource_name=datasource_name,
            default_database=row.default_database,
            mask_mode=row.mask_mode or MASK_MODE_INHERIT,
            issued_by=row.issued_by,
            source_ip=row.source_ip,
            created_at=row.created_at,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            last_used_at=row.last_used_at,
            status=status,
        )

    async def cleanup_expired(self, now_utc: datetime | None = None) -> int:
        cutoff = now_utc or utcnow()
        deleted = 0
        while True:
            async with self._session_factory() as session:
                rows = (
                    await session.execute(
                        select(ExportCredential, ApiToken.user_name, DataSource.name)
                        .join(ApiToken, ApiToken.id == ExportCredential.token_id)
                        .join(DataSource, DataSource.id == ExportCredential.datasource_id)
                        .where(ExportCredential.expires_at < cutoff)
                        .order_by(ExportCredential.id)
                        .limit(CLEANUP_BATCH_SIZE)
                    )
                ).all()
                if not rows:
                    break
                ids = [row.id for row, _, _ in rows]
                credentials = [(row.id, row.account_name, row.datasource_id, user_name, ds_name)
                               for row, user_name, ds_name in rows]
                for row, _, _ in rows:
                    await session.delete(row)
                await session.commit()
            deleted += len(ids)
            for _, account_name, datasource_id, user_name, ds_name in credentials:
                await self._audit.record_credential_event(
                    account_name=account_name,
                    user_name=user_name,
                    datasource=_DatasourceRef(datasource_id, ds_name),
                    action="expire_cleanup",
                    admin_username="system",
                    client_ip="",
                )
            if len(ids) < CLEANUP_BATCH_SIZE:
                break
        return deleted

    # --- Internal helpers -------------------------------------------------

    async def _create_credential(
        self,
        *,
        token: ApiToken,
        datasource: DataSource,
        database: str,
        kind: str,
        issued_by: str,
        expires_at: datetime,
        source_ip: str,
        lifetime_days: int | None = None,
        mask_mode: str = MASK_MODE_INHERIT,
        custom_account: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> tuple[str, str]:
        """Generate or accept the account name, generate the password, persist, and return both."""
        attempts = ACCOUNT_RETRY_LIMIT if custom_account is None else 1
        for _ in range(attempts):
            account_name = custom_account or generate_export_account()
            password = generate_export_password()
            row = ExportCredential(
                account_name=account_name,
                auth_string=native_auth_string(password),
                kind=kind,
                lifetime_days=lifetime_days,
                token_id=token.id,
                datasource_id=datasource.id,
                default_database=database,
                mask_mode=mask_mode,
                issued_by=issued_by,
                source_ip=source_ip,
                expires_at=expires_at,
                created_at=utcnow(),
            )
            try:
                if transaction is not None:
                    await reject_user_bound(transaction, token.id)
                    async with transaction.begin_nested():
                        transaction.add(row)
                        await transaction.flush()
                else:
                    async with self._session_factory() as session:
                        await reject_user_bound(session, token.id)
                        session.add(row)
                        await session.commit()
            except IntegrityError:
                if custom_account is not None:
                    raise ValidationError(
                        t("error.credential.username_taken", name=custom_account)
                    ) from None
                continue
            return account_name, password
        raise ValidationError("凭证账号生成冲突，请重试")

    async def _supersede_auto_credentials(
        self, session: AsyncSession, token_id: int, datasource_id: int,
    ) -> list[str]:
        """Revoke oldest auto credentials inside the caller's locked issuance transaction."""
        now = utcnow()
        rows = (
            await session.scalars(
                select(ExportCredential)
                .where(
                    ExportCredential.token_id == token_id,
                    ExportCredential.datasource_id == datasource_id,
                    ExportCredential.revoked_at.is_(None),
                    ExportCredential.expires_at > now,
                    ExportCredential.issued_by.like(AUTO_ISSUER_LIKE, escape="\\"),
                )
                .order_by(ExportCredential.created_at, ExportCredential.id)
                .with_for_update()
            )
        ).all()
        excess = max(0, len(rows) - self._settings.mcp_export_max_active + 1)
        superseded = rows[:excess]
        for row in superseded:
            row.revoked_at = now
        return [row.account_name for row in superseded]

    async def _record_issue_denied(
        self,
        message: str,
        datasource: DataSource | None,
        client_ip: str,
        tool: str = "issue",
    ) -> None:
        await self._audit.record_denied(
            request_id=str(uuid4()),
            event_type="credential_lifecycle",
            principal=None,
            datasource=datasource,
            tool=tool,
            sql_text=None,
            client_ip=client_ip,
            code=CREDENTIAL_ISSUE_DENIED,
            message=message,
        )

    async def _validate_database(
        self, datasource: DataSource, scope, database: str
    ) -> None:
        """The target database must be both exposed and usable by this token.

        Both failure modes share one message: issue failures are admin-side 400s, and telling them
        apart would reveal whether the database exists.
        """
        databases.use_statement(database)
        exposed, policies = await databases.exposed_and_policies(
            self._session_factory, datasource
        )
        available = databases.available_databases(
            sorted(exposed), policies, scope, datasource.id
        )
        if not available:
            raise ValidationError("该 Token 在此数据源下没有可用库，请先调整授权")
        if database not in exposed or database not in {item.name for item in available}:
            raise ValidationError("目标库不存在或未授权")

    async def _token_for_issue(self, token_id: int) -> ApiToken:
        async with self._session_factory() as session:
            await reject_user_bound(session, token_id)
            return self._validate_token_for_issue(await session.get(ApiToken, token_id))

    @staticmethod
    def _validate_token_for_issue(token: ApiToken | None) -> ApiToken:
        if (
            token is None
            or not token.enabled
            or (token.expires_at is not None and token.expires_at <= utcnow())
        ):
            raise ValidationError("Token 不存在或已停用")
        if token.actor_policy == "require":
            raise ValidationError(t("error.credential.agent_token_no_export"))
        return token

    async def _datasource_for_issue(self, datasource_id: int) -> DataSource:
        datasource = await self._datasource_or_none(datasource_id)
        if datasource is None or not datasource.enabled:
            raise ValidationError("数据源不存在或已停用")
        return datasource

    async def _get_by_account(self, account_name: str) -> ExportCredential | None:
        async with self._session_factory() as session:
            return await session.scalar(
                select(ExportCredential).where(ExportCredential.account_name == account_name)
            )

    async def _token_or_none(self, token_id: int) -> ApiToken | None:
        async with self._session_factory() as session:
            return await session.get(ApiToken, token_id)

    async def _token_user_name(self, token_id: int) -> str:
        token = await self._token_or_none(token_id)
        return token.user_name if token is not None else "unknown"

    async def _datasource_or_none(self, datasource_id: int) -> DataSource | None:
        async with self._session_factory() as session:
            return await session.get(DataSource, datasource_id)


@dataclass(frozen=True)
class _DatasourceRef:
    id: int
    name: str
