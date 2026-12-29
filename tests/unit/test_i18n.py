"""i18n catalog, negotiation, and English rendering tests (no MySQL)."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.admin.rendering import render, render_error, render_login
from app.i18n import (
    ERROR_MESSAGES,
    LABELS,
    MESSAGES,
    js_messages,
    parse_accept_language,
    reset_locale,
    resolve_locale,
    set_locale,
    t,
    translate_error,
    translate_label,
)
from app.mcp.server import build_mcp
from app.mcp.texts import TEXTS, mcp_texts

CJK = re.compile(r"[\u4e00-\u9fff]")


def make_request(path: str = "/admin/") -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [],
            "query_string": b"",
        }
    )


@pytest.fixture
def english_locale():
    token = set_locale("en")
    try:
        yield
    finally:
        reset_locale(token)


def test_accept_language_negotiation():
    assert parse_accept_language("en-US,en;q=0.9,zh-CN;q=0.8") == "en"
    assert parse_accept_language("zh;q=0.8,en;q=0.9") == "en"
    assert parse_accept_language("fr-FR") is None
    assert parse_accept_language(None) is None


def test_resolve_locale_precedence():
    assert resolve_locale("en", "zh-CN,zh;q=0.9") == "en"
    assert resolve_locale(None, "en-US") == "en"
    assert resolve_locale(None, None) == "zh-CN"
    assert resolve_locale("zh-CN", "en-US", "en") == "en"


def test_catalog_is_complete_and_consistent():
    assert MESSAGES
    for key, entry in MESSAGES.items():
        assert set(entry) == {"zh-CN", "en"}, key
        assert entry["zh-CN"].strip(), key
        assert entry["en"].strip(), key
        assert not CJK.search(entry["en"]), key
        placeholders = {
            locale: set(re.findall(r"\{(\w+)\}", text))
            for locale, text in entry.items()
        }
        assert placeholders["zh-CN"] == placeholders["en"], key
    for key, entry in {
        **{f"error:{k}": v for k, v in ERROR_MESSAGES.items()},
        **{f"label:{k}": v for k, v in LABELS.items()},
    }.items():
        assert entry.strip(), key
        assert not CJK.search(entry), key


def test_translate_error_and_label(english_locale):
    assert translate_error("数据源不存在") == "Datasource not found"
    assert translate_error("unknown message") == "unknown message"
    assert translate_label("库名") == "Database name"
    assert translate_label("unknown label") == "unknown label"


def test_t_falls_back_to_key_for_unknown():
    assert t("missing.key") == "missing.key"


def test_js_messages_are_prefixed_and_translated(english_locale):
    messages = js_messages()
    assert "scope.apply" in messages
    assert "scope.apply" not in messages["scope.apply"]
    assert messages["scope.apply"] == "Apply"
    assert all(not key.startswith("js.") for key in messages)


def test_english_error_page(english_locale):
    response = render_error(make_request(), 404, t("error.not_found"), "审计记录不存在")
    body = response.body.decode()
    assert "Audit record not found" in body


def test_english_login_page(english_locale):
    response = render_login(make_request("/admin/login"), "用户名或密码错误")
    body = response.body.decode()
    assert "Incorrect username or password" in body
    assert "Sign in" in body


def test_english_dashboard_render(english_locale):
    row = SimpleNamespace(
        request_id="8f0c0000-0000-0000-0000-000000000001",
        event_type="mcp_tool",
        user_name="alice",
        token_prefix="gw_abcdefg",
        datasource_id=1,
        datasource_name="demo",
        tool="execute_sql",
        sql_text="SELECT 1",
        status="success",
        deny_reason=None,
        error_message=None,
        duration_ms=12,
        row_count=1,
        client_ip="192.0.2.8",
        created_at=datetime(2026, 10, 22, 8, 30, 0),
        finished_at=datetime(2026, 10, 22, 8, 30, 0),
    )
    response = render(
        make_request(),
        "dashboard.html",
        {
            "session": SimpleNamespace(username="admin", csrf="c" * 64),
            "page_title": t("nav.dashboard"),
            "ds_total": 2,
            "ds_enabled": 1,
            "token_enabled": 3,
            "today_total": 10,
            "today_denied": 2,
            "recent": [row],
        },
    )
    body = response.body.decode()
    assert "Dashboard" in body
    assert "Success" in body
    assert '<html lang="en">' in body


def test_static_js_has_no_chinese_literals():
    static = Path(__file__).resolve().parents[2] / "app" / "admin" / "static"
    for path in static.glob("*.js"):
        assert not CJK.search(path.read_text(encoding="utf-8")), path.name


def test_mcp_texts_cover_both_languages():
    zh = mcp_texts("zh-CN")
    en = mcp_texts("en")
    assert set(zh) == set(en)
    assert set(zh) == set(TEXTS["zh-CN"])
    assert "数据库查询网关" in zh["instructions"]
    assert "Database query gateway" in en["instructions"]
    for key, text in en.items():
        if key == "error.unauthenticated":
            continue
        assert text.strip(), key
        assert not CJK.search(text), key
    assert mcp_texts("fr") is TEXTS["zh-CN"]


def test_mcp_registration_uses_selected_language():
    services = SimpleNamespace(settings=SimpleNamespace(mcp_language="en"))
    mcp = build_mcp(services)
    assert "Database query gateway" in mcp.instructions
    tools = {tool.name: tool.description for tool in mcp._tool_manager.list_tools()}
    assert set(tools) == {
        "list_datasources",
        "describe_datasource",
        "search_objects",
        "execute_sql",
        "issue_export_credential",
    }
    assert (tools["execute_sql"] or "").startswith("Run a single SQL statement")
    assert not any(CJK.search(text or "") for text in tools.values())


# ---------------------------------------------------------------------------
# Runtime bilingual regressions: MCP error messages, handoff hints/notices,
# API locale fallback, cron/LLM/export messages, and full admin UI English crawl.
# ---------------------------------------------------------------------------


def test_policy_and_scope_messages_follow_runtime_locale():
    from app.i18n import using_locale
    from app.policy import engine as policy

    sql_cases = [
        ("", False),
        ("DROP TABLE users", False),
        ("GRANT SELECT ON *.* TO 'u'", False),
        ("SELECT 1; SELECT 2", False),
        ("SELECT * FROM users FOR UPDATE", False),
        ("SELECT * INTO OUTFILE '/tmp/x' FROM users", False),
        ("DELETE FROM users", True),
        ("UPDATE users SET a=1", True),
        ("UPDATE users SET a=1 WHERE 1=1", True),
        ("SELECT FROM WHERE", False),
        ("SELECT /*! 1 */", False),
    ]
    with using_locale("en"):
        for sql, is_ro in sql_cases:
            d = policy.evaluate(sql, default_database="shop", read_only_for=lambda db, ro=is_ro: ro)
            assert not d.allowed, sql
            assert not CJK.search(d.message), (sql, d.message)

    with using_locale("zh-CN"):
        assert policy.evaluate("DROP TABLE t", default_database="shop", read_only_for=lambda db: False).message == (
            "禁止执行 DDL 语句（CREATE/ALTER/DROP/TRUNCATE/RENAME）"
        )
        assert policy.evaluate("", default_database="shop", read_only_for=lambda db: False).message == "SQL 不能为空"


@pytest.mark.asyncio
async def test_cron_and_llm_errors_localize_without_cjk_mixing(monkeypatch):
    from app.aireport import client as llm_client
    from app.aireport.cron import parse_cron
    from app.i18n import using_locale

    creds = llm_client.LLMCredentials(base_url="https://llm.example", model="m", api_key="k")

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def post(self, *args, **kwargs):
            return llm_client.httpx.Response(502, text="bad gateway body")

    monkeypatch.setattr(llm_client.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(llm_client, "MAX_ATTEMPTS", 1)

    with using_locale("en"):
        with pytest.raises(ValueError) as exc_info:
            parse_cron("99 * * * *")
        err = exc_info.value
        assert not CJK.search(str(err)), str(err)
        wrapped = t("error.aireport.cron_invalid", error=err)
        assert not CJK.search(wrapped), wrapped

        with pytest.raises(llm_client.LLMError) as llm_exc:
            await llm_client.complete_chat(
                credentials=creds, system_prompt="s", user_prompt="u", timeout_seconds=1, max_tokens=10
            )
        assert not CJK.search(str(llm_exc.value)), str(llm_exc.value)
        # Retry-exhausted message also localizes
        with pytest.raises(llm_client.LLMError) as llm_exc2:
            monkeypatch.setattr(llm_client, "MAX_ATTEMPTS", 2)
            await llm_client.complete_chat(
                credentials=creds, system_prompt="s", user_prompt="u", timeout_seconds=1, max_tokens=10
            )
        assert "retried 2 times" in str(llm_exc2.value) and not CJK.search(str(llm_exc2.value))

    with using_locale("zh-CN"):
        with pytest.raises(ValueError) as zh_info:
            parse_cron("99 * * * *")
        assert str(zh_info.value) == "分钟字段超出范围 0-59：99"


def test_export_wire_errors_follow_mcp_language_not_caller_context():
    from app.i18n import using_locale
    from app.mysql import streaming
    from app.mysql.session import ExportSession

    with using_locale("zh-CN"):
        en_abort = streaming.ExportAborted("ROW_LIMIT_EXCEEDED", 50, "req-1", "en")
        zh_abort = streaming.ExportAborted("ROW_LIMIT_EXCEEDED", 50, "req-1", "zh-CN")
    assert not CJK.search(str(en_abort)), str(en_abort)
    assert "导出结果行数达到上限（已发送 50 行）" in str(zh_abort)

    # Non-HTTP ExportSession with None settings in unit fixtures must not crash and must follow mcp_language
    sess = ExportSession.__new__(ExportSession)
    sess._settings = SimpleNamespace(mcp_language="en")
    with using_locale("zh-CN"):
        text = sess._t("export.concurrent_busy")
    assert not CJK.search(text)
    sess._settings = None
    assert sess._t("export.concurrent_busy") == "导出通道并发已满，请稍后重试"


async def _build_seeded_app(tmp_path, *, mcp_language: str, export_port: int):
    import base64

    from asgi_lifespan import LifespanManager

    from app.clock import utcnow
    from app.config import Settings
    from app.db.models import AiReport, DataSource, DataSourceDatabase
    from app.main import create_app
    from app.tokens.scope import TokenScope

    db_file = (tmp_path / "mgmt.db").as_posix()
    settings = Settings(
        _env_file=None,
        master_key=base64.b64encode(b"k" * 32).decode("ascii"),
        db_url=f"sqlite+aiosqlite:///{db_file}",
        db_host=None,
        db_user=None,
        db_password=None,
        admin_user="admin",
        admin_password="admin-test-123",
        admin_mfa_mode="change",
        mcp_language=mcp_language,
        mysql_export_enabled=True,
        mysql_export_host="127.0.0.1",
        mysql_export_port=export_port,
        mysql_export_allow_cidrs="127.0.0.0/8",
        mysql_export_advertise_host="127.0.0.1",
        log_level="CRITICAL",
    )
    app = create_app(settings)
    cm = LifespanManager(app, startup_timeout=60)
    await cm.__aenter__()
    svc = app.state.services
    now = utcnow()
    async with svc.session_factory() as db:
        ds = DataSource(
            name="demo", host="127.0.0.1", port=3306, username="u",
            password_cipher="cipher", default_database="shop", is_read_only=1, enabled=1,
            tls_mode="disable", created_at=now, updated_at=now,
        )
        db.add(ds)
        await db.flush()
        db.add(DataSourceDatabase(datasource_id=ds.id, name="shop", is_read_only=1, created_at=now, updated_at=now))
        db.add(
            AiReport(
                id=1, trigger_type="manual", status="success", requested_by="admin",
                period_start=now, period_end=now, model="gpt-test", content="# Report\nOK", created_at=now,
            )
        )
        await db.commit()
        ds_id = ds.id
    token, _ = await svc.tokens.create(
        "mcp_user",
        TokenScope(datasources=frozenset({ds_id}), unrestricted_tables=frozenset({ds_id})),
    )
    return cm, app, token, ds_id


def _mcp_asgi_factory(app):
    import httpx

    def factory(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
            headers=headers, timeout=timeout, auth=auth,
        )

    return factory


@pytest.mark.asyncio
async def test_mcp_runtime_errors_handoff_notice_and_exchange_are_english(tmp_path, monkeypatch, unused_tcp_port):
    import json

    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    from app.mcp import pipeline as mcp_pipeline

    cm, app, token, ds_id = await _build_seeded_app(tmp_path, mcp_language="en", export_port=unused_tcp_port)
    try:
        async with streamablehttp_client(
            "http://test/mcp/", headers={"Authorization": f"Bearer {token}"},
            httpx_client_factory=_mcp_asgi_factory(app),
        ) as (rd, wr, _):
            async with ClientSession(rd, wr) as s:
                await s.initialize()
                tool_cases = [
                    ("execute_sql", {"datasource": "demo", "database": "shop", "sql": "DROP TABLE users"}),
                    ("execute_sql", {"datasource": "demo", "database": "shop", "sql": "UPDATE users SET phone='1'"}),
                    ("execute_sql", {"datasource": "demo", "sql": "GRANT SELECT ON *.* TO 'u'"}),
                    ("execute_sql", {"datasource": "demo", "sql": "SELECT 1; SELECT 2"}),
                    ("execute_sql", {"datasource": "demo", "sql": "SELECT FROM WHERE"}),
                    ("execute_sql", {"datasource": "", "sql": "SELECT 1"}),
                    ("execute_sql", {"datasource": "nonexistent", "sql": "SELECT 1"}),
                    ("execute_sql", {"datasource": "demo", "database": "other_db", "sql": "SELECT 1"}),
                    ("execute_sql", {"datasource": "demo", "database": "bad`db", "sql": "SELECT 1"}),
                    ("search_objects", {"datasource": "demo", "pattern": ""}),
                    ("search_objects", {"datasource": "demo", "pattern": "u", "object_type": "bogus"}),
                    ("describe_datasource", {"datasource": "demo", "limit": 999}),
                    ("describe_datasource", {"datasource": "demo", "pattern": "x" * 200}),
                    ("issue_export_credential", {"datasource": "demo", "sql": "SELECT 1", "reason": ""}),
                    ("issue_export_credential", {"datasource": "demo", "sql": "SELECT 1", "reason": "x" * 300}),
                ]
                for tool_name, args in tool_cases:
                    r = await s.call_tool(tool_name, args)
                    assert r.isError is True, (tool_name, args)
                    text = r.content[0].text if r.content else ""
                    assert not CJK.search(text), (tool_name, args, text)

        # Real scope violation (unauthorized table) also English
        from app.tokens.scope import TableRef, TokenScope as TS
        restricted_tok, _ = await app.state.services.tokens.create(
            "restricted", TS(datasources=frozenset({ds_id}), tables=frozenset({TableRef(ds_id, "shop", "orders")}))
        )
        async with streamablehttp_client(
            "http://test/mcp/", headers={"Authorization": f"Bearer {restricted_tok}"},
            httpx_client_factory=_mcp_asgi_factory(app),
        ) as (rd, wr, _):
            async with ClientSession(rd, wr) as s:
                await s.initialize()
                r = await s.call_tool("execute_sql", {"datasource": "demo", "sql": "SELECT * FROM secret_users"})
                text = r.content[0].text if r.content else ""
                assert r.isError is True and not CJK.search(text), text

        # Handoff dict notice/hint assembled in English (no upstream DB needed)
        svc = app.state.services
        principal = await svc.tokens.authenticate(token)
        prepared = SimpleNamespace(
            datasource=SimpleNamespace(id=ds_id, name="demo"), database="shop", request_id="req-en-1"
        )
        cred = SimpleNamespace(
            account_name="exp_test", password="pw", source_ip="127.0.0.1", expires_at=__import__("app.clock", fromlist=["utcnow"]).utcnow()
        )

        async def fake_issue_auto(**kwargs):
            return cred

        monkeypatch.setattr(svc.credentials, "issue_auto", fake_issue_auto)
        from app.i18n import using_locale

        with using_locale("en"):
            handoff = await mcp_pipeline._maybe_issue_export(
                svc, principal, prepared, "127.0.0.1", "SELECT * FROM shop.users"
            )
            assert handoff is not None
            assert not CJK.search(json.dumps(handoff, ensure_ascii=False)), handoff

            hint_all = [
                mcp_pipeline._truncation_hint(svc.settings, "rows", None, None),
                mcp_pipeline._truncation_hint(svc.settings, "bytes", {"user": "x"}, None),
            ]
            for h in hint_all:
                assert h and not CJK.search(h), h

        with using_locale("zh-CN"):
            zh_handoff = await mcp_pipeline._maybe_issue_export(
                svc, principal, prepared, "127.0.0.1", "SELECT * FROM shop.users"
            )
            assert zh_handoff["notice"] == mcp_pipeline.HANDOFF_NOTICE

        # /api/exchange default follows mcp_language; explicit Accept-Language / ?lang wins
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/api/exchange", json={})
            assert r.status_code == 401
            assert not CJK.search(r.json()["error"]["message"]), r.text
            assert "gw_admin_lang" not in r.headers.get("set-cookie", "")

            r_zh = await c.post("/api/exchange", json={}, headers={"accept-language": "zh-CN"})
            assert "缺少" in r_zh.json()["error"]["message"]

            r_q = await c.post("/api/exchange?lang=en", json={}, headers={"accept-language": "zh-CN"})
            assert r_q.json()["error"]["message"] == "Missing bearer token"
    finally:
        await cm.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_mcp_chinese_default_unchanged_for_key_errors(tmp_path, unused_tcp_port):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    cm, app, token, _ = await _build_seeded_app(tmp_path, mcp_language="zh", export_port=unused_tcp_port)
    try:
        async with streamablehttp_client(
            "http://test/mcp/", headers={"Authorization": f"Bearer {token}"},
            httpx_client_factory=_mcp_asgi_factory(app),
        ) as (rd, wr, _):
            async with ClientSession(rd, wr) as s:
                await s.initialize()
                r = await s.call_tool("execute_sql", {"datasource": "demo", "sql": "DROP TABLE users"})
                assert "禁止执行 DDL 语句（CREATE/ALTER/DROP/TRUNCATE/RENAME）" in r.content[0].text
    finally:
        await cm.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_admin_english_pages_and_invalid_posts_have_no_cjk_leak(tmp_path, unused_tcp_port):
    import httpx

    from app.query import pipeline as qp
    from app.i18n import using_locale

    cm, app, token, ds_id = await _build_seeded_app(tmp_path, mcp_language="en", export_port=unused_tcp_port)
    try:
        svc = app.state.services
        principal = await svc.tokens.authenticate(token)
        # Real denial through prepare_read under English locale -> audit row stores English error_message
        with using_locale("en"):
            with pytest.raises(qp.GatewayError):
                await qp.prepare_read(
                    services=svc, principal=principal, client_ip="127.0.0.1",
                    datasource_name="demo", sql="DROP TABLE users", channel="mcp",
                )
        rows = await svc.audit.recent(10)
        denied = [r for r in rows if r.status == "denied"]
        assert denied, "expected a denial audit row"
        assert all(not CJK.search(r.error_message or "") for r in denied)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
            follow_redirects=False, headers={"accept-language": "en"},
        ) as client:
            await client.post("/admin/login", data={"username": "admin", "password": "admin-test-123"})
            client.cookies.set("gw_admin_lang", "en")

            pages = [
                "/admin", "/admin/datasources", "/admin/datasources/new",
                f"/admin/datasources/{ds_id}/edit", f"/admin/datasources/{ds_id}/policy",
                "/admin/tokens", "/admin/credentials", "/admin/credentials/new",
                "/admin/short-credentials", "/admin/audit", "/admin/reports",
                "/admin/reports/1", "/admin/settings", "/admin/admins",
            ] + [f"/admin/audit/{r.request_id}" for r in denied]
            for p in pages:
                r = await client.get(p)
                assert r.status_code == 200, (p, r.status_code)
                body = r.text.replace('lang="zh-CN">中文</a>', "")
                assert not CJK.search(body), (p, CJK.search(body).group(0), body[max(0, CJK.search(body).start() - 40):CJK.search(body).end() + 40])

            def csrf_of(html: str) -> str:
                m = re.search(r'name="_csrf" value="([^"]+)"', html)
                assert m, "missing csrf token"
                return m.group(1)

            ds_csrf = csrf_of((await client.get("/admin/datasources/new")).text)
            settings_csrf = csrf_of((await client.get("/admin/settings")).text)
            admins_csrf = csrf_of((await client.get("/admin/admins")).text)

            bad_posts = [
                ("/admin/datasources/new", {"_csrf": ds_csrf, "name": "", "host": "h", "port": "3306", "username": "u", "password": "p", "default_database": "shop", "tls_mode": "bad"}),
                ("/admin/datasources/new", {"_csrf": ds_csrf, "name": "t2", "host": "h", "port": "3306", "username": "u", "password": "p", "default_database": "shop", "tls_mode": "require", "tls_ca": "bad"}),
                ("/admin/settings/password", {"_csrf": settings_csrf, "old_password": "bad", "new_password": "x", "confirm_password": "y"}),
                ("/admin/settings/retention", {"_csrf": settings_csrf, "retention_days": "0"}),
                ("/admin/settings/allowlist", {"_csrf": settings_csrf, "mysql_export_allow_cidrs": "bad-ip", "mcp_allow_cidrs": "bad"}),
                ("/admin/settings/ai-report", {"_csrf": settings_csrf, "ai_report_enabled": "1", "ai_report_cron": "99 99 * * *", "ai_report_lookback_hours": "24", "ai_report_base_url": "https://x", "ai_report_model": "m"}),
                ("/admin/admins/new", {"_csrf": admins_csrf, "username": "", "password": "x", "confirm_password": "y", "role": "bogus"}),
            ]
            for url, data in bad_posts:
                r = await client.post(url, data=data)
                assert r.status_code == 400, (url, r.status_code)
                body = r.text.replace('lang="zh-CN">中文</a>', "")
                assert not CJK.search(body), (url, body[max(0, CJK.search(body).start() - 60):CJK.search(body).end() + 60])
    finally:
        await cm.__aexit__(None, None, None)


def test_translate_health_error_covers_cached_states_in_viewer_locale():
    from app.i18n import translate_health_error, using_locale

    cases = [
        "健康检查执行失败",
        "数据源连接失败",
        "连接失败（错误码 2003），请检查地址、账号与网络",
        "连接失败，请检查地址、账号与网络",
        "读取库清单失败（错误码 1045），请检查地址、账号与网络",
        "上游未建立 TLS 加密会话：服务端可能不支持 SSL，或证书握手失败；已按 TLS 模式拒绝明文连接",
    ]
    with using_locale("en"):
        for c in cases:
            out = translate_health_error(c)
            assert out and not CJK.search(out), (c, out)
        assert translate_health_error("连接失败（错误码 2003），请检查地址、账号与网络") == (
            "Connection failed (error code 2003); check the host, credentials, and network"
        )
    with using_locale("zh-CN"):
        for c in cases:
            assert translate_health_error(c) == c
