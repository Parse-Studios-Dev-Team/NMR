"""NMR-421: live close releases unused assigned into that month's leftover RTA.

Housing unused is leftover Ready to assign, not rolled_in extra. Envelopes with
in-month planned remaining keep that reserve. Next From last month is cash
(NMR-432). Future closes stay 409. One-shot Housing-hold credit must not add
on top of cash.
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.domain.balance import available, projected
from app.domain.budget_math import migrate_nmr421_housing_hold
from tests.test_budget_month_lifecycle import (
    _assign_category,
    _close_month,
    _freeze_business_today,
    _open_month,
)
from tests.test_envelopes import _admin_headers, _envelopes, _seed_account
from tests.test_housing_rollover import _housing, _income_amount, _spend_payee
from tests.test_leftover_rta import _seed_imported_month
from tests.test_unscheduled_remaining import _plan


def _envelope(body: dict, category: str) -> dict:
    return next(row for row in body["envelopes"] if row["category"] == category)


def test_close_live_month_releases_unused_groceries_into_leftover_rta(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-08-01", "3000.00")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "2600.00")
    _spend_payee(client, headers, account_id, "2026-08-10", "Groceries", "1500.00", "Store")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("400.00")
    assert Decimal(str(_envelope(august, "Groceries")["remaining"])) == Decimal("1100.00")
    preview = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(preview["from_last_month"])) == Decimal("1500.00")
    assert Decimal(str(preview["ready_to_assign"])) == Decimal("1500.00")
    closed = _close_month(client, headers, account_id, "2026-08")
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("1500.00")
    _open_month(client, headers, account_id, "2026-09")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["from_last_month"])) == Decimal("1500.00")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("1500.00")
    assert Decimal(str(september["from_last_month"])) == Decimal(
        str(preview["from_last_month"])
    )


def test_close_live_month_housing_unused_is_leftover_rta_not_rolled_in(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 10, 31))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-10-01", "4200.00", "Acme North")
    _open_month(client, headers, account_id, "2026-10")
    _assign_category(client, headers, account_id, "2026-10", "Housing", "4100.00")
    _spend_payee(client, headers, account_id, "2026-10-03", "Housing", "2500.00", "Harbor Flats")
    october = _envelopes(client, headers, account_id, "2026-10")
    assert Decimal(str(october["ready_to_assign"])) == Decimal("100.00")
    assert Decimal(str(_housing(october)["remaining"])) == Decimal("1600.00")
    _close_month(client, headers, account_id, "2026-10")
    _income_amount(client, headers, account_id, "2026-11-01", "3300.00", "Acme North")
    _open_month(client, headers, account_id, "2026-11")
    _assign_category(client, headers, account_id, "2026-11", "Housing", "900.00")
    november = _envelopes(client, headers, account_id, "2026-11")
    housing = _housing(november)
    assert Decimal(str(housing["rolled_in"])) == Decimal("0")
    assert Decimal(str(housing["assigned"])) == Decimal("900.00")
    assert Decimal(str(housing["available"])) == Decimal("900.00")
    assert Decimal(str(november["from_last_month"])) == Decimal("1700.00")
    assert Decimal(str(november["month_income"])) == Decimal("3300.00")
    assert Decimal(str(november["ready_to_assign"])) == Decimal("4100.00")
    assert Decimal(str(november["ready_to_assign"])) != Decimal("2400.00") + Decimal(
        "1600.00"
    )


def test_close_keeps_planned_remaining_off_leftover_rta(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-08-01", "3000.00")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "1000.00")
    _assign_category(client, headers, account_id, "2026-08", "Debt", "800.00")
    _spend_payee(client, headers, account_id, "2026-08-10", "Groceries", "400.00", "Store")
    created = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Acme Auto",
            "type": "loan",
            "current_balance": "2400.00",
            "apr": "9.99",
            "minimum_payment": "600.00",
            "due_day": 20,
            "funding_account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text
    _plan(
        client,
        headers,
        account_id,
        "2026-08-20",
        "Debt",
        "600.00",
        payee="Acme Auto",
        debt_id=created.json()["id"],
    )
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("1200.00")
    # debt_id planned does not count as spent, so remaining still holds the due.
    assert Decimal(str(_envelope(august, "Debt")["remaining"])) == Decimal("800.00")
    preview = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(preview["from_last_month"])) == Decimal("2000.00")
    closed = _close_month(client, headers, account_id, "2026-08")
    assert Decimal(str(_envelope(closed, "Debt")["remaining"])) == Decimal("800.00")
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("1800.00")
    _open_month(client, headers, account_id, "2026-09")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["from_last_month"])) == Decimal("2000.00")
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("1800.00")
    assert Decimal(str(september["from_last_month"])) != Decimal(str(closed["ready_to_assign"]))


def test_future_month_close_still_409(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-10-01", "100.00")
    _seed_imported_month(db, account_id, "2026-10", "40.00", locked=False)
    response = client.post(
        "/api/budget-months/close",
        headers=headers,
        json={"account_id": account_id, "month": "2026-10"},
    )
    assert response.status_code == 409, response.text
    assert "future" in str(response.json().get("detail", "")).lower()
    after = _envelopes(client, headers, account_id, "2026-10")
    assert after["locked"] is False


def test_imported_august_cash_walks_and_is_not_leftover_rta(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-08-01", "10000.00")
    _seed_imported_month(db, account_id, "2026-08", "1000.00")
    _income_amount(client, headers, account_id, "2026-09-01", "3000.00")
    _open_month(client, headers, account_id, "2026-09")
    _assign_category(client, headers, account_id, "2026-09", "Groceries", "3000.00")
    prior_end = date(2026, 8, 31)
    with db.connect() as conn:
        prior_available = available(conn, account_id, prior_end, today=prior_end)
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["from_last_month"])) == prior_available
    assert Decimal(str(september["ready_to_assign"])) == prior_available
    assert Decimal(str(september["from_last_month"])) != Decimal("9000.00")


def test_nmr421_housing_hold_migration_does_not_invent_september_leftover(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """One-shot: October Housing remaining → November leftover RTA + Housing re-seat."""
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-09-01", "3000.00")
    _open_month(client, headers, account_id, "2026-09")
    _assign_category(client, headers, account_id, "2026-09", "Groceries", "3000.00")
    _spend_payee(client, headers, account_id, "2026-09-10", "Groceries", "3000.00", "Store")
    _income_amount(client, headers, account_id, "2026-10-01", "4100.00", "Acme North")
    _seed_imported_month(db, account_id, "2026-10", "4100.00", category="Housing", locked=False)
    _spend_payee(client, headers, account_id, "2026-10-03", "Housing", "2500.00", "Harbor Flats")
    _assign_category(client, headers, account_id, "2026-11", "Housing", "900.00")
    before = _envelopes(client, headers, account_id, "2026-10")
    assert Decimal(str(_housing(before)["remaining"])) == Decimal("1600.00")
    september_before = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september_before["from_last_month"])) == Decimal("0")

    with db.begin() as conn:
        first = migrate_nmr421_housing_hold(conn)
        second = migrate_nmr421_housing_hold(conn)
    assert first["migrated"] == 1
    assert second["migrated"] == 0

    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["from_last_month"])) == Decimal("0")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("0")
    november = _envelopes(client, headers, account_id, "2026-11")
    housing = _housing(november)
    assert Decimal(str(housing["rolled_in"])) == Decimal("0")
    assert Decimal(str(housing["assigned"])) == Decimal("2500.00")
    assert Decimal(str(housing["available"])) == Decimal("2500.00")
    with db.connect() as conn:
        oct_end_projected = projected(
            conn, account_id, date(2026, 10, 31), today=date(2026, 9, 19)
        )
    assert Decimal(str(november["from_last_month"])) == oct_end_projected
    assert Decimal(str(november["ready_to_assign"])) == Decimal(
        str(Decimal(str(november["from_last_month"])) - Decimal("2500.00"))
    )

    _freeze_business_today(monkeypatch, date(2026, 10, 15))
    after_october_goes_live = _envelopes(client, headers, account_id, "2026-11")
    assert Decimal(str(after_october_goes_live["from_last_month"])) == Decimal("1600.00")
    assert Decimal(str(_housing(after_october_goes_live)["rolled_in"])) == Decimal("0")


def test_sample_close_prior_live_month_scorecard(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """Fabricated closable prior live month: unused Groceries + Housing, Debt reserved."""
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-08-01", "5000.00")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "1000.00")
    _assign_category(client, headers, account_id, "2026-08", "Housing", "2000.00")
    _assign_category(client, headers, account_id, "2026-08", "Debt", "800.00")
    _spend_payee(client, headers, account_id, "2026-08-08", "Groceries", "400.00", "Publix")
    _spend_payee(client, headers, account_id, "2026-08-03", "Housing", "1500.00", "Harbor Flats")
    created = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Acme Card",
            "type": "credit_card",
            "current_balance": "1800.00",
            "apr": "19.99",
            "minimum_payment": "600.00",
            "due_day": 26,
            "funding_account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text
    _plan(
        client,
        headers,
        account_id,
        "2026-08-26",
        "Debt",
        "600.00",
        payee="Acme Card",
        debt_id=created.json()["id"],
    )
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("1200.00")
    assert Decimal(str(_envelope(august, "Groceries")["remaining"])) == Decimal("600.00")
    assert Decimal(str(_housing(august)["remaining"])) == Decimal("500.00")
    assert Decimal(str(_envelope(august, "Debt")["remaining"])) == Decimal("800.00")
    snapshot = _envelopes(client, headers, account_id, "2026-09")
    closed = _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("2300.00")
    assert Decimal(str(_envelope(closed, "Debt")["remaining"])) == Decimal("800.00")
    assert Decimal(str(september["from_last_month"])) == Decimal("2500.00")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("2500.00")
    assert Decimal(str(snapshot["from_last_month"])) == Decimal("2500.00")
    assert Decimal(str(_housing(september)["rolled_in"])) == Decimal("0")
    assert september["ready_to_assign"] == snapshot["ready_to_assign"]
    assert Decimal(str(september["from_last_month"])) != Decimal(str(closed["ready_to_assign"]))
