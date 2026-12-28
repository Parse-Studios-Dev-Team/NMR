"""NMR-481: a month that has not started is not already overspent.

Scheduled bills stay on the envelope as planned activity. They are not
coverable holes while assigned dollars still cover the cash that has left.
Planned income in that month is Ready to Assign (NMR-488).
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from tests.test_budget_month_lifecycle import _assign_category, _freeze_business_today
from tests.test_envelopes import _admin_headers, _envelopes, _seed_account
from tests.test_housing_rollover import _income_amount


def _planned_split(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    amount: str,
    occurred_on: str,
    payee: str,
    category: str,
) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": payee,
            "status": "planned",
            "splits": [{"category": category, "amount": amount.lstrip("-")}],
        },
    )
    assert created.status_code == 200, created.text


def test_future_month_excludes_planned_income_and_does_not_overspend_scheduled_bills(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    today = date(2026, 9, 28)
    _freeze_business_today(monkeypatch, today)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-09-01", "3200.00", "Paycheck")
    _planned_split(
        client,
        headers,
        account_id,
        amount="-22.22",
        occurred_on="2026-09-28",
        payee="Dining tonight",
        category="Dining",
    )
    _planned_split(
        client,
        headers,
        account_id,
        amount="3200.00",
        occurred_on="2026-10-15",
        payee="Paycheck",
        category="Income",
    )
    _planned_split(
        client,
        headers,
        account_id,
        amount="-1650.00",
        occurred_on="2026-10-01",
        payee="Rent",
        category="Housing",
    )

    september = _envelopes(client, headers, account_id, "2026-09")
    dining = next(row for row in september["envelopes"] if row["category"] == "Dining")
    assert Decimal(str(dining["remaining"])) == Decimal("-22.22")

    october = _envelopes(client, headers, account_id, "2026-10")
    assert october["income_status"] == "planned"
    assert Decimal(str(october["month_income"])) == Decimal("3200.00")
    assert Decimal(str(october["income_planned"])) == Decimal("3200.00")
    assert Decimal(str(october["ready_to_assign"])) == Decimal(str(october["from_last_month"])) + Decimal(
        "3200.00"
    )

    housing = next(row for row in october["envelopes"] if row["category"] == "Housing")
    assert housing["assigned"] == "0.00"
    assert Decimal(str(housing["spent_planned"])) == Decimal("1650.00")
    assert Decimal(str(housing["remaining"])) == Decimal("0.00")
    assert Decimal(str(housing["remaining"])) > Decimal("-1650.00")

    _assign_category(client, headers, account_id, "2026-10", "Housing", "500.00")
    funded = _envelopes(client, headers, account_id, "2026-10")
    housing = next(row for row in funded["envelopes"] if row["category"] == "Housing")
    assert housing["assigned"] == "500.00"
    assert Decimal(str(housing["remaining"])) == Decimal("0.00")
    assert Decimal(str(funded["ready_to_assign"])) == Decimal(str(october["from_last_month"])) + Decimal(
        "3200.00"
    ) - Decimal("500.00")
