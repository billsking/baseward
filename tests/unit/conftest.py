"""Shared unit test fixtures."""

import pytest
from sqlalchemy import event


@pytest.fixture
def create_sqlite_app():
    """Catch connections left open by a test, even when Python defers finalization."""
    from app.main import create_app

    connections = set()

    def create(settings):
        assert settings.management_backend == "sqlite"
        app = create_app(settings)
        engine = app.state.services.engine.sync_engine

        @event.listens_for(engine, "connect")
        def opened(connection, _record):
            connections.add(connection)

        @event.listens_for(engine, "close")
        def closed(connection, _record):
            connections.discard(connection)

        return app

    yield create
    assert not connections, f"{len(connections)} SQLite connection(s) still open after test"
