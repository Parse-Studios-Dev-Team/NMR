"""Partial Gate: in-scope reads must not leak an out-of-scope linked account.

The owner still sees both legs in a password session. Agent sessions honor
NMR_HOUSEHOLD_ACCOUNT_IDS. Fixtures are fictional.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today

PASSWORD = "EditorPassword123!"
CHECKING = "Fictional Flats Checking"
BUSINESS = "Side Counter Holdings"
TRANSFER_AMOUNT = "275.40"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _owner(client: TestClient, db: Engine, account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "mara",
            "email": "mara@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    user_id = created.json()["id"]
    with db.begin() as conn:
        for account_id in account_ids:
            conn.execute(
                text(
                    """
                    INSERT INTO user_accounts (user_id, account_id)
                    VALUES (:user_id, :account_id)
                    ON CONFLICT DO NOTHING
                    """
                ),
                {"user_id": user_id, "account_id": account_id},
            )
    token = client.post(
        "/api/auth/login",
        json={"username": "mara", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _account(client: TestClient, name: str) -> int:
    created = client.post(
        "/api/accounts",
        headers=_admin_headers(client),
        json={"name": name, "type": "checking"},
    )
    assert created.status_code == 200, created.text
    account_id = int(created.json()["id"])
    statement = client.post(
        "/api/statements",
        headers=_admin_headers(client),
        json={
            "account_id": account_id,
            "period_end": "2026-08-01",
            "ending_balance": "1000.00",
        },
    )
    assert statement.status_code == 200, statement.text
    return account_id


def _blob_hides_business(payload: object, business_id: int) -> None:
    blob = json.dumps(payload)
    assert BUSINESS not in blob
    assert f'"account_id": {business_id}' not in blob
    assert f'"transfer_account_id": {business_id}' not in blob
    assert '"account_name": "Side Counter Holdings"' not in blob
    if isinstance(payload, dict):
        linked = payload.get("linked")
        if isinstance(linked, dict):
            assert linked.get("amount") != TRANSFER_AMOUNT
            assert linked.get("account_id") != business_id
        for entry in payload.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            nested = entry.get("linked")
            if isinstance(nested, dict):
                assert nested.get("amount") != TRANSFER_AMOUNT
                assert nested.get("account_id") != business_id
                assert nested.get("account_name") != BUSINESS


@pytest.mark.real_household_allow_list
def test_owner_agent_in_scope_transfer_hides_out_of_scope_linked_account(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    checking = _account(client, CHECKING)
    business = _account(client, BUSINESS)
    owner = _owner(client, db, [checking, business])
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(checking))
    agent = _agent(client, owner)
    occurred = (business_today() + timedelta(days=3)).isoformat()

    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": checking,
            "amount": f"-{TRANSFER_AMOUNT}",
            "occurred_on": occurred,
            "payee": f"Transfer to {BUSINESS}",
            "memo": f"Move to {BUSINESS}",
            "transfer_account_id": business,
            "splits": [{"category": "Transfer", "amount": TRANSFER_AMOUNT}],
        },
    )
    assert created.status_code == 200, created.text
    source_id = int(created.json()["entry"]["id"])

    password_view = client.get(f"/api/ledger/{source_id}", headers=owner)
    assert password_view.status_code == 200, password_view.text
    assert password_view.json()["linked"]["account_name"] == BUSINESS

    scoped = client.get(f"/api/mcp/ledger/{source_id}", headers=agent)
    assert scoped.status_code == 200, scoped.text
    body = scoped.json()
    assert body["account_id"] == checking
    assert body["linked"] == {"redacted": True}
    assert body["linked_entry_id"] is None
    _blob_hides_business(body, business)

    listed = client.get("/api/mcp/ledger", headers=agent, params={"account_id": checking})
    assert listed.status_code == 200, listed.text
    listed_body = listed.json()
    assert listed_body["entries"]
    assert listed_body["entries"][0]["linked"] == {"redacted": True}
    _blob_hides_business(listed_body, business)

    hidden = client.get("/api/mcp/ledger", headers=agent, params={"account_id": business})
    assert hidden.status_code == 403


@pytest.mark.real_household_allow_list
def test_owner_agent_scheduled_transfer_hides_out_of_scope_destination(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    checking = _account(client, CHECKING)
    business = _account(client, BUSINESS)
    owner = _owner(client, db, [checking, business])
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(checking))
    agent = _agent(client, owner)
    next_date = (business_today() + timedelta(days=4)).isoformat()

    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": checking,
            "payee": f"Transfer to {BUSINESS}",
            "amount": f"-{TRANSFER_AMOUNT}",
            "cadence": "monthly",
            "next_date": next_date,
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text

    listed = client.get("/api/scheduled", headers=agent, params={"account_id": checking})
    assert listed.status_code == 200, listed.text
    rows = listed.json()["scheduled"]
    assert rows
    assert rows[0]["transfer_account_id"] is None
    _blob_hides_business(listed.json(), business)
