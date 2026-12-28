"""Deactivating a user revokes every agent credential. Reactivating does not restore them."""

from __future__ import annotations

import hashlib
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.jwt import create_access_token
from client import NmrHttpClient
from tools import get_auth_status

PASSWORD = "EditorPassword123!"
INVALID_TOKEN = {"detail": "Invalid token"}


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _owner(client: TestClient, db: Engine) -> tuple[dict[str, str], int]:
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
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "house",
            "email": "house@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [account_id],
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": "house", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, int(created.json()["id"])


def _issue(client: TestClient, user_id: int) -> tuple[str, str]:
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    body = authed.json()
    return body["access_token"], body["credential_id"]


def _revoked_flags(db: Engine, user_id: int) -> list[bool]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT revoked_at IS NOT NULL
                FROM user_agent_credentials
                WHERE user_id = :user_id
                ORDER BY id
                """
            ),
            {"user_id": user_id},
        ).scalars().all()
    return [bool(row) for row in rows]


def _plant_second_credential(db: Engine, user_id: int) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_agent_credentials (user_id, secret_hash)
                VALUES (:user_id, :secret_hash)
                """
            ),
            {
                "user_id": user_id,
                "secret_hash": hashlib.sha256(b"second-planted-credential").hexdigest(),
            },
        )


def test_deactivate_revokes_credentials_and_reactivate_does_not_restore_tokens(
    client: TestClient, db: Engine
) -> None:
    password, user_id = _owner(client, db)
    token, credential_id = _issue(client, user_id)
    _plant_second_credential(db, user_id)
    assert client.get("/api/mcp/accounts", headers=_bearer(token)).status_code == 200
    assert _revoked_flags(db, user_id) == [False, False]

    deactivated = client.patch(
        f"/api/admin/users/{user_id}",
        headers=_admin_headers(client),
        json={"is_active": False},
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["is_active"] is False
    assert _revoked_flags(db, user_id) == [True, True]

    missing = create_access_token(user_id, agent=True, credential_id="never-issued")
    accounts = client.get("/api/accounts", headers=_bearer(token))
    unknown = client.get("/api/accounts", headers=_bearer(missing))
    me = client.get("/api/auth/me", headers=_bearer(token))
    assert accounts.status_code == unknown.status_code == me.status_code == 401
    assert accounts.content == unknown.content
    assert accounts.json() == INVALID_TOKEN

    mcp = NmrHttpClient(http=client, token=token, credential_id=credential_id)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        get_auth_status(mcp)
    assert json.loads(str(caught.value)) == {
        "status": 401,
        "code": "UNAUTHORIZED",
        "detail": "Invalid token",
    }

    reactivated = client.patch(
        f"/api/admin/users/{user_id}",
        headers=_admin_headers(client),
        json={"is_active": True},
    )
    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["is_active"] is True
    assert _revoked_flags(db, user_id) == [True, True]

    session = client.post(
        "/api/auth/login",
        json={"username": "house", "password": PASSWORD},
    )
    assert session.status_code == 200, session.text
    logged_in = {"Authorization": f"Bearer {session.json()['access_token']}"}
    assert client.get("/api/accounts", headers=logged_in).status_code == 200
    assert client.get("/api/accounts", headers=password).status_code == 200

    still = client.get("/api/accounts", headers=_bearer(token))
    still_me = client.get("/api/auth/me", headers=_bearer(token))
    assert still.status_code == still_me.status_code == 401
    assert still.json() == INVALID_TOKEN
    with pytest.raises(httpx.HTTPStatusError) as again:
        get_auth_status(mcp)
    assert json.loads(str(again.value))["status"] == 401

    fresh_token, _fresh_id = _issue(client, user_id)
    assert client.get("/api/mcp/accounts", headers=_bearer(fresh_token)).status_code == 200
    assert client.get("/api/accounts", headers=_bearer(token)).status_code == 401
