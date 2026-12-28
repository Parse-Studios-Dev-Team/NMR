"""NMR-434: Month Flow To next month is this month's ending cash.

Past / closed month-ends copy available(). Live and future month-ends
copy projected() when that day is still ahead — the same walk as
NMR-436 From last month. This is cash, not leftover Ready to assign.
Next month's From last month copies this number.
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.domain.balance import available, projected
from tests.test_budget_month_lifecycle import (
    _freeze_business_today,
    _open_month,
)
from tests.test_envelopes import _admin_headers, _assign, _envelopes, _income, _seed_account
from tests.test_housing_rollover import _income_amount
from tests.test_leftover_rta import _planned, _seed_imported_month
from tests.test_month_flow import assert_month_flow_reconciles
from tests.test_month_flow import _spend as _spend_split


def test_past_month_to_next_month_is_month_end_available_not_leftover_rta(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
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
    august = _envelopes(client, headers, account_id, "2026-08")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert prior_available == Decimal("10000.00")
    assert Decimal(str(august["to_next_month"])) == prior_available
    assert Decimal(str(september["from_last_month"])) == Decimal(str(august["to_next_month"]))
    assert Decimal(str(august["ready_to_assign"])) == Decimal("9000.00")
    assert Decimal(str(august["to_next_month"])) != Decimal(str(august["ready_to_assign"]))


def test_live_and_future_to_next_month_copy_projected_month_end(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """Live / future To next month matches next From last month (NMR-436)."""
    today = date(2026, 9, 17)
    _freeze_business_today(monkeypatch, today)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-09-01", "1000.00")
    _planned(client, headers, account_id, "2026-09-29", "1750.00", "Acme Payroll")
    _planned(client, headers, account_id, "2026-10-15", "1750.00", "Acme Payroll")
    _planned(client, headers, account_id, "2026-10-20", "-200.00", "Bill")
    _assign(client, headers, account_id, "2026-09", "400.00")

    sept_end = date(2026, 9, 30)
    oct_end = date(2026, 10, 31)
    with db.connect() as conn:
        today_available = available(conn, account_id, today, today=today)
        sept_projected = projected(conn, account_id, sept_end, today=today)
        oct_projected = projected(conn, account_id, oct_end, today=today)

    september = _envelopes(client, headers, account_id, "2026-09")
    october = _envelopes(client, headers, account_id, "2026-10")
    november = _envelopes(client, headers, account_id, "2026-11")
    assert Decimal(str(september["to_next_month"])) == sept_projected
    # The 9/29 planned paycheck is ahead of today, so the forecast counts it.
    assert Decimal(str(september["to_next_month"])) == Decimal("2750.00")
    assert Decimal(str(september["to_next_month"])) != today_available
    assert Decimal(str(september["to_next_month"])) != Decimal(str(september["ready_to_assign"]))
    assert Decimal(str(october["from_last_month"])) == Decimal(str(september["to_next_month"]))
    assert Decimal(str(october["to_next_month"])) == oct_projected
    assert Decimal(str(november["from_last_month"])) == Decimal(str(october["to_next_month"]))
    assert Decimal(str(november["from_last_month"])) != Decimal(str(october["from_last_month"]))

    _freeze_business_today(monkeypatch, date(2026, 10, 1))
    after_september_ends = _envelopes(client, headers, account_id, "2026-09")
    october_after = _envelopes(client, headers, account_id, "2026-10")
    with db.connect() as conn:
        sept_available = available(conn, account_id, sept_end, today=date(2026, 10, 1))
    assert sept_available == Decimal("2750.00")
    assert Decimal(str(after_september_ends["to_next_month"])) == sept_available
    assert Decimal(str(october_after["from_last_month"])) == Decimal(
        str(after_september_ends["to_next_month"])
    )


def test_unposted_charge_is_in_to_next_month_and_the_expense_net(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A planned charge is in ending cash, so To next month matches the net.

    There is nothing to add back for a charge that available() already holds.
    """
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "500.00")
    _spend_split(
        client,
        headers,
        account_id,
        amount="500.00",
        occurred_on="2026-08-20",
        payee="Store",
        category="Groceries",
        status="planned",
    )
    august = _envelopes(client, headers, account_id, "2026-08")
    net_plus_walk = Decimal(str(august["month_net"])) + Decimal(str(august["from_last_month"]))
    with db.connect() as conn:
        august_cash = available(conn, account_id, date(2026, 8, 31), today=date(2026, 8, 31))
    assert Decimal(str(august["to_next_month"])) == august_cash
    assert Decimal(str(august["to_next_month"])) == net_plus_walk
    assert all(row["key"] != "planned_not_cleared" for row in august["flow_adjustments"])
    assert_month_flow_reconciles(august)
