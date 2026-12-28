"""Admin console: AI report settings, manual trigger, detail/download, and robustness."""

from __future__ import annotations

import asyncio
import base64
import re
import time
from datetime import timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from app.aireport import scheduler
from app.aireport.client import LLMError, LLMResult
from app.aireport.service import API_KEY_ENC_KEY, CRON_KEY, DEFAULT_CRON
from app.clock import utcnow
from app.config import Settings
from app.db.models import AiReport, AuditLog, SystemSetting
from app.main import create_app

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")
PLAIN_KEY = "sk-test-secret-value"


@pytest.fixture
def settings(monkeypatch, tmp_path) -> Settings:
    for key in (
        "GATEWAY_DB_URL",
        "GATEWAY_DB_HOST",
        "GATEWAY_DB_USER",
        "GATEWAY_DB_PASSWORD",
        "GATEWAY_DB_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    return Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        admin_user="admin",
        admin_password="admin-test-123",
        db_path=str(tmp_path / "gateway.db"),
        log_level="WARNING",
    )


@pytest.fixture
async def env(settings):
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            response = await client.post(
                "/admin/login", data={"username": "admin", "password": "admin-test-123"}
            )
            assert response.status_code == 302
            dashboard = await client.get("/admin")
            csrf = re.search(r'name="_csrf" value="([^"]+)"', dashboard.text).group(1)
            yield client, csrf, app.state.services


def _config_form(csrf: str, **overrides) -> dict[str, str]:
    form = {
        "_csrf": csrf,
        "ai_report_enabled": "1",
        "ai_report_cron": "0 9 * * *",
        "ai_report_lookback_hours": "24",
        "ai_report_base_url": "https://llm.internal/v1",
        "ai_report_model": "qwen-max",
        "ai_report_api_key": PLAIN_KEY,
        "ai_report_prompt": "",
    }
    form.update(overrides)
    return form


async def _configure(client, csrf) -> None:
    response = await client.post("/admin/settings/ai-report", data=_config_form(csrf))
    assert response.status_code == 302
    assert "msg=ai_report_saved" in response.headers["location"]


async def _wait_status(services, report_id: int, expected: str, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    row = None
    while time.monotonic() < deadline:
        row = await services.ai_reports.get_report(report_id)
        if row is not None and row.status == expected:
            return row
        await asyncio.sleep(0.05)
    raise AssertionError(f"report {report_id} 未在 {timeout}s 内变为 {expected}（当前 {getattr(row, 'status', None)}）")


async def test_settings_page_renders_ai_report_defaults(env) -> None:
    client, _, _ = env
    page = await client.get("/admin/settings")
    assert page.status_code == 200
    assert 'name="ai_report_cron"' in page.text
    assert f'value="{DEFAULT_CRON}"' in page.text
    assert 'name="ai_report_prompt"' in page.text
    assert "查看内置默认提示词" in page.text
    assert "定时报告的内置提示词语言：中文" in page.text


async def test_save_config_encrypts_key_and_audits_masked_diff(env) -> None:
    client, csrf, services = env
    await _configure(client, csrf)

    config = await services.ai_reports.get_config()
    assert config.enabled and config.configured
    assert config.cron == "0 9 * * *" and config.lookback_hours == 24

    async with services.session_factory() as session:
        stored = await session.get(SystemSetting, API_KEY_ENC_KEY)
        assert stored is not None
        assert PLAIN_KEY not in stored.setting_value
        audits = (
            await session.scalars(select(AuditLog).where(AuditLog.event_type == "setting_change"))
        ).all()
    key_audits = [row for row in audits if row.tool == API_KEY_ENC_KEY]
    assert key_audits and key_audits[-1].deny_reason == "未配置 ⇒ 已配置"
    for row in audits:
        assert PLAIN_KEY not in (row.deny_reason or "")
        assert PLAIN_KEY not in (row.error_message or "")


@pytest.mark.parametrize(
    "overrides",
    [
        {"ai_report_cron": "bad cron"},
        {"ai_report_lookback_hours": "0"},
        {"ai_report_base_url": "ftp://llm.internal"},
        {"ai_report_model": ""},
        {"ai_report_api_key": ""},
    ],
)
async def test_invalid_config_rejected(env, overrides) -> None:
    client, csrf, services = env
    response = await client.post("/admin/settings/ai-report", data=_config_form(csrf, **overrides))
    assert response.status_code == 400
    config = await services.ai_reports.get_config()
    assert not config.enabled
    assert config.cron == DEFAULT_CRON
    async with services.session_factory() as session:
        assert await session.get(SystemSetting, CRON_KEY) is None


async def test_custom_prompt_is_used_for_generation(env, monkeypatch) -> None:
    client, csrf, services = env
    custom_prompt = "你是自定义审计提示词，只输出 Markdown。"
    response = await client.post(
        "/admin/settings/ai-report",
        data=_config_form(csrf, ai_report_prompt=custom_prompt),
    )
    assert response.status_code == 302
    config = await services.ai_reports.get_config()
    assert config.prompt == custom_prompt

    captured: dict[str, str] = {}

    async def fake_llm(credentials, system_prompt, user_prompt):
        captured["system"] = system_prompt
        return LLMResult("# 自定义报告", None, None)

    monkeypatch.setattr(services.ai_reports, "_call_llm", fake_llm)
    response = await client.post("/admin/reports/run", data={"_csrf": csrf})
    report_id = int(re.search(r"/admin/reports/(\d+)", response.headers["location"]).group(1))
    await _wait_status(services, report_id, "success")
    assert captured["system"] == custom_prompt


async def test_cleared_prompt_falls_back_to_default(env, monkeypatch) -> None:
    client, csrf, services = env
    await client.post(
        "/admin/settings/ai-report",
        data=_config_form(csrf, ai_report_prompt="自定义提示词"),
    )
    response = await client.post(
        "/admin/settings/ai-report",
        data=_config_form(csrf, ai_report_prompt="", ai_report_api_key=""),
    )
    assert response.status_code == 302
    config = await services.ai_reports.get_config()
    assert config.prompt == ""

    captured: dict[str, str] = {}

    async def fake_llm(credentials, system_prompt, user_prompt):
        captured["system"] = system_prompt
        return LLMResult("# 默认报告", None, None)

    monkeypatch.setattr(services.ai_reports, "_call_llm", fake_llm)
    response = await client.post("/admin/reports/run", data={"_csrf": csrf})
    report_id = int(re.search(r"/admin/reports/(\d+)", response.headers["location"]).group(1))
    await _wait_status(services, report_id, "success")
    assert "资深安全审计分析师" in captured["system"]


async def test_prompt_too_long_rejected(env) -> None:
    client, csrf, services = env
    response = await client.post(
        "/admin/settings/ai-report",
        data=_config_form(csrf, ai_report_prompt="x" * 4001),
    )
    assert response.status_code == 400
    config = await services.ai_reports.get_config()
    assert config.prompt == ""


async def test_manual_builtin_prompt_follows_request_locale(env, monkeypatch) -> None:
    client, csrf, services = env
    await _configure(client, csrf)

    captured: dict[str, str] = {}

    async def fake_llm(credentials, system_prompt, user_prompt):
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        return LLMResult("# report", None, None)

    monkeypatch.setattr(services.ai_reports, "_call_llm", fake_llm)
    response = await client.post("/admin/reports/run?lang=en", data={"_csrf": csrf})
    report_id = int(re.search(r"/admin/reports/(\d+)", response.headers["location"]).group(1))
    await _wait_status(services, report_id, "success")
    assert "security audit analyst" in captured["system"]
    assert "Reporting window" in captured["user"]
    assert "统计窗口" not in captured["user"]


async def test_scheduled_language_follows_settings_save(env, monkeypatch) -> None:
    client, csrf, services = env
    response = await client.post(
        "/admin/settings/ai-report?lang=en", data=_config_form(csrf)
    )
    assert response.status_code == 302
    config = await services.ai_reports.get_config()
    assert config.language == "en"

    captured: dict[str, str] = {}

    async def fake_llm(credentials, system_prompt, user_prompt):
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        return LLMResult("# scheduled", None, None)

    monkeypatch.setattr(services.ai_reports, "_call_llm", fake_llm)
    now = utcnow()
    row = await services.ai_reports.claim_scheduled(
        slot_key="scheduled:2026-12-08T09:00-en",
        period_start=now,
        period_end=now,
    )
    assert row is not None
    await _wait_status(services, row.id, "success")
    assert "security audit analyst" in captured["system"]
    assert "Reporting window" in captured["user"]


async def test_manual_report_success_and_download(env, monkeypatch) -> None:
    client, csrf, services = env
    await _configure(client, csrf)

    async def fake_llm(credentials, system_prompt, user_prompt):
        assert credentials.model == "qwen-max"
        assert "审计统计与风险摘要" in user_prompt
        return LLMResult("# AI 审计报告\n未发现高风险事件。", 100, 50)

    monkeypatch.setattr(services.ai_reports, "_call_llm", fake_llm)

    response = await client.post(
        "/admin/reports/run", data={"_csrf": csrf, "period_start": "", "period_end": ""}
    )
    assert response.status_code == 302
    match = re.search(r"/admin/reports/(\d+)\?msg=report_started", response.headers["location"])
    assert match
    report_id = int(match.group(1))

    row = await _wait_status(services, report_id, "success")
    assert row.content.startswith("# AI 审计报告")
    assert row.prompt_tokens == 100 and row.completion_tokens == 50
    assert row.requested_by == "admin"

    detail = await client.get(f"/admin/reports/{report_id}")
    assert detail.status_code == 200
    assert "未发现高风险事件" in detail.text

    download = await client.get(f"/admin/reports/{report_id}/download")
    assert download.status_code == 200
    assert download.text == row.content
    assert "attachment" in download.headers["content-disposition"]

    async with services.session_factory() as session:
        events = (
            await session.scalars(select(AuditLog).where(AuditLog.event_type == "ai_report"))
        ).all()
    assert events and events[-1].status == "success"
    assert events[-1].tool == "ai_report:manual"


async def test_manual_report_failure_is_recorded(env, monkeypatch) -> None:
    client, csrf, services = env
    await _configure(client, csrf)

    async def broken_llm(credentials, system_prompt, user_prompt):
        raise LLMError("大模型接口返回 HTTP 500：boom")

    monkeypatch.setattr(services.ai_reports, "_call_llm", broken_llm)
    response = await client.post("/admin/reports/run", data={"_csrf": csrf})
    assert response.status_code == 302
    report_id = int(re.search(r"/admin/reports/(\d+)", response.headers["location"]).group(1))

    row = await _wait_status(services, report_id, "failed")
    assert "HTTP 500" in (row.error_message or "")
    detail = await client.get(f"/admin/reports/{report_id}")
    assert "HTTP 500" in detail.text

    async with services.session_factory() as session:
        events = (
            await session.scalars(select(AuditLog).where(AuditLog.event_type == "ai_report"))
        ).all()
    assert events and events[-1].status == "failed"


async def test_manual_report_requires_configuration(env) -> None:
    client, csrf, _ = env
    response = await client.post("/admin/reports/run", data={"_csrf": csrf})
    assert response.status_code == 400


async def test_scheduled_slot_dedupes_runs(env, monkeypatch) -> None:
    client, csrf, services = env
    await _configure(client, csrf)

    async def fake_llm(credentials, system_prompt, user_prompt):
        return LLMResult("# scheduled", None, None)

    monkeypatch.setattr(services.ai_reports, "_call_llm", fake_llm)
    now = utcnow()
    first = await services.ai_reports.claim_scheduled(
        slot_key="scheduled:2026-12-08T09:00",
        period_start=now,
        period_end=now,
    )
    assert first is not None
    second = await services.ai_reports.claim_scheduled(
        slot_key="scheduled:2026-12-08T09:00",
        period_start=now,
        period_end=now,
    )
    assert second is None
    await _wait_status(services, first.id, "success")


async def test_manual_orphan_expires_without_scheduled_reports(env, monkeypatch):
    client, _, services = env
    reporter = services.ai_reports
    assert not (await reporter.get_config()).enabled
    now = utcnow()
    row = await reporter._create_report("manual", None, "admin", now - timedelta(days=1), now)
    url = f"/admin/reports/{row.id}"
    assert "location.reload()" in (await client.get(url)).text
    stop = asyncio.Event()
    checks = 0
    original = reporter.fail_stale_runs

    async def check():
        nonlocal checks
        checks += 1
        result = await original()
        if checks == 1:
            assert result == 0
            async with services.session_factory() as db:
                stored = await db.get(AiReport, row.id)
                stored.started_at = now - timedelta(hours=1)
                await db.commit()
            assert "location.reload()" not in (await client.get(url)).text
        else:
            stop.set()
        return result

    monkeypatch.setattr(scheduler, "TICK_SECONDS", 0.01)
    monkeypatch.setattr(scheduler, "CLEANUP_SECONDS", 0)
    monkeypatch.setattr(reporter, "fail_stale_runs", check)
    await asyncio.wait_for(scheduler.report_loop(services, stop), timeout=3)
    assert checks == 2
    assert (await reporter.get_report(row.id)).status == "failed"


async def test_late_result_cannot_overwrite_timed_out_report(env, monkeypatch):
    client, csrf, services = env
    await _configure(client, csrf)
    reporter = services.ai_reports
    now = utcnow()
    row = await reporter._create_report("manual", None, "admin", now - timedelta(days=1), now)

    async def late_response(*args):
        async with services.session_factory() as db:
            stored = await db.get(AiReport, row.id)
            stored.started_at = now - timedelta(hours=1)
            await db.commit()
        assert await reporter.fail_stale_runs() == 1
        return LLMResult("late", 1, 2)

    monkeypatch.setattr(reporter, "_call_llm", late_response)
    await reporter._run(row.id)
    stored = await reporter.get_report(row.id)
    assert stored.status == "failed"
    assert "超时" in stored.error_message
    assert stored.content is None


async def test_service_close_cancels_tracked_report_tasks() -> None:
    import asyncio

    from app.aireport.service import AiReportService

    reporter = AiReportService(None, None, b"k" * 32)
    started = asyncio.Event()
    cancelled = False

    async def slow_run(_report_id, _language=None):
        nonlocal cancelled
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled = True
            raise

    reporter._run = slow_run  # type: ignore[method-assign]
    reporter._spawn(1, "zh-CN")
    await asyncio.wait_for(started.wait(), timeout=2)
    assert len(reporter._tasks) == 1

    await asyncio.wait_for(reporter.close(), timeout=2)
    assert cancelled is True
    assert reporter._tasks == set()
    # close() is idempotent.
    await reporter.close()
