"""Initial admin seeding must reject the template placeholder password."""

from types import SimpleNamespace

import pytest

from app.db.schema import seed_admin
from app.errors import ConfigError


class _EmptySession:
    async def scalar(self, _stmt):
        return 0

    def add(self, _row) -> None:
        raise AssertionError("no row may be written")

    async def commit(self) -> None:
        raise AssertionError("no commit may happen")


async def test_placeholder_admin_password_is_rejected():
    settings = SimpleNamespace(admin_user="admin", admin_password="change-this-password")
    with pytest.raises(ConfigError):
        await seed_admin(_EmptySession(), settings)