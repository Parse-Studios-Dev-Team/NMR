"""NMR-529: Safe to assign holds rent, unspent envelopes, and the cash floor.

The low is the minimum projected balance from today through the next rent
date, including that date. Safe to assign is that low, minus positive
envelope balances, minus the cash floor, and never below zero. A lower
balance after the rent date is outside the window.
"""

import json
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.safe_to_assign import (
    _rent_due,
    _viewed_rent_from,
    earliest_rent_on_or_after,
    end_of_next_month,
    held_for_next_rent,
    is_housing_rent,
    mon_d,
    safe_to_assign_figure,
)
from tests.test_envelopes import _admin_headers, _assign, _envelopes, _seed_account


def test_next_rent_counts_a_payee_once_when_the_plan_and_template_share_a_date() -> None:
    day = date(2030, 1, 1)
    amount = _rent_due(
        [
            {"payee": "Rent", "category": "Housing", "amount": "-1200.00", "next_on": day},
            {"payee": "  rent ", "category": "Housing", "amount": "-1200.00", "next_on": day},
            {"payee": "Storage", "category": "Housing", "amount": "-40.00", "next_on": day},
        ],
        day,
    )
    assert amount == Decimal("1240.00")


def test_a_later_month_looks_for_that_months_rent() -> None:
    today = date(2026, 12, 13)
    assert _viewed_rent_from(today, "2027-04") == date(2027, 4, 1)
    assert _viewed_rent_from(today, "2026-12") == today


def test_worked_example_uses_the_window_minimum_not_the_rent_day_balance() -> None:
    points = [
        {"date": "2026-11-10", "projected": "1800.00"},
        {"date": "2026-11-26", "projected": "400.00"},
        {"date": "2026-11-27", "projected": "1500.00"},
        {"date": "2026-12-01", "projected": "2200.00"},
        {"date": "2026-12-03", "projected": "900.00"},
        {"date": "2026-12-04", "projected": "50.00"},
    ]
    figure = safe_to_assign_figure(
        points=points,
        through=date(2026, 12, 3),
        basis="rent",
        envelopes=[
            {"category": "Groceries", "available": "120.00", "remaining": "120.00"},
            {"category": "Transit", "available": "40.00", "remaining": "40.00"},
            {"category": "Utilities", "available": "30.00", "remaining": "30.00"},
            {"category": "Dining", "available": "-10.00", "remaining": "-10.00"},
            {"category": "Empty", "available": "0.00", "remaining": "0.00"},
        ],
        floor=Decimal("50.00"),
    )
    assert figure["low_point"] == {"date": "2026-11-26", "projected": "400.00"}
    assert figure["envelopes"] == "190.00"
    assert figure["floor"] == "50.00"
    assert figure["amount"] == "160.00"
    assert figure["basis"] == "rent"
    assert figure["through"] == "2026-12-03"
    assert figure["label"] == "Safe to assign (after rent Dec 3)"
    assert figure["breakdown"] == (
        "Low point $400.00 on Nov 26, minus envelopes $190.00, minus floor $50.00"
    )


def test_safe_to_assign_floors_the_displayed_amount_at_zero() -> None:
    figure = safe_to_assign_figure(
        points=[{"date": "2026-11-26", "projected": "100.00"}],
        through=date(2026, 11, 26),
        basis="rent",
        envelopes=[{"category": "Groceries", "available": "80.00"}],
        floor=Decimal("50"),
    )
    assert figure["amount"] == "0.00"
    assert figure["low_point"] == {"date": "2026-11-26", "projected": "100.00"}
    assert "100.00" in figure["breakdown"]


def test_positive_available_is_summed_and_remaining_is_not_a_second_total() -> None:
    figure = safe_to_assign_figure(
        points=[{"date": "2026-11-26", "projected": "500.00"}],
        through=date(2026, 11, 26),
        basis="rent",
        envelopes=[{"category": "Groceries", "available": "10.00", "remaining": "99.00"}],
        floor=Decimal("0"),
    )
    assert figure["envelopes"] == "10.00"
    assert figure["amount"] == "490.00"


def test_tied_low_points_keep_the_earlier_date() -> None:
    figure = safe_to_assign_figure(
        points=[
            {"date": "2026-11-20", "projected": "400.00"},
            {"date": "2026-11-26", "projected": "400.00"},
        ],
        through=date(2026, 11, 26),
        basis="rent",
        envelopes=[],
        floor=Decimal("0"),
    )
    assert figure["low_point"]["date"] == "2026-11-20"


def test_empty_window_displays_zero() -> None:
    figure = safe_to_assign_figure(
        points=[{"date": "2026-12-04", "projected": "10.00"}],
        through=date(2026, 12, 3),
        basis="rent",
        envelopes=[],
        floor=Decimal("50"),
    )
    assert figure["amount"] == "0.00"
    assert figure["low_point"] is None


def test_housing_category_marks_rent_when_the_payee_does_not_say_rent() -> None:
    assert is_housing_rent(category="Housing", payee="Acme Property") is True
    assert is_housing_rent(category="rent", payee="Landlord") is True
    assert is_housing_rent(category=None, payee="Rent") is True
    assert is_housing_rent(category="Entertainment", payee="Netflix") is False
    assert is_housing_rent(category="Income", payee="Paycheck") is False


def test_next_rent_is_the_earliest_housing_outflow_on_or_after_today() -> None:
    today = date(2026, 11, 10)
    chosen = earliest_rent_on_or_after(
        [
            {
                "category": "Entertainment",
                "payee": "Netflix",
                "amount": "-15.49",
                "next_on": date(2026, 12, 1),
                "active": True,
            },
            {
                "category": "Income",
                "payee": "Roommate share",
                "amount": "900.00",
                "next_on": date(2026, 12, 1),
                "active": True,
            },
            {
                "category": "Housing",
                "payee": "Acme Property",
                "amount": "-1800.00",
                "next_on": date(2026, 12, 3),
                "active": True,
            },
            {
                "category": "Housing",
                "payee": "Old lease",
                "amount": "-1800.00",
                "next_on": date(2026, 11, 1),
                "active": True,
            },
            {
                "category": "Housing",
                "payee": "Paused",
                "amount": "-1800.00",
                "next_on": date(2026, 11, 20),
                "active": False,
            },
        ],
        today,
    )
    assert chosen == date(2026, 12, 3)
    assert earliest_rent_on_or_after([], today) is None


def test_missing_rent_uses_the_end_of_next_month_and_says_so() -> None:
    assert end_of_next_month(date(2026, 11, 10)) == date(2026, 12, 31)
    assert end_of_next_month(date(2026, 12, 31)) == date(2027, 1, 31)
    figure = safe_to_assign_figure(
        points=[
            {"date": "2026-11-10", "projected": "400.00"},
            {"date": "2026-12-31", "projected": "250.00"},
            {"date": "2027-01-02", "projected": "10.00"},
        ],
        through=date(2026, 12, 31),
        basis="end_of_next_month",
        envelopes=[],
        floor=Decimal("50"),
    )
    assert figure["label"] == "Safe to assign (through end of next month)"
    assert figure["amount"] == "200.00"
    assert figure["low_point"] == {"date": "2026-12-31", "projected": "250.00"}
    assert "after rent" not in figure["label"]


def _statement(engine: Engine, account_id: int, period_end: date, ending: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, :period_end, :ending)
                """
            ),
            {"account_id": account_id, "period_end": period_end, "ending": ending},
        )


def _plus_month(day: date) -> date:
    year = day.year + (1 if day.month == 12 else 0)
    month = 1 if day.month == 12 else day.month + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _planned(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: date,
    amount: str,
    payee: str,
    category: str | None = None,
) -> None:
    body = {
        "account_id": account_id,
        "amount": amount,
        "occurred_on": occurred_on.isoformat(),
        "payee": payee,
        "status": "planned",
    }
    if category is not None:
        body["splits"] = [{"category": category, "amount": f"{abs(Decimal(amount)):.2f}"}]
    created = client.post("/api/ledger", headers=headers, json=body)
    assert created.status_code == 200, created.text


def _schedule(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    payee: str,
    amount: str,
    next_date: date,
    category: str,
) -> None:
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": payee,
            "amount": amount,
            "cadence": "monthly",
            "next_date": next_date.isoformat(),
            "category": category,
        },
    )
    assert created.status_code == 200, created.text


def test_budget_safe_to_assign_uses_the_projection_low_through_housing_rent(
    client: TestClient, db: Engine
) -> None:
    today = business_today()
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _statement(db, account_id, today - timedelta(days=1), "1000.00")
    dip = today + timedelta(days=1)
    recover = today + timedelta(days=2)
    rent_on = today + timedelta(days=5)
    later = rent_on + timedelta(days=10)
    _planned(client, headers, account_id, dip, "-400.00", "Early bill")
    _planned(client, headers, account_id, recover, "500.00", "Paycheck")
    _schedule(
        client,
        headers,
        account_id,
        payee="Acme Property",
        amount="-200.00",
        next_date=rent_on,
        category="Housing",
    )
    _schedule(
        client,
        headers,
        account_id,
        payee="Gym",
        amount="-5000.00",
        next_date=later,
        category="Health",
    )
    month = today.strftime("%Y-%m")
    _assign(client, headers, account_id, month, "100.00", "Groceries")
    body = _envelopes(client, headers, account_id, month)
    safe = body["safe_to_assign"]
    assert safe["low_point"] == {"date": dip.isoformat(), "projected": "600.00"}
    assert safe["envelopes"] == "100.00"
    assert safe["floor"] == "1000.00"
    assert safe["amount"] == "0.00"
    assert safe["basis"] == "rent"
    assert safe["through"] == rent_on.isoformat()
    assert safe["label"] == f"Safe to assign (after rent {mon_d(rent_on)})"
    assert body["left_to_assign_breakdown"]["left_to_assign"] == body["ready_to_assign"]


def test_planned_ledger_rent_beats_a_later_template_occurrence(
    client: TestClient, db: Engine
) -> None:
    """A Housing row that exists only on the ledger is still the next rent.

    The template's next occurrence is a month later. The window ends on the
    earlier planned outflow, not on that template date.
    """
    today = business_today()
    rent_on = today + timedelta(days=24)
    later = _plus_month(rent_on)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _statement(db, account_id, today - timedelta(days=1), "1000.00")
    _planned(
        client,
        headers,
        account_id,
        rent_on,
        "-1800.00",
        "Acme Property",
        category="Housing",
    )
    _schedule(
        client,
        headers,
        account_id,
        payee="Acme Property",
        amount="-1800.00",
        next_date=later,
        category="Housing",
    )
    body = _envelopes(client, headers, account_id, today.strftime("%Y-%m"))
    safe = body["safe_to_assign"]
    assert safe["through"] == rent_on.isoformat()
    assert safe["basis"] == "rent"
    assert safe["label"] == f"Safe to assign (after rent {mon_d(rent_on)})"
    assert safe["through"] != later.isoformat()


def test_budget_without_rent_includes_unmaterialized_schedules_through_next_month(
    client: TestClient, db: Engine
) -> None:
    today = business_today()
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _statement(db, account_id, today - timedelta(days=1), "1000.00")
    _planned(client, headers, account_id, today + timedelta(days=1), "-100.00", "Early bill")
    window_end = end_of_next_month(today)
    beyond_materialize = today + timedelta(days=32)
    if beyond_materialize <= window_end:
        _schedule(
            client,
            headers,
            account_id,
            payee="Gym",
            amount="-300.00",
            next_date=beyond_materialize,
            category="Health",
        )
        expected_low = "600.00"
        expected_low_on = beyond_materialize.isoformat()
    else:
        expected_low = "900.00"
        expected_low_on = (today + timedelta(days=1)).isoformat()
    body = _envelopes(client, headers, account_id, today.strftime("%Y-%m"))
    safe = body["safe_to_assign"]
    assert safe["basis"] == "end_of_next_month"
    assert safe["through"] == window_end.isoformat()
    assert safe["label"] == "Safe to assign (through end of next month)"
    assert safe["low_point"] == {"date": expected_low_on, "projected": expected_low}
    assert "after rent" not in safe["label"]


def test_hold_is_ready_to_assign_minus_safe_to_assign() -> None:
    """The cash floor is already inside safe to assign.

    Before the paycheck the low is below envelopes plus floor, so safe is 0
    and the whole ready-to-assign balance is held. After the paycheck the
    hold is ready to assign minus safe to assign.
    """
    envelopes = [{"category": "Everyday", "available": "200.00"}]
    before = safe_to_assign_figure(
        points=[{"date": "2026-11-10", "projected": "10.00"}],
        through=date(2026, 12, 3),
        basis="rent",
        envelopes=envelopes,
        floor=Decimal("50.00"),
    )
    assert before["low_point"] == {"date": "2026-11-10", "projected": "10.00"}
    assert before["envelopes"] == "200.00"
    assert before["floor"] == "50.00"
    assert before["amount"] == "0.00"
    assert held_for_next_rent(Decimal("800.00"), Decimal(before["amount"])) == "800.00"

    after = safe_to_assign_figure(
        points=[
            {"date": "2026-11-13", "projected": "900.00"},
            {"date": "2026-11-26", "projected": "400.00"},
            {"date": "2026-12-03", "projected": "700.00"},
        ],
        through=date(2026, 12, 3),
        basis="rent",
        envelopes=envelopes,
        floor=Decimal("50.00"),
    )
    assert after["low_point"] == {"date": "2026-11-26", "projected": "400.00"}
    assert after["amount"] == "150.00"
    assert held_for_next_rent(Decimal("800.00"), Decimal(after["amount"])) == "650.00"


def test_hold_floors_at_zero_when_safe_to_assign_covers_ready_to_assign() -> None:
    assert held_for_next_rent(Decimal("10.00"), Decimal("40.00")) == "0.00"
    assert held_for_next_rent(Decimal("-5.00"), Decimal("0.00")) == "0.00"
    assert held_for_next_rent(Decimal("44.00"), Decimal("44.00")) == "0.00"


def _processing_deposit(engine: Engine, account_id: int, amount: str, occurred_on: date) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, :amount, :occurred_on, 'DEMO DEPOSIT',
                    'planned', 'import', 'demo-checking-sync', :client_id
                )
                """
            ),
            {
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "client_id": f"demo-deposit-{occurred_on.isoformat()}",
            },
        )


def test_safe_to_assign_low_includes_processing_credits_available_counts(
    client: TestClient, db: Engine
) -> None:
    """Processing credits stay in available and in the safe-to-assign low.

    A paycheck and a roommate inflow still count, and only on their own dates.
    Rent is the full housing outflow.
    """
    today = business_today()
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _statement(db, account_id, today - timedelta(days=1), "100.00")
    _processing_deposit(db, account_id, "400.00", today)
    _processing_deposit(db, account_id, "25.00", today + timedelta(days=1))
    paycheck = today + timedelta(days=3)
    bill = today + timedelta(days=4)
    roommate = today + timedelta(days=5)
    rent_on = today + timedelta(days=6)
    _planned(client, headers, account_id, paycheck, "50.00", "Payroll")
    _planned(client, headers, account_id, bill, "-120.00", "Electric")
    _planned(client, headers, account_id, roommate, "20.00", "Roommate")
    _schedule(
        client,
        headers,
        account_id,
        payee="Acme Property",
        amount="-1.00",
        next_date=rent_on,
        category="Housing",
    )
    balance = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": today.isoformat()},
    )
    assert balance.status_code == 200, balance.text
    assert Decimal(balance.json()["available"]) == Decimal("500.00")
    assert Decimal(balance.json()["projected"]) == Decimal("500.00")
    body = _envelopes(client, headers, account_id, today.strftime("%Y-%m"))
    safe = body["safe_to_assign"]
    # 500 today, 525 after tomorrow's deposit, 575 after payroll, 455 after the bill.
    # Cash Floor is the $1,000 emergency floor, so nothing is safe to assign.
    assert safe["low_point"] == {"date": bill.isoformat(), "projected": "455.00"}
    assert safe["floor"] == "1000.00"
    assert safe["through"] == rent_on.isoformat()
    assert safe["amount"] == "0.00"
    assert body["held_for_next_rent"] == held_for_next_rent(
        Decimal(body["ready_to_assign"]),
        Decimal(safe["amount"]),
    )


def test_agent_hold_dollars_are_ranges(client: TestClient, db: Engine) -> None:
    today = business_today()
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _statement(db, account_id, today - timedelta(days=1), "100.00")
    _processing_deposit(db, account_id, "400.00", today)
    with db.begin() as conn:
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": auto_id, "account_id": account_id},
        )
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    agent_headers = {"Authorization": f"Bearer {token}"}
    month = today.strftime("%Y-%m")
    human = _envelopes(client, headers, account_id, month)
    agent = _envelopes(client, agent_headers, account_id, month)
    assert human["safe_to_assign"]["low_point"]["projected"].endswith(".00") or "." in human["safe_to_assign"]["amount"]
    blob = json.dumps({"safe_to_assign": agent["safe_to_assign"], "held_for_next_rent": agent["held_for_next_rent"]})
    assert ".00" not in blob
    assert agent["ready_to_assign"] == human["ready_to_assign"]
    assert agent["held_for_next_rent"] != human["held_for_next_rent"]
