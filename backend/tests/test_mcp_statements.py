"""NMR-269: MCP record_statement / get_reconciliation over HTTP."""

import json
from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import FORBIDDEN_TOOLS, REGISTERED_TOOLS
from client import NmrHttpClient
from tools import get_reconciliation, get_snapshot, record_statement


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


def test_snapshot_uses_recorded_statement_as_s(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    payload = {
        "account_id": account_id,
        "period_end": "2026-08-01",
        "ending_balance": "1000.00",
        "import_key": "demo-bank-checking-2026-08-stmt",
    }
    with db.connect() as conn:
        before = int(conn.execute(text("SELECT COUNT(*) FROM statements")).scalar_one())
    with pytest.raises(httpx.HTTPStatusError) as caught:
        record_statement(agent, payload)
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM statements")).scalar_one()) == before
    recorded = record_statement(admin, payload)
    assert Decimal(str(recorded["ending_balance"])) == Decimal("1000.00")
    snap = get_snapshot(agent, as_of=date(2026, 8, 15))
    account = next(item for item in snap["accounts"] if item["id"] == account_id)
    assert account["statement_period_end"] == "2026-08-01"
    assert Decimal(str(account["statement_ending_balance"])) == Decimal("1000.00")
    assert Decimal(str(account["available"])) == Decimal("1000.00")
    recon = get_reconciliation(agent, {"account_id": account_id, "period_end": "2026-08-01"})
    assert Decimal(str(recon["gap"])) == Decimal("0")
    with db.connect() as conn:
        after = int(conn.execute(text("SELECT COUNT(*) FROM statements")).scalar_one())
    with pytest.raises(httpx.HTTPStatusError) as again:
        record_statement(agent, payload)
    assert json.loads(str(again.value)) == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM statements")).scalar_one()) == after
    assert "record_statement" in REGISTERED_TOOLS
    assert "get_reconciliation" in REGISTERED_TOOLS
    assert "calibrate_account_balance" not in REGISTERED_TOOLS
    assert "calibrate_account_balance" in FORBIDDEN_TOOLS
