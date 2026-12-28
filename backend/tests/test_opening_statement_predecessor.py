"""Populated f8c2a1d4e6b3 predecessor upgraded by Alembic and by startup.

Each path runs on its own disposable database cloned from TEST_DATABASE_URL.
The live lab database is never opened.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

from app.migrations.account_opening import UPGRADE_STATEMENTS as OPENING_PAIR_UPGRADE
from app.schema import apply_schema

PREDECESSOR = "f8c2a1d4e6b3"
REVISION = "a1b9c3d7e5f2"
REQUIRED_DB_SUBSTRING = "nmr_v2_test"
DISPOSABLE_PREFIX = "nmr_mig_"

COMPLETE_NAME = "Complete Opening Pair"
EMPTY_NAME = "Empty Opening Pair"
EXISTING_NAME = "Existing Opening Statement"
SAME_DAY_NAME = "Same Day Bank Statement"


def _test_database_url() -> str:
    url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not url.startswith("postgresql://"):
        raise RuntimeError("TEST_DATABASE_URL must be a postgresql:// URL")
    if REQUIRED_DB_SUBSTRING not in url:
        raise RuntimeError(f"TEST_DATABASE_URL must contain {REQUIRED_DB_SUBSTRING}")
    return url


def _admin_engine() -> Engine:
    url = make_url(_test_database_url())
    return create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")


def _db_url(name: str) -> str:
    return make_url(_test_database_url()).set(database=name).render_as_string(hide_password=False)


def _create_database(name: str) -> None:
    if not name.startswith(DISPOSABLE_PREFIX) or REQUIRED_DB_SUBSTRING in name:
        raise RuntimeError(f"refusing to create non-disposable database {name}")
    admin = _admin_engine()
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        admin.dispose()


def _drop_database(name: str) -> None:
    if not name.startswith(DISPOSABLE_PREFIX):
        raise RuntimeError(f"refusing to drop non-disposable database {name}")
    admin = _admin_engine()
    try:
        with admin.connect() as conn:
            conn.execute(
                text(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = :name AND pid <> pg_backend_pid()
                    """
                ),
                {"name": name},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
    finally:
        admin.dispose()


@contextmanager
def _disposable_database() -> Iterator[tuple[str, Engine]]:
    name = f"{DISPOSABLE_PREFIX}{uuid.uuid4().hex[:16]}"
    _create_database(name)
    engine = create_engine(_db_url(name))
    try:
        yield name, engine
    finally:
        engine.dispose()
        _drop_database(name)


def _alembic_config() -> Config:
    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    return cfg


def _prepare_predecessor(engine: Engine) -> dict[str, int]:
    apply_schema(engine)
    with engine.begin() as conn:
        for statement in OPENING_PAIR_UPGRADE:
            conn.execute(text(statement))
        ids = {
            "complete": _insert_account(conn, COMPLETE_NAME, "1000.00", "2026-09-01"),
            "empty": _insert_account(conn, EMPTY_NAME, None, None),
            "existing": _insert_account(conn, EXISTING_NAME, "2500.00", "2026-08-15"),
            "same_day": _insert_account(conn, SAME_DAY_NAME, "3000.00", "2026-07-31"),
        }
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance, import_key)
                VALUES
                    (:existing, '2026-08-10', 2400.00, 'opening'),
                    (:same_day, '2026-07-31', 2999.00, 'bank-july')
                """
            ),
            {"existing": ids["existing"], "same_day": ids["same_day"]},
        )
    return ids


def _insert_account(conn, name: str, balance: str | None, as_of: str | None) -> int:
    return int(
        conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, opening_balance, opening_as_of)
                VALUES (:name, 'checking', :balance, :as_of)
                RETURNING id
                """
            ),
            {"name": name, "balance": balance, "as_of": as_of},
        ).scalar_one()
    )


def _opening_columns(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'accounts'
                  AND column_name IN ('opening_balance', 'opening_as_of')
                """
            )
        )
        return {row[0] for row in rows}


def _statement_rows(engine: Engine) -> list[tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT a.name, s.period_end::text, s.ending_balance, s.import_key
                FROM statements s
                JOIN accounts a ON a.id = s.account_id
                ORDER BY a.name, s.period_end, s.import_key
                """
            )
        )
        return [
            (row[0], row[1], Decimal(row[2]), row[3])
            for row in rows
        ]


def _account_pairs(engine: Engine) -> dict[str, tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT name, opening_balance, opening_as_of::text
                FROM accounts
                WHERE name IN (:complete, :empty, :existing, :same_day)
                ORDER BY name
                """
            ),
            {
                "complete": COMPLETE_NAME,
                "empty": EMPTY_NAME,
                "existing": EXISTING_NAME,
                "same_day": SAME_DAY_NAME,
            },
        )
        return {
            row[0]: (
                None if row[1] is None else Decimal(row[1]),
                row[2],
            )
            for row in rows
        }


def _expected_upgraded_statements() -> list[tuple]:
    return [
        (COMPLETE_NAME, "2026-09-01", Decimal("1000.00"), "opening"),
        (EXISTING_NAME, "2026-08-10", Decimal("2400.00"), "opening"),
        (SAME_DAY_NAME, "2026-07-31", Decimal("2999.00"), "bank-july"),
    ]


def _pair_constraint_present(engine: Engine) -> bool:
    with engine.connect() as conn:
        found = conn.execute(
            text(
                """
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'accounts_opening_balance_pair'
                """
            )
        ).scalar()
    return found == 1


def _alembic_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        exists = conn.execute(
            text(
                """
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'alembic_version'
                """
            )
        ).scalar()
        if exists != 1:
            return None
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _assert_upgraded(engine: Engine) -> None:
    assert _opening_columns(engine) == set()
    assert _pair_constraint_present(engine) is False
    assert _statement_rows(engine) == _expected_upgraded_statements()


@contextmanager
def _alembic_database_url(url: str) -> Iterator[None]:
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


def test_alembic_upgrade_from_populated_predecessor(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (name, engine):
        _prepare_predecessor(engine)
        with _alembic_database_url(_db_url(name)):
            cfg = _alembic_config()
            command.stamp(cfg, PREDECESSOR)
            command.upgrade(cfg, REVISION)
        _assert_upgraded(engine)
        assert _alembic_revision(engine) == REVISION


def test_startup_upgrade_from_populated_predecessor(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (_name, engine):
        _prepare_predecessor(engine)
        apply_schema(engine)
        _assert_upgraded(engine)


def test_startup_upgrade_is_idempotent(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (_name, engine):
        _prepare_predecessor(engine)
        apply_schema(engine)
        first = _statement_rows(engine)
        apply_schema(engine)
        _assert_upgraded(engine)
        assert _statement_rows(engine) == first


def test_alembic_and_startup_upgrades_match(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (alembic_name, alembic_engine):
        with _disposable_database() as (_startup_name, startup_engine):
            _prepare_predecessor(alembic_engine)
            _prepare_predecessor(startup_engine)
            with _alembic_database_url(_db_url(alembic_name)):
                cfg = _alembic_config()
                command.stamp(cfg, PREDECESSOR)
                command.upgrade(cfg, REVISION)
            apply_schema(startup_engine)
            assert _statement_rows(alembic_engine) == _statement_rows(startup_engine)
            assert _opening_columns(alembic_engine) == _opening_columns(startup_engine)


def test_alembic_downgrade_restores_documented_predecessor(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (name, engine):
        _prepare_predecessor(engine)
        with _alembic_database_url(_db_url(name)):
            cfg = _alembic_config()
            command.stamp(cfg, PREDECESSOR)
            command.upgrade(cfg, REVISION)
            assert _alembic_revision(engine) == REVISION
            command.downgrade(cfg, PREDECESSOR)
        assert _opening_columns(engine) == {"opening_balance", "opening_as_of"}
        assert _pair_constraint_present(engine) is True
        assert _alembic_revision(engine) == PREDECESSOR
        assert _statement_rows(engine) == _expected_upgraded_statements()
        pairs = _account_pairs(engine)
        assert pairs[COMPLETE_NAME] == (Decimal("1000.00"), "2026-09-01")
        assert pairs[EMPTY_NAME] == (None, None)
        # Downgrade restores the pair from the kept opening statement, not the old columns.
        assert pairs[EXISTING_NAME] == (Decimal("2400.00"), "2026-08-10")
        # Same-day bank statement is not an opening row, so the pair stays empty.
        assert pairs[SAME_DAY_NAME] == (None, None)
