"""NMR-488: a month that has not started can be projected.

Ready to Assign for that month includes its planned income and its cleared
income. The month that has already started keeps the open-month figure:
planned pay is already in it once (NMR-267) and is not added again.
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.domain.balance import available, projected
from tests.test_budget_month_lifecycle import _assign_category, _freeze_business_today
from tests.test_envelopes import _admin_headers, _envelopes, _seed_account
from tests.test_housing_rollover import _income_amount
from tests.test_month_flow import _planned_income


def _summary(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> dict:
    response = client.get(
        f"/api/accounts/{account_id}/month-summary",
        headers=headers,
        params={"month": month},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_future_month_planned_income_turns_ready_to_assign_positive(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    today = date(2026, 9, 30)
    _freeze_business_today(monkeypatch, today)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-09-01", "50.00", "Paycheck")
    _income_amount(client, headers, account_id, "2026-10-02", "25.00", "Cleared deposit")
    _planned_income(
        client,
        headers,
        account_id,
        amount="400.00",
        occurred_on="2026-10-15",
        payee="Payroll",
    )
    _assign_category(client, headers, account_id, "2026-10", "Groceries", "200.00")

    october = _envelopes(client, headers, account_id, "2026-10")
    from_last = Decimal(str(october["from_last_month"]))
    cleared = Decimal(str(october["income_cleared"]))
    planned = Decimal(str(october["income_planned"]))
    assigned = Decimal("200.00")
    without_planned = from_last + cleared - assigned
    with_planned = from_last + cleared + planned - assigned

    assert from_last == Decimal("50.00")
    assert cleared == Decimal("25.00")
    assert planned == Decimal("400.00")
    assert without_planned < 0
    assert with_planned > 0
    assert Decimal(str(october["ready_to_assign"])) == with_planned
    assert Decimal(str(october["ready_to_assign"])) != without_planned

    groceries = next(row for row in october["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["assigned"])) == assigned
    with db.connect() as conn:
        october_cash = projected(conn, account_id, date(2026, 10, 31), today=today)
    assert Decimal(str(october["to_next_month"])) == october_cash
    assert Decimal(str(october["to_next_month"])) == Decimal("450.00")
    assert Decimal(str(october["to_next_month"])) != Decimal(str(october["ready_to_assign"]))

    summary = _summary(client, headers, account_id, "2026-10")
    assert Decimal(str(summary["ready_to_assign"])) == Decimal(str(october["ready_to_assign"]))
    assert Decimal(str(summary["from_last_month"])) == from_last
    assert Decimal(str(summary["to_next_month"])) == Decimal(str(october["to_next_month"]))


def test_current_month_ready_to_assign_does_not_add_planned_income(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """September planned pay stays in the open-month figure once.

    NMR-488 does not add that planned income again, and does not drop it.
    A later month's planned paycheck is not this month's Ready to Assign.
    """
    today = date(2026, 9, 30)
    _freeze_business_today(monkeypatch, today)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-09-01", "100.00", "Paycheck")
    _planned_income(
        client,
        headers,
        account_id,
        amount="1776.57",
        occurred_on="2026-09-15",
        payee="Payroll",
    )
    _planned_income(
        client,
        headers,
        account_id,
        amount="9784.20",
        occurred_on="2026-10-15",
        payee="October payroll",
    )

    september = _envelopes(client, headers, account_id, "2026-09")
    cleared = Decimal(str(september["income_cleared"]))
    planned = Decimal(str(september["income_planned"]))
    from_last = Decimal(str(september["from_last_month"]))
    open_month = from_last + cleared + planned
    cleared_only = from_last + cleared
    counted_twice = from_last + cleared + planned + planned

    assert from_last == Decimal("0.00")
    assert cleared == Decimal("100.00")
    assert planned == Decimal("1776.57")
    assert Decimal(str(september["ready_to_assign"])) == open_month
    assert Decimal(str(september["ready_to_assign"])) != cleared_only
    assert Decimal(str(september["ready_to_assign"])) != counted_twice
    assert Decimal(str(september["ready_to_assign"])) != open_month + Decimal("9784.20")

    summary = _summary(client, headers, account_id, "2026-09")
    assert Decimal(str(summary["ready_to_assign"])) == Decimal(str(september["ready_to_assign"]))
    with db.connect() as conn:
        september_cash = available(conn, account_id, date(2026, 9, 30), today=today)
    assert Decimal(str(september["to_next_month"])) == september_cash
    assert Decimal(str(september["to_next_month"])) == Decimal("1876.57")
    assert Decimal(str(september["to_next_month"])) == open_month
