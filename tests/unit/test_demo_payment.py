"""Payment demo invariants, independent of Docker and external databases."""

from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import AsyncMock

from app.config import Settings
from app.db.schema import create_management_engine, create_session_factory
from app.tokens.service import TokenService
from scripts import demo_bootstrap as bootstrap
from scripts import demo_payment as demo


def test_payment_fixture_and_time_boundaries():
    # Execute the same samples and SELECT statements in memory. MySQL-specific
    # CREATE DATABASE, comments and ENGINE options are exercised by Compose.
    sql = (
        Path(bootstrap.__file__)
        .with_name("demo_payment.sql")
        .read_text(encoding="utf-8")
    )
    inserts = [
        line.replace("INSERT IGNORE INTO demo_shop.", "INSERT OR IGNORE INTO ")
        for line in sql.splitlines()
        if line.startswith("INSERT IGNORE")
    ]
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE pay_attempt (
            attempt_id INTEGER PRIMARY KEY, order_no, channel, status, attempted_at, phone, callback_raw
        )""")
        for _ in range(2):
            db.executescript("\n".join(inserts))
        assert db.execute("SELECT COUNT(*) FROM pay_attempt").fetchone() == (9,)
        assert db.execute(demo.COUNTS).fetchone() == (6, 4)
        assert db.execute(demo.pending("10:15")).fetchall() == [("P002",), ("P004",)]
        assert db.execute(demo.pending("10:16")).fetchall() == [("P004",)]
        assert db.execute(demo.DETAIL).fetchall()[-1][4] == "2026-12-15 10:15:00"
        db.execute(
            "UPDATE pay_attempt SET attempted_at='2026-12-15 10:14:59' WHERE attempt_id=9"
        )
        assert db.execute(demo.pending("10:15")).fetchall() == [("P004",)]


async def test_existing_demo_upgrades_once_without_changing_shop_grant(
    tmp_path, monkeypatch
):
    path = tmp_path / "demo-secrets.env"
    initial = bootstrap.load_or_create_secrets(path)
    settings = Settings(
        _env_file=None,
        db_url=None,
        db_host=None,
        db_user=None,
        db_password=None,
        db_path=str(tmp_path / "demo.db"),
        master_key=initial["GATEWAY_MASTER_KEY"],
        admin_user="admin",
        admin_password=initial["GATEWAY_ADMIN_PASSWORD"],
    )
    engine = create_management_engine(settings)
    monkeypatch.setattr(bootstrap, "_wait_for_business_db", AsyncMock())
    try:
        with monkeypatch.context() as patch:
            patch.setattr(bootstrap, "PAYMENT_ROLES", {})
            await bootstrap.prepare_demo_data(settings, engine, path, initial)
        before = bootstrap.load_or_create_secrets(path)
        assert set(before) == {*initial, "GATEWAY_DEMO_TOKEN"}
        await bootstrap.prepare_demo_data(settings, engine, path, before)
        after = bootstrap.load_or_create_secrets(path)
        assert before.items() <= after.items()
        service = TokenService(create_session_factory(engine))
        agent = await service.authenticate(after["GATEWAY_DEMO_TOKEN"])
        (ds_id,) = agent.scope.datasources
        assert agent.scope.allows_table(ds_id, "demo_shop", "customers")
        assert agent.scope.allows_table(ds_id, "demo_shop", "orders")
        for role, expected in {
            "pay-oncall": {"order_no", "channel", "status", "attempted_at"},
            "pay-support": {"order_no", "phone"},
        }.items():
            principal = await service.authenticate(
                after[bootstrap.PAYMENT_ROLES[role][0]]
            )
            assert principal.user_name == role
            scope = principal.scope
            assert scope.allowed_columns(ds_id, "demo_shop", "pay_attempt") == expected
            assert not scope.allows_table(ds_id, "demo_shop", "customers")
            assert not scope.allows_database(ds_id, "other")
            assert not scope.allows_datasource(ds_id + 1)
            assert not principal.allow_unmasked_export
        await service.disable(principal.token_id)
        await bootstrap.prepare_demo_data(settings, engine, path, after)
        assert bootstrap.load_or_create_secrets(path) == after
        assert await service.authenticate(after["GATEWAY_DEMO_SUPPORT_TOKEN"]) is None
    finally:
        await engine.dispose()


async def test_replay_without_role_fails_without_leaking_values(capsys):
    assert await demo.replay({"GATEWAY_DEMO_TOKEN": "secret-sentinel"}, "en") == 1
    out, err = capsys.readouterr()
    assert "pay-oncall" in err
    assert "secret-sentinel" not in out + err
