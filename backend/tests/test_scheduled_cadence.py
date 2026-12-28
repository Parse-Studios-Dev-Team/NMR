"""NMR-304: weekly / every_2_weeks / monthly from next_date."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today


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
                VALUES (:account_id, '2026-08-01', '5000.00')
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _planned_dates(engine: Engine, scheduled_id: int) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT occurred_on::text
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                ORDER BY occurred_on
                """
            ),
            {"scheduled_id": scheduled_id},
        ).scalars().all()
    return list(rows)


def test_monthly_next_date_derives_day_of_month_and_lists_next(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    next_date = today + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "next_date": next_date.isoformat(),
            "category": "Housing",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["cadence"] == "monthly"
    assert body["day_of_month"] == next_date.day
    assert body["next_date"] == next_date.isoformat()
    listed = client.get(
        "/api/scheduled",
        headers=headers,
        params={"account_id": account_id},
    )
    assert listed.status_code == 200
    assert listed.json()["scheduled"][0]["next_date"] == next_date.isoformat()


def test_weekly_next_date_materializes_seven_day_steps(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Allowance",
            "amount": "-40.00",
            "cadence": "weekly",
            "next_date": today.isoformat(),
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["cadence"] == "weekly"
    assert created.json()["next_date"] == today.isoformat()
    dates = _planned_dates(db, created.json()["id"])
    assert today.isoformat() in dates
    assert (today + timedelta(days=7)).isoformat() in dates
    assert (today + timedelta(days=14)).isoformat() in dates


def test_every_two_weeks_materializes_fourteen_day_steps(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Paycheck",
            "amount": "1800.00",
            "cadence": "every_2_weeks",
            "next_date": today.isoformat(),
        },
    )
    assert created.status_code == 200, created.text
    dates = _planned_dates(db, created.json()["id"])
    assert today.isoformat() in dates
    assert (today + timedelta(days=14)).isoformat() in dates
    assert (today + timedelta(days=7)).isoformat() not in dates
