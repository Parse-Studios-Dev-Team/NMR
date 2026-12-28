"""NMR-548: forward runway walk reuses projected() points and _summary."""

from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.projection import _summary
from app.domain.runway import (
    CASH_FLOOR,
    DEFAULT_HORIZON_DAYS,
    label_period,
    residual_occurrences,
    walk_periods,
)


def _points(start: date, balances: list[str]) -> list[dict[str, str]]:
    return [
        {"date": (start + timedelta(days=offset)).isoformat(), "projected": amount}
        for offset, amount in enumerate(balances)
    ]


def test_week_below_the_50_floor_is_short_and_names_the_first_date() -> None:
    start = date(2026, 11, 11)
    # Seven calm days, then a week that dips under $50 on day 9 and bottoms at 12.
    balances = ["800.00"] * 7 + ["120.00", "40.00", "12.00", "60.00", "90.00", "90.00", "90.00"]
    walked = walk_periods(
        _points(start, balances),
        floor=CASH_FLOOR,
        step_days=7,
        weekly_variable=Decimal("80.00"),
    )

    assert walked["periods"][0]["label"] == "CALM"
    assert walked["periods"][0]["projected"] == "800.00"
    assert walked["periods"][1]["label"] == "SHORT"
    assert walked["periods"][1]["low"] == "12.00"
    assert walked["first_below_floor"] == {"date": "2026-11-19", "projected": "40.00"}
    assert walked["low_point"] == _summary(_points(start, balances), [])["low_point"]


def test_tight_is_above_the_floor_but_inside_one_week_of_variable_spend() -> None:
    assert label_period(Decimal("49.99"), weekly_variable=Decimal("80")) == "SHORT"
    assert label_period(Decimal("50.00"), weekly_variable=Decimal("80")) == "TIGHT"
    assert label_period(Decimal("129.99"), weekly_variable=Decimal("80")) == "TIGHT"
    assert label_period(Decimal("130.00"), weekly_variable=Decimal("80")) == "CALM"
    assert label_period(Decimal("50.00"), weekly_variable=Decimal("0")) == "CALM"


def test_residual_variable_spend_lands_on_the_period_end_and_skips_already_planned() -> None:
    start = date(2026, 11, 11)
    periods = [(start, start + timedelta(days=6)), (start + timedelta(days=7), start + timedelta(days=13))]
    occurrences = residual_occurrences(
        periods,
        weekly_total=Decimal("100.00"),
        planned_by_date={start + timedelta(days=2): Decimal("40.00")},
    )
    assert occurrences == [
        {"date": "2026-11-17", "amount": "-60.00"},
        {"date": "2026-11-24", "amount": "-100.00"},
    ]


def test_default_horizon_is_90_days() -> None:
    assert DEFAULT_HORIZON_DAYS == 90


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, ending: str = "5000.00") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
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
                VALUES (:account_id, '2026-08-01', :ending)
                """
            ),
            {"account_id": account_id, "ending": ending},
        )
    return int(account_id)


def _table_counts(engine: Engine) -> dict[str, int]:
    names = ("ledger_entries", "ledger_splits", "scheduled", "budget_envelopes", "budget_months", "debts")
    with engine.connect() as conn:
        return {
            name: int(conn.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar_one())
            for name in names
        }


def test_runway_low_point_matches_projection_when_nothing_else_is_due(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    horizon = today + timedelta(days=DEFAULT_HORIZON_DAYS)
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": horizon.isoformat()},
    )
    assert projection.status_code == 200, projection.text
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id},
    )
    assert runway.status_code == 200, runway.text
    body = runway.json()
    assert body["horizon_days"] == DEFAULT_HORIZON_DAYS
    assert body["cash_floor"] == "1000.00"
    assert body["low_point"] == projection.json()["summary"]["low_point"]
    points = {row["date"]: row["projected"] for row in projection.json()["points"]}
    assert body["periods"]
    for period in body["periods"]:
        assert period["projected"] == points[period["end"]]
        assert period["label"] == "CALM"
    assert body["first_below_floor"] is None
    assert "payee" not in runway.text


def test_scheduled_bill_inside_the_horizon_uses_the_projection_low_point(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    dip = today + timedelta(days=10)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    assert created.status_code == 200, created.text
    horizon = today + timedelta(days=21)
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": horizon.isoformat()},
    )
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 21},
    )
    assert runway.status_code == 200, runway.text
    assert runway.json()["low_point"] == projection.json()["summary"]["low_point"]
    assert Decimal(runway.json()["low_point"]["projected"]) == Decimal("2500.00")


def test_trailing_groceries_do_not_move_the_dip_off_the_projection(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    spent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-900.00",
            "occurred_on": (today - timedelta(days=10)).isoformat(),
            "posted_on": (today - timedelta(days=10)).isoformat(),
            "payee": "Market",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "900.00"}],
        },
    )
    assert spent.status_code == 200, spent.text
    horizon_days = 13
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": horizon_days},
    )
    assert runway.status_code == 200, runway.text
    body = runway.json()
    assert body["variable_spend"] == [
        {"category": "Groceries", "weekly_average": "70.00", "lookback_days": 90}
    ]
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": today.isoformat(),
            "to": (today + timedelta(days=horizon_days)).isoformat(),
        },
    )
    assert projection.status_code == 200, projection.text
    assert body["low_point"] == projection.json()["summary"]["low_point"]
    points = {row["date"]: row["projected"] for row in projection.json()["points"]}
    for period in body["periods"]:
        assert period["projected"] == points[period["end"]]


def test_get_runway_does_not_write_rows(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    before = _table_counts(db)
    response = client.get("/api/runway", headers=headers, params={"account_id": account_id})
    assert response.status_code == 200, response.text
    assert _table_counts(db) == before


def test_pay_period_splits_on_paycheck_dates(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    payday = today + timedelta(days=10)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Payroll",
            "amount": "1000.00",
            "cadence": "weekly",
            "next_date": payday.isoformat(),
            "category": "Income",
        },
    )
    assert created.status_code == 200, created.text
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 21, "step": "pay_period"},
    )
    assert runway.status_code == 200, runway.text
    periods = runway.json()["periods"]
    assert periods[0]["start"] == today.isoformat()
    assert periods[0]["end"] == (payday - timedelta(days=1)).isoformat()
    assert periods[1]["start"] == payday.isoformat()
    assert runway.json()["step"] == "pay_period"


def test_assigning_an_envelope_does_not_move_the_runway(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    month = business_today().strftime("%Y-%m")
    before = client.get("/api/runway", headers=headers, params={"account_id": account_id, "horizon_days": 14})
    assigned = client.put(
        "/api/envelopes",
        headers=headers,
        json={"account_id": account_id, "month": month, "category": "Dining", "assigned": "500.00"},
    )
    assert assigned.status_code == 200, assigned.text
    after = client.get("/api/runway", headers=headers, params={"account_id": account_id, "horizon_days": 14})
    assert after.json()["low_point"] == before.json()["low_point"]
    assert after.json()["periods"] == before.json()["periods"]
    dining = next(row for row in after.json()["envelopes"] if row["category"] == "Dining")
    assert dining["assigned"] == "500.00"
    assert "activity" not in dining
    assert "Pattern fill" not in after.text


def test_runway_rejects_a_horizon_past_a_year(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    response = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 400},
    )
    assert response.status_code == 400


def test_runway_is_forbidden_for_an_account_the_user_does_not_own(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    response = client.get("/api/runway", headers=headers, params={"account_id": 999999})
    assert response.status_code == 403


def test_only_payroll_is_a_payday_and_every_inflow_raises_the_balance(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db, ending="4321.09")
    headers = _admin_headers(client)
    today = business_today()
    share = today + timedelta(days=4)
    power = today + timedelta(days=6)
    payroll = today + timedelta(days=10)
    for payee, amount, day, category in (
        ("Rent share", "1200.00", share, "Housing"),
        ("Power share", "43.21", power, "Utilities"),
        ("Payroll", "2000.00", payroll, "Income"),
    ):
        created = client.post(
            "/api/scheduled",
            headers=headers,
            json={
                "account_id": account_id,
                "payee": payee,
                "amount": amount,
                "cadence": "monthly",
                "next_date": day.isoformat(),
                "category": category,
            },
        )
        assert created.status_code == 200, created.text
        if payee == "Payroll":
            assert created.json()["income_type"] == "payroll"
        else:
            assert created.json()["income_type"] == "other"
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 21, "step": "pay_period"},
    )
    assert runway.status_code == 200, runway.text
    body = runway.json()
    assert payroll.isoformat() in body["payday_dates"]
    assert share.isoformat() not in body["payday_dates"]
    assert power.isoformat() not in body["payday_dates"]
    assert body["periods"][0]["end"] == (payroll - timedelta(days=1)).isoformat()
    assert body["periods"][1]["start"] == payroll.isoformat()
    chart = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": (today + timedelta(days=21)).isoformat()},
    )
    assert chart.status_code == 200, chart.text
    points = {row["date"]: Decimal(str(row["projected"])) for row in chart.json()["points"]}
    assert points[share.isoformat()] - points[(share - timedelta(days=1)).isoformat()] == Decimal("1200.00")
    assert points[power.isoformat()] - points[(power - timedelta(days=1)).isoformat()] == Decimal("43.21")
    assert points[payroll.isoformat()] - points[(payroll - timedelta(days=1)).isoformat()] == Decimal("2000.00")
