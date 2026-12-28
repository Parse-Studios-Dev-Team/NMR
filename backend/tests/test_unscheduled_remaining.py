"""NMR-391: unscheduled remaining for the selected month honesty chip."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from tests.test_budget_month_lifecycle import _assign_category, _open_month, _spend
from tests.test_envelopes import _admin_headers, _income, _seed_account


def _today_is_september(monkeypatch) -> None:
    from app.domain import projection as projection_mod

    monkeypatch.setattr(projection_mod, "business_today", lambda: date(2026, 9, 13))


def _plan(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    category: str,
    amount: str,
    *,
    payee: str = "Bill",
    debt_id: int | None = None,
) -> None:
    payload = {
        "account_id": account_id,
        "amount": f"-{amount}",
        "occurred_on": occurred_on,
        "payee": payee,
        "status": "planned",
        "splits": [{"category": category, "amount": amount}],
    }
    if debt_id is not None:
        payload["debt_id"] = debt_id
    response = client.post("/api/ledger", headers=headers, json=payload)
    assert response.status_code == 200, response.text


def _projection(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    month: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict:
    params: dict[str, str | int] = {"account_id": account_id}
    if month is not None:
        params["month"] = month
    if date_from is not None:
        params["from"] = date_from
    if date_to is not None:
        params["to"] = date_to
    response = client.get("/api/projection", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _fund_december(client: TestClient, headers: dict[str, str], account_id: int) -> None:
    _income(client, headers, account_id, "2026-09-01")
    _income(client, headers, account_id, "2026-12-01")
    _open_month(client, headers, account_id, "2026-12")
    _assign_category(client, headers, account_id, "2026-12", "Groceries", "350.00")
    _assign_category(client, headers, account_id, "2026-12", "Dining", "410.00")
    _assign_category(client, headers, account_id, "2026-12", "Utilities", "200.00")
    _assign_category(client, headers, account_id, "2026-12", "Insurance", "480.00")
    _assign_category(client, headers, account_id, "2026-12", "Debt", "2500.00")
    _plan(client, headers, account_id, "2026-12-15", "Insurance", "480.00", payee="Acme Insurance")
    created = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Acme Loan",
            "type": "student",
            "current_balance": "18400.00",
            "apr": "5.50",
            "minimum_payment": "220.00",
            "due_day": 18,
            "funding_account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text
    _plan(
        client,
        headers,
        account_id,
        "2026-12-18",
        "Debt",
        "220.00",
        payee="Acme Loan",
        debt_id=created.json()["id"],
    )


def test_unscheduled_remaining_includes_utilities_and_skips_scheduled_debt(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _today_is_september(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _fund_december(client, headers, account_id)
    body = _projection(client, headers, account_id, month="2026-12", date_from="2026-12-01", date_to="2026-12-31")
    summary = body["summary"]
    assert Decimal(str(summary["leftover_discretionary"])) == Decimal("760.00")
    assert Decimal(str(summary["envelope_remaining"])) == Decimal("3460.00")
    assert Decimal(str(summary["unscheduled_remaining"])) == Decimal("960.00")
    assert summary["unscheduled_highlight"] == {"category": "Dining", "remaining": "410.00"}


def test_unscheduled_remaining_keys_off_selected_month_not_business_today(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _today_is_september(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _open_month(client, headers, account_id, "2026-09")
    _assign_category(client, headers, account_id, "2026-09", "Groceries", "180.00")
    _spend(client, headers, account_id, "2026-09-10", "Groceries", "30.00")
    _fund_december(client, headers, account_id)

    september = _projection(client, headers, account_id, month="2026-09")
    december = _projection(
        client,
        headers,
        account_id,
        month="2026-12",
        date_from="2026-12-01",
        date_to="2026-12-31",
    )
    assert Decimal(str(september["summary"]["unscheduled_remaining"])) == Decimal("150.00")
    assert september["summary"]["unscheduled_highlight"] == {
        "category": "Groceries",
        "remaining": "150.00",
    }
    assert Decimal(str(december["summary"]["unscheduled_remaining"])) == Decimal("960.00")
    assert Decimal(str(december["summary"]["leftover_discretionary"])) == Decimal("760.00")


def test_unscheduled_remaining_is_zero_when_month_is_not_started(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _today_is_september(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    body = _projection(
        client,
        headers,
        account_id,
        month="2027-01",
        date_from="2027-01-01",
        date_to="2027-01-31",
    )
    assert Decimal(str(body["summary"]["unscheduled_remaining"])) == Decimal("0.00")
    assert body["summary"]["unscheduled_highlight"] is None
    assert Decimal(str(body["summary"]["leftover_discretionary"])) == Decimal("0.00")
    assert Decimal(str(body["summary"]["envelope_remaining"])) == Decimal("0.00")


def test_unscheduled_remaining_skips_envelope_with_planned_row(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _today_is_september(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-12-01")
    _open_month(client, headers, account_id, "2026-12")
    _assign_category(client, headers, account_id, "2026-12", "Groceries", "350.00")
    _assign_category(client, headers, account_id, "2026-12", "Dining", "410.00")
    _plan(client, headers, account_id, "2026-12-08", "Dining", "40.00", payee="Reservations")
    body = _projection(
        client,
        headers,
        account_id,
        month="2026-12",
        date_from="2026-12-01",
        date_to="2026-12-31",
    )
    assert Decimal(str(body["summary"]["unscheduled_remaining"])) == Decimal("350.00")
    assert body["summary"]["unscheduled_highlight"] == {
        "category": "Groceries",
        "remaining": "350.00",
    }
