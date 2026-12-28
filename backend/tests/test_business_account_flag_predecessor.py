"""Populated predecessor upgraded by the accounts.business name backfill.

The live lab database is never opened. Each path runs on its own disposable
database cloned from TEST_DATABASE_URL.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

from app.migrations.business_account_flag import UPGRADE_STATEMENTS
from app.schema import apply_schema

REQUIRED_DB_SUBSTRING = "nmr_v2_test"
DISPOSABLE_PREFIX = "nmr_mig_"

PLAIN_NAME = "Cedar Jar"
BIZ_NAME = "Biz Checking"
BUSINESS_NAME = "Business Checking"
LLC_NAME = "Fixture LLC"
INC_NAME = "Fixture Inc"
PARSE_NAME = "Parse Counter"
STUDIOS_NAME = "Fixture Studios"
HOUSEHOLD_INCOME_NAME = "Household Income"
MANUAL_NAME = "Manual Flag"
LEDGER_PAYEE = "Demo Grocer"
BACKFILL_FLAG = "business_account_flag_backfill"

MATCHING_NAMES = (
    BUSINESS_NAME,
    LLC_NAME,
    INC_NAME,
    PARSE_NAME,
    STUDIOS_NAME,
    HOUSEHOLD_INCOME_NAME,
)
UNMATCHED_NAMES = (PLAIN_NAME, BIZ_NAME)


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


def _insert_account(conn, name: str, *, business: bool) -> int:
    return int(
        conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active, business)
                VALUES (:name, 'checking', true, :business)
                RETURNING id
                """
            ),
            {"name": name, "business": business},
        ).scalar_one()
    )


def _prepare_predecessor(engine: Engine) -> dict[str, int]:
    apply_schema(engine)
    with engine.begin() as conn:
        ids = {
            PLAIN_NAME: _insert_account(conn, PLAIN_NAME, business=False),
            BIZ_NAME: _insert_account(conn, BIZ_NAME, business=False),
            BUSINESS_NAME: _insert_account(conn, BUSINESS_NAME, business=False),
            LLC_NAME: _insert_account(conn, LLC_NAME, business=False),
            INC_NAME: _insert_account(conn, INC_NAME, business=False),
            PARSE_NAME: _insert_account(conn, PARSE_NAME, business=False),
            STUDIOS_NAME: _insert_account(conn, STUDIOS_NAME, business=False),
            HOUSEHOLD_INCOME_NAME: _insert_account(conn, HOUSEHOLD_INCOME_NAME, business=False),
            MANUAL_NAME: _insert_account(conn, MANUAL_NAME, business=True),
        }
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -12.34, '2026-09-01', :payee, 'cleared', 'manual')
                """
            ),
            {"account_id": ids[PLAIN_NAME], "payee": LEDGER_PAYEE},
        )
        conn.execute(
            text("DELETE FROM schema_flags WHERE name = :name"),
            {"name": BACKFILL_FLAG},
        )
    return ids


def _flags(engine: Engine) -> dict[str, bool]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT name, business
                FROM accounts
                WHERE name IN (
                    :plain, :biz, :business, :llc, :inc, :parse, :studios, :income, :manual
                )
                ORDER BY name
                """
            ),
            {
                "plain": PLAIN_NAME,
                "biz": BIZ_NAME,
                "business": BUSINESS_NAME,
                "llc": LLC_NAME,
                "inc": INC_NAME,
                "parse": PARSE_NAME,
                "studios": STUDIOS_NAME,
                "income": HOUSEHOLD_INCOME_NAME,
                "manual": MANUAL_NAME,
            },
        )
        return {row[0]: bool(row[1]) for row in rows}


def _ledger_amount(engine: Engine) -> Decimal:
    with engine.connect() as conn:
        amount = conn.execute(
            text(
                """
                SELECT amount
                FROM ledger_entries
                WHERE payee = :payee
                """
            ),
            {"payee": LEDGER_PAYEE},
        ).scalar_one()
    return Decimal(amount)


def _assert_predecessor(engine: Engine) -> None:
    flags = _flags(engine)
    for name in UNMATCHED_NAMES:
        assert flags[name] is False
    for name in MATCHING_NAMES:
        assert flags[name] is False
    assert flags[MANUAL_NAME] is True
    assert _ledger_amount(engine) == Decimal("-12.34")


def _assert_upgraded(engine: Engine) -> None:
    flags = _flags(engine)
    for name in UNMATCHED_NAMES:
        assert flags[name] is False
    for name in MATCHING_NAMES:
        assert flags[name] is True
    assert flags[MANUAL_NAME] is True
    assert _ledger_amount(engine) == Decimal("-12.34")


def test_helper_upgrade_from_populated_predecessor(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (_name, engine):
        _prepare_predecessor(engine)
        _assert_predecessor(engine)
        with engine.begin() as conn:
            for statement in UPGRADE_STATEMENTS:
                conn.execute(text(statement))
        _assert_upgraded(engine)


def test_startup_backfill_from_populated_predecessor(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (_name, engine):
        _prepare_predecessor(engine)
        _assert_predecessor(engine)
        apply_schema(engine)
        _assert_upgraded(engine)


def test_startup_backfill_is_idempotent(test_database_url: str) -> None:
    del test_database_url
    with _disposable_database() as (_name, engine):
        _prepare_predecessor(engine)
        apply_schema(engine)
        first = _flags(engine)
        assert first[HOUSEHOLD_INCOME_NAME] is True
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE accounts SET business = false WHERE name = :name"),
                {"name": HOUSEHOLD_INCOME_NAME},
            )
        apply_schema(engine)
        corrected = _flags(engine)
        assert corrected[HOUSEHOLD_INCOME_NAME] is False
        assert corrected[BUSINESS_NAME] is True
        assert corrected[PLAIN_NAME] is False
        assert corrected[MANUAL_NAME] is True
        assert _ledger_amount(engine) == Decimal("-12.34")
        apply_schema(engine)
        assert _flags(engine) == corrected
        assert first[HOUSEHOLD_INCOME_NAME] is True
