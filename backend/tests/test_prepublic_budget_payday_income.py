"""Budget Guard RTA cover, due planned income, and PAYDAY false positives.

Synthetic accounts and amounts only.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import available, is_processing_row, unposted_counts
from app.domain.income_type import counts_as_payday
from app.domain.payroll_marks import text_marks_non_payroll
from tests.test_budget_guard import MONTH, TODAY, _admin_headers, _assign, _freeze, _seed_household, _spend
from tests.test_envelopes import _seed_account


def test_utilities_tokens_are_non_payroll() -> None:
    assert text_marks_non_payroll("utilities")
    assert text_marks_non_payroll("Utility reimbursement")
    assert counts_as_payday(None, ["Income"], "Roommate utilities") is False
    assert counts_as_payday("payroll", ["Income"], "Acme Payroll", memo="January utilities share") is False
    assert counts_as_payday(None, ["Utilities"], "Alex") is False
    assert counts_as_payday(None, ["Income"], "Acme Payroll") is True
    assert counts_as_payday("bonus", ["Income"], "Year end bonus") is True


def test_planned_income_is_processing_only_once_due() -> None:
    today = date(2026, 10, 25)
    future = {
        "amount": Decimal("1600.00"),
        "status": "planned",
        "posted_on": None,
        "occurred_on": date(2026, 11, 1),
        "source": "manual",
        "processing": False,
    }
    due = {**future, "occurred_on": today}
    overdue = {**future, "occurred_on": date(2026, 10, 24)}
    imported = {**due, "source": "import", "import_key": None}
    assert is_processing_row(future, today) is False
    assert is_processing_row(due, today) is True
    assert is_processing_row(overdue, today) is True
    assert is_processing_row(imported, today) is False
    assert unposted_counts(due, today) is True
    assert unposted_counts(future, today) is False


def test_budget_guard_covers_overspend_from_ready_to_assign(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    headers = _admin_headers(client)
    income = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": "400.00",
            "occurred_on": "2026-09-01",
            "posted_on": "2026-09-01",
            "payee": "Fixture Pay",
            "status": "cleared",
            "splits": [{"category": "Income", "amount": "400.00"}],
        },
    )
    assert income.status_code == 200, income.text
    _assign(client, headers, "Household", "0.00")
    _spend(client, headers, "Household", "80.00", "Demo Hardware")
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": 12, "month": MONTH},
    )
    assert envelopes.status_code == 200, envelopes.text
    rta = Decimal(envelopes.json()["ready_to_assign"])
    assert rta > 0
    response = client.post(
        "/api/budget-guard/rebalance",
        headers=headers,
        json={"account_id": 12, "month": MONTH},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["moves"], body
    covered = [move for move in body["moves"] if move["to_category"] == "Household"]
    assert covered
    assert sum(Decimal(move["amount"]) for move in covered) >= Decimal("80.00")


def test_due_planned_income_counts_in_available_and_marks_processing(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    today = date(2026, 9, 24)
    monkeypatch.setattr("app.domain.balance.business_today", lambda: today)
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: today)
    monkeypatch.setattr("app.domain.ledger.business_today", lambda: today)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    statement = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-01", "ending_balance": "100.00"},
    )
    assert statement.status_code == 200, statement.text
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "250.00",
            "occurred_on": today.isoformat(),
            "payee": "Fixture Paycheck",
            "status": "planned",
            "splits": [{"category": "Income", "amount": "250.00"}],
        },
    )
    assert created.status_code == 200, created.text
    future = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "90.00",
            "occurred_on": "2026-09-30",
            "payee": "Later Pay",
            "status": "planned",
            "splits": [{"category": "Income", "amount": "90.00"}],
        },
    )
    assert future.status_code == 200, future.text

    row = {
        "amount": Decimal("250.00"),
        "status": "planned",
        "posted_on": None,
        "occurred_on": today,
        "processing": False,
        "source": "manual",
    }
    assert unposted_counts(row, today) is True
    future_row = {**row, "amount": Decimal("90.00"), "occurred_on": date(2026, 9, 30)}
    assert unposted_counts(future_row, today) is False

    with db.connect() as conn:
        cash = available(conn, account_id, today, today=today)
    assert cash == Decimal("350.00")

    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id},
    )
    assert listed.status_code == 200, listed.text
    due = next(item for item in listed.json()["entries"] if item["payee"] == "Fixture Paycheck")
    later = next(item for item in listed.json()["entries"] if item["payee"] == "Later Pay")
    assert due["processing"] is True
    assert later["processing"] is False

    balance = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": today.isoformat()},
    )
    assert balance.status_code == 200, balance.text
    assert balance.json()["available"] == "350.00"


def test_runway_utilities_reimbursement_is_not_payday(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    today = date(2026, 12, 21)
    monkeypatch.setattr("app.domain.balance.business_today", lambda: today)
    monkeypatch.setattr("app.domain.projection.business_today", lambda: today)
    monkeypatch.setattr("app.domain.runway.business_today", lambda: today)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    statement = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-12-01", "ending_balance": "400.00"},
    )
    assert statement.status_code == 200, statement.text
    roommate = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "180.00",
            "occurred_on": "2027-01-01",
            "payee": "Alex",
            "memo": "January utilities share",
            "status": "planned",
            "splits": [{"category": "Income", "amount": "180.00"}],
        },
    )
    assert roommate.status_code == 200, roommate.text
    payroll = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "2650.00",
            "occurred_on": "2027-01-02",
            "payee": "Acme Payroll",
            "status": "planned",
            "splits": [{"category": "Income", "amount": "2650.00"}],
        },
    )
    assert payroll.status_code == 200, payroll.text
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": "2027-01-05"},
    )
    assert projection.status_code == 200, projection.text
    body = projection.json()
    rows = (body.get("upcoming") or []) + (body.get("processing") or []) + (body.get("overdue") or [])
    by_payee = {row["payee"]: row for row in rows}
    assert by_payee["Alex"]["is_payday"] is False
    assert by_payee["Acme Payroll"]["is_payday"] is True

    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 30},
    )
    assert runway.status_code == 200, runway.text
    payday_dates = runway.json()["payday_dates"]
    assert "2027-01-01" not in payday_dates
    assert "2027-01-02" in payday_dates
