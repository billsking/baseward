"""Admin temporary export credentials: auth, CSRF, one-time plaintext, scope filtering, and revocation."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.clock import utcnow
from app.credentials.service import STATUS_REVOKED
from app.tokens.scope import TokenScope
from tests.integration.conftest import (
    admin_login,
    create_datasource,
    extra_database,
)

pytestmark = pytest.mark.integration

PASSWORD_RE = re.compile(r'id="credential-password">([^<]+)</code>')


async def _ids(env) -> tuple[int, int]:
    datasource = await env.services.datasources.get_by_name(env.ds_name)
    assert datasource is not None
    token = (await env.services.tokens.list_all())[0]
    return token.id, datasource.id


async def _credential_count(env) -> int:
    async with env.services.session_factory() as session:
        return int(
            await session.scalar(text("SELECT COUNT(*) FROM export_credential"))
        )


async def _issued(env, response):
    """Follow the PRG redirect to the one-time credential page."""
    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/admin/credentials/issued"
    page = await env.client.get(response.headers["location"])
    assert page.status_code == 200
    return page


async def test_credentials_require_admin(env):
    page = await env.client.get("/admin/credentials")
    assert page.status_code == 401
    form = await env.client.get("/admin/credentials/new")
    assert form.status_code == 401


async def test_issue_short_credential_uses_configured_ttl(env):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    before = {row.account_name for row in await env.services.credentials.list_all()}
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "kind": "short",
        },
    )
    await _issued(env, response)
    rows = [
        row
        for row in await env.services.credentials.list_all()
        if row.account_name not in before
    ]
    assert len(rows) == 1
    assert rows[0].kind == "short"
    lifetime = rows[0].expires_at - rows[0].created_at
    expected = env.settings.short_credential_ttl_minutes * 60
    assert abs(lifetime.total_seconds() - expected) < 120


async def test_issue_long_credential_with_custom_username_and_days(env):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "kind": "long",
            "username": "report_reader",
            "ttl_days": "7",
        },
    )
    page = await _issued(env, response)
    assert "report_reader" in page.text
    row = next(
        item
        for item in await env.services.credentials.list_all()
        if item.account_name == "report_reader"
    )
    assert row.kind == "long"
    lifetime = row.expires_at - row.created_at
    assert abs(lifetime.total_seconds() - 7 * 24 * 3600) < 120
    listing = await env.client.get("/admin/credentials")
    assert "长期" in listing.text


async def test_issue_requires_csrf(env):
    await admin_login(env)
    token_id, datasource_id = await _ids(env)
    before = await _credential_count(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
        },
    )
    assert response.status_code == 400
    assert await _credential_count(env) == before


async def test_issue_shows_plaintext_once_and_list_hides_it(env):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)

    form = await env.client.get("/admin/credentials/new")
    assert form.status_code == 200
    assert "导出通道未启用" in form.text
    assert "签发" in form.text
    assert 'name="kind"' in form.text
    assert 'name="username"' in form.text
    assert 'name="ttl_days"' in form.text

    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
        },
    )
    issued = await _issued(env, response)
    assert "凭证已签发" in issued.text
    assert "密码仅本次展示" in issued.text
    match = PASSWORD_RE.search(issued.text)
    assert match is not None, "结果页缺少一次性明文密码"
    password = match.group(1)
    assert len(password) == 32
    assert "mysql -h" in issued.text
    assert "pandas" in issued.text
    assert "SQLAlchemy" in issued.text
    assert "jdbc:mysql://" in issued.text
    # The one-time payload is consumed: reloading the result page no longer shows the password.
    replay = await env.client.get("/admin/credentials/issued")
    assert replay.status_code == 303
    assert replay.headers["location"] == "/admin/credentials"

    rows = await env.services.credentials.list_all()
    account = rows[0].account_name
    listing = await env.client.get("/admin/credentials")
    assert listing.status_code == 200
    assert account in listing.text
    assert password not in listing.text
    assert "credential-password" not in listing.text
    assert "明文" not in listing.text

    async with env.services.session_factory() as session:
        audit_rows = (
            await session.execute(
                text(
                    "SELECT sql_text, error_message FROM audit_log "
                    "WHERE credential_account = :account"
                ),
                {"account": account},
            )
        ).all()
    for sql_text, error_message in audit_rows:
        assert password not in (sql_text or "")
        assert password not in (error_message or "")


async def test_datasource_options_follow_token_scope(env):
    datasource = await env.services.datasources.get_by_name(env.ds_name)
    assert datasource is not None
    await env.services.datasources.create(
        name="testds-bak",
        host=env.db_host,
        port=env.db_port,
        username=env.db_user,
        password=env.db_password,
        default_database=env.biz_db,
        remark="集成测试数据源备份",
    )
    unrestricted_row = (await env.services.tokens.list_all())[0]
    scoped, scoped_row = await env.services.tokens.create(
        "scoped-user",
        TokenScope(datasources=frozenset({datasource.id})),
    )
    assert scoped
    _, disabled_row = await env.services.tokens.create("disabled-user")
    await env.services.tokens.disable(disabled_row.id)

    await admin_login(env)
    scoped_page = await env.client.get(
        f"/admin/credentials/new?token_id={scoped_row.id}"
    )
    assert scoped_page.status_code == 200
    assert f'<option value="{datasource.id}"' in scoped_page.text
    assert "testds-bak" not in scoped_page.text
    assert f'<option value="{env.biz_db}"' in scoped_page.text
    assert "disabled-user" not in scoped_page.text

    full_page = await env.client.get(
        f"/admin/credentials/new?token_id={unrestricted_row.id}"
    )
    assert full_page.status_code == 200
    assert "testds-bak" in full_page.text

    missing = await env.client.get("/admin/credentials/new?datasource_id=999999")
    assert missing.status_code == 404


async def test_issue_uses_selected_target_database(env):
    """AC41: both the result-page connection string and the stored row use the target database chosen in the form."""
    async with extra_database(env, "target", [(1, "13900000011")]) as target_db:
        datasource = await create_datasource(
            env, "admin-target", [env.biz_db, target_db], default_database=env.biz_db
        )
        try:
            csrf = await admin_login(env)
            token_id = (await env.services.tokens.list_all())[0].id
            form = await env.client.get(
                f"/admin/credentials/new?token_id={token_id}"
                f"&datasource_id={datasource.id}"
            )
            assert form.status_code == 200
            assert f'<option value="{target_db}"' in form.text

            response = await env.client.post(
                "/admin/credentials/new",
                data={
                    "_csrf": csrf,
                    "token_id": token_id,
                    "datasource_id": datasource.id,
                    "default_database": target_db,
                },
            )
            issued = await _issued(env, response)
            assert f"本凭证的默认落点已固定为库 {target_db}" in issued.text
            assert f"/{target_db}" in issued.text
            assert "mysql -h" in issued.text
            assert f" {target_db}" in issued.text

            row = next(iter(await env.services.credentials.list_all()))
            assert row.default_database == target_db
            assert row.default_database != datasource.default_database
        finally:
            await env.services.datasources.delete(datasource.id)


async def test_issue_rejects_unauthorized_target_database(env):
    """AC44: exposed but not granted to the token -> 400 and nothing persisted."""
    async with extra_database(env, "denied", [(1, "13900000012")]) as denied_db:
        datasource = await create_datasource(
            env, "admin-denied", [env.biz_db, denied_db]
        )
        _, token_row = await env.services.tokens.create(
            "admin-denied",
            TokenScope(
                datasources=frozenset({datasource.id}),
                unrestricted_databases=frozenset({(datasource.id, env.biz_db)}),
            ),
        )
        try:
            csrf = await admin_login(env)
            before = await _credential_count(env)
            response = await env.client.post(
                "/admin/credentials/new",
                data={
                    "_csrf": csrf,
                    "token_id": token_row.id,
                    "datasource_id": datasource.id,
                    "default_database": denied_db,
                },
            )
            assert response.status_code == 400
            assert "目标库不存在或未授权" in response.text
            assert await _credential_count(env) == before
        finally:
            await env.services.datasources.delete(datasource.id)


async def test_issue_without_available_database_blocks_form_and_post(env):
    """E36: with no usable database the dropdown is empty and submission is disabled; the server rejects too."""
    datasource = await create_datasource(env, "admin-empty", [env.biz_db])
    _, token_row = await env.services.tokens.create(
        "admin-empty",
        TokenScope(
            datasources=frozenset({datasource.id}),
            unrestricted_databases=frozenset(),
        ),
    )
    try:
        csrf = await admin_login(env)
        form = await env.client.get(
            f"/admin/credentials/new?token_id={token_row.id}"
            f"&datasource_id={datasource.id}"
        )
        assert form.status_code == 200
        assert "没有可用库" in form.text
        assert "disabled" in form.text

        before = await _credential_count(env)
        response = await env.client.post(
            "/admin/credentials/new",
            data={
                "_csrf": csrf,
                "token_id": token_row.id,
                "datasource_id": datasource.id,
                "default_database": env.biz_db,
            },
        )
        assert response.status_code == 400
        assert "没有可用库" in response.text
        assert await _credential_count(env) == before
    finally:
        await env.services.datasources.delete(datasource.id)


@pytest.mark.parametrize("ttl_days", ["0", "-1", "31", "1000", "abc", ""])
async def test_issue_long_term_invalid_ttl_rejected(env, ttl_days):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    before = await _credential_count(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "kind": "long",
            "username": "period_reader",
            "ttl_days": ttl_days,
        },
    )
    assert response.status_code == 400
    assert "有效期" in response.text
    assert await _credential_count(env) == before


@pytest.mark.parametrize("username", ["", "has space", "a" * 33])
async def test_issue_long_term_invalid_username_rejected(env, username):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    before = await _credential_count(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "kind": "long",
            "username": username,
            "ttl_days": "1",
        },
    )
    assert response.status_code == 400
    assert "用户名" in response.text
    assert await _credential_count(env) == before


async def test_issue_long_term_duplicate_username_rejected(env):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    payload = {
        "_csrf": csrf,
        "token_id": token_id,
        "datasource_id": datasource_id,
        "default_database": env.biz_db,
        "kind": "long",
        "username": "dup_reader",
        "ttl_days": "1",
    }
    first = await env.client.post("/admin/credentials/new", data=payload)
    await _issued(env, first)
    before = await _credential_count(env)
    second = await env.client.post("/admin/credentials/new", data=payload)
    assert second.status_code == 400
    assert "已被使用" in second.text
    assert await _credential_count(env) == before


async def test_issue_datasource_outside_scope_rejected(env):
    allowed_ds = await env.services.datasources.get_by_name(env.ds_name)
    assert allowed_ds is not None
    outside = await env.services.datasources.create(
        name="testds-outside",
        host=env.db_host,
        port=env.db_port,
        username=env.db_user,
        password=env.db_password,
        default_database=env.biz_db,
        remark="范围外数据源",
    )
    _, token_row = await env.services.tokens.create(
        "scoped-issue",
        TokenScope(datasources=frozenset({allowed_ds.id})),
    )

    csrf = await admin_login(env)
    before = await _credential_count(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_row.id,
            "datasource_id": outside.id,
            "default_database": env.biz_db,
        },
    )
    assert response.status_code == 400
    assert "不在该 Token 授权范围内" in response.text
    assert await _credential_count(env) == before

    async with env.services.session_factory() as session:
        denied = (
            await session.execute(
                text(
                    "SELECT deny_reason FROM audit_log "
                    "WHERE event_type='credential_lifecycle' AND status='denied' "
                    "ORDER BY id DESC LIMIT 1"
                )
            )
        ).scalar()
    assert denied == "CREDENTIAL_ISSUE_DENIED"


async def test_issue_binds_form_source_ip(env):
    """The admin specifies the actual consumer IP; the stored value and the result page both show it normalized."""
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "source_ip": "::ffff:172.16.0.9",
        },
    )
    issued = await _issued(env, response)
    assert "172.16.0.9" in issued.text
    row = next(iter(await env.services.credentials.list_all()))
    assert row.source_ip == "172.16.0.9"
    listing = await env.client.get("/admin/credentials")
    assert "172.16.0.9" in listing.text


async def test_issue_defaults_to_request_ip(env):
    """An empty form field binds the requester IP (127.0.0.1 from the in-process ASGI view)."""
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
        },
    )
    await _issued(env, response)
    row = next(iter(await env.services.credentials.list_all()))
    assert row.source_ip == "127.0.0.1"


@pytest.mark.parametrize("source_ip", ["192.0.2.9/32", "not-an-ip"])
async def test_issue_invalid_source_ip_rejected(env, source_ip):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    before = await _credential_count(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "source_ip": source_ip,
        },
    )
    assert response.status_code == 400
    assert "来源 IP 不合法" in response.text
    assert await _credential_count(env) == before


async def _issue_long(env, csrf: str, username: str = "lifecycle_reader", days: str = "7"):
    token_id, datasource_id = await _ids(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "kind": "long",
            "username": username,
            "ttl_days": days,
        },
    )
    await _issued(env, response)
    return next(
        item
        for item in await env.services.credentials.list_all()
        if item.account_name == username
    )


async def _issue_short(env, csrf: str):
    token_id, datasource_id = await _ids(env)
    before = {item.account_name for item in await env.services.credentials.list_all()}
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
        },
    )
    await _issued(env, response)
    return next(
        item
        for item in await env.services.credentials.list_all()
        if item.account_name not in before
    )


async def test_edit_source_ip_updates_long_credential(env):
    csrf = await admin_login(env)
    view = await _issue_long(env, csrf, username="ip_reader")

    form = await env.client.get(f"/admin/credentials/{view.id}/edit")
    assert form.status_code == 200
    assert "ip_reader" in form.text
    assert 'name="source_ip"' in form.text

    response = await env.client.post(
        f"/admin/credentials/{view.id}/source-ip",
        data={
            "_csrf": csrf,
            "source_ip": "::ffff:172.16.0.9, 10.0.0.2\n10.0.0.2",
        },
    )
    assert response.status_code == 302
    assert (
        response.headers["location"]
        == "/admin/credentials?msg=credential_source_ip_updated"
    )
    refreshed = next(
        item for item in await env.services.credentials.list_all() if item.id == view.id
    )
    assert refreshed.source_ip == "172.16.0.9,10.0.0.2"

    listing = await env.client.get(response.headers["location"])
    assert "来源 IP 已更新" in listing.text


async def test_issue_binds_multiple_source_ips(env):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    response = await env.client.post(
        "/admin/credentials/new",
        data={
            "_csrf": csrf,
            "token_id": token_id,
            "datasource_id": datasource_id,
            "default_database": env.biz_db,
            "kind": "long",
            "username": "multi_ip_reader",
            "ttl_days": "3",
            "source_ip": "172.16.0.9\n::ffff:10.1.1.1",
        },
    )
    issued = await _issued(env, response)
    assert "172.16.0.9, 10.1.1.1" in issued.text
    row = next(
        item
        for item in await env.services.credentials.list_all()
        if item.account_name == "multi_ip_reader"
    )
    assert row.source_ip == "172.16.0.9,10.1.1.1"


async def test_edit_source_ip_rejects_invalid_value(env):
    csrf = await admin_login(env)
    view = await _issue_long(env, csrf, username="bad_ip_reader")
    response = await env.client.post(
        f"/admin/credentials/{view.id}/source-ip",
        data={"_csrf": csrf, "source_ip": "not-an-ip"},
    )
    assert response.status_code == 400
    assert "来源 IP 不合法" in response.text
    refreshed = next(
        item for item in await env.services.credentials.list_all() if item.id == view.id
    )
    assert refreshed.source_ip == view.source_ip


async def test_short_credential_has_no_edit_page(env):
    csrf = await admin_login(env)
    view = await _issue_short(env, csrf)
    response = await env.client.get(f"/admin/credentials/{view.id}/edit")
    assert response.status_code == 404
    denied = await env.client.post(
        f"/admin/credentials/{view.id}/renew", data={"_csrf": csrf}
    )
    assert denied.status_code == 302
    assert denied.headers["location"] == "/admin/credentials?msg=credential_renew_denied"


async def test_renew_long_credential_uses_configured_days(env):
    csrf = await admin_login(env)
    view = await _issue_long(env, csrf, username="renew_reader", days="7")

    before = utcnow()
    response = await env.client.post(
        f"/admin/credentials/{view.id}/renew", data={"_csrf": csrf}
    )
    assert response.status_code == 302
    assert response.headers["location"] == "/admin/credentials?msg=credential_renewed"
    refreshed = next(
        item for item in await env.services.credentials.list_all() if item.id == view.id
    )
    assert refreshed.lifetime_days == 7
    assert abs(
        (refreshed.expires_at - (before + timedelta(days=7))).total_seconds()
    ) < 300

    listing = await env.client.get(response.headers["location"])
    assert "凭证已续期" in listing.text

    await env.client.post(f"/admin/credentials/{view.id}/renew", data={"_csrf": csrf})
    again = next(
        item for item in await env.services.credentials.list_all() if item.id == view.id
    )
    assert again.lifetime_days == 7
    assert again.expires_at - again.created_at < timedelta(days=8)


async def test_revoke_updates_status(env):
    csrf = await admin_login(env)
    token_id, datasource_id = await _ids(env)
    account, _ = await env.services.credentials.issue(
        token_id=token_id,
        datasource_id=datasource_id,
        database=env.biz_db,
        admin_username=env.admin_user,
        client_ip="127.0.0.1",
    )
    view = next(
        item for item in await env.services.credentials.list_all() if item.account_name == account
    )
    assert view.status != STATUS_REVOKED

    revoked = await env.client.post(
        f"/admin/credentials/{view.id}/revoke", data={"_csrf": csrf}
    )
    assert revoked.status_code == 302
    assert revoked.headers["location"] == "/admin/credentials?msg=credential_revoked"

    listing = await env.client.get(revoked.headers["location"])
    assert listing.status_code == 200
    assert "凭证已撤销" in listing.text
    assert "已撤销" in listing.text
    refreshed = next(
        item for item in await env.services.credentials.list_all() if item.id == view.id
    )
    assert refreshed.status == STATUS_REVOKED

    again = await env.client.post(
        f"/admin/credentials/{view.id}/revoke", data={"_csrf": csrf}
    )
    assert again.status_code == 302
