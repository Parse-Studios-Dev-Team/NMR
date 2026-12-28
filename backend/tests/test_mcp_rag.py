"""NMR-291: MCP suggest_category is thin HTTP and does not write."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import suggest_category


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def test_mcp_suggest_category_matches_http_and_does_not_write(client: TestClient, db: Engine) -> None:
    mcp = _agent_client(client)
    with db.begin() as conn:
        before = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
        before_splits = conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one()
    suggested = suggest_category(mcp, {"payee": "Publix", "amount": "-17.48"})
    http = client.post(
        "/api/rag/suggest",
        headers=mcp._headers,
        json={"payee": "Publix", "amount": "-17.48"},
    )
    assert suggested == http.json()
    assert suggested.get("wrote") is not True
    assert "suggest_category" in REGISTERED_TOOLS
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one() == before
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one() == before_splits
