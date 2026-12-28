"""Protected account route: 401 without token, 403 for a foreign account."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _admin_token(client: TestClient) -> str:
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    return response.json()["access_token"]


def _seed_foreign_account(engine: Engine) -> int:
    """Create an account linked only to admin, plus an unlinked viewer."""
    from app.auth.password import hash_password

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
        user_id = conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES (:username, :email, :password_hash, 'viewer', true)
                RETURNING id
                """
            ),
            {
                "username": "stranger",
                "email": "stranger@example.com",
                "password_hash": hash_password("StrangerPassword123!"),
            },
        ).scalar_one()
        admin_id = conn.execute(
            text("SELECT id FROM users WHERE username = 'admin'")
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:admin_id, :account_id)
                """
            ),
            {"admin_id": admin_id, "account_id": account_id},
        )
        # stranger is intentionally not linked
        assert user_id is not None
    return account_id


def test_account_route_401_without_token(client: TestClient, db: Engine) -> None:
    account_id = _seed_foreign_account(db)
    response = client.get(f"/api/accounts/{account_id}")
    assert response.status_code == 401


def test_account_route_403_for_foreign_account(client: TestClient, db: Engine) -> None:
    account_id = _seed_foreign_account(db)
    login = client.post(
        "/api/auth/login",
        json={"username": "stranger", "password": "StrangerPassword123!"},
    )
    token = login.json()["access_token"]
    response = client.get(
        f"/api/accounts/{account_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Access denied"


def test_account_route_200_for_linked_user(client: TestClient, db: Engine) -> None:
    account_id = _seed_foreign_account(db)
    token = _admin_token(client)
    response = client.get(
        f"/api/accounts/{account_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["id"] == account_id
    assert response.json()["name"] == "Checking"
