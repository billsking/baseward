"""Audit service: intent / update / query / retention / cleanup."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clock import SHANGHAI, utcnow
from app.db.models import AdminLoginEvent, AdminUser, AuditJoinLeg, AuditLog, SystemSetting, TokenScopeHistory
from app.errors import AuditUnavailableError
from app.sanitize import validate_retention_days
from app.security.actor import current_actor

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_DAYS = 180
CLEANUP_BATCH_SIZE = 5000
ERROR_MESSAGE_LIMIT = 4000
AUDIT_REQUEST_ID_MAX_LEN = 36
CLEANUP_LAST_RUN_KEY = "audit_cleanup_last_run"
CLEANUP_CATCHUP_INTERVAL = timedelta(hours=20)


def _like_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _as_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _audit_request_id(value: str) -> str:
    """Audit ids are 36-char unique strings; a client-supplied X-Request-ID must not make the row unwritable."""
    return value if 0 < len(value) <= AUDIT_REQUEST_ID_MAX_LEN else str(uuid4())


class AuditService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _principal_fields(principal: Any | None) -> tuple[str, int | None, str | None]:
        if principal is None:
            return "unknown", None, None
        return principal.user_name, principal.token_id, principal.token_prefix

    @staticmethod
    def _actor_fields() -> tuple[str | None, str | None, str | None, str | None]:
        actor = current_actor.get()
        if actor is None:
            return None, None, None, None
        return actor.provider, actor.actor_id, actor.name, actor.trust

    async def start(
        self,
        request_id: str,
        event_type: str,
        principal: Any | None,
        datasource: Any | None,
        tool: str,
        sql_text: str | None,
        client_ip: str,
        credential_account: str | None = None,
        database_name: str | None = None,
        mask_mode: str | None = None,
    ) -> None:
        """Write the pre-execution intent; callers must block execution when this fails."""
        user_name, token_id, token_prefix = self._principal_fields(principal)
        actor_provider, actor_id, actor_name, actor_trust = self._actor_fields()
        row = AuditLog(
            request_id=request_id,
            event_type=event_type,
            mask_mode=mask_mode,
            user_name=user_name,
            token_id=token_id,
            token_prefix=token_prefix,
            credential_account=credential_account,
            actor_provider=actor_provider,
            actor_id=actor_id,
            actor_name=actor_name,
            actor_trust=actor_trust,
            datasource_id=getattr(datasource, "id", None),
            datasource_name=getattr(datasource, "name", None),
            database_name=database_name,
            tool=tool,
            sql_text=sql_text,
            status="pending",
            client_ip=client_ip[:64] if client_ip else None,
            created_at=utcnow(),
        )
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - any audit write failure must block execution
            logger.exception("审计 intent 写入失败 request_id=%s", request_id)
            raise AuditUnavailableError("审计服务不可用") from exc

    async def mark_success(self, request_id: str, duration_ms: int, row_count: int) -> None:
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    update(AuditLog)
                    .where(AuditLog.request_id == request_id)
                    .values(
                        status="success",
                        duration_ms=duration_ms,
                        row_count=row_count,
                        finished_at=utcnow(),
                    )
                )
                if result.rowcount != 1:
                    await session.rollback()
                    raise AuditUnavailableError("审计记录更新失败")
                await session.commit()
        except AuditUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("审计 success 更新失败 request_id=%s", request_id)
            raise AuditUnavailableError("审计服务不可用") from exc

    async def mark_error(
        self,
        request_id: str,
        code: str,
        message: str,
        duration_ms: int,
    ) -> None:
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    update(AuditLog)
                    .where(
                        AuditLog.request_id == request_id,
                        AuditLog.status.in_(("pending", "success")),
                    )
                    .values(
                        status="error",
                        deny_reason=code[:512],
                        error_message=message[:ERROR_MESSAGE_LIMIT],
                        duration_ms=duration_ms,
                        finished_at=utcnow(),
                    )
                )
                if result.rowcount == 0:
                    await session.rollback()
                    raise AuditUnavailableError("审计记录更新失败")
                await session.commit()
        except AuditUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("审计 error 更新失败 request_id=%s", request_id)
            raise AuditUnavailableError("审计服务不可用") from exc

    async def mark_interrupted(
        self,
        request_id: str,
        duration_ms: int,
        row_count: int,
        reason: str,
    ) -> None:
        """Best effort: update failures are logged instead of raised into a disconnected client."""
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    update(AuditLog)
                    .where(
                        AuditLog.request_id == request_id,
                        AuditLog.status.in_(("pending", "success")),
                    )
                    .values(
                        status="interrupted",
                        deny_reason=reason[:512],
                        duration_ms=duration_ms,
                        row_count=row_count,
                        finished_at=utcnow(),
                    )
                )
                if result.rowcount == 0:
                    await session.rollback()
                    logger.error(
                        "审计 interrupted 未命中记录 request_id=%s", request_id
                    )
                    return
                await session.commit()
        except Exception:  # noqa: BLE001 - the export channel is best effort
            logger.exception("审计 interrupted 更新失败 request_id=%s", request_id)

    async def mark_denied(
        self,
        request_id: str,
        code: str,
        message: str,
        duration_ms: int,
    ) -> None:
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    update(AuditLog)
                    .where(AuditLog.request_id == request_id, AuditLog.status == "pending")
                    .values(
                        status="denied",
                        deny_reason=code[:512],
                        error_message=message[:ERROR_MESSAGE_LIMIT],
                        duration_ms=duration_ms,
                        finished_at=utcnow(),
                    )
                )
                if result.rowcount != 1:
                    await session.rollback()
                    raise AuditUnavailableError("审计记录更新失败")
                await session.commit()
        except AuditUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("审计 denied 更新失败 request_id=%s", request_id)
            raise AuditUnavailableError("审计服务不可用") from exc

    async def mark_denied_best_effort(
        self,
        request_id: str,
        code: str,
        message: str,
        duration_ms: int,
    ) -> None:
        try:
            await self.mark_denied(request_id, code, message, duration_ms)
        except AuditUnavailableError:
            logger.error("审计 denied 更新失败（best effort）request_id=%s code=%s", request_id, code)

    async def mark_error_best_effort(
        self,
        request_id: str,
        code: str,
        message: str,
        duration_ms: int,
    ) -> None:
        try:
            await self.mark_error(request_id, code, message, duration_ms)
        except AuditUnavailableError:
            logger.error("审计 error 更新失败（best effort）request_id=%s code=%s", request_id, code)

    async def record_denied(
        self,
        request_id: str,
        event_type: str,
        principal: Any | None,
        datasource: Any | None,
        tool: str | None,
        sql_text: str | None,
        client_ip: str,
        code: str,
        message: str,
        duration_ms: int = 0,
        credential_account: str | None = None,
        database_name: str | None = None,
        mask_mode: str | None = None,
        status: str = "denied",
        *,
        retry_on_conflict: bool = False,
    ) -> str | None:
        """Return the stored audit ID on success. Recording a denial is best effort."""
        user_name, token_id, token_prefix = self._principal_fields(principal)
        actor_provider, actor_id, actor_name, actor_trust = self._actor_fields()
        now = utcnow()
        fields = dict(
            event_type=event_type,
            mask_mode=mask_mode,
            user_name=user_name,
            token_id=token_id,
            token_prefix=token_prefix,
            credential_account=credential_account,
            actor_provider=actor_provider,
            actor_id=actor_id,
            actor_name=actor_name,
            actor_trust=actor_trust,
            datasource_id=getattr(datasource, "id", None),
            datasource_name=getattr(datasource, "name", None),
            database_name=database_name,
            tool=tool,
            sql_text=sql_text,
            status=status,
            deny_reason=code[:512],
            error_message=message[:ERROR_MESSAGE_LIMIT] if message else None,
            client_ip=client_ip[:64] if client_ip else None,
            created_at=now,
            finished_at=now,
            duration_ms=duration_ms,
        )
        for attempt in range(2):
            try:
                async with self._session_factory() as session:
                    session.add(AuditLog(request_id=request_id, **fields))
                    await session.commit()
                return request_id
            except Exception as exc:  # noqa: BLE001 - SQLAlchemy errors can contain audit parameters
                if retry_on_conflict and attempt == 0 and isinstance(exc, IntegrityError):
                    # A reused trace ID must never overwrite or hide a separate denial.
                    request_id = str(uuid4())
                    continue
                logger.warning("审计 denied 写入失败 request_id=%s error_type=%s", request_id, type(exc).__name__)
                return None

    async def _insert_best_effort(
        self,
        build: Callable[[str], AuditLog],
        request_id: str,
        label: str,
    ) -> None:
        # A client-controlled request id can overflow the column or collide with an existing row;
        # retry once with a server id so an unauthenticated caller cannot suppress this audit row.
        for attempt in range(2):
            rid = _audit_request_id(request_id) if attempt == 0 else str(uuid4())
            try:
                async with self._session_factory() as session:
                    session.add(build(rid))
                    await session.commit()
                return
            except Exception:  # noqa: BLE001 - best effort
                logger.exception("%s写入失败 request_id=%s", label, rid)

    async def record_auth_failure(
        self,
        request_id: str,
        token_prefix: str | None,
        client_ip: str,
        code: str = "AUTH_INVALID",
    ) -> None:
        now = utcnow()

        def build(rid: str) -> AuditLog:
            return AuditLog(
                request_id=rid,
                event_type="auth_failure",
                user_name="unknown",
                token_prefix=(token_prefix or "")[:16] or None,
                status="denied",
                deny_reason=code[:512],
                client_ip=client_ip[:64] if client_ip else None,
                created_at=now,
                finished_at=now,
            )

        await self._insert_best_effort(build, request_id, "认证失败审计")

    async def record_admin_login(
        self,
        request_id: str,
        username: str,
        client_ip: str,
        success: bool,
        reason: str | None = None,
    ) -> None:
        """Admin sign-in outcome; passwords never reach the audit, and failures are best effort.

        On success a supplied reason is kept as a risk note (for example an unbound account
        signing in from a new device); without one, successful rows carry no deny_reason.
        """
        now = utcnow()

        def build(rid: str) -> AuditLog:
            if reason:
                deny_reason = reason[:512]
            else:
                deny_reason = None if success else "INVALID_CREDENTIALS"
            return AuditLog(
                request_id=rid,
                event_type="admin_login",
                user_name=(username or "").strip()[:64] or "unknown",
                status="success" if success else "denied",
                deny_reason=deny_reason,
                client_ip=client_ip[:64] if client_ip else None,
                created_at=now,
                finished_at=now,
            )

        await self._insert_best_effort(build, request_id, "管理员登录审计")

    @staticmethod
    def setting_change_row(
        setting_key: str,
        before: str,
        after: str,
        admin_username: str,
        client_ip: str,
    ) -> AuditLog:
        """Record setting changes; if the diff exceeds deny_reason's length, keep the full text in details instead of losing the audit."""
        diff = f"{before} ⇒ {after}"
        now = utcnow()
        return AuditLog(
            request_id=str(uuid4()),
            event_type="setting_change",
            user_name=(admin_username or "unknown")[:64],
            tool=setting_key[:32],
            status="success",
            deny_reason=diff[:512],
            error_message=diff if len(diff) > 512 else None,
            client_ip=client_ip[:64] if client_ip else None,
            created_at=now,
            finished_at=now,
        )

    async def record_setting_change(
        self, setting_key: str, before: str, after: str, admin_username: str, client_ip: str,
    ) -> None:
        row = self.setting_change_row(setting_key, before, after, admin_username, client_ip)
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()
        except Exception:  # noqa: BLE001 - best effort
            logger.exception("设置变更审计写入失败 key=%s", setting_key)

    async def record_admin_account(
        self,
        *,
        action: str,
        target_username: str,
        detail: str,
        actor_username: str,
        client_ip: str,
        status: str = "success",
    ) -> None:
        """Audit admin-account lifecycle changes and RBAC denials (event_type=admin_account)."""
        now = utcnow()
        text = f"{target_username}: {detail}" if target_username else detail
        row = AuditLog(
            request_id=str(uuid4()),
            event_type="admin_account",
            user_name=(actor_username or "system")[:64],
            tool=action[:32],
            status=status,
            deny_reason=(text[:512] or None),
            error_message=text if len(text) > 512 else None,
            client_ip=client_ip[:64] if client_ip else None,
            created_at=now,
            finished_at=now,
        )
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()
        except Exception:  # noqa: BLE001 - best effort
            logger.exception("管理员账号审计写入失败 action=%s", action)

    async def record_ai_report(
        self,
        *,
        trigger: str,
        status: str,
        report_id: int,
        user_name: str,
        duration_ms: int | None = None,
        message: str | None = None,
    ) -> None:
        """Best-effort audit row for one AI report generation attempt."""
        now = utcnow()
        row = AuditLog(
            request_id=str(uuid4()),
            event_type="ai_report",
            user_name=(user_name or "system")[:64],
            tool=f"ai_report:{trigger}"[:32],
            status="success" if status == "success" else "failed",
            error_message=(message or "")[:ERROR_MESSAGE_LIMIT] or None,
            duration_ms=duration_ms,
            created_at=now,
            finished_at=now,
        )
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()
        except Exception:  # noqa: BLE001 - report generation must not fail on the audit trail
            logger.exception("AI 报告审计写入失败 report_id=%s", report_id)

    async def record_policy_change(
        self,
        datasource_name: str,
        before: dict[str, bool],
        after: dict[str, bool],
        admin_username: str,
        client_ip: str,
    ) -> None:
        """Merge per-database policy changes into one audit record; list real changes only, skip no-ops."""
        keys = sorted(
            key for key in set(before) | set(after) if key != "总开关"
        )
        if "总开关" in before or "总开关" in after:
            keys.insert(0, "总开关")

        def label(value: bool) -> str:
            return "只读" if value else "可写"

        parts = [
            f"{key}：{label(before.get(key, True))} ⇒ {label(after.get(key, True))}"
            for key in keys
            if before.get(key) != after.get(key)
        ]
        if not parts:
            return
        diff = "；".join(parts)
        now = utcnow()
        row = AuditLog(
            request_id=str(uuid4()),
            event_type="policy_change",
            user_name=(admin_username or "unknown")[:64],
            datasource_name=datasource_name,
            tool="datasource_policy",
            sql_text=None,
            database_name=None,
            status="success",
            deny_reason=diff[:512],
            error_message=diff if len(diff) > 512 else None,
            client_ip=client_ip[:64] if client_ip else None,
            created_at=now,
            finished_at=now,
        )
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()
        except Exception:  # noqa: BLE001 - best effort
            logger.exception("策略变更审计写入失败 datasource=%s", datasource_name)

    async def record_export_auth_failure(
        self,
        request_id: str,
        account_name: str | None,
        user_name: str | None,
        client_ip: str,
        code: str,
    ) -> None:
        """Export-channel authentication failure; account name and reason go to the audit only (clients always get 1045)."""
        now = utcnow()
        row = AuditLog(
            request_id=request_id,
            event_type="mysql_auth",
            user_name=user_name or "unknown",
            credential_account=account_name or None,
            status="denied",
            deny_reason=code[:512],
            client_ip=client_ip[:64] if client_ip else None,
            created_at=now,
            finished_at=now,
        )
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()
        except Exception:  # noqa: BLE001 - best effort, an auth failure still returns 1045
            logger.exception("导出认证失败审计写入失败 request_id=%s", request_id)

    async def record_credential_event(
        self,
        account_name: str,
        user_name: str,
        datasource: Any | None,
        action: str,
        admin_username: str,
        client_ip: str,
        mask_mode: str | None = None,
    ) -> None:
        """Credential lifecycle events (issue/revoke/expire cleanup); best effort."""
        actor_provider, actor_id, actor_name, actor_trust = self._actor_fields()
        now = utcnow()
        row = AuditLog(
            request_id=str(uuid4()),
            event_type="credential_lifecycle",
            mask_mode=mask_mode,
            user_name=user_name,
            credential_account=account_name,
            actor_provider=actor_provider,
            actor_id=actor_id,
            actor_name=actor_name,
            actor_trust=actor_trust,
            datasource_id=getattr(datasource, "id", None),
            datasource_name=getattr(datasource, "name", None),
            tool=action,
            status="success",
            deny_reason=(admin_username or "")[:512] or None,
            client_ip=client_ip[:64] if client_ip else None,
            created_at=now,
            finished_at=now,
        )
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()
        except Exception:  # noqa: BLE001 - best effort
            logger.exception("凭证事件审计写入失败 account=%s action=%s", account_name, action)

    async def start_join(
        self,
        request_id: str,
        event_type: str,
        principal: Any | None,
        tool: str,
        sql_text: str | None,
        client_ip: str,
        *,
        join_type: str,
        legs: dict[str, dict[str, Any]],
    ) -> None:
        """Commit the main intent and both pending leg intents in one transaction.

        Callers must not access upstream metadata before this succeeds.
        """
        user_name, token_id, token_prefix = self._principal_fields(principal)
        actor_provider, actor_id, actor_name, actor_trust = self._actor_fields()
        now = utcnow()
        row = AuditLog(
            request_id=request_id,
            event_type=event_type,
            mask_mode="inherit",
            user_name=user_name,
            token_id=token_id,
            token_prefix=token_prefix,
            credential_account=getattr(principal, "short_prefix", None),
            actor_provider=actor_provider,
            actor_id=actor_id,
            actor_name=actor_name,
            actor_trust=actor_trust,
            datasource_id=None,
            datasource_name=None,
            database_name=None,
            tool=tool,
            sql_text=sql_text,
            status="pending",
            client_ip=client_ip[:64] if client_ip else None,
            created_at=now,
        )
        try:
            async with self._session_factory() as session:
                session.add(row)
                await session.flush()
                for side in ("left", "right"):
                    meta = legs.get(side) or {}
                    session.add(
                        AuditJoinLeg(
                            audit_id=row.id,
                            side=side,
                            join_type=join_type,
                            datasource_id=meta.get("datasource_id"),
                            datasource_name=meta.get("datasource_name"),
                            database_name=meta.get("database_name"),
                            table_name=meta.get("table_name"),
                            key_column=meta.get("key_column"),
                            sql_template=meta.get("sql_template"),
                            row_count=None,
                            batch_count=0,
                            attempted_batch_count=0,
                            batch_key_counts=None,
                            duration_ms=None,
                            status="pending",
                            failed_stage=None,
                        )
                    )
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - audit intent failure must block execution
            logger.warning(
                "关联审计 intent 写入失败 request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            raise AuditUnavailableError("审计服务不可用") from exc

    async def mark_join_success(
        self,
        request_id: str,
        duration_ms: int,
        row_count: int,
        legs: dict[str, dict[str, Any]],
    ) -> None:
        """Update the main row and both leg rows atomically; failure must block returning data."""
        try:
            async with self._session_factory() as session:
                main = await session.scalar(
                    select(AuditLog).where(AuditLog.request_id == request_id)
                )
                if main is None:
                    await session.rollback()
                    raise AuditUnavailableError("审计记录更新失败")
                finished = utcnow()
                result = await session.execute(
                    update(AuditLog)
                    .where(AuditLog.id == main.id, AuditLog.status == "pending")
                    .values(
                        status="success",
                        duration_ms=duration_ms,
                        row_count=row_count,
                        finished_at=finished,
                    )
                )
                if result.rowcount != 1:
                    await session.rollback()
                    raise AuditUnavailableError("审计记录更新失败")
                for side in ("left", "right"):
                    leg_update = legs.get(side) or {}
                    counts = leg_update.get("batch_key_counts")
                    if isinstance(counts, (list, tuple)):
                        counts = json.dumps(list(counts), separators=(",", ":"))
                    values = {
                        "status": leg_update.get("status")
                        or ("skipped" if side == "right" and leg_update.get("skipped") else "success"),
                        "row_count": leg_update.get("row_count"),
                        "batch_count": int(leg_update.get("batch_count") or 0),
                        "attempted_batch_count": int(
                            leg_update.get("attempted_batch_count")
                            if leg_update.get("attempted_batch_count") is not None
                            else leg_update.get("batch_count")
                            or 0
                        ),
                        "batch_key_counts": counts,
                        "duration_ms": leg_update.get("duration_ms"),
                        "failed_stage": leg_update.get("failed_stage"),
                    }
                    if leg_update.get("sql_template") is not None:
                        values["sql_template"] = leg_update["sql_template"]
                    leg_result = await session.execute(
                        update(AuditJoinLeg)
                        .where(
                            AuditJoinLeg.audit_id == main.id,
                            AuditJoinLeg.side == side,
                            AuditJoinLeg.status == "pending",
                        )
                        .values(**values)
                    )
                    if leg_result.rowcount != 1:
                        await session.rollback()
                        raise AuditUnavailableError("审计记录更新失败")
                await session.commit()
        except AuditUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "关联审计 success 更新失败 request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            raise AuditUnavailableError("审计服务不可用") from exc

    async def mark_join_failure(
        self,
        request_id: str,
        status: str,
        code: str,
        message: str,
        duration_ms: int,
        *,
        failed_stage: str | None = None,
        row_count: int | None = None,
        legs: dict[str, dict[str, Any]] | None = None,
        best_effort: bool = True,
    ) -> None:
        """Record a failed join (denied/error/interrupted) on the main and leg rows.

        Best-effort mode logs write failures and leaves rows pending for later lookup by request id.
        """
        try:
            async with self._session_factory() as session:
                main = await session.scalar(
                    select(AuditLog).where(AuditLog.request_id == request_id)
                )
                if main is None:
                    await session.rollback()
                    raise AuditUnavailableError("审计记录更新失败")
                finished = utcnow()
                # A merge/finalization failure can follow two successful reads.
                # Keep the overall stage on the main row without relabeling either leg.
                detail = f"[{failed_stage}] {message}" if failed_stage and message else message
                values = {
                    "status": status,
                    "deny_reason": code[:512],
                    "error_message": detail[:ERROR_MESSAGE_LIMIT] if detail else None,
                    "duration_ms": duration_ms,
                    "finished_at": finished,
                }
                if row_count is not None:
                    values["row_count"] = row_count
                result = await session.execute(
                    update(AuditLog)
                    .where(AuditLog.id == main.id, AuditLog.status == "pending")
                    .values(**values)
                )
                if result.rowcount != 1:
                    await session.rollback()
                    raise AuditUnavailableError("审计记录更新失败")
                for side in ("left", "right"):
                    leg_update = (legs or {}).get(side) or {}
                    counts = leg_update.get("batch_key_counts")
                    if isinstance(counts, (list, tuple)):
                        counts = json.dumps(list(counts), separators=(",", ":"))
                    leg_values = {
                        "status": leg_update.get("status", status),
                        "row_count": leg_update.get("row_count"),
                        "batch_count": int(leg_update.get("batch_count") or 0),
                        "attempted_batch_count": int(
                            leg_update.get("attempted_batch_count")
                            if leg_update.get("attempted_batch_count") is not None
                            else leg_update.get("batch_count")
                            or 0
                        ),
                        "batch_key_counts": counts,
                        "duration_ms": leg_update.get("duration_ms"),
                        "failed_stage": leg_update.get("failed_stage", failed_stage),
                    }
                    if leg_update.get("sql_template") is not None:
                        leg_values["sql_template"] = leg_update["sql_template"]
                    leg_result = await session.execute(
                        update(AuditJoinLeg)
                        .where(
                            AuditJoinLeg.audit_id == main.id,
                            AuditJoinLeg.side == side,
                            AuditJoinLeg.status == "pending",
                        )
                        .values(**leg_values)
                    )
                    if leg_result.rowcount != 1:
                        await session.rollback()
                        raise AuditUnavailableError("审计记录更新失败")
                await session.commit()
        except AuditUnavailableError:
            if best_effort:
                logger.error(
                    "关联审计失败状态回写失败（保留 pending）request_id=%s status=%s",
                    request_id,
                    status,
                )
                return
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "关联审计失败状态回写异常（保留 pending）request_id=%s status=%s error_type=%s",
                request_id,
                status,
                type(exc).__name__,
            )
            if not best_effort:
                raise AuditUnavailableError("审计服务不可用") from None

    async def record_join_denied(
        self,
        request_id: str,
        principal: Any | None,
        client_ip: str,
        code: str,
        message: str,
        duration_ms: int = 0,
        sql_text: str | None = None,
        *,
        status: str = "denied",
    ) -> str | None:
        """Early rejection before the intent exists: only confirmable main-row fields are written."""
        return await self.record_denied(
            request_id,
            "mcp_tool",
            principal,
            None,
            "join_query",
            sql_text,
            client_ip,
            code,
            message,
            duration_ms,
            credential_account=getattr(principal, "short_prefix", None) if principal else None,
            mask_mode="inherit",
            status=status,
            retry_on_conflict=True,
        )

    async def join_legs(self, request_id: str) -> list[AuditJoinLeg]:
        async with self._session_factory() as session:
            rows = (
                await session.scalars(
                    select(AuditJoinLeg)
                    .join(AuditLog, AuditLog.id == AuditJoinLeg.audit_id)
                    .where(AuditLog.request_id == request_id)
                )
            ).all()
        # Migration 024 gave old rows zero attempts. Completed batches are a known
        # lower bound. Normalize detached results without rewriting audit history.
        for leg in rows:
            leg.attempted_batch_count = max(leg.attempted_batch_count, leg.batch_count)
        order = {"left": 0, "right": 1}
        return sorted(rows, key=lambda item: order.get(item.side, 9))

    async def join_sources(self, rows: list[AuditLog]) -> dict[int, str]:
        """Batch-load left -> right datasource labels for join main rows on an audit page."""
        ids = [row.id for row in rows if row.tool == "join_query" and row.id is not None]
        if not ids:
            return {}
        async with self._session_factory() as session:
            leg_rows = (
                await session.execute(
                    select(
                        AuditJoinLeg.audit_id,
                        AuditJoinLeg.side,
                        AuditJoinLeg.datasource_name,
                    ).where(AuditJoinLeg.audit_id.in_(ids))
                )
            ).all()
        sides: dict[int, dict[str, str | None]] = {}
        for audit_id, side, name in leg_rows:
            sides.setdefault(audit_id, {})[side] = name
        labels: dict[int, str] = {}
        for audit_id, pair in sides.items():
            left = pair.get("left") or "—"
            right = pair.get("right") or "—"
            if left == "—" and right == "—":
                continue
            labels[audit_id] = f"{left} → {right}"
        return labels

    async def query(
        self,
        filters: dict[str, Any],
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[AuditLog], int]:
        conditions = []
        if filters.get("from"):
            conditions.append(AuditLog.created_at >= filters["from"])
        if filters.get("to"):
            conditions.append(AuditLog.created_at <= filters["to"])
        if filters.get("user_name"):
            conditions.append(AuditLog.user_name == filters["user_name"])
        if filters.get("datasource_name"):
            source_name = filters["datasource_name"]
            conditions.append(
                or_(
                    AuditLog.datasource_name == source_name,
                    exists(
                        select(AuditJoinLeg.audit_id).where(
                            AuditJoinLeg.audit_id == AuditLog.id,
                            AuditJoinLeg.datasource_name == source_name,
                        )
                    ),
                )
            )
        if filters.get("status"):
            conditions.append(AuditLog.status == filters["status"])
        if filters.get("actor"):
            pattern = _like_pattern(filters["actor"])
            conditions.append(
                or_(
                    AuditLog.actor_id.like(pattern, escape="\\"),
                    AuditLog.actor_name.like(pattern, escape="\\"),
                )
            )
        if filters.get("q"):
            pattern = _like_pattern(filters["q"])
            conditions.append(
                or_(
                    AuditLog.sql_text.like(pattern, escape="\\"),
                    AuditLog.user_name.like(pattern, escape="\\"),
                    AuditLog.datasource_name.like(pattern, escape="\\"),
                    exists(
                        select(AuditJoinLeg.audit_id).where(
                            AuditJoinLeg.audit_id == AuditLog.id,
                            AuditJoinLeg.datasource_name.like(pattern, escape="\\"),
                        )
                    ),
                    AuditLog.credential_account.like(pattern, escape="\\"),
                    AuditLog.actor_id.like(pattern, escape="\\"),
                    AuditLog.actor_name.like(pattern, escape="\\"),
                    AuditLog.client_ip.like(pattern, escape="\\"),
                    AuditLog.deny_reason.like(pattern, escape="\\"),
                )
            )

        page = max(1, page)
        offset = (page - 1) * page_size
        async with self._session_factory() as session:
            total = await session.scalar(select(func.count()).select_from(AuditLog).where(*conditions))
            rows = (
                await session.scalars(
                    select(AuditLog)
                    .where(*conditions)
                    .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                    .offset(offset)
                    .limit(page_size)
                )
            ).all()
        return list(rows), int(total or 0)

    async def scope_change(self, request_id: str) -> TokenScopeHistory | None:
        async with self._session_factory() as session:
            return await session.scalar(
                select(TokenScopeHistory).join(AuditLog).where(AuditLog.request_id == request_id)
            )

    async def get(self, request_id: str) -> AuditLog | None:
        async with self._session_factory() as session:
            return await session.scalar(select(AuditLog).where(AuditLog.request_id == request_id))

    async def recent(self, limit: int = 10) -> list[AuditLog]:
        async with self._session_factory() as session:
            rows = (
                await session.scalars(
                    select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
                )
            ).all()
        return list(rows)

    async def today_stats(self) -> tuple[int, int]:
        local_now = datetime.now(SHANGHAI)
        start_local = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
        async with self._session_factory() as session:
            total = await session.scalar(
                select(func.count()).select_from(AuditLog).where(AuditLog.created_at >= start_utc)
            )
            denied = await session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.created_at >= start_utc, AuditLog.status == "denied")
            )
        return int(total or 0), int(denied or 0)

    async def get_retention_days(self) -> int:
        async with self._session_factory() as session:
            value = await session.scalar(
                select(SystemSetting.setting_value).where(SystemSetting.setting_key == "audit_retention_days")
            )
        if value is None:
            return DEFAULT_RETENTION_DAYS
        try:
            return int(value)
        except ValueError:
            logger.warning("审计保留期配置非法，回退默认值：%s", value)
            return DEFAULT_RETENTION_DAYS

    async def set_retention_days(self, days: int) -> None:
        days = validate_retention_days(days)
        async with self._session_factory() as session:
            row = await session.get(SystemSetting, "audit_retention_days")
            now = utcnow()
            if row is None:
                session.add(
                    SystemSetting(
                        setting_key="audit_retention_days",
                        setting_value=str(days),
                        updated_at=now,
                    )
                )
            else:
                row.setting_value = str(days)
                row.updated_at = now
            await session.commit()

    async def cleanup_once(self, now_utc: datetime | None = None) -> int:
        days = await self.get_retention_days()
        now = now_utc or utcnow()
        cutoff = now - timedelta(days=days)
        async with self._session_factory() as session:
            await session.execute(delete(AdminLoginEvent).where(AdminLoginEvent.created_at < cutoff))
            await session.execute(
                update(AdminUser).where(AdminUser.mfa_display_until <= now)
                .values(mfa_display_hash=None, mfa_display_cipher=None, mfa_display_until=None)
            )
            await session.execute(
                update(AdminUser)
                .where(
                    AdminUser.totp_confirmed_at.is_(None),
                    AdminUser.totp_secret_cipher.is_not(None),
                    or_(
                        AdminUser.totp_setup_until.is_(None),
                        AdminUser.totp_setup_until <= now,
                    ),
                )
                .values(totp_secret_cipher=None, totp_setup_owner=None, totp_setup_until=None)
            )
            await session.commit()
        deleted = 0
        while True:
            async with self._session_factory() as session:
                ids = (
                    await session.scalars(
                        select(AuditLog.id)
                        .where(AuditLog.created_at < cutoff)
                        .order_by(AuditLog.id)
                        .limit(CLEANUP_BATCH_SIZE)
                    )
                ).all()
                if not ids:
                    break
                result = await session.execute(delete(AuditLog).where(AuditLog.id.in_(ids)))
                await session.commit()
            deleted += result.rowcount or 0
            if len(ids) < CLEANUP_BATCH_SIZE:
                break
        return deleted

    async def cleanup_due(self, now_utc: datetime | None = None) -> bool:
        """True when retention cleanup has not run for a full catch-up interval."""
        try:
            async with self._session_factory() as session:
                row = await session.get(SystemSetting, CLEANUP_LAST_RUN_KEY)
                if row is None or not row.setting_value:
                    return True
                try:
                    last = datetime.fromisoformat(row.setting_value)
                except ValueError:
                    logger.warning("审计清理时间格式非法，将立即执行：%s", row.setting_value)
                    return True
                return (
                    _as_naive_utc(now_utc or utcnow()) - _as_naive_utc(last)
                    >= CLEANUP_CATCHUP_INTERVAL
                )
        except Exception:  # noqa: BLE001 - let the cleanup itself surface store failures
            logger.exception("读取审计清理时间失败")
            return False

    async def mark_cleanup_done(self, now_utc: datetime | None = None) -> None:
        """Best-effort record of the last successful retention run."""
        now = _as_naive_utc(now_utc or utcnow())
        try:
            async with self._session_factory() as session:
                row = await session.get(SystemSetting, CLEANUP_LAST_RUN_KEY)
                if row is None:
                    session.add(
                        SystemSetting(
                            setting_key=CLEANUP_LAST_RUN_KEY,
                            setting_value=now.isoformat(),
                            updated_at=now,
                        )
                    )
                else:
                    row.setting_value = now.isoformat()
                    row.updated_at = now
                await session.commit()
        except Exception:  # noqa: BLE001 - the next cycle retries
            logger.exception("记录审计清理时间失败")
