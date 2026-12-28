"""A revoked agent credential ends tokens already issued from it.

The refusal matches a credential that never existed and a token that does not
decode. The body does not say the credential was revoked. A new token from a
live credential still works. A password session does not use that credential.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.jwt import create_access_token
from client import NmrHttpClient
from tools import add_transactions, get_auth_status

PASSWORD = "EditorPassword123!"
INVALID_TOKEN = {"detail": "Invalid token"}


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _user(client: TestClient, username: str, role: str, account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _grant(db: Engine, username: str, account_ids: list[int]) -> None:
    with db.begin() as conn:
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": username},
        ).scalar_one()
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


def _issue(client: TestClient, headers: dict[str, str]) -> tuple[str, str, str]:
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    body = authed.json()
    return str(user_id), body["access_token"], body["credential_id"]


def _revoke(client: TestClient, user_id: str) -> None:
    revoked = client.delete(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert revoked.status_code == 200, revoked.text


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _account(db: Engine) -> int:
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
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    return int(account_id)


def _ledger_body(account_id: int) -> dict:
    return {
        "account_id": account_id,
        "amount": "-8.00",
        "occurred_on": "2026-09-05",
        "payee": "Market",
    }


def _ledger_count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())


def _envelope_count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one())


def _same_refusal(response: object, other: object) -> None:
    assert response.status_code == other.status_code == 401
    assert response.content == other.content
    assert response.json() == INVALID_TOKEN
    assert b"revok" not in response.content.lower()


def test_revoked_owner_agent_token_cannot_write_the_ledger(client: TestClient, db: Engine) -> None:
    account_id = _account(db)
    password = _user(client, "house", "owner", [account_id])
    user_id, token, _credential_id = _issue(client, password)
    _revoke(client, user_id)
    missing = create_access_token(int(user_id), agent=True, credential_id="999999999")
    before = _ledger_count(db)

    revoked = client.post("/api/ledger", headers=_bearer(token), json=_ledger_body(account_id))
    unknown = client.post("/api/ledger", headers=_bearer(missing), json=_ledger_body(account_id))
    garbage = client.post("/api/ledger", headers=_bearer("not-a-token"), json=_ledger_body(account_id))
    _same_refusal(revoked, unknown)
    _same_refusal(revoked, garbage)
    assert _ledger_count(db) == before

    _fresh_id, fresh_token, _fresh_credential = _issue(client, password)
    wrote = client.post("/api/ledger", headers=_bearer(fresh_token), json=_ledger_body(account_id))
    assert wrote.status_code == 200, wrote.text
    assert _ledger_count(db) == before + 1

    session = client.post(
        "/api/ledger",
        headers=password,
        json=_ledger_body(account_id),
    )
    assert session.status_code == 200, session.text
    assert _ledger_count(db) == before + 2


def test_revoked_editor_agent_token_cannot_read_me_or_write_an_envelope(
    client: TestClient, db: Engine
) -> None:
    account_id = _account(db)
    password = _user(client, "books", "editor", [account_id])
    _grant(db, "books", [account_id])
    user_id, token, _credential_id = _issue(client, password)
    live = client.get("/api/auth/me", headers=_bearer(token))
    assert live.status_code == 200, live.text
    assigned = client.put(
        "/api/envelopes",
        headers=_bearer(token),
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": "40.00",
        },
    )
    assert assigned.status_code == 200, assigned.text
    assert _envelope_count(db) == 1

    _revoke(client, user_id)
    missing = create_access_token(int(user_id), agent=True, credential_id="999999999")
    envelopes_before = _envelope_count(db)

    me = client.get("/api/auth/me", headers=_bearer(token))
    me_missing = client.get("/api/auth/me", headers=_bearer(missing))
    me_garbage = client.get("/api/auth/me", headers=_bearer("not-a-token"))
    _same_refusal(me, me_missing)
    _same_refusal(me, me_garbage)

    envelope = {
        "account_id": account_id,
        "month": "2026-09",
        "category": "Rent",
        "assigned": "15.00",
    }
    wrote = client.put("/api/envelopes", headers=_bearer(token), json=envelope)
    wrote_missing = client.put("/api/envelopes", headers=_bearer(missing), json=envelope)
    _same_refusal(wrote, wrote_missing)
    assert _envelope_count(db) == envelopes_before

    _fresh_id, fresh_token, _fresh_credential = _issue(client, password)
    again = client.put("/api/envelopes", headers=_bearer(fresh_token), json=envelope)
    assert again.status_code == 200, again.text
    assert _envelope_count(db) == envelopes_before + 1


def test_revoked_owner_agent_token_cannot_call_mcp(client: TestClient, db: Engine) -> None:
    account_id = _account(db)
    password = _user(client, "house", "owner", [account_id])
    user_id, token, credential_id = _issue(client, password)
    _revoke(client, user_id)
    before = _ledger_count(db)
    mcp = NmrHttpClient(http=client, token=token, credential_id=credential_id)

    with pytest.raises(httpx.HTTPStatusError) as caught:
        add_transactions(
            mcp,
            {
                "account_id": account_id,
                "import_key": "revoked-token",
                "entries": [
                    {
                        "client_id": "row-1",
                        "payee": "Market",
                        "amount": "-3.00",
                        "occurred_on": "2026-09-06",
                    }
                ],
            },
        )
    body = json.loads(str(caught.value))
    assert body == {"status": 401, "code": "UNAUTHORIZED", "detail": "Invalid token"}
    assert "revok" not in str(caught.value).lower()
    assert _ledger_count(db) == before

    with pytest.raises(httpx.HTTPStatusError) as status:
        get_auth_status(mcp)
    assert json.loads(str(status.value)) == body

    _fresh_id, fresh_token, fresh_credential = _issue(client, password)
    fresh = NmrHttpClient(http=client, token=fresh_token, credential_id=fresh_credential)
    profile = get_auth_status(fresh)
    assert profile["authenticated"] is True
    assert profile["username"] == "house"
