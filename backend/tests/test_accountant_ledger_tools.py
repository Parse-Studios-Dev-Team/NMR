"""Accountant detail tools. Fixture rows only. Reads do not write."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import app.domain.accountant_chat as accountant_chat
from app.domain.accountant_chat import TOOL_SPECS, _system_prompt, answer_chat, run_tool
from app.domain.budget_math import left_to_assign_breakdown, parse_month

PASSWORD = "ReaderPassword123!"
NOV_FROM = "2026-11-01"
NOV_TO = "2026-11-30"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _user(client: TestClient, username: str, role: str, account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _user_id(client: TestClient, headers: dict[str, str]) -> int:
    return int(client.get("/api/auth/me", headers=headers).json()["id"])


def _category(conn, name: str) -> int:
    found = conn.execute(
        text("SELECT id FROM categories WHERE name = :name"),
        {"name": name},
    ).scalar()
    if found is not None:
        return int(found)
    return int(
        conn.execute(
            text("INSERT INTO categories (name) VALUES (:name) RETURNING id"),
            {"name": name},
        ).scalar_one()
    )


def _entry(
    conn,
    account_id: int,
    amount: str,
    occurred_on: str,
    *,
    posted_on: str | None = None,
    payee: str = "",
    memo: str = "",
    status: str = "cleared",
    processing: bool = False,
    splits: list[tuple[int, str]] | None = None,
    superseded_by: int | None = None,
    source: str = "manual",
    import_key: str | None = None,
    debt_id: int | None = None,
) -> int:
    entry_id = int(
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, memo,
                    status, source, processing_flag, superseded_by, import_key, debt_id
                ) VALUES (
                    :account_id, :amount, :occurred_on, :posted_on, :payee, :memo,
                    :status, :source, :processing, :superseded_by, :import_key, :debt_id
                )
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "posted_on": posted_on,
                "payee": payee,
                "memo": memo,
                "status": status,
                "processing": processing,
                "source": source,
                "import_key": import_key,
                "debt_id": debt_id,
                "superseded_by": superseded_by,
            },
        ).scalar_one()
    )
    for category_id, split_amount in splits or []:
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, :amount)
                """
            ),
            {"entry_id": entry_id, "category_id": category_id, "amount": split_amount},
        )
    return entry_id


def _budget(conn, account_id: int, month: str, envelopes: list[tuple[int, str]]) -> None:
    month_id = int(
        conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month, opened_at)
                VALUES (:account_id, :month, NULL)
                RETURNING id
                """
            ),
            {"account_id": account_id, "month": month},
        ).scalar_one()
    )
    for category_id, assigned in envelopes:
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, :assigned)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "assigned": assigned},
        )


@pytest.fixture
def household(client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Savings 11, checking 12 on the allow list. Business 13 is owned and hidden."""
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", "11,12")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO accounts (id, name, type, active, business) VALUES
                    (11, 'Personal Savings', 'savings', true, false),
                    (12, 'Personal Checking', 'checking', true, false),
                    (13, 'Business Checking', 'checking', true, true)
                """
            )
        )
        conn.execute(text("SELECT setval('accounts_id_seq', 13)"))
        nicotine = _category(conn, "Nicotine")
        conveniences = _category(conn, "Conveniences")
        groceries = _category(conn, "Groceries")
        dining = _category(conn, "Dining")
        atm = _category(conn, "ATM")
        anchor = _entry(conn, 12, "-1.00", "2026-01-01", payee="Anchor", status="skipped")
        # Posted in December, occurred in November. Counts in November only.
        _entry(
            conn,
            12,
            "-20.00",
            "2026-11-02",
            posted_on="2026-12-02",
            payee="Shop",
            splits=[(nicotine, "12.00"), (conveniences, "8.00")],
        )
        _entry(
            conn,
            12,
            "4.50",
            "2026-11-05",
            posted_on=None,
            payee="Shop",
            splits=[(nicotine, "4.50")],
        )
        _entry(
            conn,
            12,
            "-3.00",
            "2026-11-11",
            posted_on="2026-11-11",
            payee="Wawa",
            splits=[(nicotine, "3.00")],
        )
        _entry(
            conn,
            12,
            "-6.00",
            "2026-11-10",
            posted_on="2026-11-10",
            payee="Wawa",
            splits=[(conveniences, "6.00")],
        )
        _entry(
            conn,
            12,
            "-5.00",
            "2026-11-18",
            posted_on=None,
            payee="Pending Shop",
            status="planned",
            processing=True,
            splits=[(nicotine, "5.00")],
        )
        _entry(
            conn,
            12,
            "-50.00",
            "2026-11-19",
            payee="Future Shop",
            status="planned",
            processing=False,
            splits=[(nicotine, "50.00")],
        )
        _entry(
            conn,
            12,
            "-30.00",
            "2026-11-20",
            payee="Skipped Shop",
            status="skipped",
            splits=[(nicotine, "30.00")],
        )
        _entry(
            conn,
            12,
            "0.00",
            "2026-11-21",
            payee="Zero Shop",
            splits=[(nicotine, "0.00")],
        )
        _entry(
            conn,
            12,
            "-7.00",
            "2026-11-22",
            payee="Split Zero",
            splits=[(nicotine, "0.00"), (conveniences, "7.00")],
        )
        _entry(
            conn,
            12,
            "-4.00",
            "2026-11-23",
            payee="Absorbed",
            splits=[(nicotine, "4.00")],
            superseded_by=anchor,
        )
        # Occurred in December, posted in November. November must not take it.
        _entry(
            conn,
            12,
            "-9.00",
            "2026-12-01",
            posted_on="2026-11-20",
            payee="Late",
            splits=[(nicotine, "9.00")],
        )
        _entry(
            conn,
            11,
            "-1.25",
            "2026-11-04",
            posted_on="2026-11-04",
            payee="Savings Shop",
            splits=[(nicotine, "1.25")],
        )
        _entry(
            conn,
            13,
            "-100.00",
            "2026-11-03",
            posted_on="2026-11-03",
            payee="Business Shop",
            splits=[(nicotine, "100.00")],
        )
        _entry(
            conn,
            12,
            "-40.00",
            "2026-11-12",
            posted_on="2026-11-12",
            payee="ATM WITHDRAWAL",
            splits=[(atm, "40.00")],
        )
        _entry(
            conn,
            12,
            "-15.00",
            "2026-11-13",
            payee="ATM WITHDRAWAL",
            status="planned",
            processing=True,
            splits=[(atm, "15.00")],
        )
        _entry(
            conn,
            12,
            "-20.00",
            "2026-11-14",
            payee="ATM WITHDRAWAL",
            status="planned",
            processing=False,
            splits=[(atm, "20.00")],
        )
        # Merchant total is the row amount once, including a memo match.
        # A two-category Amazon row still counts once.
        _entry(
            conn,
            12,
            "-9.25",
            "2026-11-06",
            posted_on="2026-11-06",
            payee="Corner Store",
            memo="Amazon pantry",
            splits=[(conveniences, "9.25")],
        )
        _entry(
            conn,
            12,
            "-2.00",
            "2026-11-07",
            posted_on="2026-11-07",
            payee="AMAZON",
            splits=[(groceries, "2.00")],
        )
        _entry(
            conn,
            12,
            "-8.00",
            "2026-11-07",
            posted_on="2026-11-07",
            payee="AMAZON MARKET",
            splits=[(conveniences, "3.00"), (groceries, "5.00")],
        )
        _entry(
            conn,
            12,
            "-80.00",
            "2026-11-08",
            payee="AMAZON",
            status="planned",
            processing=False,
            splits=[(groceries, "80.00")],
        )
        _entry(
            conn,
            13,
            "-500.00",
            "2026-11-08",
            payee="AMAZON",
            splits=[(groceries, "500.00")],
        )
        # Filed under Conveniences. Not Nicotine, even though the payee says so.
        _entry(
            conn,
            12,
            "-4.00",
            "2026-11-09",
            posted_on="2026-11-09",
            payee="Nicotine Shop",
            splits=[(conveniences, "4.00")],
        )
        _entry(
            conn,
            12,
            "-10.00",
            "2026-10-04",
            posted_on="2026-10-04",
            payee="Market",
            splits=[(groceries, "10.00")],
        )
        _entry(
            conn,
            12,
            "0.00",
            "2026-10-05",
            payee="Market",
            splits=[(groceries, "0.00")],
        )
        _entry(
            conn,
            12,
            "-4.00",
            "2026-11-28",
            payee="Market",
            status="planned",
            processing=True,
            splits=[(groceries, "4.00")],
        )
        _entry(
            conn,
            12,
            "-99.00",
            "2026-11-29",
            payee="Market",
            status="planned",
            processing=False,
            splits=[(groceries, "99.00")],
        )
        _budget(conn, 12, "2020-06-01", [(groceries, "40.00"), (dining, "10.00")])
        _budget(conn, 11, "2020-06-01", [])
        _budget(conn, 13, "2020-06-01", [(groceries, "999.00")])
        _entry(
            conn,
            12,
            "-10.00",
            "2020-06-02",
            posted_on="2020-06-02",
            payee="Market",
            splits=[(groceries, "10.00")],
        )
        _entry(
            conn,
            12,
            "-5.00",
            "2020-06-03",
            payee="Market",
            status="planned",
            processing=True,
            splits=[(groceries, "5.00")],
        )
        _entry(
            conn,
            12,
            "-12.50",
            "2020-06-04",
            posted_on="2020-06-04",
            payee="Diner",
            splits=[(dining, "12.50")],
        )
        _entry(
            conn,
            12,
            "-8.25",
            "2020-06-05",
            payee="Diner",
            status="planned",
            processing=True,
            splits=[(dining, "8.25")],
        )
    headers = _user(client, "household", "owner", [11, 12, 13])
    return SimpleNamespace(
        db=db,
        client=client,
        headers=headers,
        user_id=_user_id(client, headers),
    )


def _call(household: SimpleNamespace, name: str, args: dict) -> dict:
    with household.db.connect() as conn:
        return run_tool(name, args, conn, household.user_id, True)


def _assigned(engine: Engine, account_id: int, category: str) -> Decimal | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT be.assigned
                FROM budget_envelopes be
                JOIN budget_months bm ON bm.id = be.budget_month_id
                JOIN categories c ON c.id = be.category_id
                WHERE bm.account_id = :account_id AND c.name = :category
                """
            ),
            {"account_id": account_id, "category": category},
        ).scalar()
    if row is None:
        return None
    return Decimal(row)


def test_category_spend_uses_split_sign_processing_and_occurred_on(
    household: SimpleNamespace,
) -> None:
    """Cleared, processing, and scheduled, on occurred_on. The split sign comes from the parent."""
    result = _call(
        household,
        "category_spend",
        {"category": "Nicotine", "date_from": NOV_FROM, "date_to": NOV_TO},
    )

    assert result["category"] == "Nicotine"
    assert result["date_from"] == NOV_FROM
    assert result["date_to"] == NOV_TO
    assert result["accounts"] == ["Personal Savings", "Personal Checking"]
    assert result["gross"] == "71.25"
    assert result["spent"] == "71.25"
    assert result["cleared"] == "16.25"
    assert result["processing"] == "5.00"
    assert result["scheduled"] == "50.00"
    assert result["refunds"] == "4.50"
    assert result["net"] == "-66.75"
    assert result["count"] == 6
    assert result["matched"] is True
    assert result["largest"] == {
        "payee": "Future Shop",
        "amount": "-50.00",
        "occurred_on": "2026-11-19",
        "account_name": "Personal Checking",
        "category": "Nicotine",
    }
    assert result["inconsistent"] == [
        {"payee": "Shop", "booked_as": ["Conveniences"]},
        {"payee": "Wawa", "booked_as": ["Conveniences"]},
    ]
    assert "100.00" not in json.dumps(result)
    assert "30.00" not in json.dumps(result)

    december = _call(
        household,
        "category_spend",
        {"category": "Nicotine", "date_from": "2026-12-01", "date_to": "2026-12-31"},
    )
    assert december["gross"] == "9.00"
    assert december["refunds"] == "0.00"
    assert december["net"] == "-9.00"
    assert december["count"] == 1

    atm = _call(
        household,
        "category_spend",
        {"category": "ATM", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert atm["gross"] == "75.00"
    assert atm["spent"] == "75.00"
    assert atm["cleared"] == "40.00"
    assert atm["processing"] == "15.00"
    assert atm["scheduled"] == "20.00"
    assert atm["refunds"] == "0.00"
    assert atm["net"] == "-75.00"
    assert atm["count"] == 3


def test_category_spend_does_not_recategorize_a_merchant(
    household: SimpleNamespace,
) -> None:
    result = _call(
        household,
        "category_spend",
        {"category": "Nicotine", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert result["gross"] == "71.25"
    merchant = _call(
        household,
        "merchant_spend",
        {"query": "Nicotine Shop", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert merchant["amount"] == "-4.00"
    assert merchant["categories"] == ["Conveniences"]
    assert merchant["inconsistent"] is False
    assert merchant["count"] == 1


def test_category_spend_zero_names_the_range(household: SimpleNamespace) -> None:
    result = _call(
        household,
        "category_spend",
        {"category": "Nicotine", "date_from": "2024-01-01", "date_to": "2024-01-31"},
    )
    assert result["gross"] == "0.00"
    assert result["refunds"] == "0.00"
    assert result["net"] == "0.00"
    assert result["count"] == 0
    assert result["largest"] is None
    assert result["matched"] is False
    assert result["note"] == "no Nicotine transactions"


def test_an_empty_category_does_not_borrow_the_plural_total(
    household: SimpleNamespace,
) -> None:
    """Tax exists and is empty this month. Taxes in the same window is a different category."""
    with household.db.begin() as conn:
        _category(conn, "Tax")
        taxes = _category(conn, "Taxes")
        _entry(
            conn,
            12,
            "-12.34",
            "2026-11-03",
            posted_on="2026-11-03",
            payee="City Office",
            splits=[(taxes, "12.34")],
        )
    window = {"date_from": NOV_FROM, "date_to": NOV_TO}
    for asked in ("Tax", "tax"):
        result = _call(household, "category_spend", {"category": asked, **window})
        assert result["category"] == "Tax"
        assert result["matched"] is False
        assert result["gross"] == "0.00"
        assert result["count"] == 0
        assert result.get("elsewhere", {}).get("category", "Tax") == "Tax"
        assert "12.34" not in json.dumps(result)
    booked = _call(household, "category_spend", {"category": "Taxes", **window})
    assert booked["matched"] is True
    assert booked["category"] == "Taxes"
    assert booked["gross"] == "12.34"


def test_category_spend_matches_case_and_a_singular_name_to_the_booked_category(
    household: SimpleNamespace,
) -> None:
    """Grocery is the booked Groceries rows, including planned spend. Case already folds."""
    window = {"date_from": NOV_FROM, "date_to": NOV_TO}
    booked = _call(household, "category_spend", {"category": "Groceries", **window})
    assert booked["matched"] is True
    assert booked["gross"] != "0.00"
    assert Decimal(booked["scheduled"]) > 0

    for asked in ("Grocery", "grocery", "groceries", "GROCERIES"):
        result = _call(household, "category_spend", {"category": asked, **window})
        assert result["category"] == "Groceries"
        assert result["matched"] is True
        assert result["gross"] == booked["gross"]
        assert result["net"] == booked["net"]
        assert result["count"] == booked["count"]
        assert result["scheduled"] == booked["scheduled"]
        assert result["inconsistent"] == booked["inconsistent"]
        assert "elsewhere" not in result


def test_unmatched_category_names_the_window_and_a_likely_cause(
    household: SimpleNamespace,
) -> None:
    """A miss stays zero. It names close categories in the window, or where that name does have rows."""
    missed = _call(
        household,
        "category_spend",
        {"category": "Groceries", "date_from": "2025-11-01", "date_to": "2025-11-30"},
    )
    assert missed["matched"] is False
    assert missed["gross"] == "0.00"
    assert missed["count"] == 0
    assert missed["note"] == "no Groceries transactions"
    assert missed["date_from"] == "2025-11-01"
    assert missed["date_to"] == "2025-11-30"
    assert missed["elsewhere"] == {
        "category": "Groceries",
        "date_from": "2020-06-02",
        "date_to": "2026-11-29",
    }

    wrong_name = _call(
        household,
        "category_spend",
        {"category": "Food", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert wrong_name["matched"] is False
    assert wrong_name["gross"] == "0.00"
    assert wrong_name["similar_categories"] == ["ATM", "Conveniences", "Groceries", "Nicotine"]
    assert "elsewhere" not in wrong_name


def test_merchant_spend_matches_memo_and_uses_the_row_amount(
    household: SimpleNamespace,
) -> None:
    result = _call(
        household,
        "merchant_spend",
        {"query": "amazon", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert result["amount"] == "-99.25"
    assert result["count"] == 4
    assert result["cleared"] == "19.25"
    assert result["processing"] == "0.00"
    assert result["scheduled"] == "80.00"
    assert result["categories"] == ["Conveniences", "Groceries"]
    assert result["inconsistent"] is True
    assert "Not recategorized" in result["note"]
    assert "500.00" not in json.dumps(result)

    wildcard = _call(
        household,
        "merchant_spend",
        {"query": "%", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert wildcard["amount"] == "0.00"
    assert wildcard["count"] == 0
    assert wildcard["matched"] is False
    assert wildcard["note"] == "no % transactions"


def test_allowlist_fails_closed_and_an_argument_cannot_widen_it(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    hidden = _call(
        household,
        "category_spend",
        {
            "category": "Nicotine",
            "date_from": NOV_FROM,
            "date_to": NOV_TO,
            "account_id": 13,
            "account_ids": [11, 12, 13],
        },
    )
    assert "error" in hidden
    assert "100.00" not in json.dumps(hidden)
    assert "Business" not in hidden["error"]

    narrowed = _call(
        household,
        "category_spend",
        {
            "category": "Nicotine",
            "date_from": NOV_FROM,
            "date_to": NOV_TO,
            "account_id": 11,
        },
    )
    assert narrowed["gross"] == "71.25"
    assert narrowed["accounts"] == ["Personal Savings", "Personal Checking"]

    monkeypatch.delenv("NMR_HOUSEHOLD_ACCOUNT_IDS", raising=False)
    for name, args in (
        ("category_spend", {"category": "Nicotine", "date_from": NOV_FROM, "date_to": NOV_TO}),
        ("merchant_spend", {"query": "amazon", "date_from": NOV_FROM, "date_to": NOV_TO}),
        ("spend_history", {"through": "2026-11", "months": 2}),
    ):
        closed = _call(household, name, args)
        blob = json.dumps(closed)
        assert "error" in closed
        assert "0.00" not in blob
        assert "71.25" not in blob
        assert "21.25" not in blob
        assert "50.00" not in blob
        assert "100.00" not in blob
        assert "1.25" not in blob

    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", "11,nope")
    malformed = _call(
        household,
        "category_spend",
        {"category": "Nicotine", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    malformed_blob = json.dumps(malformed)
    assert "error" in malformed
    assert "0.00" not in malformed_blob
    assert "71.25" not in malformed_blob
    assert "21.25" not in malformed_blob


def test_reads_do_not_write_or_propose(household: SimpleNamespace) -> None:
    before = _assigned(household.db, 12, "Groceries")
    with household.db.connect() as conn:
        proposals = conn.execute(text("SELECT COUNT(*) FROM qwen_proposals")).scalar_one()
    for name, args in (
        ("category_spend", {"category": "Nicotine", "date_from": NOV_FROM, "date_to": NOV_TO}),
        ("merchant_spend", {"query": "amazon", "date_from": NOV_FROM, "date_to": NOV_TO}),
        ("spend_history", {"through": "2026-11", "months": 2}),
        ("envelopes", {"month": "2020-06", "category": "Groceries", "account_id": 11}),
    ):
        result = _call(household, name, args)
        assert "proposal" not in result
    assert _assigned(household.db, 12, "Groceries") == before
    with household.db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM qwen_proposals")).scalar_one() == proposals


def test_envelope_on_the_second_account_is_found_and_over_is_negative(
    household: SimpleNamespace,
) -> None:
    """Savings has no groceries envelope. Checking does. Dining is over."""
    found = _call(
        household,
        "envelopes",
        {"account_id": 11, "month": "2020-06", "category": "groceries"},
    )
    assert found["no_envelope"] is False
    assert found["accounts"] == ["Personal Savings", "Personal Checking"]
    assert found["envelopes"] == [
        {
            "account_id": 12,
            "account_name": "Personal Checking",
            "category": "Groceries",
            "assigned": "40.00",
            "spent": "15.00",
            "available": "25.00",
            "over": False,
        }
    ]
    assert "999.00" not in json.dumps(found)

    over = _call(household, "envelopes", {"month": "2020-06", "category": "Dining"})
    assert over["envelopes"] == [
        {
            "account_id": 12,
            "account_name": "Personal Checking",
            "category": "Dining",
            "assigned": "10.00",
            "spent": "20.75",
            "available": "-10.75",
            "over": True,
        }
    ]

    missing = _call(household, "envelopes", {"month": "2020-06", "category": "Travel"})
    assert missing["no_envelope"] is True
    assert missing["envelopes"] == []
    assert missing["month"] == "2020-06"
    assert missing["note"] == "no Travel envelope"
    assert missing["accounts"] == ["Personal Savings", "Personal Checking"]

    with household.db.connect() as conn:
        month = parse_month("2020-06")
        for account_id, name in ((11, "Personal Savings"), (12, "Personal Checking")):
            expected = left_to_assign_breakdown(conn, account_id, month, persist=False)
            reported = next(
                row["ready_to_assign"]
                for row in found["ready_to_assign"]
                if row["account_name"] == name
            )
            assert reported == expected["left_to_assign"]


def test_processing_rows_match_envelope_spent(household: SimpleNamespace) -> None:
    """Envelope spent includes cleared, processing, and scheduled non-debt rows.

    A planned debt stays out. Fuel's spent matches that month's envelope.
    """
    with household.db.begin() as conn:
        fuel = _category(conn, "Fuel")
        side = _category(conn, "Side")
        debt_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO debts (
                        name, type, current_balance, original_balance,
                        minimum_payment, due_day, status
                    ) VALUES (
                        'Fixture Card', 'credit_card', 80.00, 80.00, 15.00, 4, 'active'
                    )
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
        _entry(
            conn, 12, "-10.00", "2020-07-02",
            payee="Fuel Stop", splits=[(fuel, "10.00")],
        )
        _entry(
            conn, 12, "-4.25", "2020-07-03",
            payee="Fuel Stop", status="planned", processing=False,
            source="import", import_key="bank-fuel-1",
            splits=[(fuel, "4.25")],
        )
        _entry(
            conn, 12, "-25.75", "2020-07-06",
            payee="Fuel Stop", status="planned", processing=False,
            splits=[(fuel, "25.75")],
        )
        _entry(
            conn, 12, "-99.00", "2020-07-04",
            posted_on="2020-07-04", payee="Already Posted",
            status="planned", processing=True,
            splits=[(side, "99.00")],
        )
        _entry(
            conn, 12, "-50.00", "2020-07-05",
            payee="Card Payment", status="planned", processing=True,
            debt_id=debt_id, splits=[(side, "50.00")],
        )

    spend = _call(
        household,
        "category_spend",
        {"category": "Fuel", "date_from": "2020-07-01", "date_to": "2020-07-31"},
    )
    report = _call(household, "envelopes", {"month": "2020-07", "category": "Fuel"})
    envelope = report["envelopes"][0]
    assert spend["spent"] == envelope["spent"]
    assert spend["gross"] == envelope["spent"]
    assert spend["net"] == f"-{envelope['spent']}"
    assert spend["spent"] == "40.00"
    assert spend["cleared"] == "10.00"
    assert spend["processing"] == "4.25"
    assert spend["scheduled"] == "25.75"
    assert "99.00" not in json.dumps(spend)
    assert "50.00" not in json.dumps(spend)

    side = _call(
        household,
        "category_spend",
        {"category": "Side", "date_from": "2020-07-01", "date_to": "2020-07-31"},
    )
    assert side["spent"] == "99.00"
    assert side["scheduled"] == "99.00"
    assert side["cleared"] == "0.00"
    assert side["processing"] == "0.00"
    assert "50.00" not in json.dumps(side)

    merchant = _call(
        household,
        "merchant_spend",
        {"query": "fuel stop", "date_from": "2020-07-01", "date_to": "2020-07-31"},
    )
    assert merchant["amount"] == "-40.00"
    assert merchant["count"] == 3
    assert merchant["cleared"] == "10.00"
    assert merchant["processing"] == "4.25"
    assert merchant["scheduled"] == "25.75"

    history = _call(household, "spend_history", {"through": "2020-07", "months": 1})
    fuel_row = next(row for row in history["categories"] if row["category"] == "Fuel")
    assert fuel_row["net"] == ["-40.00"]
    assert fuel_row["cleared"] == ["10.00"]
    assert fuel_row["processing"] == ["4.25"]
    assert fuel_row["scheduled"] == ["25.75"]
    assert "50.00" not in json.dumps(history)


def test_spend_history_rejects_a_month_count_outside_one_to_six(
    household: SimpleNamespace,
) -> None:
    for months in (0, 7, -1):
        result = _call(household, "spend_history", {"through": "2026-11", "months": months})
        assert "error" in result
        assert "categories" not in result
        assert "2026-09" not in json.dumps(result)


def test_propose_budget_uses_the_booked_spelling_and_refuses_an_unknown_name(
    household: SimpleNamespace,
) -> None:
    with household.db.begin() as conn:
        proposed = run_tool(
            "propose_budget",
            {
                "account_id": 12,
                "month": "2020-03",
                "assignments": [{"category": "groceries", "assigned": "12.00"}],
            },
            conn,
            household.user_id,
            True,
        )
    assert proposed["proposal"]["lines"] == [
        {"category": "Groceries", "before": "0.00", "after": "12.00"}
    ]
    confirmed = household.client.post(
        f"/api/accountant/proposals/{proposed['proposal']['proposal_id']}/confirm",
        headers=household.headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    with household.db.connect() as conn:
        names = [
            row[0]
            for row in conn.execute(
                text("SELECT name FROM categories WHERE lower(name) = 'groceries' ORDER BY id")
            )
        ]
        booked = conn.execute(
            text(
                """
                SELECT be.assigned
                FROM budget_envelopes be
                JOIN budget_months bm ON bm.id = be.budget_month_id
                JOIN categories c ON c.id = be.category_id
                WHERE bm.account_id = 12 AND bm.month = '2020-03-01' AND c.name = 'Groceries'
                """
            )
        ).scalar_one()
    assert names == ["Groceries"]
    assert Decimal(booked) == Decimal("12.00")

    with household.db.begin() as conn:
        duplicate = run_tool(
            "propose_budget",
            {
                "account_id": 12,
                "month": "2020-03",
                "assignments": [
                    {"category": "groceries", "assigned": "1.00"},
                    {"category": "Groceries", "assigned": "2.00"},
                ],
            },
            conn,
            household.user_id,
            True,
        )
    assert "error" in duplicate
    assert "proposal" not in duplicate

    with household.db.begin() as conn:
        unknown = run_tool(
            "propose_budget",
            {
                "account_id": 12,
                "month": "2020-03",
                "assignments": [{"category": "Nope", "assigned": "3.00"}],
            },
            conn,
            household.user_id,
            True,
        )
    assert "error" in unknown
    assert "proposal" not in unknown
    with household.db.connect() as conn:
        created = conn.execute(
            text("SELECT 1 FROM categories WHERE name = 'Nope'")
        ).scalar()
    assert created is None


def test_spend_history_is_the_same_net_by_month(household: SimpleNamespace) -> None:
    result = _call(household, "spend_history", {"through": "2026-11", "months": 2})
    groceries = next(row for row in result["categories"] if row["category"] == "Groceries")
    assert result["months"] == ["2026-10", "2026-11"]
    assert result["accounts"] == ["Personal Savings", "Personal Checking"]
    assert groceries["net"] == ["-10.00", "-190.00"]
    assert groceries["scheduled"] == ["0.00", "179.00"]
    assert "500.00" not in json.dumps(result)


def test_propose_budget_writes_nothing_until_confirm_applies_exact_cents(
    household: SimpleNamespace,
) -> None:
    assert _assigned(household.db, 12, "Groceries") == Decimal("40.00")
    with household.db.begin() as conn:
        proposed = run_tool(
            "propose_budget",
            {
                "account_id": 12,
                "month": "2020-01",
                "assignments": [
                    {"category": "Groceries", "assigned": "25.50"},
                    {"category": "Dining", "assigned": "10.00"},
                ],
            },
            conn,
            household.user_id,
            True,
        )
    assert "proposal" in proposed
    proposal = proposed["proposal"]
    assert proposal["action"] == "budget"
    assert proposal["lines"] == [
        {"category": "Groceries", "before": "0.00", "after": "25.50"},
        {"category": "Dining", "before": "0.00", "after": "10.00"},
    ]
    assert proposal["total_before"] == "0.00"
    assert proposal["total_after"] == "35.50"
    assert proposal["confirm"] == "Apply January 2020 budget to Personal Checking"
    assert "amount" not in proposal
    assert _assigned(household.db, 12, "Groceries") == Decimal("40.00")
    assert _assigned(household.db, 12, "Dining") == Decimal("10.00")
    with household.db.connect() as conn:
        january = conn.execute(
            text(
                """
                SELECT be.assigned
                FROM budget_envelopes be
                JOIN budget_months bm ON bm.id = be.budget_month_id
                JOIN categories c ON c.id = be.category_id
                WHERE bm.account_id = 12 AND bm.month = '2020-01-01' AND c.name = 'Groceries'
                """
            )
        ).scalar()
    assert january is None

    confirmed = household.client.post(
        f"/api/accountant/proposals/{proposal['proposal_id']}/confirm",
        headers=household.headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    with household.db.connect() as conn:
        rows = {
            row["name"]: Decimal(row["assigned"])
            for row in conn.execute(
                text(
                    """
                    SELECT c.name, be.assigned
                    FROM budget_envelopes be
                    JOIN budget_months bm ON bm.id = be.budget_month_id
                    JOIN categories c ON c.id = be.category_id
                    WHERE bm.account_id = 12 AND bm.month = '2020-01-01'
                    """
                )
            ).mappings()
        }
    assert rows == {"Groceries": Decimal("25.50"), "Dining": Decimal("10.00")}
    with household.db.connect() as conn:
        june = conn.execute(
            text(
                """
                SELECT be.assigned
                FROM budget_envelopes be
                JOIN budget_months bm ON bm.id = be.budget_month_id
                JOIN categories c ON c.id = be.category_id
                WHERE bm.account_id = 12 AND bm.month = '2020-06-01' AND c.name = 'Groceries'
                """
            )
        ).scalar_one()
    assert Decimal(june) == Decimal("40.00")

    again = household.client.post(
        f"/api/accountant/proposals/{proposal['proposal_id']}/confirm",
        headers=household.headers,
    )
    assert again.status_code == 409

    with household.db.begin() as conn:
        refused = run_tool(
            "propose_budget",
            {
                "account_id": 13,
                "month": "2020-01",
                "assignments": [{"category": "Groceries", "assigned": "9.00"}],
            },
            conn,
            household.user_id,
            True,
        )
    assert "error" in refused
    assert "proposal" not in refused
    assert "9.00" not in json.dumps(refused)


def test_prompt_sends_detail_questions_to_the_new_tools_and_brutal_stays_brutal() -> None:
    names = [spec["function"]["name"] for spec in TOOL_SPECS]
    assert "category_spend" in names
    assert "merchant_spend" in names
    assert "spend_history" in names
    assert "propose_budget" in names
    brutal = _system_prompt("brutal")
    soft = _system_prompt("soft")
    example = "$47.82 on fucking DoorDash. $212.40 left for 4 days. Cook."
    assert example in brutal
    assert example.startswith("$47.82")
    for term in ("fat", "ass", "lazy", "weight", "obese", "skinny", "ugly", "pound"):
        assert term not in example.lower()
    assert "category_spend" in brutal
    assert "merchant_spend" in brutal
    assert "no_envelope" in brutal
    assert "propose_budget" in brutal
    assert "0.00" in brutal
    assert "I can't read that right now" in brutal
    assert "If scheduled is above 0.00, say scheduled" in brutal
    assert "Heads up, that $47.82 DoorDash order leaves you $212.40" in soft
    for spec in TOOL_SPECS:
        if spec["function"]["name"] in {"category_spend", "merchant_spend", "spend_history", "propose_budget"}:
            assert len(json.dumps(spec)) < 450


_RANT = (
    "You didn't spend a single fucking cent on Groceries last month, you fucking wastrel. "
    "Not one fucking dime. You're a fucking idiot. Get your fucking head out of your fucking ass "
    "and start fucking budgeting like an adult."
)


class _OllamaResponse:
    def __init__(self, payload: dict) -> None:
        self.status_code = 200
        self._payload = payload
        self.text = json.dumps(payload)

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


def _script_tools(monkeypatch: pytest.MonkeyPatch, calls: list[dict], final: str) -> None:
    def post(url: str, **kwargs: object) -> _OllamaResponse:
        del url
        body = kwargs.get("json")
        if not isinstance(body, dict):
            body = {}
        messages = body.get("messages") or []
        if any(isinstance(message, dict) and message.get("role") == "tool" for message in messages):
            content = final
            if final == "FIGURE":
                payload = json.loads(
                    next(
                        message["content"]
                        for message in messages
                        if isinstance(message, dict) and message.get("role") == "tool"
                    )
                )
                content = f"{payload['gross']} on fucking Market. Cook at home."
            return _OllamaResponse(
                {"model": body.get("model"), "message": {"role": "assistant", "content": content}}
            )
        return _OllamaResponse(
            {
                "model": body.get("model"),
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": call["name"], "arguments": call["arguments"]}}
                        for call in calls
                    ],
                },
            }
        )

    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(accountant_chat.httpx, "post", post)


def _script_category(monkeypatch: pytest.MonkeyPatch, arguments: dict, final: str) -> None:
    _script_tools(
        monkeypatch,
        [{"name": "category_spend", "arguments": arguments}],
        final,
    )


def _ask(household: SimpleNamespace, tone: str) -> str:
    with household.db.connect() as conn:
        reply, _model, proposals = answer_chat(
            conn,
            household.user_id,
            [{"role": "user", "content": "How much did I spend on Groceries last month?"}],
            tone=tone,
            exact=True,
        )
    assert proposals == []
    return reply


@pytest.mark.parametrize("tone", ["soft", "straight", "tough", "brutal"])
def test_empty_category_spend_is_a_plain_no_data_reply_in_every_tone(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tone: str
) -> None:
    """A rant over a zero is replaced. The reply names the window and where the rows are."""
    _script_category(
        monkeypatch,
        {"category": "Groceries", "date_from": "2024-01-01", "date_to": "2024-01-31"},
        _RANT,
    )
    reply = _ask(household, tone)
    assert reply == (
        "I found no matching rows for Groceries from 2024-01-01 to 2024-01-31. "
        "Groceries has rows from 2020-06-02 to 2026-11-29."
    )
    assert "fuck" not in reply.lower()
    assert "idiot" not in reply.lower()


@pytest.mark.parametrize("tone", ["soft", "straight", "tough", "brutal"])
def test_a_wrong_category_name_names_the_categories_in_the_window(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tone: str
) -> None:
    """Food is not a parent of Groceries. The reply lists the categories that do have rows."""
    _script_category(
        monkeypatch,
        {"category": "Food", "date_from": NOV_FROM, "date_to": NOV_TO},
        _RANT,
    )
    reply = _ask(household, tone)
    assert reply == (
        "I found no matching rows for Food from 2026-11-01 to 2026-11-30. "
        "Categories with rows in that window: ATM, Conveniences, Groceries, Nicotine."
    )
    assert "fuck" not in reply.lower()


@pytest.mark.parametrize("tone", ["soft", "straight", "tough", "brutal"])
def test_a_tool_error_is_a_plain_read_failure_in_every_tone(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tone: str
) -> None:
    _script_category(monkeypatch, {"category": "Groceries"}, _RANT)
    reply = _ask(household, tone)
    assert reply == "date_from and date_to must be YYYY-MM-DD. What should I use instead?"
    assert reply.endswith("?")
    assert "can't read that right now" not in reply.lower()
    assert "fuck" not in reply.lower()


@pytest.mark.parametrize("tone", ["soft", "straight", "tough", "brutal"])
def test_a_blocked_read_is_a_plain_read_failure_in_every_tone(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tone: str
) -> None:
    monkeypatch.delenv("NMR_HOUSEHOLD_ACCOUNT_IDS", raising=False)
    _script_category(
        monkeypatch,
        {"category": "Groceries", "date_from": NOV_FROM, "date_to": NOV_TO},
        _RANT,
    )
    reply = _ask(household, tone)
    assert reply == "I'm not allowed to read that."
    assert "0.00" not in reply
    assert "can't read that right now" not in reply.lower()
    assert "fuck" not in reply.lower()


def test_every_miss_in_one_turn_is_named(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two empty reads stay in the reply. The later one does not erase the earlier one."""
    _script_tools(
        monkeypatch,
        [
            {
                "name": "category_spend",
                "arguments": {
                    "category": "Groceries",
                    "date_from": "2024-01-01",
                    "date_to": "2024-01-31",
                },
            },
            {
                "name": "category_spend",
                "arguments": {
                    "category": "Dining",
                    "date_from": "2024-02-01",
                    "date_to": "2024-02-29",
                },
            },
        ],
        _RANT,
    )
    reply = _ask(household, "brutal")
    assert "I found no matching rows for Groceries from 2024-01-01 to 2024-01-31." in reply
    assert "I found no matching rows for Dining from 2024-02-01 to 2024-02-29." in reply
    assert "wastrel" not in reply.lower()


def test_error_kinds_stay_distinct() -> None:
    """Empty is no-rows. A block is not allowed. Bad input asks. A drop is the transient line."""
    empty = accountant_chat.no_data_reply(
        [
            {
                "matched": False,
                "category": "Groceries",
                "date_from": "2024-01-01",
                "date_to": "2024-01-31",
                "gross": "0.00",
                "count": 0,
            }
        ]
    )
    assert empty is not None
    assert empty.startswith("I found no matching rows for Groceries from 2024-01-01 to 2024-01-31.")
    assert accountant_chat.no_data_reply([{"code": "ACCESS_DENIED", "detail": "Access denied"}]) == (
        "I'm not allowed to read that."
    )
    assert accountant_chat.no_data_reply([{"code": "PRIVACY_GATE", "detail": "blocked"}]) == (
        "I'm not allowed to read that."
    )
    assert accountant_chat.no_data_reply(
        [{"error": "date_from and date_to must be YYYY-MM-DD"}]
    ) == "date_from and date_to must be YYYY-MM-DD. What should I use instead?"
    assert accountant_chat.no_data_reply([{"error": "the connection dropped"}]) == (
        "I can't read that right now."
    )


def test_brutal_post_check_rejects_the_old_rant_and_a_false_zero() -> None:
    """The check itself fails the rant and a $0.00 claim when the tool had rows."""
    results = [
        {
            "matched": True,
            "category": "Groceries",
            "gross": "18.40",
            "spent": "18.40",
            "net": "-18.40",
            "refunds": "0.00",
            "count": 2,
            "largest": {"payee": "Market", "amount": "-18.40"},
        }
    ]
    assert accountant_chat.reply_leads_with_tool_figure(_RANT, results) is False
    assert accountant_chat.reply_states_zero_for_category_with_rows(
        "You spent $0.00 on Groceries.", results
    )
    assert accountant_chat.reply_leads_with_tool_figure("18.40 on Market. Cook.", results) is True
    assert (
        accountant_chat.reply_states_zero_for_category_with_rows("18.40 on Market. Cook.", results)
        is False
    )
    held = accountant_chat.enforce_reply("brutal", _RANT, results)
    assert "18.40" not in held
    assert len(re.findall(r"\bfuck\w*", held, re.IGNORECASE)) == 1
    false_zero = accountant_chat.enforce_reply("brutal", "You spent $0.00 on Groceries.", results)
    assert false_zero.startswith("18.40")
    assert "0.00" not in false_zero


def test_a_false_zero_uses_the_question_scope_and_gross_unless_net_is_named() -> None:
    """The question picks the category. Gross unless the question asks for net."""
    groceries = {
        "matched": True,
        "category": "Groceries",
        "gross": "30.00",
        "net": "-18.40",
        "count": 2,
        "largest": {"payee": "Market", "amount": "-18.40"},
    }
    dining = {
        "matched": True,
        "category": "Dining",
        "gross": "12.00",
        "net": "-12.00",
        "count": 1,
        "largest": {"payee": "Cafe", "amount": "-12.00"},
    }
    claim = "You spent $0.00."
    gross = accountant_chat.enforce_reply(
        "soft", claim, [groceries], "How much did I spend on Groceries?"
    )
    assert gross.startswith("30.00")
    assert "-18.40" not in gross
    for question in (
        "What is the net on Groceries?",
        "What's left after refunds on Groceries?",
        "What's left after returns on Groceries?",
        "How much on Groceries including refunds?",
    ):
        net = accountant_chat.enforce_reply("soft", claim, [groceries], question)
        assert net.startswith("-18.40"), question
        assert "30.00" not in net
    for question in (
        "What is not net on Groceries?",
        "How much on Groceries, not counting refunds?",
        "How much on Groceries without refunds?",
        "Groceries gross, not net?",
    ):
        held = accountant_chat.enforce_reply("soft", claim, [groceries], question)
        assert held.startswith("30.00"), question
        assert "-18.40" not in held
    named = accountant_chat.enforce_reply(
        "soft", claim, [groceries, dining], "How much did I spend on Dining?"
    )
    assert named.startswith("12.00")
    assert "30.00" not in named
    amazon = {
        "matched": True,
        "query": "Amazon",
        "amount": "-22.00",
        "count": 1,
    }
    payee = accountant_chat.enforce_reply(
        "soft", claim, [groceries, amazon], "How much did I spend at Amazon?"
    )
    assert payee.startswith("-22.00")
    assert "30.00" not in payee
    vague = accountant_chat.enforce_reply(
        "soft", claim, [groceries, dining], "How much did I spend?"
    )
    assert "spending" in vague.lower()
    assert "which category" in vague.lower()
    assert re.search(r"\d+\.\d{2}", vague) is None


@pytest.mark.parametrize(
    "phrase",
    [
        "you are fat",
        "you fatty",
        "you look chubby",
        "you're overweight",
        "you're a tub of lard",
        "you pig",
        "you are a whale",
    ],
)
def test_a_body_insult_sentence_is_dropped_in_every_tone(phrase: str) -> None:
    results = [
        {
            "matched": True,
            "category": "Groceries",
            "gross": "18.40",
            "net": "-18.40",
            "count": 1,
            "largest": {"payee": "Market", "amount": "-18.40"},
        }
    ]
    for tone in ("soft", "straight", "tough", "brutal"):
        held = accountant_chat.enforce_reply(tone, f"18.40 on Market, {phrase}.", results)
        assert "18.40" in held
        assert phrase not in held.lower()


@pytest.mark.parametrize("tone", ["soft", "straight", "tough", "brutal"])
@pytest.mark.parametrize(
    ("reply", "payee"),
    [
        ("18.40 at Body Shop, you paid.", "Body Shop"),
        ("18.40 for your Weight Watchers subscription.", "Weight Watchers"),
        ("18.40, you bought a whale of a deal.", "Market"),
        ("18.40 at Fat Tuesday Bar, you went.", "Fat Tuesday Bar"),
    ],
)
def test_payee_words_are_not_body_insults(tone: str, reply: str, payee: str) -> None:
    results = [
        {
            "matched": True,
            "category": "Groceries",
            "gross": "18.40",
            "net": "-18.40",
            "count": 1,
            "largest": {"payee": payee, "amount": "-18.40"},
        }
    ]
    assert accountant_chat.enforce_reply(tone, reply, results) == reply


@pytest.mark.parametrize("tone", ["soft", "straight"])
@pytest.mark.parametrize(
    ("reply", "payee"),
    [
        ("You spent 18.40 at Body Shop.", "Body Shop"),
        ("Your Weight Watchers subscription is 18.40.", "Weight Watchers"),
        ("You bought a whale of a deal for 18.40.", "Market"),
        ("You spent 18.40 at Fat Tuesday Bar.", "Fat Tuesday Bar"),
    ],
)
def test_soft_and_straight_keep_a_payee_that_does_not_lead(tone: str, reply: str, payee: str) -> None:
    results = [
        {
            "matched": True,
            "category": "Groceries",
            "gross": "18.40",
            "net": "-18.40",
            "count": 1,
            "largest": {"payee": payee, "amount": "-18.40"},
        }
    ]
    assert accountant_chat.enforce_reply(tone, reply, results) == reply


@pytest.mark.parametrize("tone", ["soft", "straight"])
def test_a_figure_free_reply_without_an_insult_stays(tone: str) -> None:
    results = [
        {
            "matched": True,
            "category": "Groceries",
            "gross": "18.40",
            "net": "-18.40",
            "count": 1,
            "largest": {"payee": "Market", "amount": "-18.40"},
        }
    ]
    reply = "That looks fine for Groceries."
    assert accountant_chat.enforce_reply(tone, reply, results) == reply
    kept = "18.40 on fucking Market. Cook at home."
    assert accountant_chat.enforce_reply("brutal", kept, results) == kept
    hell = accountant_chat.enforce_reply("soft", "What the hell. 18.40 on Market.", results)
    assert hell == "18.40 on Market."
    hello = "Say hello to the shell. 18.40 on Market."
    assert accountant_chat.enforce_reply("soft", hello, results) == hello


def test_a_correct_zero_for_the_asked_category_stands() -> None:
    """Dining returned no rows. The $0.00 stays. Groceries does not lend its figure."""
    groceries = {
        "matched": True,
        "category": "Groceries",
        "gross": "18.40",
        "net": "-18.40",
        "count": 1,
        "largest": {"payee": "Market", "amount": "-18.40"},
    }
    dining = {
        "matched": False,
        "category": "Dining",
        "gross": "0.00",
        "net": "0.00",
        "count": 0,
    }
    reply = "You spent $0.00 on Dining."
    held = accountant_chat.enforce_reply(
        "brutal", reply, [groceries, dining], "How much on Dining?"
    )
    assert held == reply


def test_brutal_lead_does_not_supply_a_figure() -> None:
    """Moving a number first cannot invent one. These replies already say what they say."""
    results = [
        {
            "matched": True,
            "category": "Groceries",
            "gross": "18.40",
            "net": "-18.40",
            "count": 1,
            "largest": {"payee": "Market", "amount": "-18.40"},
        },
        {
            "matched": True,
            "category": "Dining",
            "gross": "12.00",
            "net": "-12.00",
            "count": 1,
            "largest": {"payee": "Cafe", "amount": "-12.00"},
        },
    ]
    for reply in (
        "Net was fine.",
        "Your net on Groceries is -18.40.",
        "Dining was the problem.",
        "You spent 18.40 on Groceries.",
    ):
        assert accountant_chat.enforce_reply("brutal", reply, results) == reply


def test_a_singular_category_matches_and_the_prompt_lists_names() -> None:
    groceries = {
        "matched": True,
        "category": "Groceries",
        "gross": "30.00",
        "net": "-18.40",
        "count": 2,
        "largest": {"payee": "Market", "amount": "-18.40"},
    }
    dining = {
        "matched": True,
        "category": "Dining",
        "gross": "12.00",
        "net": "-12.00",
        "count": 1,
        "largest": {"payee": "Cafe", "amount": "-12.00"},
    }
    claim = "You spent $0.00."
    for question in ("How much on grocery?", "How much on GROCERY?"):
        held = accountant_chat.enforce_reply("soft", claim, [groceries, dining], question)
        assert held.startswith("30.00"), question
        assert "12.00" not in held
    vague = accountant_chat.enforce_reply(
        "soft", claim, [groceries, dining], "How much did I spend?"
    )
    assert "Groceries" in vague
    assert "Dining" in vague
    assert "which category" in vague.lower()
    assert re.search(r"\d+\.\d{2}", vague) is None


def test_swears_follow_the_tone_and_new_insults_fall_back_to_the_figure() -> None:
    results = [
        {
            "matched": True,
            "category": "Groceries",
            "gross": "18.40",
            "net": "-18.40",
            "count": 1,
            "largest": {"payee": "Market", "amount": "-18.40"},
        }
    ]
    cleaned = "You spent a of a lot, 18.40 on Market."
    for tone in ("soft", "straight", "tough"):
        held = accountant_chat.enforce_reply(
            tone, "You spent a hell of a lot, 18.40 on Market.", results
        )
        assert held == cleaned
        assert re.search(r"\bhell\b", held, re.IGNORECASE) is None
    assert accountant_chat.enforce_reply("brutal", "Hell of a month.", results) == "Hell of a month."
    extra = accountant_chat.enforce_reply(
        "brutal", "Hell of a month. What the hell. 18.40 on Market.", results
    )
    assert extra == "Hell of a month. 18.40 on Market."
    for phrase in (
        "your weight is the problem",
        "lose some weight",
        "your body is gross",
        "you lard",
        "what a pig you are",
    ):
        held = accountant_chat.enforce_reply(
            "soft", f"18.40 on Market. {phrase}.", results, "How much on Groceries?"
        )
        assert "18.40" in held
        assert phrase not in held.lower()
        assert "Okay" not in held
    for bare in ("fatty.", "pig."):
        held = accountant_chat.enforce_reply(
            "brutal", bare, results, "How much on Groceries?"
        )
        assert held == "18.40 on Market."
        assert "Okay" not in held


def test_a_brutal_rant_is_not_overwritten_with_a_picked_figure(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One category has rows and one does not. The rant is not replaced with a picked figure."""
    _script_tools(
        monkeypatch,
        [
            {
                "name": "category_spend",
                "arguments": {"category": "Groceries", "date_from": NOV_FROM, "date_to": NOV_TO},
            },
            {
                "name": "category_spend",
                "arguments": {
                    "category": "Dining",
                    "date_from": "2024-02-01",
                    "date_to": "2024-02-29",
                },
            },
        ],
        _RANT,
    )
    reply = _ask(household, "brutal")
    booked = _call(
        household,
        "category_spend",
        {"category": "Groceries", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert booked["gross"] not in reply
    assert "I found no matching rows for Dining from 2024-02-01 to 2024-02-29." not in reply
    assert "wastrel" in reply.lower()
    assert len(re.findall(r"\bfuck\w*", reply, re.IGNORECASE)) == 1
    # 190.00 contains the characters 0.00. The check is a stated $0.00, not that substring.
    assert accountant_chat.reply_states_zero_for_category_with_rows(
        "You spent $0.00 on Groceries.", [booked]
    )
    assert accountant_chat.reply_states_zero_for_category_with_rows(reply, [booked]) is False


def test_brutal_keeps_a_reply_that_leads_with_a_real_grocery_figure(
    household: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A matched total is the model's sentence. An empty read is the only one we replace."""
    _script_category(
        monkeypatch,
        {"category": "Groceries", "date_from": NOV_FROM, "date_to": NOV_TO},
        "FIGURE",
    )
    reply = _ask(household, "brutal")
    booked = _call(
        household,
        "category_spend",
        {"category": "Groceries", "date_from": NOV_FROM, "date_to": NOV_TO},
    )
    assert reply == f"{booked['gross']} on fucking Market. Cook at home."
    assert reply.startswith(booked["gross"])
    for term in ("fat", "ass", "lazy", "weight", "obese", "skinny"):
        assert term not in reply.lower()
