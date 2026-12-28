"""NMR-421: Housing leftover-as-extra is off. Unused Housing is leftover RTA."""

from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.test_budget_month_lifecycle import (
    _assign_category,
    _close_month,
    _freeze_business_today,
    _open_month,
)
from tests.test_envelopes import _admin_headers, _envelopes, _seed_account


@pytest.fixture(autouse=True)
def _october_is_current(monkeypatch) -> None:
    _freeze_business_today(monkeypatch, date(2026, 10, 31))


def _income_amount(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    amount: str,
    payee: str = "Paycheck",
) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": payee,
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text


def _spend_payee(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    category: str,
    amount: str,
    payee: str,
) -> None:
    response = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": f"-{amount}",
            "occurred_on": occurred_on,
            "payee": payee,
            "status": "cleared",
            "splits": [{"category": category, "amount": amount}],
        },
    )
    assert response.status_code == 200, response.text


def _housing(body: dict) -> dict:
    return next(row for row in body["envelopes"] if row["category"] == "Housing")


def _seed_october_hold(client: TestClient, headers: dict[str, str], account_id: int) -> None:
    """Oct Housing assigned $4,100, Harbor Flats $2,500, remaining $1,600, RTA $100.00."""
    _income_amount(client, headers, account_id, "2026-10-01", "4200.00", "Acme North")
    _open_month(client, headers, account_id, "2026-10")
    _assign_category(client, headers, account_id, "2026-10", "Housing", "4100.00")
    _spend_payee(
        client, headers, account_id, "2026-10-03", "Housing", "2500.00", "Harbor Flats"
    )


def test_housing_rollover_flag_defaults_off(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-10-01", "100.00")
    _open_month(client, headers, account_id, "2026-10")
    _assign_category(client, headers, account_id, "2026-10", "Housing", "50.00")
    _assign_category(client, headers, account_id, "2026-10", "Groceries", "50.00")
    with db.connect() as conn:
        flags = {
            row["name"]: row["rollover"]
            for row in conn.execute(text("SELECT name, rollover FROM categories")).mappings()
        }
    assert flags["Housing"] is False
    assert flags["Groceries"] is False


def test_october_housing_remaining_is_november_leftover_rta_not_extra(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _seed_october_hold(client, headers, account_id)
    october = _envelopes(client, headers, account_id, "2026-10")
    assert Decimal(str(_housing(october)["remaining"])) == Decimal("1600.00")
    assert Decimal(str(october["ready_to_assign"])) == Decimal("100.00")
    _close_month(client, headers, account_id, "2026-10")
    _income_amount(client, headers, account_id, "2026-11-01", "3300.00", "Acme North")
    _open_month(client, headers, account_id, "2026-11")
    _assign_category(client, headers, account_id, "2026-11", "Housing", "900.00")
    november = _envelopes(client, headers, account_id, "2026-11")
    housing = _housing(november)
    assert Decimal(str(housing["rolled_in"])) == Decimal("0")
    assert Decimal(str(housing["originally_budgeted"])) == Decimal("900.00")
    assert Decimal(str(housing["assigned"])) == Decimal("900.00")
    assert Decimal(str(housing["available"])) == Decimal("900.00")
    assert Decimal(str(november["from_last_month"])) == Decimal("1700.00")
    assert Decimal(str(november["month_income"])) == Decimal("3300.00")
    assert Decimal(str(november["ready_to_assign"])) == Decimal("4100.00")


def test_november_housing_is_not_paper_short_after_assigning_leftover(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _seed_october_hold(client, headers, account_id)
    _close_month(client, headers, account_id, "2026-10")
    _income_amount(client, headers, account_id, "2026-11-01", "3300.00", "Acme North")
    _open_month(client, headers, account_id, "2026-11")
    _assign_category(client, headers, account_id, "2026-11", "Housing", "2500.00")
    _spend_payee(
        client, headers, account_id, "2026-11-03", "Housing", "2500.00", "Harbor Flats"
    )
    november = _envelopes(client, headers, account_id, "2026-11")
    housing = _housing(november)
    assert Decimal(str(housing["rolled_in"])) == Decimal("0")
    assert Decimal(str(housing["assigned"])) == Decimal("2500.00")
    assert Decimal(str(housing["available"])) == Decimal("0.00")
    assert Decimal(str(housing["remaining"])) == Decimal("0.00")
    assert Decimal(str(housing["remaining"])) != Decimal("-1600.00")
    assert Decimal(str(november["from_last_month"])) == Decimal("1700.00")
    assert Decimal(str(november["month_income"])) == Decimal("3300.00")
    assert Decimal(str(november["ready_to_assign"])) == Decimal("2500.00")


def test_housing_unused_preview_is_leftover_rta_while_prior_open(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _seed_october_hold(client, headers, account_id)
    _income_amount(client, headers, account_id, "2026-11-01", "3300.00")
    _assign_category(client, headers, account_id, "2026-11", "Housing", "900.00")
    live = _envelopes(client, headers, account_id, "2026-11")
    assert Decimal(str(_housing(live)["rolled_in"])) == Decimal("0")
    assert Decimal(str(_housing(live)["available"])) == Decimal("900.00")
    assert Decimal(str(live["from_last_month"])) == Decimal("1700.00")

    _spend_payee(client, headers, account_id, "2026-10-20", "Housing", "100.00", "Hold trim")
    after_trim = _envelopes(client, headers, account_id, "2026-11")
    assert Decimal(str(_housing(after_trim)["rolled_in"])) == Decimal("0")
    assert Decimal(str(after_trim["from_last_month"])) == Decimal("1600.00")


def test_housing_leftover_rta_freezes_on_close(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _seed_october_hold(client, headers, account_id)
    _income_amount(client, headers, account_id, "2026-11-01", "3300.00")
    _assign_category(client, headers, account_id, "2026-11", "Housing", "900.00")
    preview = _envelopes(client, headers, account_id, "2026-11")
    _close_month(client, headers, account_id, "2026-10")
    october = _envelopes(client, headers, account_id, "2026-10")
    assert october["locked"] is True
    assert Decimal(str(_housing(october)["remaining"])) == Decimal("0")
    november = _envelopes(client, headers, account_id, "2026-11")
    housing = _housing(november)
    assert Decimal(str(housing["rolled_in"])) == Decimal("0")
    assert Decimal(str(housing["available"])) == Decimal("900.00")
    assert Decimal(str(november["from_last_month"])) == Decimal(
        str(preview["from_last_month"])
    )
    assert Decimal(str(november["from_last_month"])) == Decimal("1700.00")


def test_close_releases_unused_housing_into_leftover_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _seed_october_hold(client, headers, account_id)
    before = _envelopes(client, headers, account_id, "2026-10")
    assert Decimal(str(before["ready_to_assign"])) == Decimal("100.00")
    closed = _close_month(client, headers, account_id, "2026-10")
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("1700.00")
    assert Decimal(str(_housing(closed)["remaining"])) == Decimal("0")
    _open_month(client, headers, account_id, "2026-11")
    november = _envelopes(client, headers, account_id, "2026-11")
    assert Decimal(str(november["from_last_month"])) == Decimal("1700.00")
    assert Decimal(str(_housing(november)["rolled_in"])) == Decimal("0")


def test_close_covers_housing_overspend_only(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-10-01", "500.00")
    _open_month(client, headers, account_id, "2026-10")
    _assign_category(client, headers, account_id, "2026-10", "Housing", "100.00")
    _spend_payee(client, headers, account_id, "2026-10-03", "Housing", "150.00", "Harbor Flats")
    open_month = _envelopes(client, headers, account_id, "2026-10")
    assert Decimal(str(open_month["ready_to_assign"])) == Decimal("350.00")
    closed = _close_month(client, headers, account_id, "2026-10")
    housing = _housing(closed)
    assert Decimal(str(housing["assigned"])) == Decimal("150.00")
    assert Decimal(str(housing["remaining"])) == Decimal("0")
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("350.00")


def test_groceries_leftover_does_not_roll_as_extra(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-10-01", "3000.00")
    _open_month(client, headers, account_id, "2026-10")
    _assign_category(client, headers, account_id, "2026-10", "Groceries", "2000.00")
    _spend_payee(client, headers, account_id, "2026-10-10", "Groceries", "1500.00", "Store")
    _close_month(client, headers, account_id, "2026-10")
    _income_amount(client, headers, account_id, "2026-11-01", "900.00")
    _open_month(client, headers, account_id, "2026-11")
    _assign_category(client, headers, account_id, "2026-11", "Groceries", "900.00")
    november = _envelopes(client, headers, account_id, "2026-11")
    groceries = next(row for row in november["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["rolled_in"])) == Decimal("0")
    assert Decimal(str(groceries["assigned"])) == Decimal("900.00")
    assert Decimal(str(groceries["available"])) == Decimal("900.00")
    assert Decimal(str(november["from_last_month"])) == Decimal("1500.00")
    assert Decimal(str(november["ready_to_assign"])) == Decimal("1500.00")
