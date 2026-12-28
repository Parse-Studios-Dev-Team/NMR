"""NMR-287: MCP category rules are thin HTTP. explain_category does not write."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import create_category_rule, explain_category, list_category_rules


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


def _count(db: Engine, table: str) -> int:
    with db.connect() as conn:
        return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def test_mcp_explain_matches_http_and_does_not_write(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    rule = {
        "match_text": "Publix",
        "category": "Groceries",
        "direction": "debit",
        "account_id": account_id,
    }
    rules_before = _count(db, "category_rules")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        create_category_rule(agent, rule)
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL
    assert _count(db, "category_rules") == rules_before
    created = create_category_rule(admin, rule)
    assert created["rule"]["category"] == "Groceries"
    listed = list_category_rules(admin)
    assert listed["rules"][0]["id"] == created["rule"]["id"]

    explained = explain_category(
        admin, {"payee": "PUBLIX #1", "amount": "-22.00", "account_id": account_id}
    )
    http = client.post(
        "/api/category-rules/explain",
        headers=admin._headers,
        json={"payee": "PUBLIX #1", "amount": "-22.00", "account_id": account_id},
    )
    assert explained == http.json()
    assert explained["category"] == "Groceries"
    agent_explained = explain_category(
        agent, {"payee": "PUBLIX #1", "amount": "-22.00", "account_id": account_id}
    )
    agent_http = client.post(
        "/api/category-rules/explain",
        headers=agent._headers,
        json={"payee": "PUBLIX #1", "amount": "-22.00", "account_id": account_id},
    )
    assert agent_explained == agent_http.json()

    ledger_body = {
        "account_id": account_id,
        "amount": "-9.00",
        "occurred_on": "2026-08-10",
        "payee": "Unknown",
        "status": "cleared",
    }
    ledger_before = _count(db, "ledger_entries")
    refused = client.post("/api/mcp/ledger", headers=agent._headers, json=ledger_body)
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "ledger_entries") == ledger_before
    posted = client.post("/api/ledger", headers=admin._headers, json=ledger_body)
    assert posted.status_code == 200, posted.text
    explain_category(agent, {"payee": "Publix", "amount": "-9.00"})
    listed_ledger = client.get("/api/mcp/ledger", headers=agent._headers, params={"account_id": account_id})
    row = next(item for item in listed_ledger.json()["entries"] if item["id"] == posted.json()["entry"]["id"])
    assert row["splits"] == []
    assert _count(db, "ledger_entries") == ledger_before + 1
    assert "explain_category" in REGISTERED_TOOLS
    assert "list_category_rules" in REGISTERED_TOOLS
    assert "create_category_rule" in REGISTERED_TOOLS
