"""NMR-297: MCP suggest_month_plan is thin HTTP and does not write."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import suggest_month_plan
from tests.test_envelopes import _assign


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


def test_mcp_suggest_month_matches_http_and_does_not_write(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    mcp = _agent_client(client)
    admin = _admin_headers(client)
    _assign(client, admin, account_id, "2026-08", "800.00")
    _assign(client, admin, account_id, "2026-08", "1400.00")
    with db.begin() as conn:
        before_history = conn.execute(text("SELECT COUNT(*) FROM budget_envelope_assignment_history")).scalar_one()
        before_envelopes = conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one()
    refused = client.put(
        "/api/envelopes",
        headers=mcp._headers,
        json={
            "account_id": account_id,
            "month": "2026-08",
            "category": "Groceries",
            "assigned": "900.00",
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM budget_envelope_assignment_history")).scalar_one() == before_history
        assert conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one() == before_envelopes
    suggested = suggest_month_plan(mcp, {"account_id": account_id, "month": "2026-09"})
    http = client.post(
        "/api/rag/suggest-month",
        headers=mcp._headers,
        json={"account_id": account_id, "month": "2026-09"},
    )
    assert suggested == http.json()
    assert suggested.get("wrote") is False
    assert suggested["ok"] is True
    assert "suggest_month_plan" in REGISTERED_TOOLS
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM budget_envelope_assignment_history")).scalar_one() == before_history
        assert conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one() == before_envelopes
