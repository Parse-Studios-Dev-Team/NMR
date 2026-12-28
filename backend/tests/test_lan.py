"""NMR-325: LAN bind + connection posture. Auth required. Not public internet."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.domain.lan import DOCKER_BRIDGE, is_lan_ip, lan_urls, parse_host

ROOT = Path(__file__).resolve().parents[2]


def _auth(client: TestClient) -> dict[str, str]:
    login = client.post("/api/auth/login", json={"username": "admin", "password": "AdminPassword123!"})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_rfc1918_is_lan_except_docker_bridge() -> None:
    assert is_lan_ip("192.168.0.8")
    assert is_lan_ip("10.0.0.8")
    assert is_lan_ip("172.16.4.2")
    assert not is_lan_ip("172.17.0.2")
    assert not is_lan_ip("172.30.0.2")
    assert not is_lan_ip("127.0.0.1")
    assert not is_lan_ip("8.8.8.8")
    assert str(DOCKER_BRIDGE) == "172.17.0.0/16"


def test_lan_urls_drop_a_compose_network_address() -> None:
    urls = lan_urls(
        advertised_url=None,
        advertised_host=None,
        request_host="127.0.0.1:3010",
        frontend_port=3010,
        discovered_ips=["172.30.0.2"],
    )
    assert urls == []


def test_lan_urls_drop_an_advertised_compose_host() -> None:
    urls = lan_urls(
        advertised_url="http://172.30.0.2:3010",
        advertised_host="172.30.0.2",
        request_host="127.0.0.1:3010",
        frontend_port=3010,
        discovered_ips=["172.30.0.2"],
    )
    assert urls == []


def test_lan_urls_prefer_advertised_host_over_localhost() -> None:
    urls = lan_urls(
        advertised_url=None,
        advertised_host="10.0.0.42",
        request_host="localhost:3010",
        frontend_port=3010,
        discovered_ips=["172.17.0.2", "10.0.0.8"],
    )
    assert urls == ["http://10.0.0.42:3010"]


def test_lan_urls_use_request_host_when_already_on_wifi() -> None:
    urls = lan_urls(
        advertised_url=None,
        advertised_host=None,
        request_host="10.0.0.42:3010",
        frontend_port=3010,
        discovered_ips=[],
    )
    assert urls[0] == "http://10.0.0.42:3010"


def test_lan_urls_ignore_backend_port_on_vite_proxy_host() -> None:
    urls = lan_urls(
        advertised_url=None,
        advertised_host="10.0.0.42",
        request_host="127.0.0.1:8010",
        frontend_port=3010,
        discovered_ips=[],
    )
    assert urls == ["http://10.0.0.42:3010"]
    assert all(":8010" not in url for url in urls)


def test_parse_host_strips_port() -> None:
    assert parse_host("10.0.0.42:3010") == ("10.0.0.42", 3010)
    assert parse_host("localhost") == ("localhost", None)


def test_connection_requires_auth(client: TestClient) -> None:
    response = client.get("/api/connection")
    assert response.status_code == 401


def test_connection_returns_lan_url_and_localhost_posture_by_default(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_LAN_HOST", "10.0.0.42")
    monkeypatch.setenv("NMR_LAN_PORT", "3010")
    monkeypatch.delenv("NMR_BIND_HOST", raising=False)
    headers = _auth(client)
    response = client.get("/api/connection", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["lan_url"] == "http://10.0.0.42:3010"
    assert body["bind"] == "127.0.0.1"
    assert body["auth_required"] is True
    assert body["public_internet"] is False
    assert "this computer only" in body["posture"]
    assert "NMR_BIND_HOST=0.0.0.0" in body["posture"]


def test_connection_wifi_posture_when_bind_opted_in(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("NMR_LAN_HOST", "10.0.0.42")
    monkeypatch.setenv("NMR_LAN_PORT", "3010")
    monkeypatch.setenv("NMR_BIND_HOST", "0.0.0.0")
    headers = _auth(client)
    response = client.get("/api/connection", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["bind"] == "0.0.0.0"
    assert body["posture"] == (
        "Anyone on this wifi can open NMR. Sign-in still required. Not exposed to the internet."
    )


def test_connection_via_api_host_advertises_frontend_port(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("NMR_LAN_HOST", "127.0.0.1")
    monkeypatch.delenv("NMR_LAN_URL", raising=False)
    monkeypatch.delenv("NMR_LAN_PORT", raising=False)
    headers = _auth(client)
    response = client.get("/api/connection", headers={**headers, "Host": "127.0.0.1:8010"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["lan_url"] == "http://127.0.0.1:3010"
    assert body["frontend_port"] == 3010
    assert ":8010" not in body["lan_url"]
    assert all(":8010" not in url for url in body["lan_urls"])


def test_cors_allows_lan_frontend(client: TestClient) -> None:
    response = client.options(
        "/health",
        headers={
            "Origin": "http://10.0.0.42:3010",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.headers.get("access-control-allow-origin") == "http://10.0.0.42:3010"


def test_cors_regex_allows_lan_origin_without_database() -> None:
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.testclient import TestClient as IsolatedClient

    from app.main import app as real_app

    app = FastAPI()
    cors = next(m for m in real_app.user_middleware if m.cls is CORSMiddleware)
    app.add_middleware(CORSMiddleware, **cors.kwargs)
    app.add_api_route("/health", lambda: {"status": "ok"})
    isolated = IsolatedClient(app)
    response = isolated.options(
        "/health",
        headers={
            "Origin": "http://10.0.0.42:3010",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.headers.get("access-control-allow-origin") == "http://10.0.0.42:3010"


def test_compose_and_vite_bind_localhost_unless_opt_in() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    vite = (ROOT / "frontend/vite.config.js").read_text()
    docs = (ROOT / "docs/lan.md").read_text()
    install = (ROOT / "INSTALL.md").read_text()
    assert "0.0.0.0:3010:80" not in compose
    assert "0.0.0.0:8010:8000" not in compose
    assert "${NMR_BIND_HOST:-127.0.0.1}:3010:80" in compose
    assert "${NMR_BIND_HOST:-127.0.0.1}:8010:8000" in compose
    assert "${NMR_BIND_HOST:-127.0.0.1}:5433:5432" in compose
    assert "POSTGRES_PASSWORD:-password" not in compose
    assert "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}" in compose
    assert "host: true" not in vite
    assert "127.0.0.1" in vite
    assert "NMR_BIND_HOST" in vite
    assert "127.0.0.1" in docs
    assert "NMR_BIND_HOST" in docs
    assert "Sign-in still required" in docs
    assert "POSTGRES_PASSWORD" in install
    assert "NMR_BIND_HOST" in docs
    assert not (ROOT / "".join((".env", ".example"))).exists()


def test_lab_compose_keeps_postgres_and_embedder_on_loopback() -> None:
    """LAN bind is for the UI and API. Postgres and the embedder stay on this computer."""
    lab = (ROOT / "docker-compose.lab.yml").read_text()
    docs = (ROOT / "docs/lan.md").read_text()
    assert "127.0.0.1:5433:5432" in lab
    assert "127.0.0.1:8091:80" in lab
    assert "${NMR_BIND_HOST" not in lab
    assert "Postgres" in docs
    assert "127.0.0.1:5433" in docs
    assert "even when" in docs.lower() or "always" in docs.lower()
