"""Prepare the test process before app.main constructs its module-level app."""

import base64
import os


def prepare_test_environment() -> None:
    # Settings reads names case-insensitively, even on Linux. A blank override
    # also masks a developer's .env URL before any SQLite directory is created.
    for key in list(os.environ):
        if key.lower() == "gateway_db_url":
            del os.environ[key]
    os.environ["GATEWAY_DB_URL"] = ""
    os.environ.setdefault(
        "GATEWAY_MASTER_KEY", base64.b64encode(b"k" * 32).decode("ascii")
    )
    os.environ.setdefault("GATEWAY_DB_HOST", "127.0.0.1")
    os.environ.setdefault("GATEWAY_DB_USER", "test")
    os.environ.setdefault("GATEWAY_DB_PASSWORD", "test")
