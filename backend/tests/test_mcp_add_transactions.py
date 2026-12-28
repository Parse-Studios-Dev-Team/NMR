"""NMR-264: MCP add_transactions is a thin client over POST /api/ledger/batch."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import add_transactions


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
                VALUES (:account_id, '2026-08-01', 1000.00)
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


def _admin_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def test_mcp_add_transactions_imports_and_is_idempotent(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    payload = {
        "account_id": account_id,
        "import_key": "paste-10-line-stmt",
        "default_status": "cleared",
        "entries": [
            {"client_id": f"row-{i}", "payee": f"Payee {i}", "amount": "-1.00", "occurred_on": "2026-08-10"}
            for i in range(10)
        ],
    }
    with db.connect() as conn:
        before = int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())
    with pytest.raises(httpx.HTTPStatusError) as caught:
        add_transactions(agent, payload)
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()) == before
    first = add_transactions(admin, payload)
    assert len(first["created"]) == 10
    second = add_transactions(admin, payload)
    assert second["created"] == []
    assert [row["id"] for row in second["existing"]] == [row["id"] for row in first["created"]]
    assert "add_transactions" in REGISTERED_TOOLS
    assert "list_transactions" in REGISTERED_TOOLS
