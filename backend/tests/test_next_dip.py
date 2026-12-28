"""The chart low and the payday next dip are one calculation for the window."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.demo_seed import seed_demo_household
from app.domain.balance import business_today
from app.domain.projection import next_dip_of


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


def _same_dip(chart_points: list[dict], dip: dict) -> None:
    assert next_dip_of(chart_points) is not None
    low = next_dip_of(chart_points)
    assert dip["date"] == low["date"]
    assert Decimal(str(dip["projected"])) == Decimal(str(low["projected"]))


def test_demo_ranges_share_the_chart_minimum(client: TestClient, db: Engine) -> None:
    del db
    seeded = seed_demo_household(client)
    headers = seeded["headers"]
    account_id = seeded["checking_id"]
    today = business_today()
    for days in (3, 7, 14, 30, 90, 365):
        end = today + timedelta(days=days)
        chart = client.get(
            "/api/projection",
            headers=headers,
            params={"account_id": account_id, "from": today.isoformat(), "to": end.isoformat()},
        )
        assert chart.status_code == 200, chart.text
        points = chart.json()["points"]
        summary = chart.json()["summary"]["low_point"]
        _same_dip(points, summary)
        runway = client.get(
            "/api/runway",
            headers=headers,
            params={"account_id": account_id, "horizon_days": days},
        )
        assert runway.status_code == 200, runway.text
        body = runway.json()
        _same_dip(points, body["low_point"])
        # Next dip is the next 45 days from today, on every horizon.
        dip_chart = client.get(
            "/api/projection",
            headers=headers,
            params={
                "account_id": account_id,
                "from": today.isoformat(),
                "to": (today + timedelta(days=45)).isoformat(),
            },
        )
        assert dip_chart.status_code == 200, dip_chart.text
        _same_dip(dip_chart.json()["points"], body["payday"]["next_dip"])
    backward = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": today.replace(day=1).isoformat(),
            "to": today.isoformat(),
        },
    )
    assert backward.status_code == 200, backward.text
    _same_dip(backward.json()["points"], backward.json()["summary"]["low_point"])


def test_dip_on_the_window_edge_is_included(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    end = today + timedelta(days=10)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-100.00",
            "occurred_on": end.isoformat(),
            "payee": "Edge bill",
            "status": "planned",
        },
    )
    assert created.status_code == 200, created.text
    chart = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": end.isoformat()},
    )
    assert chart.status_code == 200, chart.text
    points = chart.json()["points"]
    assert points[-1]["date"] == end.isoformat()
    _same_dip(points, chart.json()["summary"]["low_point"])
    assert chart.json()["summary"]["low_point"]["date"] == end.isoformat()
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": (end - today).days},
    )
    assert runway.status_code == 200, runway.text
    _same_dip(points, runway.json()["payday"]["next_dip"])


def test_dip_after_payday_is_still_the_chart_minimum(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db, ending="1000.00")
    headers = _admin_headers(client)
    today = business_today()
    payday = today + timedelta(days=5)
    dip_on = today + timedelta(days=12)
    scheduled = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Payroll",
            "amount": "2000.00",
            "cadence": "monthly",
            "next_date": payday.isoformat(),
        },
    )
    assert scheduled.status_code == 200, scheduled.text
    bill = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-2500.00",
            "occurred_on": dip_on.isoformat(),
            "payee": "After payday",
            "status": "planned",
        },
    )
    assert bill.status_code == 200, bill.text
    end = today + timedelta(days=20)
    chart = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": end.isoformat()},
    )
    assert chart.status_code == 200, chart.text
    points = chart.json()["points"]
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": (end - today).days},
    )
    assert runway.status_code == 200, runway.text
    body = runway.json()
    assert body["payday"]["next_payday"] == payday.isoformat()
    assert body["payday"]["next_dip"]["date"] == dip_on.isoformat()
    assert body["payday"]["next_dip"]["date"] > body["payday"]["next_payday"]
    assert body["payday"]["ok_until_payday"] is True
    _same_dip(points, body["payday"]["next_dip"])
    _same_dip(points, chart.json()["summary"]["low_point"])
