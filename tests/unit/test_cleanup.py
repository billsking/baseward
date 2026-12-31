"""Cleanup scheduling math and loop behavior (no MySQL)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

from app.audit import cleanup as module
from app.clock import SHANGHAI


def test_seconds_until_next_run() -> None:
    before = datetime(2026, 1, 2, 2, 59, 30, tzinfo=SHANGHAI)
    assert module.seconds_until_next_run(before) == 30

    exactly = datetime(2026, 1, 2, 3, 0, 0, tzinfo=SHANGHAI)
    assert module.seconds_until_next_run(exactly) == 24 * 3600

    noon = datetime(2026, 1, 2, 12, 0, 0, tzinfo=SHANGHAI)
    assert module.seconds_until_next_run(noon) == 15 * 3600

    late = datetime(2026, 1, 2, 3, 0, 1, tzinfo=SHANGHAI)
    assert module.seconds_until_next_run(late) == 24 * 3600 - 1


class _FakeAudit:
    def __init__(self, *, due: bool = False, fail_first: bool = False) -> None:
        self.due = due
        self.fail_first = fail_first
        self.calls = 0
        self.marked_calls: list[int] = []

    async def cleanup_due(self) -> bool:
        return self.due

    async def cleanup_once(self) -> int:
        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise RuntimeError("boom")
        return 0

    async def mark_cleanup_done(self) -> None:
        self.marked_calls.append(self.calls)


class _FakeExpiring:
    def __init__(self) -> None:
        self.calls = 0

    async def cleanup_expired(self) -> int:
        self.calls += 1
        return 0


def _services(audit: _FakeAudit) -> SimpleNamespace:
    return SimpleNamespace(
        audit=audit,
        credentials=_FakeExpiring(),
        short_credentials=_FakeExpiring(),
    )


async def _run_until_scheduled(
    monkeypatch, audit: _FakeAudit, *, run_next: bool = False
) -> SimpleNamespace:
    scheduled = asyncio.Event()
    stop = asyncio.Event()
    services = _services(audit)

    def next_run() -> int:
        nonlocal run_next
        if run_next:
            run_next = False
            return 0
        scheduled.set()
        return 3600

    monkeypatch.setattr(module, "seconds_until_next_run", next_run)
    task = asyncio.create_task(module.cleanup_loop(services, stop))
    try:
        await asyncio.wait_for(scheduled.wait(), timeout=1)
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=1)
    return services


async def test_loop_waits_before_first_cleanup(monkeypatch) -> None:
    audit = _FakeAudit(due=False)
    services = await _run_until_scheduled(monkeypatch, audit)
    assert audit.calls == 0
    assert audit.marked_calls == []
    assert services.credentials.calls == services.short_credentials.calls == 0


async def test_loop_runs_catchup_when_overdue(monkeypatch) -> None:
    audit = _FakeAudit(due=True)
    services = await _run_until_scheduled(monkeypatch, audit)
    assert audit.calls == 1
    assert audit.marked_calls == [1]
    assert services.credentials.calls == services.short_credentials.calls == 1


async def test_loop_keeps_running_after_failure(monkeypatch) -> None:
    class FakeAudit(_FakeAudit):
        async def cleanup_once(self) -> int:
            self.calls += 1
            raise RuntimeError("boom")

    audit = FakeAudit(due=True)
    services = await _run_until_scheduled(monkeypatch, audit, run_next=True)
    assert audit.calls == 2
    assert audit.marked_calls == []
    assert services.credentials.calls == services.short_credentials.calls == 2


async def test_failed_catchup_is_marked_only_after_successful_retry(monkeypatch) -> None:
    audit = _FakeAudit(due=True, fail_first=True)
    services = await _run_until_scheduled(monkeypatch, audit, run_next=True)
    assert audit.calls == 2
    assert audit.marked_calls == [2]
    assert services.credentials.calls == services.short_credentials.calls == 2
