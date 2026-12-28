"""NMR-267: get_snapshot ready_to_assign and envelopes match HTTP."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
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


def _count(db: Engine, table: str) -> int:
    with db.connect() as conn:
        return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def test_http_rta_equals_snapshot_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    headers = _agent_client(client)._headers
    admin = _admin_headers(client)
    ledger_before = _count(db, "ledger_entries")
    refused_ledger = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "3000.00",
            "occurred_on": "2026-08-01",
            "payee": "Paycheck",
            "status": "cleared",
        },
    )
    assert refused_ledger.status_code == 403, refused_ledger.text
    assert refused_ledger.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "ledger_entries") == ledger_before
    created = client.post(
        "/api/ledger",
        headers=admin,
        json={
            "account_id": account_id,
            "amount": "3000.00",
            "occurred_on": "2026-08-01",
            "payee": "Paycheck",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    envelopes_before = _count(db, "budget_envelopes")
    refused_assigned = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-08",
            "category": "Groceries",
            "assigned": "2000.00",
        },
    )
    assert refused_assigned.status_code == 403, refused_assigned.text
    assert refused_assigned.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "budget_envelopes") == envelopes_before
    assigned = client.put(
        "/api/envelopes",
        headers=admin,
        json={
            "account_id": account_id,
            "month": "2026-08",
            "category": "Groceries",
            "assigned": "2000.00",
        },
    )
    assert assigned.status_code == 200, assigned.text
    http = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-08"},
    )
    assert http.status_code == 200, http.text
    snap = get_snapshot(_agent_client(client), as_of=date(2026, 8, 15))
    assert Decimal(str(snap["ready_to_assign"])) == Decimal(str(http.json()["ready_to_assign"]))
    assert snap["envelopes"] == http.json()["envelopes"]
    assert snap["month"] == "2026-08"
