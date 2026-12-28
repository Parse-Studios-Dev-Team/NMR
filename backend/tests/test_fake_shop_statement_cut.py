"""NMR-516: the four fake shops tie through available() and get_reconciliation.

The posted-date total is whatever those production functions return. The
authorized-date total is only a contrast, summed from occurred_on in the test.
Three shops miss the bank on that contrast. Cleaning ties either way.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import available
from app.domain.statements import get_reconciliation, record_statement

FEEDS = Path(__file__).parent / "fixtures" / "fake_shops"
PERIOD_END = date(2026, 7, 31)
PRIOR_END = date(2026, 6, 30)


def _feed(shop: str) -> dict:
    return json.loads((FEEDS / f"{shop}.json").read_text(encoding="utf-8"))


def _authorized_date_total(feed: dict) -> Decimal:
    """Contrast only. This is not the production statement cut."""
    total = Decimal("0.00")
    for row in feed["rows"]:
        if date.fromisoformat(row["occurred_on"]) <= PERIOD_END:
            total += Decimal(row["amount"])
    return total


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def _payees(rows: list[dict]) -> list[str]:
    return [row["payee"] for row in rows]


def _through_production(engine: Engine, shop: str) -> dict:
    """Load one fake-shop feed and read it back from balance.py and statements.py."""
    feed = _feed(shop)
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": f"Fake {shop}"},
        ).scalar_one()
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = 'admin'")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"
            ),
            {"user_id": user_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, :period_end, 0)
                """
            ),
            {"account_id": account_id, "period_end": PRIOR_END},
        )
        for row in feed["rows"]:
            posted = row.get("posted_on")
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, :amount, :occurred_on, :posted_on, :payee, 'cleared', 'import'
                    )
                    """
                ),
                {
                    "account_id": account_id,
                    "amount": row["amount"],
                    "occurred_on": date.fromisoformat(row["occurred_on"]),
                    "posted_on": date.fromisoformat(posted) if posted else None,
                    "payee": row["payee"],
                },
            )
        books = available(conn, int(account_id), PERIOD_END)
        record_statement(
            conn,
            int(user_id),
            {
                "account_id": int(account_id),
                "period_end": PERIOD_END,
                "ending_balance": feed["bank_ending"],
                "import_key": f"fake-{shop}-2026-07",
            },
        )
        recon = get_reconciliation(conn, int(user_id), int(account_id), PERIOD_END)
    in_period = sum((_money(row["amount"]) for row in recon["in_period_cleared"]), Decimal("0.00"))
    return {
        "feed": feed,
        "books": books,
        "authorized": _authorized_date_total(feed),
        "in_period": in_period,
        "gap": _money(recon["gap"]),
        "in_period_payees": _payees(recon["in_period_cleared"]),
        "posted_after": _payees(recon["post_statement_cleared"]),
    }


def test_cigar_shop_posted_path_ties_and_authorized_date_misses(db: Engine) -> None:
    result = _through_production(db, "cigar")
    assert result["books"] == Decimal("66080.18")
    assert result["in_period"] == Decimal("66080.18")
    assert result["gap"] == Decimal("0.00")
    assert result["authorized"] == Decimal("64501.61")
    assert result["books"] != result["authorized"]
    assert "Fake Cigar Posts In August" in result["posted_after"]
    assert "Fake Cigar Posts In August" not in result["in_period_payees"]


def test_alterations_shop_posted_path_ties_and_authorized_date_misses(db: Engine) -> None:
    result = _through_production(db, "alterations")
    assert result["books"] == Decimal("57890.84")
    assert result["in_period"] == Decimal("57890.84")
    assert result["gap"] == Decimal("0.00")
    assert result["authorized"] == Decimal("59277.16")
    assert result["books"] != result["authorized"]
    assert "Fake Alterations Posts In August" in result["posted_after"]
    assert "Fake Alterations Posts In August" not in result["in_period_payees"]


def test_water_shop_posted_path_ties_and_authorized_date_misses(db: Engine) -> None:
    result = _through_production(db, "water")
    assert result["books"] == Decimal("12454.20")
    assert result["in_period"] == Decimal("12454.20")
    assert result["gap"] == Decimal("0.00")
    assert result["authorized"] == Decimal("12135.30")
    assert result["books"] != result["authorized"]
    assert "Fake Water Posts In August" in result["posted_after"]
    assert "Fake Water Posts In August" not in result["in_period_payees"]


def test_cleaning_shop_ties_on_authorized_date_and_posted_on(db: Engine) -> None:
    result = _through_production(db, "cleaning")
    assert result["books"] == Decimal("64660.59")
    assert result["in_period"] == Decimal("64660.59")
    assert result["gap"] == Decimal("0.00")
    assert result["authorized"] == Decimal("64660.59")
    assert result["books"] == result["authorized"]
    assert "Fake Cleaning No Post Date" in result["in_period_payees"]
    assert "Fake Cleaning August Only" in result["posted_after"]
