"""Logout, password rotation, and deactivation invalidate JWTs immediately."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.migrations.token_revocation import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS
from app.schema import apply_schema

PASSWORD = "EditorPassword123!"
NEW_PASSWORD = "RotatedPassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _owner(client: TestClient) -> tuple[dict[str, str], int, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "riley",
            "email": "riley@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    login = client.post(
        "/api/auth/login",
        json={"username": "riley", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    return headers, int(user_id), token


def test_logout_rejects_the_same_jwt_immediately(client: TestClient) -> None:
    headers, _user_id, _token = _owner(client)
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    logged_out = client.post("/api/auth/logout", headers=headers)
    assert logged_out.status_code == 200, logged_out.text
    rejected = client.get("/api/auth/me", headers=headers)
    assert rejected.status_code == 401, rejected.text
    again = client.post(
        "/api/auth/login",
        json={"username": "riley", "password": PASSWORD},
    )
    assert again.status_code == 200, again.text
    fresh = {"Authorization": f"Bearer {again.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=fresh).status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_password_change_rejects_existing_jwt_immediately(client: TestClient) -> None:
    headers, user_id, _token = _owner(client)
    changed = client.patch(
        f"/api/admin/users/{user_id}",
        headers=_admin_headers(client),
        json={"password": NEW_PASSWORD},
    )
    assert changed.status_code == 200, changed.text
    rejected = client.get("/api/auth/me", headers=headers)
    assert rejected.status_code == 401, rejected.text
    login = client.post(
        "/api/auth/login",
        json={"username": "riley", "password": NEW_PASSWORD},
    )
    assert login.status_code == 200, login.text
    fresh = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=fresh).status_code == 200


def test_deactivated_user_existing_jwt_is_rejected_immediately(
    client: TestClient, db: Engine
) -> None:
    headers, user_id, _token = _owner(client)
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    deactivated = client.patch(
        f"/api/admin/users/{user_id}",
        headers=_admin_headers(client),
        json={"is_active": False},
    )
    assert deactivated.status_code == 200, deactivated.text
    rejected = client.get("/api/auth/me", headers=headers)
    assert rejected.status_code == 401, rejected.text
    with db.connect() as conn:
        active = conn.execute(
            text("SELECT is_active FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
    assert active is False


def test_active_user_token_continues_to_work(client: TestClient) -> None:
    headers, _user_id, _token = _owner(client)
    first = client.get("/api/auth/me", headers=headers)
    second = client.get("/api/accounts", headers=headers)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["username"] == "riley"
    assert first.json()["is_active"] is True


def test_revoked_jwt_stays_rejected_after_schema_reapply(
    client: TestClient, db: Engine
) -> None:
    """Revocation is stored in Postgres, so a process restart cannot revive it."""
    headers, _user_id, _token = _owner(client)
    logged_out = client.post("/api/auth/logout", headers=headers)
    assert logged_out.status_code == 200, logged_out.text
    apply_schema(db)
    rejected = client.get("/api/auth/me", headers=headers)
    assert rejected.status_code == 401, rejected.text


def test_token_revocation_migration_adds_version_and_blocklist(db: Engine) -> None:
    """Existing users keep version 0. The upgrade is additive and repeatable."""
    with db.begin() as conn:
        user_id = conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('kept', 'kept@example.com', 'x', 'editor', true)
                RETURNING id
                """
            )
        ).scalar_one()
        for statement in DOWNGRADE_STATEMENTS:
            conn.execute(text(statement))

    with db.begin() as conn:
        for statement in UPGRADE_STATEMENTS:
            conn.execute(text(statement))
            conn.execute(text(statement))
        version = conn.execute(
            text("SELECT token_version FROM users WHERE id = :id"),
            {"id": user_id},
        ).scalar_one()
        table = conn.execute(
            text(
                """
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = 'revoked_access_tokens'
                """
            )
        ).scalar()
    assert version == 0
    assert table == 1
    apply_schema(db)
