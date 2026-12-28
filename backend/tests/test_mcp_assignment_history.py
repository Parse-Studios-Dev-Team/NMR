"""NMR-296: MCP assign_envelope is the only write; history reads are user-scoped HTTP."""

import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import tools
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import assign_envelope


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


def _admin_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def test_mcp_assign_overwrites_and_appends_history(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    first_payload = {
        "account_id": account_id,
        "month": "2026-08",
        "category": "Groceries",
        "assigned": "800.00",
    }
    with db.connect() as conn:
        before = int(
            conn.execute(text("SELECT COUNT(*) FROM budget_envelope_assignment_history")).scalar_one()
        )
    with pytest.raises(httpx.HTTPStatusError) as caught:
        assign_envelope(agent, first_payload)
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert (
            int(conn.execute(text("SELECT COUNT(*) FROM budget_envelope_assignment_history")).scalar_one())
            == before
        )
    first = assign_envelope(admin, first_payload)
    second = assign_envelope(
        admin,
        {"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "1400.00"},
    )
    groceries = next(row for row in second["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["assigned"])) == Decimal("1400.00")
    assert Decimal(str(first["envelopes"][0]["assigned"])) == Decimal("800.00")

    listed = tools.list_envelope_history(admin, {"account_id": account_id, "month": "2026-08"})
    http = client.get(
        "/api/envelopes/history",
        headers=admin._headers,
        params={"account_id": account_id, "month": "2026-08"},
    )
    assert http.status_code == 200, http.text
    assert listed == http.json()
    rows = listed["history"]
    assert len(rows) == 2
    assert Decimal(str(rows[0]["previous_assigned"])) == Decimal("0")
    assert Decimal(str(rows[0]["new_assigned"])) == Decimal("800.00")
    assert Decimal(str(rows[1]["previous_assigned"])) == Decimal("800.00")
    assert Decimal(str(rows[1]["new_assigned"])) == Decimal("1400.00")
    assert rows[0]["changed_by"] == "admin"
    assert "list_envelope_history" in REGISTERED_TOOLS
    with db.connect() as conn:
        after = int(
            conn.execute(text("SELECT COUNT(*) FROM budget_envelope_assignment_history")).scalar_one()
        )
    with pytest.raises(httpx.HTTPStatusError) as again:
        assign_envelope(
            agent,
            {"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "900.00"},
        )
    assert json.loads(str(again.value)) == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert (
            int(conn.execute(text("SELECT COUNT(*) FROM budget_envelope_assignment_history")).scalar_one())
            == after
        )
