"""Periodic datasource health checks: probe enabled datasources and keep the latest result in memory."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from app.clock import utcnow
from app.datasources.pool import test_connection
from app.errors import DataSourceConnectionError
from app.security.crypto import decrypt_secret

if TYPE_CHECKING:
    from app.services import Services

logger = logging.getLogger(__name__)

HEALTH_INTERVAL_SETTING_KEY = "datasource_health_interval"
# Re-read the configured interval at this cadence so settings-page changes apply without a restart.
HEALTH_TICK_SECONDS = 15


@dataclass(frozen=True)
class HealthState:
    status: str  # "healthy" | "unhealthy"
    checked_at: datetime
    latency_ms: int
    error: str | None


class HealthRegistry:
    """Latest result per datasource; in-memory only, so a restart starts from "not checked"."""

    def __init__(self) -> None:
        self._states: dict[int, HealthState] = {}

    def record(self, datasource_id: int, state: HealthState) -> None:
        self._states[datasource_id] = state

    def get(self, datasource_id: int) -> HealthState | None:
        return self._states.get(datasource_id)

    def snapshot(self) -> dict[int, HealthState]:
        return dict(self._states)

    def prune(self, keep: set[int]) -> None:
        for datasource_id in list(self._states):
            if datasource_id not in keep:
                del self._states[datasource_id]


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


async def check_datasource(row, master_key: bytes, registry: HealthRegistry) -> None:
    """Probe one datasource on a temporary connection; failures are recorded, never raised."""
    started = time.perf_counter()
    try:
        password = decrypt_secret(row.password_cipher, master_key)
        latency_ms = await test_connection(
            row.host,
            row.port,
            row.username,
            password,
            row.default_database,
            tls_mode=getattr(row, "tls_mode", "disable") or "disable",
            tls_ca=getattr(row, "tls_ca", None),
        )
    except DataSourceConnectionError as exc:
        registry.record(
            row.id, HealthState("unhealthy", utcnow(), _elapsed_ms(started), str(exc))
        )
        return
    except Exception:  # noqa: BLE001 - one bad row must not abort the round
        logger.exception("数据源健康检查异常：%s（id=%s）", row.name, row.id)
        registry.record(
            row.id,
            HealthState("unhealthy", utcnow(), _elapsed_ms(started), "健康检查执行失败"),
        )
        return
    registry.record(row.id, HealthState("healthy", utcnow(), latency_ms, None))


async def run_round(services: "Services", registry: HealthRegistry) -> None:
    """Check every enabled datasource once, sequentially; disabled rows are left as-is in the UI."""
    rows = await services.datasources.list_all()
    registry.prune({row.id for row in rows})
    master_key = services.settings.master_key_bytes
    for row in rows:
        if not row.enabled:
            continue
        await check_datasource(row, master_key, registry)


def seconds_until_due(interval: int, last_run: float | None, now: float) -> float:
    if last_run is None:
        return 0.0
    return max(0.0, last_run + interval - now)


async def health_loop(services: "Services", stop_event: asyncio.Event) -> None:
    """Run an immediate first round, then re-check every configured interval; 0 pauses the rounds."""
    registry = services.datasource_health
    last_run: float | None = None
    while not stop_event.is_set():
        try:
            interval = await services.datasources.get_health_interval_seconds()
        except Exception:  # noqa: BLE001 - a management-store hiccup must not kill the loop
            logger.exception("读取数据源健康检查间隔失败，本轮跳过")
            interval = 0
        if stop_event.is_set():
            return
        if interval > 0 and seconds_until_due(interval, last_run, time.monotonic()) <= 0:
            try:
                await run_round(services, registry)
            except Exception:  # noqa: BLE001 - retried on the next tick
                logger.exception("数据源健康检查轮次失败")
            last_run = time.monotonic()
        wait = HEALTH_TICK_SECONDS
        if interval > 0 and last_run is not None:
            wait = min(
                HEALTH_TICK_SECONDS,
                max(1.0, seconds_until_due(interval, last_run, time.monotonic())),
            )
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=wait)
            return
        except asyncio.TimeoutError:
            pass
