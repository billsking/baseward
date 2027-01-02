"""One-click demo bootstrap secrets persistence and demo configuration sanity."""

from __future__ import annotations

import base64
import importlib.util
import os
from pathlib import Path

import pytest

from app.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP_PATH = PROJECT_ROOT / "scripts" / "demo_bootstrap.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("demo_bootstrap", BOOTSTRAP_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_secrets_persist_across_restarts(tmp_path) -> None:
    mod = _load_module()
    path = tmp_path / "data" / "demo-secrets.env"

    first = mod.load_or_create_secrets(path)
    raw_key = base64.b64decode(first["GATEWAY_MASTER_KEY"], validate=True)
    assert len(raw_key) == 32
    assert len(first["GATEWAY_ADMIN_PASSWORD"]) >= 16

    second = mod.load_or_create_secrets(path)
    assert second == first, "restart must never rotate master key or admin password"

    mod.save_demo_token(path, "gw_demo_plaintext_token_value_123456")
    third = mod.load_or_create_secrets(path)
    assert third["GATEWAY_MASTER_KEY"] == first["GATEWAY_MASTER_KEY"]
    assert third["GATEWAY_DEMO_TOKEN"] == "gw_demo_plaintext_token_value_123456"

    if os.name != "nt":
        assert (path.stat().st_mode & 0o777) == 0o600


def test_demo_partial_secrets_file_keeps_existing_master_key(tmp_path) -> None:
    mod = _load_module()
    path = tmp_path / "demo-secrets.env"
    path.write_text("GATEWAY_MASTER_KEY=custom-existing-master-key\n", encoding="utf-8")
    values = mod.load_or_create_secrets(path)
    assert values["GATEWAY_MASTER_KEY"] == "custom-existing-master-key"
    assert values["GATEWAY_ADMIN_PASSWORD"]


@pytest.mark.parametrize("blocked_attempts", [2, 5])
def test_demo_atomic_replace_handles_windows_locks(tmp_path, monkeypatch, blocked_attempts):
    mod = _load_module()
    path = tmp_path / "demo-secrets.env"
    previous = "GATEWAY_MASTER_KEY=existing-key\n"
    path.write_text(previous, encoding="utf-8")
    replace = os.replace
    attempts = []

    def locked(src, dst):
        assert path.read_text(encoding="utf-8") == previous
        attempts.append(src)
        if len(attempts) <= blocked_attempts:
            exc = PermissionError("file in use")
            exc.winerror = 5 if len(attempts) % 2 else 32
            raise exc
        replace(src, dst)

    monkeypatch.setattr(mod.os, "replace", locked)
    if blocked_attempts == 5:
        with pytest.raises(PermissionError):
            mod.load_or_create_secrets(path)
        assert len(attempts) == 5
        assert path.read_text(encoding="utf-8") == previous
    else:
        saved = mod.load_or_create_secrets(path)
        assert saved["GATEWAY_MASTER_KEY"] == "existing-key"
        assert saved["GATEWAY_ADMIN_PASSWORD"]
        assert mod.load_or_create_secrets(path) == saved
        assert 3 <= len(attempts) <= 5
    assert list(tmp_path.iterdir()) == [path]


def test_demo_banner_contains_access_info() -> None:
    mod = _load_module()
    banner = mod.build_banner(
        public_url="http://127.0.0.1:8080/",
        admin_user="admin",
    )
    assert "http://127.0.0.1:8080/admin" in banner
    assert "demo_payment.py" in banner
    assert "demo-secrets.env" not in banner
    assert "demo_shop.customers" in banner


def test_demo_settings_and_compose_are_consistent(monkeypatch) -> None:
    monkeypatch.delenv("GATEWAY_DB_URL", raising=False)
    settings = Settings(
        _env_file=None,
        master_key=base64.b64encode(b"k" * 32).decode("ascii"),
        db_url=None,
        db_host="demo-db",
        db_port=3306,
        db_name="db_gateway",
        db_user="dbgw",
        db_password="dbgw-demo-local-pw",
        admin_user="admin",
        admin_password="generated-admin-pass",
        mysql_export_enabled=True,
        mysql_export_allow_cidrs="127.0.0.0/8,172.16.0.0/12",
        mysql_export_advertise_host="127.0.0.1",
        mysql_export_advertise_port=13307,
    )
    assert settings.management_backend == "mysql"
    assert settings.mysql_export_enabled is True

    compose = (PROJECT_ROOT / "docker-compose.demo.yml").read_text(encoding="utf-8")
    assert "name: baseward-demo" in compose
    assert "scripts/demo_init.sql" in compose
    assert "--init-file=/etc/baseward/payment.sql" in compose
    assert "demo_payment.sql:/etc/baseward/payment.sql:ro" in compose
    assert "scripts/demo_bootstrap.py" in compose
    # Demo MySQL must not be published to the host network.
    assert "3306:3306" not in compose

    init_sql = (PROJECT_ROOT / "scripts" / "demo_init.sql").read_text(encoding="utf-8")
    assert "GRANT SELECT, SHOW VIEW ON demo_shop.* TO 'demo_reader'@'%'" in init_sql
    assert "ON demo_shop.* TO 'demo_reader'@'%'" in init_sql
