"""Two independent browser contexts against the real ASGI app and a new SQLite file."""

import asyncio
import base64
import os
from pathlib import Path
import socket

import pytest
import uvicorn

from app.clock import utcnow
from app.config import Settings
from app.db.models import DataSource
from app.main import create_app


@pytest.fixture
async def site(tmp_path):
    app = create_app(
        Settings(
            _env_file=None,
            master_key=base64.b64encode(b"s" * 32).decode(),
            db_host=None,
            db_url=None,
            db_path=str(tmp_path / "portal.db"),
            admin_user="root",
            admin_password="synthetic-admin-123",
            admin_mfa_mode="off",
            mysql_export_enabled=False,
            datasource_health_interval_seconds=0,
            cookie_secure=False,
            log_level="WARNING",
        )
    )
    assert app.state.settings.management_backend == "sqlite"
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(20):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Server failed to start")
                    await asyncio.sleep(0.05)
            async with app.state.services.session_factory.begin() as db:
                now = utcnow()
                db.add(
                    DataSource(
                        name="internal-sales",
                        host="127.0.0.1",
                        port=1,
                        username="synthetic",
                        password_cipher="unused",
                        default_database="private_db",
                        remark="internal-note",
                        enabled=1,
                        is_read_only=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


async def snapshot(page, name):
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if out := os.environ.get("ACCESS_SCREENSHOTS"):
        await page.screenshot(path=Path(out) / f"{name}.png", full_page=True)


async def sign_in(page, name, password):
    await page.locator("[name=username]").fill(name)
    await page.locator("[name=password]").fill(password)
    await page.locator('form[action$="/login"] button').click()


async def test_access_live(site):
    playwright = pytest.importorskip("playwright.async_api")
    async with playwright.async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH")
        )
        admin = await browser.new_page(
            locale="zh-CN", viewport={"width": 1280, "height": 900}
        )
        user = await browser.new_page(
            locale="zh-CN", viewport={"width": 390, "height": 844}
        )
        for page in (admin, user):
            page.set_default_timeout(7000)
            await page.goto(site + "/")
        await sign_in(admin, "root", "synthetic-admin-123")
        await admin.locator('a[href="/admin/access"]').click()
        await admin.locator("#catalog summary").first.click()
        await admin.locator("[name=title]").fill("销售分析")
        await admin.locator("[name=summary]").fill(
            "供季度销售与订单统计使用，不包含客户联系方式。"
        )
        await admin.locator("[name=scope_lines]").fill(
            "订单统计 | private_db | orders | id, amount\n发货分析 | private_db | shipments | id"
        )
        await admin.locator("[name=enabled]").check()
        await admin.locator("#catalog button").click()
        await admin.locator("#users [name=username]").fill("chen.sales")
        await admin.locator("#users .inline-create button").click()
        temporary = await admin.locator(".secret pre").inner_text()
        await user.locator('a[href="/portal/login"]').click()
        await sign_in(user, "chen.sales", temporary)
        await user.locator("[name=old_password]").fill(temporary)
        password = "changed-synthetic-123"
        for field in ["new_password", "confirm_password"]:
            await user.locator(f"[name={field}]").fill(password)
        await user.locator('form[action="/portal/password"] button').click()
        await sign_in(user, "chen.sales", password)
        await user.locator(".source summary").first.click()
        assert "private_db" not in await user.content()
        await user.get_by_label("订单统计").check()
        await user.locator("[name=purpose]").fill("核对季度销售报表中的订单数量")
        await snapshot(user, "request-mobile")
        await user.locator(".request-form button").click()
        await user.locator(".status").first.wait_for()
        await admin.goto(site + "/admin/access")
        assert "shipments" not in await admin.locator("#pending").inner_text()
        assert (
            await admin.locator("#pending [name=scope_lines]").input_value()
            == "private_db | orders | amount, id"
        )
        await admin.locator("[name=reason]").fill("仅用于核对季度订单数量")
        await admin.locator("#pending [name=scope_lines]").fill(
            "private_db | orders | id"
        )
        await admin.locator("#pending [name=days]").fill("3")
        await snapshot(admin, "review-desktop")
        await admin.locator("[value=approve]").click()
        await user.reload()
        await user.locator('form[action="/portal/token/issue"] button').click()
        await user.locator(".secret").wait_for()
        await user.locator('nav a[lang="en"]').click()
        await user.wait_for_url(site + "/portal?lang=en")
        assert not await user.locator(".secret").count()
        assert "private_db" not in await user.content()
        await user.locator('nav a[lang="zh-CN"]').click()
        assert "获批 3 天" in await user.locator("main").inner_text()
        await snapshot(user, "granted-mobile")
        await user.locator('form[action="/portal/token/revoke"] button').click()
        await user.locator('form[action="/portal/token/issue"] button').click()
        await user.locator(".secret").wait_for()
        await user.goto(site + "/portal")
        await admin.locator("#grants button").click()
        await user.reload()
        await user.get_by_text("已撤销", exact=True).wait_for()
        await user.locator('form[action="/portal/logout"] button').click()
        await user.wait_for_url(site + "/portal/login")
        await browser.close()
