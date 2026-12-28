"""Rotating NMR_AGENT_SECRET ends tokens minted with the old secret.

The credential id is a fingerprint of the secret, checked against
NMR_AGENT_SECRET and NMR_AGENT_SECRET_PREV. It is not the secret. A token
from a secret this process is not configured with gets the same 401 as a
credential id that was never issued, on every route and through MCP. The
signing key stays the one already configured.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.agent_credentials import env_credential_id, validate_agent_secrets
from app.auth.jwt import create_access_token
from app.main import app
from client import NmrHttpClient
from tools import get_auth_status

INVALID_TOKEN = {"detail": "Invalid token"}
SECRET_A = "rotation-secret-a-value-0123456789ab"
SECRET_B = "rotation-secret-b-value-0123456789ab"
_OPEN = {"/health", "/api/auth/login", "/api/auth/register", "/api/agent/auth"}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _sample(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def _mint(client: TestClient, secret: str) -> tuple[str, str, int]:
    authed = client.post("/api/agent/auth", json={"agent_secret": secret})
    assert authed.status_code == 200, authed.text
    body = authed.json()
    token = body["access_token"]
    assert secret not in body["credential_id"]
    assert secret not in token
    assert body["credential_id"] == env_credential_id(secret)
    me = client.get("/api/auth/me", headers=_bearer(token))
    assert me.status_code == 200, me.text
    assert me.json()["is_automation"] is True
    return token, body["credential_id"], int(me.json()["id"])


def _same_refusal(response: object, other: object) -> None:
    assert response.status_code == other.status_code
    assert response.content == other.content
    if response.status_code == 401:
        assert response.json() == INVALID_TOKEN
        assert b"revok" not in response.content.lower()


def _every_route(client: TestClient, old_token: str, missing_token: str) -> None:
    saw_accounts = False
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        path = _sample(route.path)
        for method in sorted(route.methods or []):
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            old = client.request(method, path, headers=_bearer(old_token))
            missing = client.request(method, path, headers=_bearer(missing_token))
            _same_refusal(old, missing)
            if path == "/api/accounts" and method == "GET":
                saw_accounts = True
                assert old.status_code == 401
    assert saw_accounts


def _mcp_refusal(client: TestClient, old_token: str, old_credential: str, missing_token: str) -> None:
    old = NmrHttpClient(http=client, token=old_token, credential_id=old_credential)
    missing = NmrHttpClient(http=client, token=missing_token, credential_id="never-issued")
    with pytest.raises(httpx.HTTPStatusError) as old_error:
        get_auth_status(old)
    with pytest.raises(httpx.HTTPStatusError) as missing_error:
        get_auth_status(missing)
    old_body = json.loads(str(old_error.value))
    missing_body = json.loads(str(missing_error.value))
    assert old_body == missing_body == {
        "status": 401,
        "code": "UNAUTHORIZED",
        "detail": "Invalid token",
    }


def test_rotating_the_secret_ends_the_old_token_on_every_route_and_mcp(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_A)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    token, credential_id, user_id = _mint(client, SECRET_A)
    assert client.get("/api/mcp/accounts", headers=_bearer(token)).status_code == 200

    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_B)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    assert client.post("/api/agent/auth", json={"agent_secret": SECRET_A}).status_code == 401
    fresh = client.post("/api/agent/auth", json={"agent_secret": SECRET_B})
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["credential_id"] == env_credential_id(SECRET_B)
    assert fresh.json()["credential_id"] != credential_id

    missing = create_access_token(user_id, agent=True, credential_id="never-issued")
    _every_route(client, token, missing)
    _mcp_refusal(client, token, credential_id, missing)


def test_previous_secret_keeps_the_old_token_until_it_is_removed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_A)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    old_token, old_id, _user_id = _mint(client, SECRET_A)

    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_B)
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", SECRET_A)
    assert client.get("/api/mcp/accounts", headers=_bearer(old_token)).status_code == 200
    current = client.post("/api/agent/auth", json={"agent_secret": SECRET_B})
    assert current.status_code == 200, current.text
    assert current.json()["credential_id"] != old_id
    assert client.get("/api/mcp/accounts", headers=_bearer(current.json()["access_token"])).status_code == 200

    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    assert client.get("/api/accounts", headers=_bearer(old_token)).status_code == 401
    assert client.get("/api/accounts", headers=_bearer(old_token)).json() == INVALID_TOKEN
    assert client.get("/api/mcp/accounts", headers=_bearer(current.json()["access_token"])).status_code == 200


def test_second_backend_with_another_secret_refuses_the_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same signing key, different NMR_AGENT_SECRET. The token does not travel."""
    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_A)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    token, _credential_id, user_id = _mint(client, SECRET_A)
    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_B)
    missing = create_access_token(user_id, agent=True, credential_id="never-issued")
    accounts = client.get("/api/accounts", headers=_bearer(token))
    unknown = client.get("/api/accounts", headers=_bearer(missing))
    _same_refusal(accounts, unknown)
    assert accounts.status_code == 401


def test_env_fingerprint_is_not_live_for_a_human_user(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_A)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    with db.connect() as conn:
        owner_id = conn.execute(
            text("SELECT id FROM users WHERE username = 'admin'")
        ).scalar_one()
    forged = create_access_token(int(owner_id), agent=True, credential_id=env_credential_id(SECRET_A))
    refused = client.get("/api/accounts", headers=_bearer(forged))
    assert refused.status_code == 401
    assert refused.json() == INVALID_TOKEN


def test_fingerprint_depends_on_the_server_key_and_the_hardcoded_key_is_rejected(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_AGENT_SECRET", SECRET_A)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    first_key = "a" * 32
    second_key = "b" * 32
    assert env_credential_id(SECRET_A, key=first_key) != env_credential_id(SECRET_A, key=second_key)
    legacy = hmac.new(b"nmr-v2-env-credential", SECRET_A.encode(), hashlib.sha256).hexdigest()[:32]
    assert legacy != env_credential_id(SECRET_A)
    _token, _credential_id, user_id = _mint(client, SECRET_A)
    rejected = create_access_token(user_id, agent=True, credential_id=legacy)
    response = client.get("/api/accounts", headers=_bearer(rejected))
    assert response.status_code == 401
    assert response.json() == INVALID_TOKEN
    assert legacy not in response.text


def test_short_and_whitespace_secrets_fail_startup_and_auth(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    short = "short-secret-value"
    blank = " " * 32
    monkeypatch.setenv("NMR_AGENT_SECRET", short)
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", blank)
    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError) as caught:
            validate_agent_secrets()
    message = str(caught.value)
    assert "NMR_AGENT_SECRET" in message
    assert "NMR_AGENT_SECRET_PREV" in message
    assert "32" in message
    assert "whitespace" in message
    assert short not in message
    assert short not in caplog.text
    assert blank not in message
    refused = client.post("/api/agent/auth", json={"agent_secret": short})
    assert refused.status_code == 401
    assert short not in refused.text
    assert "NMR_AGENT_SECRET" in caplog.text

    padded = ("n" * 31) + " "
    monkeypatch.setenv("NMR_AGENT_SECRET", padded)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    with pytest.raises(RuntimeError) as padded_short:
        validate_agent_secrets()
    assert "NMR_AGENT_SECRET" in str(padded_short.value)
    assert "32" in str(padded_short.value)
    assert padded.strip() not in str(padded_short.value)

    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    monkeypatch.setenv("NMR_AGENT_SECRET", "valid-agent-secret-value-32ch!!!")
    validate_agent_secrets()
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", "p" * 31)
    with pytest.raises(RuntimeError) as previous_short:
        validate_agent_secrets()
    assert "NMR_AGENT_SECRET_PREV" in str(previous_short.value)
    assert "p" * 31 not in str(previous_short.value)
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", " " * 40)
    with pytest.raises(RuntimeError) as previous_blank:
        validate_agent_secrets()
    assert "NMR_AGENT_SECRET_PREV" in str(previous_blank.value)
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", "valid-prev-secret-value-32ch!!!!")
    validate_agent_secrets()


_COMMITTED_AGENT_SECRETS = (
    "replace-with-a-long-agent-secret",
    "gate-only-agent-secret-32chars-min",
)
_CONFTEST_AGENT_SECRET = "test-agent-shared-secret-32chars"


def test_repeated_character_agent_secrets_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("NMR_AGENT_SECRET", "a" * 32)
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    with pytest.raises(RuntimeError) as current:
        validate_agent_secrets()
    assert "NMR_AGENT_SECRET" in str(current.value)
    assert "repeated" in str(current.value)
    assert "a" * 32 not in str(current.value)
    monkeypatch.setenv("NMR_AGENT_SECRET", "valid-agent-secret-value-32ch!!!")
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", "b" * 40)
    with pytest.raises(RuntimeError) as previous:
        validate_agent_secrets()
    assert "NMR_AGENT_SECRET_PREV" in str(previous.value)
    assert "b" * 40 not in str(previous.value)


def test_committed_agent_secret_literals_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    for literal in _COMMITTED_AGENT_SECRETS:
        monkeypatch.setenv("NMR_AGENT_SECRET", literal)
        with pytest.raises(RuntimeError) as caught:
            validate_agent_secrets()
        message = str(caught.value)
        assert "NMR_AGENT_SECRET" in message
        assert "placeholder" in message
        assert literal not in message
    monkeypatch.setenv("NMR_AGENT_SECRET", "valid-agent-secret-value-32ch!!!")
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", _COMMITTED_AGENT_SECRETS[0])
    with pytest.raises(RuntimeError) as previous:
        validate_agent_secrets()
    previous_message = str(previous.value)
    assert "NMR_AGENT_SECRET_PREV" in previous_message
    assert "placeholder" in previous_message
    assert _COMMITTED_AGENT_SECRETS[0] not in previous_message
    monkeypatch.delenv("NMR_AGENT_SECRET_PREV", raising=False)
    monkeypatch.setenv("NMR_AGENT_SECRET", _CONFTEST_AGENT_SECRET)
    with pytest.raises(RuntimeError) as outside:
        validate_agent_secrets()
    assert "NMR_AGENT_SECRET" in str(outside.value)
    assert "placeholder" in str(outside.value)
    assert _CONFTEST_AGENT_SECRET not in str(outside.value)
    monkeypatch.setenv("ENVIRONMENT", "test")
    validate_agent_secrets()
