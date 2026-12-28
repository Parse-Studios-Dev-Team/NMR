"""SQLAlchemy engine and request-scoped connection."""

import logging
import re
import time
from collections.abc import Callable, Generator
from typing import TypeVar

from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine

from app.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

_engine: Engine | None = None

STARTUP_DB_CONNECT_TRIES = 5
_DB_URL_PASSWORD = re.compile(r"(://[^/\s:@]+:)([^@/\s]+)@")
_DB_KEYWORD_PASSWORD = re.compile(r"(?i)(\bpassword\s*=\s*)(\S+)")


def _redact_db_url_password(message: str) -> str:
    redacted = _DB_URL_PASSWORD.sub(r"\1***@", message)
    return _DB_KEYWORD_PASSWORD.sub(r"\1***", redacted)


def retry_startup_connect(operation: Callable[[], T]) -> T:
    """Retry a startup connect or migration: 5 tries, backoff 1, 2, 4, 8 seconds.

    Each failed attempt is logged with the database URL password removed.
    The last failure is raised.
    """
    for attempt in range(1, STARTUP_DB_CONNECT_TRIES + 1):
        try:
            return operation()
        except Exception as exc:
            logger.warning(
                "startup database connect failed (attempt %s of %s): %s",
                attempt,
                STARTUP_DB_CONNECT_TRIES,
                _redact_db_url_password(str(exc)),
            )
            if attempt == STARTUP_DB_CONNECT_TRIES:
                raise
            time.sleep(2 ** (attempt - 1))


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(
            get_settings().database_url,
            connect_args={"application_name": APP_NAME},
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _engine


APP_NAME = "nmr-backend"
MIGRATION_APP_NAME = "nmr-migrate"


def create_migration_engine() -> Engine:
    """Owner/superuser engine used only to apply schema at startup."""
    return create_engine(
        get_settings().migration_database_url,
        connect_args={"application_name": MIGRATION_APP_NAME},
        pool_pre_ping=True,
        pool_recycle=1800,
    )


def get_db() -> Generator[Connection, None, None]:
    engine = get_engine()
    with engine.connect() as connection:
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise


def reset_engine() -> None:
    global _engine
    if _engine is not None:
        _engine.dispose()
        _engine = None
