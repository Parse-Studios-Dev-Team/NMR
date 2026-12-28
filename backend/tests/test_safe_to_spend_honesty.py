"""Safe-to-Spend / payday honesty: unmaterialized scheduled bills count.

Fixtures are fictional. The suite uses TEST_DATABASE_URL only.
"""

from datetime import timedelta
from decimal import Decimal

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


def _seed_account(engine: Engine, ending: str = "800.00") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Fictional Flats Checking', 'checking', true)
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


def test_ok_until_payday_is_false_when_unmaterialized_bill_goes_negative(
    client: TestClient, db: Engine
) -> None:
    """A scheduled bill that is not yet a planned row still moves payday honesty."""
    account_id = _seed_account(db, "2500.00")
    headers = _admin_headers(client)
    today = business_today()
    # Past the 31-day materialize cap so the bill stays a schedule preview.
    bill_on = today + timedelta(days=35)
    payday_on = today + timedelta(days=42)

    rent = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Harbor Rent",
            "amount": "-3000.00",
            "cadence": "monthly",
            "next_date": bill_on.isoformat(),
            "category": "Housing",
        },
    )
    assert rent.status_code == 200, rent.text
    payroll = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Payroll",
            "amount": "2500.00",
            "cadence": "monthly",
            "next_date": payday_on.isoformat(),
            "category": "Income",
            "income_type": "payroll",
        },
    )
    assert payroll.status_code == 200, payroll.text

    with db.begin() as conn:
        conn.execute(
            text("DELETE FROM ledger_entries WHERE account_id = :account_id"),
            {"account_id": account_id},
        )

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
    points = {row["date"]: Decimal(str(row["projected"])) for row in projection.json()["points"]}
    assert points[bill_on.isoformat()] < 0

    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 45},
    )
    assert runway.status_code == 200, runway.text
    payday = runway.json()["payday"]
    assert payday["next_payday"] == payday_on.isoformat()
    assert Decimal(str(payday["next_dip"]["projected"])) < 0
    assert payday["ok_until_payday"] is False
