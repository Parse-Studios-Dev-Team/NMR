"""NMR-432 / NMR-436 / NMR-434: From last month is prior month-end cash.

Past / live month-ends copy available(). Future month-ends copy
projected() so yearbook months walk. That cash is next-month Ready to
assign inflow. This month's To next month is the same number. Closed-month
leftover unused assigned stays that month's leftover RTA (NMR-421) and
does not walk. Do not mint a starting-balance income row. Imported cash
walks (NMR-433). Guard is cash, not summed leftover RTA.
"""

from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import available, projected
from tests.test_budget_month_lifecycle import (
    _assign_category,
    _close_month,
    _freeze_business_today,
    _open_month,
)
from tests.test_envelopes import _admin_headers, _assign, _envelopes, _income, _seed_account
from tests.test_housing_rollover import _housing, _income_amount, _spend_payee


def _spend(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    category: str,
    amount: str,
) -> None:
    _spend_payee(client, headers, account_id, occurred_on, category, amount, "Store")


def test_prior_leftover_rta_appears_in_next_month_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "2600.00")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("400.00")
    _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("400.00")
    assert Decimal(str(september["from_last_month"])) == Decimal("400.00")


def test_from_last_month_is_distinct_from_dated_income(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "2600.00")
    _close_month(client, headers, account_id, "2026-08")
    _income(client, headers, account_id, "2026-09-02")
    _open_month(client, headers, account_id, "2026-09")
    _assign(client, headers, account_id, "2026-09", "1000.00")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["month_income"])) == Decimal("3000.00")
    assert Decimal(str(september["from_last_month"])) == Decimal("400.00")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("2400.00")
    assert september["month_income"] != september["from_last_month"]


def test_zero_prior_rta_brings_forward_zero(client: TestClient, db: Engine) -> None:
    """Sept→Oct household: leftover cash is assigned, so brought-forward is $0."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-09-01", "4650.00")
    _open_month(client, headers, account_id, "2026-09")
    _assign_category(client, headers, account_id, "2026-09", "Housing", "4100.00")
    _assign_category(client, headers, account_id, "2026-09", "Debt", "550.00")
    _spend(client, headers, account_id, "2026-09-03", "Housing", "4100.00")
    _spend(client, headers, account_id, "2026-09-05", "Debt", "550.00")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("0")
    _close_month(client, headers, account_id, "2026-09")
    _income_amount(client, headers, account_id, "2026-10-01", "4650.00")
    _open_month(client, headers, account_id, "2026-10")
    _assign_category(client, headers, account_id, "2026-10", "Housing", "4100.00")
    october = _envelopes(client, headers, account_id, "2026-10")
    assert Decimal(str(october["from_last_month"])) == Decimal("0")
    assert Decimal(str(october["month_income"])) == Decimal("4650.00")
    assert Decimal(str(october["ready_to_assign"])) == Decimal("550.00")


def test_unused_assigned_releases_into_next_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "1500.00")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("400.00")
    groceries = next(row for row in august["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["remaining"])) == Decimal("1100.00")
    _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["from_last_month"])) == Decimal("1500.00")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("1500.00")


def test_live_preview_matches_close_leftover_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "2600.00")
    preview = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(preview["from_last_month"])) == Decimal("400.00")
    assert Decimal(str(preview["ready_to_assign"])) == Decimal("400.00")
    _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    after_close = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(after_close["from_last_month"])) == Decimal(
        str(preview["from_last_month"])
    )
    assert Decimal(str(after_close["ready_to_assign"])) == Decimal(
        str(preview["ready_to_assign"])
    )


def test_housing_unused_is_leftover_rta_not_rolled_in(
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


def test_from_last_month_copies_prior_month_end_available(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-01",
            "ending_balance": "500.00",
        },
    )
    assert recorded.status_code == 200, recorded.text
    _income(client, headers, account_id, "2026-08-02")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "2600.00")
    prior_end = date(2026, 8, 31)
    with db.connect() as conn:
        prior_available = available(conn, account_id, prior_end, today=prior_end)
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "date_from": "2026-08-01", "date_to": "2026-09-30"},
    )
    assert listed.status_code == 200, listed.text
    payees = [str(row.get("payee") or "").lower() for row in listed.json().get("entries", [])]
    assert all("starting" not in payee and "opening" not in payee for payee in payees)
    september = _envelopes(client, headers, account_id, "2026-09")
    assert prior_available == Decimal("900.00")
    assert Decimal(str(september["from_last_month"])) == prior_available
    assert Decimal(str(september["ready_to_assign"])) == prior_available


def test_first_month_from_last_month_is_zero(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["from_last_month"])) == Decimal("0")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("3000.00")


def _seed_imported_month(
    db: Engine,
    account_id: int,
    month: str,
    assigned: str,
    category: str = "Groceries",
    *,
    locked: bool = True,
) -> None:
    """V1 migrate: envelopes + imprints, history_imported."""
    month_start = date.fromisoformat(f"{month}-01")
    opened_at = datetime.combine(month_start, datetime.min.time(), tzinfo=timezone.utc)
    locked_at = opened_at if locked else None
    with db.begin() as conn:
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (
                    account_id, month, opened_at, locked_at, history_imported
                )
                VALUES (:account_id, :month, :opened_at, :locked_at, true)
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "month": month_start,
                "opened_at": opened_at,
                "locked_at": locked_at,
            },
        ).scalar_one()
        category_id = conn.execute(
            text("SELECT id FROM categories WHERE name = :name"),
            {"name": category},
        ).scalar_one_or_none()
        if category_id is None:
            category_id = conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived)
                    VALUES (:name, false)
                    RETURNING id
                    """
                ),
                {"name": category},
            ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, :assigned)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "assigned": assigned},
        )
        conn.execute(
            text(
                """
                INSERT INTO budget_envelope_imprints (budget_month_id, category_id, imprint)
                VALUES (:month_id, :category_id, :imprint)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "imprint": assigned},
        )


def test_imported_august_cash_walks_into_september(
    client: TestClient, db: Engine
) -> None:
    """NMR-433: imported month-end available walks. Not summed leftover RTA."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-08-01", "10000.00")
    _seed_imported_month(db, account_id, "2026-08", "1000.00")
    _income(client, headers, account_id, "2026-09-01")
    _open_month(client, headers, account_id, "2026-09")
    _assign(client, headers, account_id, "2026-09", "3000.00")
    prior_end = date(2026, 8, 31)
    with db.connect() as conn:
        prior_available = available(conn, account_id, prior_end, today=prior_end)
    september = _envelopes(client, headers, account_id, "2026-09")
    assert prior_available == Decimal("10000.00")
    assert Decimal(str(september["from_last_month"])) == prior_available
    assert Decimal(str(september["ready_to_assign"])) == Decimal("10000.00")
    assert Decimal(str(september["from_last_month"])) != Decimal("9000.00")
    assert Decimal(str(september["from_last_month"])) != Decimal("173000.00")


def test_live_leftover_rolls_after_imported_history(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-07-01", "10000.00")
    _seed_imported_month(db, account_id, "2026-07", "0.00")
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "2600.00")
    _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    prior_end = date(2026, 8, 31)
    with db.connect() as conn:
        prior_available = available(conn, account_id, prior_end, today=prior_end)
    september = _envelopes(client, headers, account_id, "2026-09")
    assert prior_available == Decimal("10400.00")
    assert Decimal(str(september["from_last_month"])) == prior_available
    assert Decimal(str(september["ready_to_assign"])) == prior_available
    assert Decimal(str(september["from_last_month"])) != Decimal("173000.00")


def test_close_future_history_imported_month_is_rejected(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """NMR-420: future migrate-flagged months stay unlocked; assigns unchanged."""
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-10-01", "100.00")
    _seed_imported_month(db, account_id, "2026-10", "40.00", locked=False)
    before = _envelopes(client, headers, account_id, "2026-10")
    groceries = next(row for row in before["envelopes"] if row["category"] == "Groceries")
    assert before["locked"] is False
    assert before["history_imported"] is True
    assert Decimal(str(groceries["assigned"])) == Decimal("40.00")
    response = client.post(
        "/api/budget-months/close",
        headers=headers,
        json={"account_id": account_id, "month": "2026-10"},
    )
    assert response.status_code == 409, response.text
    assert "future" in str(response.json().get("detail", "")).lower()
    after = _envelopes(client, headers, account_id, "2026-10")
    groceries_after = next(row for row in after["envelopes"] if row["category"] == "Groceries")
    assert after["locked"] is False
    assert after["history_imported"] is True
    assert Decimal(str(groceries_after["assigned"])) == Decimal("40.00")


def test_close_imported_month_does_not_roll_leftover_while_next_is_open(
    client: TestClient, db: Engine
) -> None:
    """Close August leftover RTA stays on August; next From last month is cash."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-08-01", "10000.00")
    _seed_imported_month(db, account_id, "2026-08", "1000.00", locked=False)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "3000.00")
    prior_end = date(2026, 8, 31)
    with db.connect() as conn:
        prior_available = available(conn, account_id, prior_end, today=prior_end)
    before = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(before["from_last_month"])) == prior_available
    closed = _close_month(client, headers, account_id, "2026-08")
    assert closed["locked"] is True
    assert closed["history_imported"] is True
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("9000.00")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["from_last_month"])) == prior_available
    assert Decimal(str(september["ready_to_assign"])) == prior_available
    assert Decimal(str(september["from_last_month"])) != Decimal(str(closed["ready_to_assign"]))


def test_current_month_flagged_imported_excludes_prior_imported_leftover(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """September flagged imported still walks August cash, not leftover RTA."""
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-08-01", "10000.00")
    _seed_imported_month(db, account_id, "2026-08", "1000.00")
    _income(client, headers, account_id, "2026-09-01")
    _seed_imported_month(db, account_id, "2026-09", "3000.00")
    august_end = date(2026, 8, 31)
    september_end = date(2026, 9, 30)
    today = date(2026, 9, 19)
    with db.connect() as conn:
        august_cash = available(conn, account_id, august_end, today=august_end)
        september_cash = projected(conn, account_id, september_end, today=today)
    september = _envelopes(client, headers, account_id, "2026-09")
    # A read leaves the imported flag. The cash walk does not depend on unflagging it.
    assert september["history_imported"] is True
    assert Decimal(str(september["from_last_month"])) == august_cash
    assert Decimal(str(september["from_last_month"])) != Decimal("9000.00")
    october = _envelopes(client, headers, account_id, "2026-10")
    assert Decimal(str(october["from_last_month"])) == september_cash
    assert Decimal(str(october["month_income"])) == Decimal("0")


def _planned(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    amount: str,
    payee: str,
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
        },
    )
    assert created.status_code == 200, created.text


def test_future_from_last_month_copies_prior_month_end_projected(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """NMR-436: yearbook From last month walks projected month-end cash."""
    today = date(2026, 9, 17)
    _freeze_business_today(monkeypatch, today)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-09-01", "1000.00")
    _planned(client, headers, account_id, "2026-09-29", "1750.00", "Acme Payroll")
    _planned(client, headers, account_id, "2026-10-15", "1750.00", "Acme Payroll")
    _planned(client, headers, account_id, "2026-10-20", "-200.00", "Bill")

    sept_end = date(2026, 9, 30)
    oct_end = date(2026, 10, 31)
    with db.connect() as conn:
        today_available = available(conn, account_id, today, today=today)
        sept_projected = projected(conn, account_id, sept_end, today=today)
        oct_projected = projected(conn, account_id, oct_end, today=today)

    assert today_available == Decimal("1000.00")
    # The forecast counts the planned paychecks dated after today.
    assert sept_projected == Decimal("2750.00")
    assert oct_projected == Decimal("4300.00")

    september = _envelopes(client, headers, account_id, "2026-09")
    october = _envelopes(client, headers, account_id, "2026-10")
    november = _envelopes(client, headers, account_id, "2026-11")
    assert Decimal(str(october["from_last_month"])) == sept_projected
    assert Decimal(str(october["from_last_month"])) != today_available
    assert Decimal(str(november["from_last_month"])) == oct_projected
    assert Decimal(str(november["from_last_month"])) != Decimal(
        str(october["from_last_month"])
    )
    assert Decimal(str(october["month_income"])) == Decimal("1750.00")
    assert Decimal(str(october["ready_to_assign"])) == sept_projected + Decimal("1750.00")
    assert Decimal(str(november["ready_to_assign"])) == oct_projected
    assert Decimal(str(september["to_next_month"])) == sept_projected
    assert Decimal(str(october["from_last_month"])) == Decimal(str(september["to_next_month"]))
    assert Decimal(str(october["to_next_month"])) == oct_projected
    assert Decimal(str(november["from_last_month"])) == Decimal(str(october["to_next_month"]))

    _freeze_business_today(monkeypatch, date(2026, 10, 1))
    after_september_ends = _envelopes(client, headers, account_id, "2026-10")
    september_after = _envelopes(client, headers, account_id, "2026-09")
    with db.connect() as conn:
        sept_available = available(
            conn, account_id, sept_end, today=date(2026, 10, 1)
        )
    assert sept_available == Decimal("2750.00")
    assert Decimal(str(after_september_ends["from_last_month"])) == sept_available
    assert Decimal(str(september_after["to_next_month"])) == sept_available
    assert Decimal(str(after_september_ends["from_last_month"])) == Decimal(
        str(september_after["to_next_month"])
    )
