"""Login is throttled per client IP and normalized username."""

from fastapi.testclient import TestClient

from app.auth.login_rate_limit import reset_login_rate_limit


def _fail_login(client: TestClient, username: str = "admin") -> int:
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": "wrong-password"},
    )
    return response.status_code


def test_login_returns_429_after_ten_attempts_in_a_minute(client: TestClient) -> None:
    for _ in range(10):
        assert _fail_login(client) == 401
    blocked = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "wrong-password"},
    )
    assert blocked.status_code == 429
    assert blocked.headers.get("retry-after")
    assert int(blocked.headers["retry-after"]) >= 1


def test_login_rate_limit_reset_allows_another_attempt(client: TestClient) -> None:
    for _ in range(10):
        assert _fail_login(client) == 401
    assert _fail_login(client) == 429
    reset_login_rate_limit()
    assert _fail_login(client) == 401


def test_login_rate_limit_is_keyed_by_normalized_username(client: TestClient) -> None:
    for _ in range(10):
        assert _fail_login(client, "Admin") == 401
    blocked = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "wrong-password"},
    )
    assert blocked.status_code == 429
    other = client.post(
        "/api/auth/login",
        json={"username": "someone-else", "password": "wrong-password"},
    )
    assert other.status_code == 401


def test_login_rate_limit_zero_disables_throttling(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_LOGIN_RATE_LIMIT_MAX", "0")
    for _ in range(12):
        assert _fail_login(client) == 401
