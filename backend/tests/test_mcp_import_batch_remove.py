"""NMR-428: MCP remove_import_batch is confirm-gated over HTTP."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import add_transactions, list_transactions, remove_import_batch


def _seed_linked_account(engine: Engine, name: str = "Checking") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": name},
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
                VALUES (:account_id, '2026-08-31', 1000.00)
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


def _count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())


def _assert_mcp_write_refused(call) -> None:
    with pytest.raises(httpx.HTTPStatusError) as caught:
        call()
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL


def test_mcp_remove_without_confirm_is_dry_run(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    add_transactions(
        admin,
        {
            "account_id": account_id,
            "import_key": "demo-checking-2024-01-to-2024-12",
            "default_status": "cleared",
            "entries": [
                {"client_id": "a", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"},
                {"client_id": "b", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-20"},
            ],
        },
    )
    before = _count(db)
    remove_payload = {
        "account_id": account_id,
        "import_key": "demo-checking-2024-01-to-2024-12",
        "occurred_on_to": "2026-08-31",
    }
    _assert_mcp_write_refused(lambda: remove_import_batch(agent, remove_payload))
    assert _count(db) == before
    preview = remove_import_batch(admin, remove_payload)
    assert preview.get("error") is None
    assert preview["dry_run"] is True
    assert preview["entries"] == 2
    assert "confirm" in str(preview.get("note") or "").lower() or preview["confirm_required"] is True
    listed = list_transactions(agent, {"account_id": account_id})
    assert len(listed["entries"]) == 2
    assert _count(db) == before


def test_mcp_remove_with_confirm_deletes_and_is_registered(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    add_transactions(
        admin,
        {
            "account_id": account_id,
            "import_key": "demo-checking-2024-01-to-2024-12",
            "default_status": "cleared",
            "entries": [
                {"client_id": "gone", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"},
            ],
        },
    )
    before = _count(db)
    remove_payload = {
        "account_id": account_id,
        "import_key": "demo-checking-2024-01-to-2024-12",
        "occurred_on_to": "2026-08-31",
        "confirm": True,
    }
    _assert_mcp_write_refused(lambda: remove_import_batch(agent, remove_payload))
    assert _count(db) == before
    deleted = remove_import_batch(admin, remove_payload)
    assert deleted.get("error") is None
    assert deleted["dry_run"] is False
    assert deleted["deleted_entries"] == 1
    listed = list_transactions(agent, {"account_id": account_id})
    assert listed["entries"] == []
    assert "remove_import_batch" in REGISTERED_TOOLS
