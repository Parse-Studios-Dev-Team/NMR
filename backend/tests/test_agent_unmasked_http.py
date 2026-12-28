"""Agent and MCP tokens cannot read unmasked human HTTP ledger routes.

Human password sessions keep the same routes. MCP keeps a privacy-gate
prefix that still reaches the ledger through the existing handlers.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

PASSWORD = "EditorPassword123!"
AGENT_REFUSAL = {
    "detail": "Agent tokens cannot read unmasked ledger HTTP endpoints",
}


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _human_headers(client: TestClient) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "casey",
            "email": "casey@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": "casey", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_headers(client: TestClient, human: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=human).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _seed(db: Engine, username: str) -> tuple[int, int]:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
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
                VALUES (:account_id, '2026-09-30', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
        entry_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, payee, occurred_on, posted_on, status, source
                )
                VALUES (
                    :account_id, -12.34, 'Corner Market', '2026-09-03', '2026-09-03',
                    'cleared', 'manual'
                )
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    return int(account_id), int(entry_id)


def test_agent_token_cannot_read_unmasked_ledger_list(
    client: TestClient, db: Engine
) -> None:
    human = _human_headers(client)
    account_id, _entry_id = _seed(db, "casey")
    agent = _agent_headers(client, human)
    blocked = client.get("/api/ledger", headers=agent, params={"account_id": account_id})
    assert blocked.status_code == 403, blocked.text
    assert blocked.json() == AGENT_REFUSAL
    allowed = client.get("/api/ledger", headers=human, params={"account_id": account_id})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["entries"][0]["payee"] == "Corner Market"


def test_agent_token_cannot_read_unmasked_ledger_entry(
    client: TestClient, db: Engine
) -> None:
    human = _human_headers(client)
    _account_id, entry_id = _seed(db, "casey")
    agent = _agent_headers(client, human)
    blocked = client.get(f"/api/ledger/{entry_id}", headers=agent)
    assert blocked.status_code == 403, blocked.text
    assert blocked.json() == AGENT_REFUSAL
    allowed = client.get(f"/api/ledger/{entry_id}", headers=human)
    assert allowed.status_code == 200, allowed.text
    body = allowed.json()
    entry = body["entry"] if "entry" in body else body
    assert entry["payee"] == "Corner Market"


def test_agent_token_cannot_read_unmasked_accounts_or_transactions(
    client: TestClient, db: Engine
) -> None:
    human = _human_headers(client)
    account_id, _entry_id = _seed(db, "casey")
    agent = _agent_headers(client, human)
    paths = (
        "/api/accounts",
        f"/api/accounts/{account_id}",
        f"/api/accounts/{account_id}/transactions",
        f"/api/accounts/{account_id}/balance",
        "/api/accounts/balances",
        f"/api/accounts/{account_id}/month-summary?month=2026-09",
    )
    for path in paths:
        blocked = client.get(path, headers=agent)
        assert blocked.status_code == 403, (path, blocked.text)
        assert blocked.json() == AGENT_REFUSAL
        allowed = client.get(path, headers=human)
        assert allowed.status_code == 200, (path, allowed.text)


def test_automation_agent_token_cannot_read_unmasked_ledger(
    client: TestClient, db: Engine
) -> None:
    human = _human_headers(client)
    account_id, _entry_id = _seed(db, "casey")
    with db.begin() as conn:
        automation_id = conn.execute(
            text("SELECT id FROM users WHERE username = 'automation'")
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, :account_id)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": automation_id, "account_id": account_id},
        )
    authed = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    )
    assert authed.status_code == 200, authed.text
    agent = {"Authorization": f"Bearer {authed.json()['access_token']}"}
    blocked = client.get("/api/ledger", headers=agent, params={"account_id": account_id})
    assert blocked.status_code == 403, blocked.text
    assert blocked.json() == AGENT_REFUSAL
    me = client.get("/api/auth/me", headers=agent)
    assert me.status_code == 200, me.text
    privacy = client.get("/api/privacy/status", headers=agent)
    assert privacy.status_code == 200, privacy.text
    human_ok = client.get("/api/ledger", headers=human, params={"account_id": account_id})
    assert human_ok.status_code == 200, human_ok.text


def test_mcp_privacy_gate_ledger_route_still_serves_an_agent_token(
    client: TestClient, db: Engine
) -> None:
    human = _human_headers(client)
    account_id, entry_id = _seed(db, "casey")
    agent = _agent_headers(client, human)
    listed = client.get("/api/mcp/ledger", headers=agent, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    assert listed.json()["entries"][0]["payee"] == "Corner Market"
    one = client.get(f"/api/mcp/ledger/{entry_id}", headers=agent)
    assert one.status_code == 200, one.text
    accounts = client.get("/api/mcp/accounts", headers=agent)
    assert accounts.status_code == 200, accounts.text
    txns = client.get(f"/api/mcp/accounts/{account_id}/transactions", headers=agent)
    assert txns.status_code == 200, txns.text
    human_mcp = client.get("/api/mcp/ledger", headers=human, params={"account_id": account_id})
    assert human_mcp.status_code == 403, human_mcp.text
