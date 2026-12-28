"""Admin-provisioned passwords must meet a minimum length."""

from fastapi.testclient import TestClient

PASSWORD = "RolePassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_create_user_accepts_a_twelve_character_password(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "twelveok",
            "email": "twelveok@example.com",
            "password": "TwelveChars!",
            "role": "viewer",
        },
    )
    assert created.status_code == 200, created.text
    login = client.post(
        "/api/auth/login",
        json={"username": "twelveok", "password": "TwelveChars!"},
    )
    assert login.status_code == 200


def test_create_user_rejects_a_short_password(client: TestClient) -> None:
    headers = _admin_headers(client)
    response = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "shortpw",
            "email": "shortpw@example.com",
            "password": "Short1!",
            "role": "viewer",
        },
    )
    assert response.status_code in {400, 422}


def test_create_user_rejects_empty_and_whitespace_passwords(client: TestClient) -> None:
    headers = _admin_headers(client)
    for password in ("", "            "):
        response = client.post(
            "/api/admin/users",
            headers=headers,
            json={
                "username": "emptypw",
                "email": "emptypw@example.com",
                "password": password,
                "role": "viewer",
            },
        )
        assert response.status_code in {400, 422}


def test_patch_user_rejects_a_short_password(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "patchpw",
            "email": "patchpw@example.com",
            "password": PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 200, created.text
    user_id = created.json()["id"]
    patched = client.patch(
        f"/api/admin/users/{user_id}",
        headers=headers,
        json={"password": "tiny"},
    )
    assert patched.status_code in {400, 422}
    still = client.post(
        "/api/auth/login",
        json={"username": "patchpw", "password": PASSWORD},
    )
    assert still.status_code == 200
