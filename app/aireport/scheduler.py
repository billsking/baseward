"""Background scheduler for cron-triggered AI audit reports (Asia/Shanghai)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.aireport.cron import parse_cron
from app.aireport.service import AiReportConfig
from app.clock import SHANGHAI, utcnow

if TYPE_CHECKING:
    from app.services import Services

logger = logging.getLogger(__name__)

TICK_SECONDS = 20
CLEANUP_SECONDS = 60


def _next_fire(expression: str, after: datetime) -> datetime | None:
    try:
        return parse_cron(expression).next_fire(after)
    except ValueError:
        logger.warning("AI 报告 cron 表达式非法，定时生成暂停：%s", expression)
        return None


async def _fire(services: "Services", config: AiReportConfig, fire_time: datetime) -> None:
    reporter = services.ai_reports
    if not config.configured:
        logger.warning("AI 报告已启用但接口配置不完整，跳过本次生成")
        return
    if await reporter.has_active_scheduled():
        logger.warning("上一份定时 AI 报告仍在生成，跳过本次触发")
        return
    end = utcnow()
    start = end - timedelta(hours=config.lookback_hours)
    slot_key = f"scheduled:{fire_time.strftime('%Y-%m-%dT%H:%M')}"
    row = await reporter.claim_scheduled(
        slot_key=slot_key, period_start=start, period_end=end
    )
    if row is None:
        logger.info("AI 报告定时任务已被其他实例领取，跳过 slot=%s", slot_key)
        return
    logger.info(
        "AI 报告定时任务已启动 report_id=%s slot=%s window=%s~%s",
        row.id,
        slot_key,
        start,
        end,
    )


async def report_loop(services: "Services", stop_event: asyncio.Event) -> None:
    """Re-read settings every tick; fire once per cron slot (a unique slot row dedupes replicas)."""
    next_cleanup = 0.0
    cron_expression: str | None = None
    next_fire: datetime | None = None
    while not stop_event.is_set():
        now = asyncio.get_running_loop().time()
        if now >= next_cleanup:
            try:
                stale = await services.ai_reports.fail_stale_runs()
                if stale:
                    logger.info("AI 报告：%s 个中断任务已标记为失败", stale)
            except Exception:
                logger.exception("AI 报告中断任务清理失败")
            next_cleanup = now + CLEANUP_SECONDS
        if stop_event.is_set():
            return
        config: AiReportConfig | None = None
        try:
            config = await services.ai_reports.get_config()
        except Exception:  # noqa: BLE001 - a management-store hiccup must not kill the loop
            logger.exception("读取 AI 报告配置失败，本轮跳过")

        if stop_event.is_set():
            return
        now_local = datetime.now(SHANGHAI)
        if config is None or not config.enabled:
            cron_expression = None
            next_fire = None
        else:
            if config.cron != cron_expression:
                cron_expression = config.cron
                next_fire = _next_fire(config.cron, now_local)
            if next_fire is not None and now_local >= next_fire:
                try:
                    await _fire(services, config, next_fire)
                except Exception:  # noqa: BLE001 - retried on the next slot
                    logger.exception("AI 报告定时触发失败")
                next_fire = _next_fire(config.cron, datetime.now(SHANGHAI))

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=TICK_SECONDS)
            return
        except asyncio.TimeoutError:
            pass
