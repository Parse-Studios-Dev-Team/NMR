"""NMR-266: get_snapshot.upcoming balances match GET /api/projection."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.domain.balance import business_today
from client import NmrHttpClient
from tools import get_snapshot


def _seed_linked_account(engine: Engine) -> int:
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
        for username in ("admin", "automation"):
            user_id = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username},
            ).scalar_one()
            conn.execute(
                text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
                {"user_id": user_id, "account_id": account_id},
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
    return account_id


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_snapshot_upcoming_matches_projection(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    headers = _agent_client(client)._headers
    admin = _admin_headers(client)
    today = business_today()
    dip = today + timedelta(days=2)
    body = {
        "account_id": account_id,
        "payee": "Rent",
        "amount": "-2500.00",
        "cadence": "monthly",
        "day_of_month": dip.day,
    }
    with db.connect() as conn:
        before = int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one())
    refused = client.post("/api/scheduled", headers=headers, json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one()) == before
    created = client.post("/api/scheduled", headers=admin, json=body)
    assert created.status_code == 200, created.text
    to = today + timedelta(days=14)
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": to.isoformat()},
    )
    assert projection.status_code == 200, projection.text
    points = {row["date"]: Decimal(str(row["projected"])) for row in projection.json()["points"]}

    snap = get_snapshot(_agent_client(client))
    upcoming = [row for row in snap["upcoming"] if row.get("account_id") == account_id]
    assert upcoming
    for row in upcoming:
        assert Decimal(str(row["projected"])) == points[row["date"]]
        assert row["payee"] == "Rent"
        assert Decimal(str(row["amount"])) == Decimal("-2500.00")
