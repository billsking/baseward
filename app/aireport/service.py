"""AI audit report service: configuration, report records, and generation."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.aireport.analyzer import build_prompt, collect_report_data
from app.aireport.client import LLMCredentials, LLMError, LLMResult, complete_chat
from app.aireport.cron import parse_cron
from app.audit.service import AuditService
from app.clock import SHANGHAI, utcnow
from app.db.models import AiReport, SystemSetting
from app.errors import CryptoError, ValidationError
from app.i18n import normalize_locale, t, using_locale
from app.security.crypto import decrypt_secret, derive_key, encrypt_secret

logger = logging.getLogger(__name__)

ENABLED_KEY = "ai_report_enabled"
CRON_KEY = "ai_report_cron"
LOOKBACK_KEY = "ai_report_lookback_hours"
BASE_URL_KEY = "ai_report_base_url"
MODEL_KEY = "ai_report_model"
API_KEY_ENC_KEY = "ai_report_api_key_enc"
PROMPT_KEY = "ai_report_prompt"
LANGUAGE_KEY = "ai_report_language"
ALL_KEYS = (
    ENABLED_KEY,
    CRON_KEY,
    LOOKBACK_KEY,
    BASE_URL_KEY,
    MODEL_KEY,
    API_KEY_ENC_KEY,
    PROMPT_KEY,
    LANGUAGE_KEY,
)

DEFAULT_CRON = "0 9 * * *"
DEFAULT_LOOKBACK_HOURS = 24
MAX_LOOKBACK_HOURS = 720
BASE_URL_LIMIT = 512
MODEL_LIMIT = 128
API_KEY_LIMIT = 512
PROMPT_LIMIT = 4000
MAX_MANUAL_RANGE = timedelta(days=31)
# A run older than this is treated as dead (process restart) so it cannot block the scheduler forever.
ACTIVE_RUN_SECONDS = 30 * 60
LLM_TIMEOUT_SECONDS = 120.0
# Thinking models draw reasoning tokens from the same budget, so a small cap can be spent
# before the report body starts and the completion comes back empty.
LLM_MAX_TOKENS = 8_192


class AiReportError(Exception):
    """AI report configuration or generation failure with a displayable message."""


@dataclass(frozen=True)
class AiReportConfig:
    enabled: bool
    cron: str
    lookback_hours: int
    base_url: str
    model: str
    api_key_configured: bool
    prompt: str
    language: str

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model and self.api_key_configured)


def validate_manual_period(period_start: datetime, period_end: datetime) -> None:
    if period_start >= period_end:
        raise ValidationError(t("error.aireport.period_order"))
    if period_end - period_start > MAX_MANUAL_RANGE:
        raise ValidationError(
            t("error.aireport.period_range", days=MAX_MANUAL_RANGE.days)
        )


def _safe_int(value: str | None, default: int) -> int:
    try:
        parsed = int(value or "")
    except (TypeError, ValueError):
        return default
    return parsed if 1 <= parsed <= MAX_LOOKBACK_HOURS else default


def _limit_text(text: str, limit: int) -> str:
    return text[:limit]


def _prompt_label(value: str) -> str:
    """Audit summary for the prompt: never dump thousands of characters into the audit list."""
    return t("aireport.audit_custom", count=len(value)) if value else t("aireport.audit_default")


class AiReportService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        audit: AuditService,
        master_key: bytes,
    ) -> None:
        self._session_factory = session_factory
        self._audit = audit
        self._key = derive_key(master_key, b"dbgw-ai-report")
        self._tasks: set[asyncio.Task[None]] = set()

    async def close(self) -> None:
        """Cancel and await tracked generation tasks before the database engine is disposed.

        Untracked tasks would otherwise keep running across shutdown, call session_factory()
        after engine.dispose() and leave aiosqlite connections attached to closed event loops.
        """
        tasks = list(self._tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    # ---------- configuration ----------

    async def _read_values(self, session: AsyncSession) -> dict[str, str]:
        rows = await session.execute(
            select(SystemSetting.setting_key, SystemSetting.setting_value).where(
                SystemSetting.setting_key.in_(ALL_KEYS)
            )
        )
        return dict(rows.all())

    async def get_config(self) -> AiReportConfig:
        async with self._session_factory() as session:
            values = await self._read_values(session)
        return AiReportConfig(
            enabled=values.get(ENABLED_KEY) == "1",
            cron=(values.get(CRON_KEY) or "").strip() or DEFAULT_CRON,
            lookback_hours=_safe_int(values.get(LOOKBACK_KEY), DEFAULT_LOOKBACK_HOURS),
            base_url=(values.get(BASE_URL_KEY) or "").strip(),
            model=(values.get(MODEL_KEY) or "").strip(),
            api_key_configured=bool(values.get(API_KEY_ENC_KEY)),
            prompt=values.get(PROMPT_KEY) or "",
            language=normalize_locale(values.get(LANGUAGE_KEY)) or "zh-CN",
        )

    async def save_config(
        self,
        *,
        enabled: bool,
        cron: str,
        lookback_hours: int,
        base_url: str,
        model: str,
        api_key: str,
        clear_api_key: bool,
        prompt: str,
        language: str,
        admin_username: str,
        client_ip: str,
    ) -> None:
        cron = (cron or "").strip() or DEFAULT_CRON
        try:
            schedule = parse_cron(cron)
        except ValueError as exc:
            raise ValidationError(t("error.aireport.cron_invalid", error=exc)) from exc
        if schedule.next_fire(datetime.now(SHANGHAI)) is None:
            raise ValidationError(t("error.aireport.cron_never_fires"))
        if not 1 <= lookback_hours <= MAX_LOOKBACK_HOURS:
            raise ValidationError(
                t("error.aireport.lookback_range", max=MAX_LOOKBACK_HOURS)
            )
        base_url = (base_url or "").strip().rstrip("/")
        if len(base_url) > BASE_URL_LIMIT:
            raise ValidationError(
                t("error.aireport.base_url_too_long", limit=BASE_URL_LIMIT)
            )
        if base_url:
            parsed = urlparse(base_url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValidationError(t("error.aireport.base_url_invalid"))
        model = (model or "").strip()
        if len(model) > MODEL_LIMIT:
            raise ValidationError(t("error.aireport.model_too_long", limit=MODEL_LIMIT))
        api_key = (api_key or "").strip()
        if len(api_key) > API_KEY_LIMIT:
            raise ValidationError(
                t("error.aireport.api_key_too_long", limit=API_KEY_LIMIT)
            )
        prompt = (prompt or "").strip()
        if len(prompt) > PROMPT_LIMIT:
            raise ValidationError(
                t("error.aireport.prompt_too_long", limit=PROMPT_LIMIT)
            )
        language = normalize_locale(language) or "zh-CN"

        async with self._session_factory() as session:
            values = await self._read_values(session)
            key_before = values.get(API_KEY_ENC_KEY) or ""
            if api_key:
                key_after = encrypt_secret(api_key, self._key)
            elif clear_api_key:
                key_after = ""
            else:
                key_after = key_before
            if enabled and not (base_url and model and key_after):
                raise ValidationError(t("error.aireport.incomplete"))

            stored = {
                ENABLED_KEY: "1" if enabled else "0",
                CRON_KEY: cron,
                LOOKBACK_KEY: str(lookback_hours),
                BASE_URL_KEY: base_url,
                MODEL_KEY: model,
                PROMPT_KEY: prompt,
                # Implicit: the UI language of the admin who saves this card drives the
                # built-in prompt for scheduled runs (there is no request locale then).
                LANGUAGE_KEY: language,
            }
            before = {
                ENABLED_KEY: values.get(ENABLED_KEY, "0"),
                CRON_KEY: (values.get(CRON_KEY) or "").strip() or DEFAULT_CRON,
                LOOKBACK_KEY: values.get(LOOKBACK_KEY) or str(DEFAULT_LOOKBACK_HOURS),
                BASE_URL_KEY: (values.get(BASE_URL_KEY) or "").strip(),
                MODEL_KEY: (values.get(MODEL_KEY) or "").strip(),
                PROMPT_KEY: values.get(PROMPT_KEY) or "",
                LANGUAGE_KEY: normalize_locale(values.get(LANGUAGE_KEY)) or "zh-CN",
            }
            now = utcnow()
            for key, value in stored.items():
                await self._upsert(session, key, value, now)
            if key_after != key_before:
                await self._upsert(session, API_KEY_ENC_KEY, key_after, now)
            await session.commit()

        for key, value in stored.items():
            if before[key] == value or key == LANGUAGE_KEY:
                continue
            if key == PROMPT_KEY:
                await self._audit.record_setting_change(
                    key, _prompt_label(before[key]), _prompt_label(value), admin_username, client_ip
                )
            else:
                await self._audit.record_setting_change(
                    key, before[key], value, admin_username, client_ip
                )
        if key_after != key_before:
            await self._audit.record_setting_change(
                API_KEY_ENC_KEY,
                t("aireport.audit_configured") if key_before else t("aireport.audit_not_configured"),
                t("aireport.audit_configured") if key_after else t("aireport.audit_not_configured"),
                admin_username,
                client_ip,
            )

    @staticmethod
    async def _upsert(session: AsyncSession, key: str, value: str, now: datetime) -> None:
        row = await session.get(SystemSetting, key)
        if row is None:
            session.add(SystemSetting(setting_key=key, setting_value=value, updated_at=now))
        else:
            row.setting_value = value
            row.updated_at = now

    async def _custom_prompt(self) -> str:
        async with self._session_factory() as session:
            value = await session.scalar(
                select(SystemSetting.setting_value).where(
                    SystemSetting.setting_key == PROMPT_KEY
                )
            )
        return (value or "").strip()

    async def _report_language(self) -> str:
        """Scheduled runs have no request locale; use the language stored when the card was last saved."""
        async with self._session_factory() as session:
            value = await session.scalar(
                select(SystemSetting.setting_value).where(
                    SystemSetting.setting_key == LANGUAGE_KEY
                )
            )
        return normalize_locale(value) or "zh-CN"

    async def _resolved_credentials(self) -> LLMCredentials | None:
        async with self._session_factory() as session:
            values = await self._read_values(session)
        base_url = (values.get(BASE_URL_KEY) or "").strip()
        model = (values.get(MODEL_KEY) or "").strip()
        encrypted = values.get(API_KEY_ENC_KEY) or ""
        if not (base_url and model and encrypted):
            return None
        try:
            api_key = decrypt_secret(encrypted, self._key)
        except CryptoError as exc:
            raise AiReportError(t("error.aireport.api_key_decrypt_failed")) from exc
        return LLMCredentials(base_url=base_url, model=model, api_key=api_key)

    def preview_next_run(self, config: AiReportConfig) -> datetime | None:
        if not config.enabled:
            return None
        try:
            return parse_cron(config.cron).next_fire(datetime.now(SHANGHAI))
        except ValueError:
            return None

    # ---------- report records ----------

    async def start_manual(
        self,
        *,
        period_start: datetime,
        period_end: datetime,
        requested_by: str,
        language: str,
    ) -> AiReport:
        row = await self._create_report("manual", None, requested_by, period_start, period_end)
        self._spawn(row.id, normalize_locale(language) or "zh-CN")
        return row

    async def claim_scheduled(
        self,
        *,
        slot_key: str,
        period_start: datetime,
        period_end: datetime,
    ) -> AiReport | None:
        try:
            row = await self._create_report("scheduled", slot_key, None, period_start, period_end)
        except IntegrityError:
            return None
        self._spawn(row.id)
        return row

    async def _create_report(
        self,
        trigger_type: str,
        slot_key: str | None,
        requested_by: str | None,
        period_start: datetime,
        period_end: datetime,
    ) -> AiReport:
        now = utcnow()
        row = AiReport(
            trigger_type=trigger_type,
            status="running",
            slot_key=slot_key,
            requested_by=(requested_by or "")[:64] or None,
            period_start=period_start,
            period_end=period_end,
            created_at=now,
            started_at=now,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
        return row

    async def list_page(self, page: int, page_size: int) -> tuple[list[AiReport], int]:
        page = max(1, page)
        async with self._session_factory() as session:
            total = await session.scalar(select(func.count()).select_from(AiReport))
            rows = (
                await session.scalars(
                    select(AiReport)
                    .order_by(AiReport.created_at.desc(), AiReport.id.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
        return list(rows), int(total or 0)

    async def get_report(self, report_id: int) -> AiReport | None:
        async with self._session_factory() as session:
            return await session.get(AiReport, report_id)

    async def has_active_scheduled(self) -> bool:
        cutoff = utcnow() - timedelta(seconds=ACTIVE_RUN_SECONDS)
        async with self._session_factory() as session:
            active = await session.scalar(
                select(func.count())
                .select_from(AiReport)
                .where(
                    AiReport.trigger_type == "scheduled",
                    AiReport.status == "running",
                    AiReport.started_at >= cutoff,
                )
            )
        return bool(active)

    async def fail_stale_runs(self) -> int:
        """Mark runs orphaned by a process restart as failed so they stop blocking the scheduler."""
        cutoff = utcnow() - timedelta(seconds=ACTIVE_RUN_SECONDS)
        stale_message = t("error.aireport.stale_interrupted")
        async with self._session_factory() as session:
            result = await session.execute(
                update(AiReport)
                .where(AiReport.status == "running", AiReport.started_at < cutoff)
                .values(
                    status="failed",
                    error_message=stale_message,
                    finished_at=utcnow(),
                )
            )
            await session.commit()
        return int(result.rowcount or 0)

    # ---------- generation ----------

    def _spawn(self, report_id: int, language: str | None = None) -> None:
        task = asyncio.create_task(self._run(report_id, language))
        self._tasks.add(task)

        def _done(done: asyncio.Task[None]) -> None:
            self._tasks.discard(done)
            if done.cancelled():
                return
            error = done.exception()
            if error is not None:
                logger.error("AI 报告任务异常退出 report_id=%s", report_id, exc_info=error)

        task.add_done_callback(_done)

    async def _run(self, report_id: int, language: str | None = None) -> None:
        started = time.perf_counter()
        async with self._session_factory() as session:
            row = await session.get(AiReport, report_id)
        if row is None:
            return
        payload = None
        credentials: LLMCredentials | None = None
        result: LLMResult | None = None
        failure: str | None = None
        locale = language or await self._report_language()
        try:
            with using_locale(locale):
                credentials = await self._resolved_credentials()
                if credentials is None:
                    raise AiReportError(t("error.aireport.missing_llm_config"))
            payload = await collect_report_data(
                self._session_factory, row.period_start, row.period_end
            )
            system_prompt, user_prompt = build_prompt(
                payload, await self._custom_prompt(), locale
            )
            with using_locale(locale):
                result = await self._call_llm(credentials, system_prompt, user_prompt)
        except Exception as exc:  # noqa: BLE001 - every failure is persisted on the report row
            if isinstance(exc, (AiReportError, LLMError, ValidationError)):
                failure = _limit_text(str(exc), 4000)
            else:
                failure = _limit_text(f"{exc.__class__.__name__}: {exc}", 4000)
            logger.warning("AI 报告生成失败 report_id=%s：%s", report_id, failure)

        duration_ms = int((time.perf_counter() - started) * 1000)
        now = utcnow()
        trigger = row.trigger_type
        requested_by = row.requested_by or "system"
        success = failure is None and result is not None and credentials is not None
        values = {
            "finished_at": now,
            "duration_ms": duration_ms,
            "status": "success" if success else "failed",
            "model": credentials.model if credentials is not None else None,
            "stats_json": json.dumps(payload, ensure_ascii=False) if payload is not None else None,
        }
        if success:
            values.update(
                content=result.content,
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
            )
        else:
            with using_locale(locale):
                failure = failure or t("error.aireport.unknown_error")
            values["error_message"] = failure

        async with self._session_factory() as session:
            # A timeout cleanup can win while the LLM request is in flight.
            changed = await session.execute(
                update(AiReport)
                .where(AiReport.id == report_id, AiReport.status == "running")
                .values(**values)
            )
            if changed.rowcount != 1:
                return
            await session.commit()

        await self._audit.record_ai_report(
            trigger=trigger,
            status="success" if failure is None else "failed",
            report_id=report_id,
            user_name=requested_by,
            duration_ms=duration_ms,
            message=failure,
        )
        logger.info(
            "AI 报告生成结束 report_id=%s status=%s duration_ms=%s",
            report_id,
            "success" if failure is None else "failed",
            duration_ms,
        )

    async def _call_llm(
        self, credentials: LLMCredentials, system_prompt: str, user_prompt: str
    ) -> LLMResult:
        return await complete_chat(
            credentials=credentials,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            timeout_seconds=LLM_TIMEOUT_SECONDS,
            max_tokens=LLM_MAX_TOKENS,
        )