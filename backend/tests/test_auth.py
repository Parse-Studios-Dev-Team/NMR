"""Invite-only auth: public register blocked, login + admin provision work."""

from fastapi.testclient import TestClient


def test_health_returns_200(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_cors_allows_local_frontend(client: TestClient) -> None:
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3010",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3010"


def test_public_registration_disabled_returns_403(client: TestClient) -> None:
    response = client.post(
        "/api/auth/register",
        json={
            "username": "invite_only_user",
            "email": "invite_only_user@example.com",
            "password": "SecurePassword123!",
        },
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Registration is disabled"


def test_bootstrap_admin_can_login(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]


def test_login_rejects_bad_password(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "wrong-password"},
    )
    assert response.status_code == 401


def test_me_requires_token(client: TestClient) -> None:
    response = client.get("/api/auth/me")
    assert response.status_code == 401


def test_me_returns_current_user(client: TestClient) -> None:
    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    token = login.json()["access_token"]
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "admin"
    assert body["role"] == "super_admin"
    assert body["is_automation"] is False


def test_admin_can_provision_user_who_then_logs_in(client: TestClient) -> None:
    admin = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    token = admin.json()["access_token"]
    created = client.post(
        "/api/admin/users",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "username": "viewer1",
            "email": "viewer1@example.com",
            "password": "ViewerPassword123!",
            "role": "viewer",
        },
    )
    assert created.status_code == 200
    assert created.json()["username"] == "viewer1"

    login = client.post(
        "/api/auth/login",
        json={"username": "viewer1", "password": "ViewerPassword123!"},
    )
    assert login.status_code == 200


def test_non_admin_cannot_provision_users(client: TestClient) -> None:
    admin = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    admin_token = admin.json()["access_token"]
    client.post(
        "/api/admin/users",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "username": "viewer1",
            "email": "viewer1@example.com",
            "password": "ViewerPassword123!",
            "role": "viewer",
        },
    )
    viewer = client.post(
        "/api/auth/login",
        json={"username": "viewer1", "password": "ViewerPassword123!"},
    )
    viewer_token = viewer.json()["access_token"]
    response = client.post(
        "/api/admin/users",
        headers={"Authorization": f"Bearer {viewer_token}"},
        json={
            "username": "viewer2",
            "email": "viewer2@example.com",
            "password": "ViewerPassword123!",
            "role": "viewer",
        },
    )
    assert response.status_code == 403


def test_csv_import_route_does_not_exist(client: TestClient) -> None:
    assert client.get("/api/csv-import").status_code == 404
    assert client.post("/api/csv-import").status_code == 404
