"""NMR-525: Left to assign breakdown lines sum to Ready to assign.

Cash carried in is the prior month's ending cash, not that month's leftover
Ready to assign. Income received and pay still expected are Ready to assign
income: linked inbound transfers are left out. Month Flow income still counts
those transfers. The gap is named ``linked_transfer_inflow`` and is not a
term in the equation, so the displayed lines still add up.
"""

from calendar import monthrange
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.domain.balance import available, business_today
from tests.test_budget_month_lifecycle import _open_month
from tests.test_envelopes import _admin_headers, _assign, _envelopes, _seed_account
from tests.test_housing_rollover import _income_amount, _spend_payee
from tests.test_transfer_rta import _seed_account as _seed_named_account
from tests.test_transfer_rta import _transfer


def _month_start(day: date) -> date:
    return date(day.year, day.month, 1)


def _prior_month(month_start: date) -> date:
    if month_start.month == 1:
        return date(month_start.year - 1, 12, 1)
    return date(month_start.year, month_start.month - 1, 1)


def _month_end(month_start: date) -> date:
    last = monthrange(month_start.year, month_start.month)[1]
    return date(month_start.year, month_start.month, last)


def _planned_income(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    amount: str,
) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": "Planned paycheck",
            "status": "planned",
        },
    )
    assert created.status_code == 200, created.text


def _equation(parts: dict[str, str]) -> Decimal:
    return (
        Decimal(parts["cash_carried_in"])
        + Decimal(parts["income_received"])
        + Decimal(parts["pay_still_expected"])
        - Decimal(parts["set_aside"])
        - Decimal(parts["over_budget"])
        + Decimal(parts["released_unused"])
    )


def test_breakdown_sums_with_overspend_planned_pay_and_carry_in(
    client: TestClient, db: Engine
) -> None:
    today = business_today()
    current = _month_start(today)
    prior = _prior_month(current)
    current_key = current.strftime("%Y-%m")
    prior_key = prior.strftime("%Y-%m")
    planned_on = date(current.year, current.month, min(28, _month_end(current).day))

    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, prior.isoformat(), "400.00", "Prior payday")
    _planned_income(
        client,
        headers,
        account_id,
        date(prior.year, prior.month, min(20, _month_end(prior).day)).isoformat(),
        "200.00",
    )
    _income_amount(client, headers, account_id, current.isoformat(), "1000.00", "Payday")
    _planned_income(client, headers, account_id, planned_on.isoformat(), "500.00")
    _open_month(client, headers, account_id, current_key)
    _assign(client, headers, account_id, current_key, "200.00", "Groceries")
    _spend_payee(client, headers, account_id, current.isoformat(), "Groceries", "250.00", "Market")

    prior_body = _envelopes(client, headers, account_id, prior_key)
    body = _envelopes(client, headers, account_id, current_key)
    parts = body["left_to_assign_breakdown"]

    with db.connect() as conn:
        ending_cash = available(conn, account_id, _month_end(prior))

    assert Decimal(parts["cash_carried_in"]) == ending_cash
    assert Decimal(parts["cash_carried_in"]) == Decimal(str(body["from_last_month"]))
    assert Decimal(parts["cash_carried_in"]) == Decimal("600.00")
    assert Decimal(str(prior_body["ready_to_assign"])) == Decimal("600.00")
    assert Decimal(parts["cash_carried_in"]) == Decimal(str(prior_body["ready_to_assign"]))
    assert Decimal(parts["income_received"]) == Decimal("1000.00")
    assert Decimal(parts["pay_still_expected"]) == Decimal("500.00")
    assert Decimal(parts["set_aside"]) == Decimal("200.00")
    assert Decimal(parts["over_budget"]) == Decimal("50.00")
    assert "Groceries" in parts["over_budget_categories"]
    assert Decimal(parts["released_unused"]) == Decimal("0.00")
    assert _equation(parts) == Decimal(parts["left_to_assign"])
    assert Decimal(parts["left_to_assign"]) == Decimal(str(body["ready_to_assign"]))
    assert Decimal(parts["left_to_assign"]) == Decimal("1850.00")


def test_linked_transfer_is_month_flow_income_and_not_an_equation_term(
    client: TestClient, db: Engine
) -> None:
    today = business_today()
    current = _month_start(today)
    current_key = current.strftime("%Y-%m")
    planned_on = date(current.year, current.month, min(20, _month_end(current).day))

    checking = _seed_named_account(db, "Checking")
    savings = _seed_named_account(db, "Savings", "savings")
    headers = _admin_headers(client)
    _transfer(
        client,
        headers,
        checking,
        savings,
        "150.00",
        current.isoformat(),
        dest_name="Savings",
    )
    _planned_income(client, headers, savings, planned_on.isoformat(), "200.00")
    _open_month(client, headers, savings, current_key)
    _assign(client, headers, savings, current_key, "10.00", "Dining")
    _spend_payee(client, headers, savings, current.isoformat(), "Dining", "35.00", "Lunch")

    body = _envelopes(client, headers, savings, current_key)
    parts = body["left_to_assign_breakdown"]
    equation_income = Decimal(parts["income_received"]) + Decimal(parts["pay_still_expected"])

    assert Decimal(str(body["month_income"])) == Decimal("350.00")
    assert equation_income == Decimal("200.00")
    assert Decimal(parts["income_received"]) == Decimal("0.00")
    assert Decimal(parts["pay_still_expected"]) == Decimal("200.00")
    assert Decimal(parts["linked_transfer_inflow"]) == Decimal("150.00")
    assert Decimal(str(body["month_income"])) - equation_income == Decimal(parts["linked_transfer_inflow"])
    assert Decimal(parts["over_budget"]) == Decimal("25.00")
    assert _equation(parts) == Decimal(parts["left_to_assign"])
    assert Decimal(parts["left_to_assign"]) == Decimal(str(body["ready_to_assign"]))
    assert Decimal(parts["left_to_assign"]) == Decimal("165.00")


def test_cash_carried_in_matches_cash_flow_month_start(client: TestClient, db: Engine) -> None:
    """Budget cash carried in and Cash flow's month start are one balance."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-11-30",
            "ending_balance": "2500.00",
        },
    )
    assert recorded.status_code == 200, recorded.text
    budget = _envelopes(client, headers, account_id, "2026-12")
    chart = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": "2026-12-01", "to": "2026-12-31"},
    )
    assert chart.status_code == 200, chart.text
    carried = Decimal(budget["left_to_assign_breakdown"]["cash_carried_in"])
    opening = Decimal(chart.json()["summary"]["opening"])
    assert carried == opening
    assert carried == Decimal(str(budget["from_last_month"]))
    assert carried == Decimal("2500.00")
    assert chart.json()["summary"]["opening_on"] == "2026-11-30"
