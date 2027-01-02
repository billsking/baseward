"""Interaction and UX regressions for the admin console (SQLite, no MySQL)."""

from __future__ import annotations

import base64
import re
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
from asgi_lifespan import LifespanManager
from starlette.requests import Request

from app.admin.rendering import render
from app.clock import utcnow
from app.config import Settings
from app.datasources import databases as databases_module
from app.db.models import DataSource
from app.i18n.deny import translate_deny_reason
from app.i18n import reset_locale, set_locale
from app.main import create_app
from app.security.crypto import encrypt_secret

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")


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
            yield SimpleNamespace(
                app=app, services=app.state.services, client=client, csrf=csrf
            )


def _fresh_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        follow_redirects=False,
    )


async def _seed_datasource(services, name: str = "demo", databases=("sales",)) -> int:
    now = utcnow()
    async with services.session_factory() as db:
        row = DataSource(
            name=name,
            host="127.0.0.1",
            port=1,
            username="reader",
            password_cipher=encrypt_secret("pw", services.datasources._master_key),
            default_database=databases[0],
            enabled=1,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        datasource_id = row.id
    await databases_module.sync_on_save(
        services.session_factory, datasource_id, list(databases), databases[0]
    )
    return datasource_id


# ---------- language switch on POST-rendered pages ----------


async def test_language_switch_on_post_error_page_uses_get_path(env) -> None:
    response = await env.client.post(
        "/admin/settings/password",
        data={
            "_csrf": env.csrf,
            "old_password": "admin-test-123",
            "new_password": "new-password-1",
            "confirm_password": "new-password-2",
        },
    )
    assert response.status_code == 400
    assert 'href="/admin/settings?lang=en"' in response.text
    assert "/admin/settings/password?lang=" not in response.text

    bad_token = await env.client.post(
        "/admin/tokens/new", data={"_csrf": env.csrf, "user_name": "x"}
    )
    assert bad_token.status_code == 400
    assert 'href="/admin/tokens?lang=en"' in bad_token.text
    assert "/admin/tokens/new?lang=" not in bad_token.text


# ---------- settings: preserved input + inline error + localized errors ----------


async def test_settings_error_preserves_input_and_shows_inline_error(env) -> None:
    response = await env.client.post(
        "/admin/settings/ai-report",
        data={
            "_csrf": env.csrf,
            "ai_report_enabled": "1",
            "ai_report_cron": "not a cron",
            "ai_report_lookback_hours": "12",
            "ai_report_base_url": "https://llm.internal/v1",
            "ai_report_model": "qwen-max",
            "ai_report_api_key": "sk-typed",
            "ai_report_prompt": "保留这段自定义提示词",
        },
    )
    assert response.status_code == 400
    body = response.text
    assert "保留这段自定义提示词" in body
    assert 'value="https://llm.internal/v1"' in body
    assert 'value="qwen-max"' in body
    assert "API Key 不会回填" in body
    section = body.index('id="settings-ai-report"')
    error = body.index("Cron 表达式不合法")
    form = body.index('action="/admin/settings/ai-report"')
    assert section < error < form
    # The inline alert replaces the top banner.
    assert body.index("Cron 表达式不合法") > body.index('class="container"')

    english = await env.client.post(
        "/admin/settings/ai-report",
        data={
            "_csrf": env.csrf,
            "ai_report_cron": "not a cron",
            "ai_report_lookback_hours": "12",
            "ai_report_base_url": "https://llm.internal/v1",
            "ai_report_model": "qwen-max",
        },
        headers={"Accept-Language": "en"},
    )
    assert english.status_code == 400
    assert "Invalid cron expression" in english.text
    assert "Cron 表达式不合法" not in english.text


async def test_settings_allowlist_error_preserves_typed_text(env) -> None:
    response = await env.client.post(
        "/admin/settings/allowlist",
        data={
            "_csrf": env.csrf,
            "mysql_export_allow_cidrs": "10.0.0.0/24",
            "mcp_allow_cidrs": "not-an-ip",
        },
    )
    assert response.status_code == 400
    body = response.text
    assert "10.0.0.0/24" in body
    assert "not-an-ip" in body
    assert body.index('id="settings-allowlist"') < body.index("白名单") < body.index(
        'action="/admin/settings/allowlist"'
    )


# ---------- tokens: policy flash, disable/enable ----------


async def test_token_policy_save_shows_flash_and_enable_toggle(env) -> None:
    plaintext, row = await env.services.tokens.create("ui-user")
    updated = await env.client.post(
        f"/admin/tokens/{row.id}/policy",
        data={"_csrf": env.csrf, "actor_policy": "require"},
    )
    assert updated.status_code == 302
    assert updated.headers["location"] == "/admin/tokens?msg=token_policy_updated"
    page = await env.client.get(updated.headers["location"])
    assert "Token 行为人策略已更新" in page.text

    disabled = await env.client.post(
        f"/admin/tokens/{row.id}/disable", data={"_csrf": env.csrf}
    )
    assert disabled.status_code == 302
    assert "Token 已停用" in (await env.client.get(disabled.headers["location"])).text
    assert await env.services.tokens.authenticate(plaintext) is None

    enabled = await env.client.post(
        f"/admin/tokens/{row.id}/enable", data={"_csrf": env.csrf}
    )
    assert enabled.status_code == 302
    assert enabled.headers["location"] == "/admin/tokens?msg=token_enabled"
    assert "Token 已启用" in (await env.client.get(enabled.headers["location"])).text
    assert await env.services.tokens.authenticate(plaintext) is not None

    # A second enabled token for the same user blocks re-enabling the old one.
    await env.client.post(f"/admin/tokens/{row.id}/disable", data={"_csrf": env.csrf})
    await env.services.tokens.create("ui-user")
    denied = await env.client.post(
        f"/admin/tokens/{row.id}/enable", data={"_csrf": env.csrf}
    )
    assert denied.status_code == 302
    assert denied.headers["location"] == "/admin/tokens?msg=token_enable_denied"
    denied_page = await env.client.get(denied.headers["location"])
    assert "无法启用" in denied_page.text


async def test_token_disable_action_label_in_english(env) -> None:
    await env.services.tokens.create("label-user")
    page = await env.client.get("/admin/tokens", headers={"Accept-Language": "en"})
    assert page.status_code == 200
    assert ">Disable</button>" in page.text
    assert ">Disabled</button>" not in page.text


# ---------- credentials: PRG and one-time display ----------


async def test_credential_issue_redirects_and_password_is_shown_once(env) -> None:
    datasource_id = await _seed_datasource(env.services)
    _, token_row = await env.services.tokens.create("exporter")
    before = {item.account_name for item in await env.services.credentials.list_all()}
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": env.csrf,
            "token_id": token_row.id,
            "datasource_id": datasource_id,
            "default_database": "sales",
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/credentials/issued"
    issued = await env.client.get(response.headers["location"])
    assert issued.status_code == 200
    assert "凭证已签发" in issued.text
    assert 'id="credential-password"' in issued.text
    replay = await env.client.get("/admin/credentials/issued")
    assert replay.status_code == 303
    assert replay.headers["location"] == "/admin/credentials"
    rows = [
        item
        for item in await env.services.credentials.list_all()
        if item.account_name not in before
    ]
    assert len(rows) == 1


# ---------- datasources: test failure context, toggle, message_context ----------


async def test_datasource_test_failure_keeps_list_context_and_toggle_works(env) -> None:
    datasource_id = await _seed_datasource(env.services, name="broken", databases=("sales",))
    failed = await env.client.post(
        f"/admin/datasources/{datasource_id}/test", data={"_csrf": env.csrf}
    )
    assert failed.status_code == 400
    body = failed.text
    assert 'class="db-chip' in body
    assert "sales" in body
    assert "broken" in body

    disabled = await env.client.post(
        f"/admin/datasources/{datasource_id}/disable", data={"_csrf": env.csrf}
    )
    assert disabled.status_code == 302
    assert disabled.headers["location"] == "/admin/datasources?msg=datasource_disabled"
    page = await env.client.get(disabled.headers["location"])
    assert "数据源已停用" in page.text
    assert (await env.services.datasources.get(datasource_id)).enabled == 0

    enabled = await env.client.post(
        f"/admin/datasources/{datasource_id}/enable", data={"_csrf": env.csrf}
    )
    assert enabled.status_code == 302
    assert enabled.headers["location"] == "/admin/datasources?msg=datasource_enabled"
    assert (await env.services.datasources.get(datasource_id)).enabled == 1


async def test_datasource_new_page_unpacks_message_context(env) -> None:
    page = await env.client.get("/admin/datasources/new?msg=datasource_created")
    assert page.status_code == 200
    assert "数据源已创建" in page.text


# ---------- login: inline error, username preserved, next redirect, JSON 401 ----------


async def test_login_error_inline_keeps_username_and_honors_next(env) -> None:
    async with _fresh_client(env.app) as client:
        guarded = await client.get("/admin/audit?status=denied")
        assert guarded.status_code == 401
        assert 'name="next" value="/admin/audit?status=denied"' in guarded.text

        wrong = await client.post(
            "/admin/login",
            data={
                "username": "admin",
                "password": "wrong-password",
                "next": "/admin/audit?status=denied",
            },
        )
        assert wrong.status_code == 401
        body = wrong.text
        assert 'value="admin"' in body
        assert 'role="alert"' in body
        assert body.index("用户名或密码错误") < body.index(
            '<form method="post" action="/admin/login"'
        )

        ok = await client.post(
            "/admin/login",
            data={
                "username": "admin",
                "password": "admin-test-123",
                "next": "/admin/audit?status=denied",
            },
        )
        assert ok.status_code == 302
        assert ok.headers["location"].startswith("/admin/audit?status=denied")

        evil = await client.post(
            "/admin/login",
            data={
                "username": "admin",
                "password": "admin-test-123",
                "next": "//evil.example/steal",
            },
        )
        assert evil.status_code == 302
        assert "evil.example" not in evil.headers["location"]

    async with _fresh_client(env.app) as client:
        ajax = await client.get("/admin/credentials/options?token_id=1")
        assert ajax.status_code == 401
        assert ajax.json()["error"]["code"] == "UNAUTHORIZED"


async def test_error_page_keeps_session_navigation(env) -> None:
    response = await env.client.get("/admin/audit/does-not-exist")
    assert response.status_code == 404
    assert "返回仪表盘" in response.text
    assert 'href="/admin/tokens"' in response.text
    assert "前往登录" not in response.text


# ---------- audit, MFA, policy templates ----------


def test_deny_reason_labels_and_audit_back_link() -> None:
    token = set_locale("en")
    try:
        assert translate_deny_reason("TABLE_DENIED") == "Table outside token scope"
        assert translate_deny_reason("CUSTOM_DIFF") == "CUSTOM_DIFF"
    finally:
        reset_locale(token)
    token = set_locale("zh-CN")
    try:
        assert translate_deny_reason("NO_WHERE") == "写操作缺少 WHERE 条件"
    finally:
        reset_locale(token)

    row = SimpleNamespace(
        request_id="req-1",
        event_type="mcp_tool",
        user_name="alice",
        token_prefix="gw_abcdefg",
        datasource_id=1,
        datasource_name="demo",
        tool="execute_sql",
        sql_text="SELECT 1",
        status="denied",
        deny_reason="TABLE_DENIED",
        error_message=None,
        duration_ms=3,
        row_count=0,
        client_ip="10.0.0.8",
        created_at=datetime(2026, 10, 22, 8, 30, 0),
        finished_at=datetime(2026, 10, 22, 8, 30, 0),
        actor_id=None,
        actor_name=None,
        actor_provider=None,
        credential_account=None,
        database_name=None,
        mask_mode=None,
    )
    session = SimpleNamespace(username="admin", csrf="c" * 64)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/admin/audit",
            "query_string": b"status=denied&page=2",
            "headers": [],
        }
    )
    listing = render(
        request,
        "audit.html",
        {
            "session": session,
            "rows": [row],
            "total": 1,
            "page": 2,
            "pages": 3,
            "raw": {"status": "denied"},
            "prev_url": None,
            "next_url": None,
        },
    ).body.decode()
    assert "表不在授权范围" in listing
    assert "back=/admin/audit%3Fstatus%3Ddenied%26page%3D2" in listing

    detail = render(
        Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/admin/audit/req-1",
                "query_string": b"",
                "headers": [],
            }
        ),
        "audit_detail.html",
        {"session": session, "row": row, "back_url": "/admin/audit?status=denied"},
    ).body.decode()
    assert 'href="/admin/audit?status=denied"' in detail
    assert 'data-copy-target="audit-request-id"' in detail
    assert "表不在授权范围" in detail


def test_mfa_and_policy_templates_have_new_controls() -> None:
    session = SimpleNamespace(username="admin", csrf="c" * 64)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/admin/settings/mfa/codes",
            "query_string": b"",
            "headers": [],
        }
    )
    codes = render(
        request, "mfa_codes.html", {"session": session, "codes": ["AAAA-BBBB", "CCCC-DDDD"]}
    ).body.decode()
    assert 'data-copy-target="mfa-codes"' in codes
    assert 'data-download-target="mfa-codes"' in codes

    setup = render(
        request,
        "mfa_setup.html",
        {"session": session, "qr_svg": "<svg></svg>", "secret": "S", "uri": "otpauth://x"},
    ).body.decode()
    assert 'data-copy-target="mfa-secret"' in setup
    assert 'data-copy-target="mfa-uri"' in setup
    assert 'class="btn btn-secondary" href="/admin/settings"' in setup

    policy = render(
        request,
        "policy.html",
        {
            "session": session,
            "datasource": SimpleNamespace(
                id=1, name="demo", default_database="sales", is_read_only=0
            ),
            "database_rows": [
                {"name": "sales", "stored_read_only": True, "is_read_only": True}
            ],
            "rules": [],
            "auto_rules": [],
            "patterns": [],
        },
    ).body.decode()
    assert "data-confirm-check" in policy
    assert 'name="confirm" value="1" required' in policy
    assert 'class="btn btn-small btn-secondary" disabled' in policy
    assert '<label class="check"><input type="checkbox" name="confirm"' in policy


async def test_settings_values_roundtrip_after_ai_report_error(env) -> None:
    services = env.services
    before = await services.ai_reports.get_config()
    assert before.prompt == ""
    response = await env.client.post(
        "/admin/settings/ai-report",
        data={
            "_csrf": env.csrf,
            "ai_report_enabled": "1",
            "ai_report_cron": "bad",
            "ai_report_lookback_hours": "12",
            "ai_report_base_url": "https://llm.internal/v1",
            "ai_report_model": "m",
            "ai_report_prompt": "draft prompt",
        },
    )
    assert response.status_code == 400
    assert "draft prompt" in response.text
    assert await services.ai_reports.get_config() == before
