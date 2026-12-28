"""Startup database connect retries transient failures with a short backoff."""

import asyncio
import logging
import secrets
from unittest.mock import MagicMock

import pytest

from app.database import (
    create_migration_engine,
    get_engine,
    reset_engine,
    retry_startup_connect,
)
from app.main import lifespan

_SECRET = "postgresql://nmr_app:super-secret@db:5432/nmr_v2"


def test_startup_connect_succeeds_after_transient_failures(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("app.database.time.sleep", lambda seconds: sleeps.append(seconds))
    attempts = {"n": 0}

    def connect() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise ConnectionError(f"connection refused {_SECRET}")
        return "ready"

    with caplog.at_level(logging.WARNING):
        assert retry_startup_connect(connect) == "ready"

    assert attempts["n"] == 3
    assert sleeps == [1, 2]
    assert "super-secret" not in caplog.text
    assert "attempt 1 of 5" in caplog.text
    assert "attempt 2 of 5" in caplog.text


def test_startup_connect_gives_up_after_five_tries(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("app.database.time.sleep", lambda seconds: sleeps.append(seconds))
    attempts = {"n": 0}

    def connect() -> str:
        attempts["n"] += 1
        raise ConnectionError(f"connection refused {_SECRET}")

    with caplog.at_level(logging.WARNING), pytest.raises(ConnectionError):
        retry_startup_connect(connect)

    assert attempts["n"] == 5
    assert sleeps == [1, 2, 4, 8]
    assert "super-secret" not in caplog.text
    for attempt in range(1, 6):
        assert f"attempt {attempt} of 5" in caplog.text


def test_engines_pre_ping_and_recycle_pooled_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("DATABASE_URL", "postgresql://nmr_app:s3cret@127.0.0.1:5432/nmr_v2")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    seen: list[dict] = []

    def spy(url, *args, **kwargs):
        seen.append(kwargs)
        return MagicMock()

    monkeypatch.setattr("app.database.create_engine", spy)
    reset_engine()
    try:
        get_engine()
        create_migration_engine()
    finally:
        reset_engine()

    assert len(seen) == 2
    for kwargs in seen:
        assert kwargs["pool_pre_ping"] is True
        assert kwargs["pool_recycle"] == 1800


def test_lifespan_retries_migration_until_schema_applies(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("app.database.time.sleep", lambda seconds: sleeps.append(seconds))
    attempts = {"n": 0}

    def flaky(_engine: object) -> None:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise ConnectionError(f"connection refused {_SECRET}")

    monkeypatch.setattr("app.main.create_migration_engine", lambda: MagicMock())
    monkeypatch.setattr("app.main.apply_schema", flaky)
    monkeypatch.setattr("app.main.disable_published_bootstrap_admin", lambda _engine: None)
    monkeypatch.setattr("app.main.ensure_bootstrap_owner_agent", lambda _engine: None)
    monkeypatch.setattr("app.main.refuse_published_admin_on_lan", lambda _engine: None)

    async def run() -> None:
        async with lifespan(MagicMock()):
            return None

    asyncio.run(run())
    assert attempts["n"] == 3
    assert sleeps == [1, 2]
