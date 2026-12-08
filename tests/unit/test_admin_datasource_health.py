"""Admin console: datasource health-check interval setting and the health column (SQLite, no MySQL)."""

from __future__ import annotations

import base64
import re

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from app.config import Settings
from app.datasources.health import HEALTH_INTERVAL_SETTING_KEY
from app.db.models import AuditLog
from app.main import create_app

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")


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


async def test_settings_page_shows_default_interval(env) -> None:
    client, _, _ = env
    page = await client.get("/admin/settings")
    assert page.status_code == 200
    assert 'name="health_interval_seconds"' in page.text
    assert 'value="60"' in page.text


async def test_save_interval_takes_effect_and_is_audited(env) -> None:
    client, csrf, services = env
    response = await client.post(
        "/admin/settings/datasource-health",
        data={"_csrf": csrf, "health_interval_seconds": "120"},
    )
    assert response.status_code == 302
    assert "msg=health_saved" in response.headers["location"]
    assert await services.datasources.get_health_interval_seconds() == 120

    async with services.session_factory() as session:
        rows = (
            await session.scalars(
                select(AuditLog).where(AuditLog.event_type == "setting_change")
            )
        ).all()
    assert len(rows) == 1
    assert rows[0].tool == HEALTH_INTERVAL_SETTING_KEY
    assert rows[0].deny_reason == "60 ⇒ 120"


@pytest.mark.parametrize("value", ["5", "-1", "", "abc", "86401"])
async def test_invalid_interval_rejected(env, value: str) -> None:
    client, csrf, services = env
    response = await client.post(
        "/admin/settings/datasource-health",
        data={"_csrf": csrf, "health_interval_seconds": value},
    )
    assert response.status_code == 400
    assert await services.datasources.get_health_interval_seconds() == 60


async def test_datasources_page_loads_with_health_context(env) -> None:
    client, _, _ = env
    page = await client.get("/admin/datasources")
    assert page.status_code == 200


def test_datasource_list_renders_health_column() -> None:
    from types import SimpleNamespace

    from starlette.requests import Request

    from app.admin.rendering import render
    from app.clock import utcnow
    from app.datasources.health import HealthState

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/admin/datasources",
            "headers": [],
            "query_string": b"",
        }
    )
    ds = SimpleNamespace(
        id=1,
        name="demo",
        host="10.0.0.9",
        port=3306,
        default_database="demo",
        is_read_only=1,
        enabled=1,
        remark=None,
    )
    healthy = SimpleNamespace(
        id=2,
        name="healthy-ds",
        host="10.0.0.10",
        port=3306,
        default_database="demo",
        is_read_only=1,
        enabled=1,
        remark=None,
    )
    unchecked = SimpleNamespace(
        id=3,
        name="unchecked-ds",
        host="10.0.0.11",
        port=3306,
        default_database="demo",
        is_read_only=1,
        enabled=1,
        remark=None,
    )
    response = render(
        request,
        "datasources.html",
        {
            "session": SimpleNamespace(username="admin", csrf="c"),
            "rows": [ds, healthy, unchecked],
            "health": {
                1: HealthState("unhealthy", utcnow(), 5, "数据源连接失败"),
                2: HealthState("healthy", utcnow(), 5, None),
            },
        },
    )
    body = response.body.decode()
    assert "健康" in body
    assert "health-bad" in body
    assert "health-ok" in body
    assert "health-unknown" in body
    assert "数据源连接失败" in body
    assert "10.0.0.9" not in body