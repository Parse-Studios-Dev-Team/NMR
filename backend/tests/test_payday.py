"""NMR-599: Home, Runway, Budget, and Export share one payday."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.config import get_settings
from app.domain.balance import business_today
from app.domain.projection import next_dip_of, _balance_points


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Personal Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', 5000.00)
                """
            ),
            {"account_id": account_id},
        )
    return int(account_id)


def test_runway_budget_and_export_share_one_payday(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    runway = client.get("/api/runway", headers=headers, params={"account_id": account_id})
    assert runway.status_code == 200, runway.text
    month = today.strftime("%Y-%m")
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    assert envelopes.status_code == 200, envelopes.text
    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [account_id], "as_of": today.isoformat(), "format": "json"},
    )
    assert exported.status_code == 200, exported.text

    budget_payday = envelopes.json()["payday"]
    export_payday = exported.json()["payday"]
    runway_body = runway.json()
    assert budget_payday["cash_floor"] == "1000.00"
    assert budget_payday["left_to_assign"] == envelopes.json()["ready_to_assign"]
    assert export_payday["left_to_assign"] == budget_payday["left_to_assign"]
    assert export_payday["cash_floor"] == budget_payday["cash_floor"]
    assert isinstance(budget_payday["ok_until_payday"], bool)
    horizon = today + timedelta(days=get_settings().projection_horizon_days)
    chart = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": horizon.isoformat()},
    )
    assert chart.status_code == 200, chart.text
    chart_body = chart.json()
    assert budget_payday["next_dip"] == chart_body["summary"]["low_point"]
    with db.connect() as conn:
        points = _balance_points(conn, account_id, today, horizon, today)
    assert next_dip_of(points) == chart_body["summary"]["low_point"]
    assert runway_body["low_point"] == runway_body["payday"]["next_dip"]
    assert runway_body["cash_floor"] == budget_payday["cash_floor"]
    export_points = export_payday and exported.json()["cashflow"]["points"]
    export_low = min(export_points, key=lambda point: (Decimal(str(point["projected"])), point["date"]))
    assert export_payday["next_dip"]["date"] == export_low["date"]
    assert Decimal(export_payday["next_dip"]["projected"]) == Decimal(str(export_low["projected"]))


def test_only_the_payroll_date_is_a_payday_and_other_inflows_still_raise_balance(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    share = today + timedelta(days=4)
    payroll = today + timedelta(days=10)
    rent = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent share",
            "amount": "1200.00",
            "cadence": "monthly",
            "next_date": share.isoformat(),
            "category": "Housing",
        },
    )
    assert rent.status_code == 200, rent.text
    assert rent.json()["income_type"] == "other"
    paycheck = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Payroll",
            "amount": "2000.00",
            "cadence": "monthly",
            "next_date": payroll.isoformat(),
            "category": "Income",
            "income_type": "payroll",
        },
    )
    assert paycheck.status_code == 200, paycheck.text
    runway = client.get("/api/runway", headers=headers, params={"account_id": account_id, "horizon_days": 21})
    assert runway.status_code == 200, runway.text
    assert runway.json()["payday"]["next_payday"] == payroll.isoformat()
    assert share.isoformat() not in runway.json()["payday_dates"]
    assert payroll.isoformat() in runway.json()["payday_dates"]
    chart = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": (today + timedelta(days=21)).isoformat()},
    )
    points = {row["date"]: Decimal(str(row["projected"])) for row in chart.json()["points"]}
    assert points[share.isoformat()] > points[(share - timedelta(days=1)).isoformat()]
    assert points[payroll.isoformat()] > points[(payroll - timedelta(days=1)).isoformat()]


def test_next_dip_is_the_lowest_balance_in_the_next_45_days(db: Engine) -> None:
    """A dip on day 40 wins over a smaller dip inside a 30-day chart."""
    from app.domain.payday import FORWARD_DIP_DAYS, build_payday
    from app.domain.projection import account_projection

    account_id = _seed_account(db)
    today = business_today()
    near = today + timedelta(days=10)
    far = today + timedelta(days=40)
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                VALUES
                    (:account_id, -100.00, :near, 'Near bill', 'planned', 'manual'),
                    (:account_id, -400.00, :far, 'Far bill', 'planned', 'manual')
                """
            ),
            {"account_id": account_id, "near": near, "far": far},
        )
    with db.connect() as conn:
        payday = build_payday(conn, int(admin_id), account_id, today=today)
        short = account_projection(
            conn,
            int(admin_id),
            account_id,
            start=today,
            to=today + timedelta(days=30),
            today=today,
        )
    assert FORWARD_DIP_DAYS == 45
    assert payday["next_dip"]["date"] == far.isoformat()
    assert short["summary"]["low_point"]["date"] == near.isoformat()


def test_projected_to_payday_is_the_balance_on_the_next_payday(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    bill = today + timedelta(days=3)
    payday = today + timedelta(days=10)
    opening = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": (today - timedelta(days=1)).isoformat(),
            "ending_balance": "4000.00",
        },
    )
    assert opening.status_code == 200, opening.text
    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-500.00",
            "occurred_on": bill.isoformat(),
            "payee": "Rent",
            "status": "planned",
        },
    )
    assert planned.status_code == 200, planned.text
    payroll = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Payroll",
            "amount": "2000.00",
            "cadence": "monthly",
            "next_date": payday.isoformat(),
            "income_type": "payroll",
        },
    )
    assert payroll.status_code == 200, payroll.text
    live = client.get(f"/api/accounts/{account_id}/balance", headers=headers)
    assert live.status_code == 200, live.text
    on_payday = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": payday.isoformat()},
    )
    assert Decimal(live.json()["projected_to_payday"]) == Decimal(on_payday.json()["projected"])
    assert Decimal(live.json()["projected_to_payday"]) != Decimal(live.json()["projected"])


def test_next_payday_anchors_to_planned_payroll_ledger_entry_and_ignores_non_payroll(
    client: TestClient, db: Engine
) -> None:
    """NMR-UI-029: planned payroll rows anchor next_payday; refunds/rent shares do not."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    refund_day = today + timedelta(days=3)
    manual_payday = today + timedelta(days=8)

    refund = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "125.00",
            "occurred_on": refund_day.isoformat(),
            "payee": "Store Refund",
            "status": "planned",
            "splits": [{"category": "Personal", "amount": "125.00"}],
        },
    )
    assert refund.status_code == 200, refund.text

    payroll = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "2400.00",
            "occurred_on": manual_payday.isoformat(),
            "payee": "Direct Deposit Payroll",
            "status": "planned",
            "splits": [{"category": "Income", "amount": "2400.00"}],
        },
    )
    assert payroll.status_code == 200, payroll.text

    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 30},
    )
    assert runway.status_code == 200, runway.text
    body = runway.json()
    assert body["payday"]["next_payday"] == manual_payday.isoformat()
    assert manual_payday.isoformat() in body["payday_dates"]
    assert refund_day.isoformat() not in body["payday_dates"]


def test_projection_returns_unmaterialized_projected_occurrences_for_long_horizon(
    client: TestClient, db: Engine
) -> None:
    """6M/1Y projection exposes unmaterialized schedule occurrences with real cadence."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    first_rent = today + timedelta(days=10)
    first_pay = today + timedelta(days=7)

    rent = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Landlord",
            "amount": "-1500.00",
            "cadence": "monthly",
            "next_date": first_rent.isoformat(),
            "category": "Housing",
        },
    )
    assert rent.status_code == 200, rent.text

    paycheck = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Payroll",
            "amount": "2400.00",
            "cadence": "every_2_weeks",
            "next_date": first_pay.isoformat(),
            "category": "Income",
            "income_type": "payroll",
        },
    )
    assert paycheck.status_code == 200, paycheck.text

    horizon = today + timedelta(days=182)
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": horizon.isoformat()},
    )
    assert projection.status_code == 200, projection.text
    body = projection.json()
    assert "projected_occurrences" in body
    all_rent_dates = sorted(
        {
            row["date"]
            for row in body["upcoming"] + body["projected_occurrences"]
            if row["payee"] == "Landlord"
        }
    )
    all_pay_dates = sorted(
        {
            row["date"]
            for row in body["upcoming"] + body["projected_occurrences"]
            if row["payee"] == "Payroll"
        }
    )
    # Monthly rent across 182 days (~6 months) should appear 5-7 times, NEVER biweekly (~13)
    assert 5 <= len(all_rent_dates) <= 7
    # Biweekly payroll across 182 days should appear 12-14 times
    assert 12 <= len(all_pay_dates) <= 14
    # No duplicate date between upcoming and projected_occurrences for the same template
    upcoming_pairs = {(row["date"], row["payee"]) for row in body["upcoming"]}
    preview_pairs = {(row["date"], row["payee"]) for row in body["projected_occurrences"]}
    assert upcoming_pairs.isdisjoint(preview_pairs)


def test_recurring_rent_split_and_reimbursements_under_income_are_not_paydays(
    client: TestClient, db: Engine
) -> None:
    """NMR-UI-029 follow-up: non-payroll inflows (even under Income) never anchor PAYDAY."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    rent_split_day = today + timedelta(days=3)
    reimb_day = today + timedelta(days=5)
    refund_day = today + timedelta(days=6)
    transfer_day = today + timedelta(days=7)
    payroll_day = today + timedelta(days=10)

    # Recurring Housemate Rent Split filed under generic Income category
    split = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Housemate Rent Split",
            "amount": "850.00",
            "cadence": "monthly",
            "next_date": rent_split_day.isoformat(),
            "category": "Income",
        },
    )
    assert split.status_code == 200, split.text
    assert split.json()["income_type"] == "other"

    # Planned manual inflows filed under generic Income category
    for payee, amount, day in (
        ("Expense Reimbursement", "180.00", reimb_day),
        ("Store Refund", "65.00", refund_day),
        ("Savings Transfer", "400.00", transfer_day),
    ):
        created = client.post(
            "/api/ledger",
            headers=headers,
            json={
                "account_id": account_id,
                "amount": amount,
                "occurred_on": day.isoformat(),
                "payee": payee,
                "status": "planned",
                "splits": [{"category": "Income", "amount": amount}],
            },
        )
        assert created.status_code == 200, created.text

    # Actual recurring payroll
    payroll = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Payroll",
            "amount": "2650.00",
            "cadence": "every_2_weeks",
            "next_date": payroll_day.isoformat(),
            "category": "Income",
        },
    )
    assert payroll.status_code == 200, payroll.text
    assert payroll.json()["income_type"] == "payroll"

    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 45},
    )
    assert runway.status_code == 200, runway.text
    runway_body = runway.json()
    assert runway_body["payday"]["next_payday"] == payroll_day.isoformat()
    assert payroll_day.isoformat() in runway_body["payday_dates"]
    assert rent_split_day.isoformat() not in runway_body["payday_dates"]
    assert reimb_day.isoformat() not in runway_body["payday_dates"]
    assert refund_day.isoformat() not in runway_body["payday_dates"]
    assert transfer_day.isoformat() not in runway_body["payday_dates"]

    projection = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": today.isoformat(),
            "to": (today + timedelta(days=45)).isoformat(),
        },
    )
    assert projection.status_code == 200, projection.text
    proj_body = projection.json()
    all_rows = proj_body["upcoming"] + proj_body["projected_occurrences"]
    by_payee = {row["payee"]: row for row in all_rows}
    assert by_payee["Acme Payroll"]["is_payday"] is True
    assert by_payee["Housemate Rent Split"]["is_payday"] is False
    assert by_payee["Expense Reimbursement"]["is_payday"] is False
    assert by_payee["Store Refund"]["is_payday"] is False
    assert by_payee["Savings Transfer"]["is_payday"] is False

    # Non-payroll inflows still raise the projected balance normally
    points = {row["date"]: Decimal(str(row["projected"])) for row in proj_body["points"]}
    assert (
        points[rent_split_day.isoformat()] - points[(rent_split_day - timedelta(days=1)).isoformat()]
        == Decimal("850.00")
    )


