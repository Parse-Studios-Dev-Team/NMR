"""NMR-477: password login cannot mint an automation session."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password, verify_password
from app.config import openapi_route_options
from app.schema import _ensure_automation_user
from client import NmrHttpClient
from tools import get_auth_status


def test_automation_password_login_returns_401(client: TestClient, db: Engine) -> None:
    usable = hash_password("KnownAutomationPassword123!")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE users
                SET password_hash = :password_hash
                WHERE username = 'automation'
                """
            ),
            {"password_hash": usable},
        )
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active, is_automation)
                VALUES ('batch-bot', 'batch-bot@local', :password_hash, 'viewer', true, true)
                """
            ),
            {"password_hash": usable},
        )

    for username in ("automation", "automation@local", "batch-bot"):
        response = client.post(
            "/api/auth/login",
            json={"username": username, "password": "KnownAutomationPassword123!"},
        )
        assert response.status_code == 401, response.text
        assert "access_token" not in response.json()


def test_agent_auth_still_issues_working_mcp_session(client: TestClient) -> None:
    response = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]

    mcp = NmrHttpClient(http=client, token=body["access_token"])
    status = get_auth_status(mcp)
    assert status["username"] == "automation"

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["username"] == "automation"


def test_startup_replaces_usable_automation_password_hash(db: Engine) -> None:
    usable = hash_password("KnownAutomationPassword123!")
    assert verify_password("KnownAutomationPassword123!", usable)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE users
                SET password_hash = :password_hash
                WHERE is_automation = true
                """
            ),
            {"password_hash": usable},
        )
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active, is_automation)
                VALUES ('batch-bot', 'batch-bot@local', :password_hash, 'viewer', true, true)
                """
            ),
            {"password_hash": usable},
        )

    _ensure_automation_user(db)

    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT username, password_hash
                FROM users
                WHERE is_automation = true
                ORDER BY username
                """
            )
        ).fetchall()
    stored = {row[0]: row[1] for row in rows}
    assert set(stored) >= {"automation", "batch-bot"}
    for password_hash in stored.values():
        assert password_hash != usable
        assert not password_hash.startswith("$2")
        assert verify_password("KnownAutomationPassword123!", password_hash) is False

    _ensure_automation_user(db)

    with db.connect() as conn:
        again = {
            row[0]: row[1]
            for row in conn.execute(
                text(
                    """
                    SELECT username, password_hash
                    FROM users
                    WHERE is_automation = true
                    ORDER BY username
                    """
                )
            ).fetchall()
        }
    assert again == stored

    with db.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE is_automation = true OR username = 'automation'"))
    _ensure_automation_user(db)
    with db.connect() as conn:
        fresh = conn.execute(
            text("SELECT password_hash FROM users WHERE username = 'automation'")
        ).scalar_one()
    assert fresh == stored["automation"]
    assert verify_password("KnownAutomationPassword123!", fresh) is False


def test_normal_user_login_still_works(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "admin"
    assert me.json()["role"] == "super_admin"


def test_openapi_docs_are_off_without_dev_flag(client: TestClient) -> None:
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_openapi_docs_turn_on_with_dev_flag(monkeypatch) -> None:
    monkeypatch.setenv("NMR_OPENAPI_ENABLED", "1")
    app = FastAPI(**openapi_route_options())
    isolated = TestClient(app)
    assert isolated.get("/openapi.json").status_code == 200
    assert isolated.get("/docs").status_code == 200
    assert isolated.get("/redoc").status_code == 200
