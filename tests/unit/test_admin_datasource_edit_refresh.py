"""Edit-page database-list refresh: probe with the form's unsaved connection parameters (SQLite, no MySQL)."""

from __future__ import annotations

import base64
import re

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.clock import utcnow
from app.config import Settings
from app.datasources import databases as databases_module
from app.db.models import DataSource
from app.errors import DataSourceConnectionError
from app.main import create_app
from app.security.crypto import encrypt_secret

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")
PASSWORD = "stored-secret"


@pytest.fixture
def settings(monkeypatch, tmp_path) -> Settings:
    for key in (
        "GATEWAY_DB_URL",
        "GATEWAY_DB_HOST",
        "GATEWAY_DB_USER",
        "GATEWAY_DB_PASSWORD",
        "GATEWAY_DB_PATH",
        "GATEWAY_DATASOURCE_HEALTH_INTERVAL_SECONDS",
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
async def env(settings, monkeypatch):
    probed: list = []

    async def fake_list_upstream(datasource, *, master_key=None):
        probed.append((datasource, master_key))
        if int(datasource.port) != 3306:
            raise DataSourceConnectionError("读取库清单失败，请检查地址、账号与网络")
        return ["demo"]

    monkeypatch.setattr(databases_module, "list_upstream_databases", fake_list_upstream)

    app = create_app(settings)
    async with LifespanManager(app):
        services = app.state.services
        async with services.session_factory() as session:
            row = DataSource(
                name="broken-ds",
                host="old-host",
                port=1,
                username="old-user",
                password_cipher=encrypt_secret(PASSWORD, settings.master_key_bytes),
                default_database="demo",
                is_read_only=1,
                enabled=0,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            session.add(row)
            await session.commit()
            datasource_id = row.id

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
            yield client, csrf, datasource_id, probed


async def test_saved_refresh_still_uses_the_saved_row(env) -> None:
    client, csrf, datasource_id, probed = env
    response = await client.post(
        f"/admin/datasources/{datasource_id}/databases/refresh", data={"_csrf": csrf}
    )
    assert response.status_code == 502
    assert probed[-1][0].port == 1
    assert probed[-1][1] == base64.b64decode(MASTER_KEY)


async def test_edit_refresh_uses_form_values_and_keeps_stored_password(env) -> None:
    client, csrf, datasource_id, probed = env
    response = await client.post(
        f"/admin/datasources/{datasource_id}/databases/refresh",
        data={
            "_csrf": csrf,
            "host": "new-host",
            "port": "3306",
            "username": "new-user",
            "password": "",
            "default_database": "demo",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["databases"] == ["demo"]
    target = probed[-1][0]
    assert (target.host, target.port, target.username) == ("new-host", 3306, "new-user")
    assert target.password == PASSWORD
    assert target.default_database == ""

    explicit = await client.post(
        f"/admin/datasources/{datasource_id}/databases/refresh",
        data={
            "_csrf": csrf,
            "host": "new-host",
            "port": "3306",
            "username": "new-user",
            "password": "typed-password",
        },
    )
    assert explicit.status_code == 200, explicit.text
    assert probed[-1][0].password == "typed-password"


async def test_edit_refresh_rejects_incomplete_connection_fields(env) -> None:
    client, csrf, datasource_id, _probed = env
    response = await client.post(
        f"/admin/datasources/{datasource_id}/databases/refresh",
        data={"_csrf": csrf, "host": "new-host", "port": "abc", "username": "new-user"},
    )
    assert response.status_code == 400
    assert "连接参数" in response.text


async def test_database_remarks_round_trip_and_confirmation(env, monkeypatch) -> None:
    client, csrf, datasource_id, _ = env

    async def connected(*args, **kwargs):
        return 1

    monkeypatch.setattr("app.datasources.service.test_connection", connected)
    url = f"/admin/datasources/{datasource_id}/edit"
    form = {
        "_csrf": csrf, "name": "broken-ds", "host": "localhost", "port": "3306",
        "username": "reader", "default_database": "demo", "databases": ["demo", "archive"],
    }
    remarks = '{"demo":"orders <script>bad()</script>","archive":"archive-history-note"}'
    saved = await client.post(url, data={**form, "database_remarks": remarks})
    assert saved.status_code == 302, saved.text
    assert (await client.post(url, data=form)).status_code == 302
    page = await client.get(url)
    assert "orders" in page.text and "archive-history-note" in page.text
    assert "<script>bad()</script>" not in page.text

    for invalid in (
        '[1]', '{', '{"demo":42}', '{"other":"note"}', '{"demo":"' + 'x' * 257 + '"}',
        '{"demo":"old","demo":"overwrite"}', r'{"demo":"\ud800"}', r'{"demo":"one\ntwo"}',
        r'{"demo":"nul\u0000value"}',
    ):
        rejected = await client.post(url, data={**form, "database_remarks": invalid})
        assert rejected.status_code == 400
    assert "orders" in (await client.get(url)).text
    repeated = await client.post(url, data={**form, "database_remarks": [remarks, '{"demo":""}']})
    assert repeated.status_code == 400
    assert "orders" in (await client.get(url)).text

    narrowed = {**form, "databases": ["demo"], "database_remarks": '{"demo":"new-note"}'}
    preview = await client.post(url, data=narrowed)
    assert preview.status_code == 400
    assert "new-note" in preview.text and "archive" in preview.text
    assert "archive-history-note" in (await client.get(url)).text
    assert 'name="confirm_removed" value="archive"' in preview.text
    for stale in ({}, {"confirm_removed": "other"}, {"confirm_removed": ["archive", "other"]}):
        retry = await client.post(url, data={**narrowed, "confirm": "1", **stale})
        assert retry.status_code == 400
        assert "new-note" in retry.text and "archive-history-note" in (await client.get(url)).text
    confirmed = {**narrowed, "confirm": "1", "confirm_removed": "archive"}
    assert (await client.post(url, data=confirmed)).status_code == 302
    page = await client.get(url)
    assert "new-note" in page.text and "archive-history-note" not in page.text
    cleared = await client.post(url, data={**narrowed, "database_remarks": '{"demo":""}'})
    assert cleared.status_code == 302
    assert "new-note" not in (await client.get(url)).text
