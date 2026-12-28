"""NMR-263: AGENT_SECRET exchanges for a JWT."""

import jwt
from fastapi.testclient import TestClient

from app.auth.agent_credentials import env_credential_id
from app.auth.jwt import AGENT_CLAIM, CREDENTIAL_CLAIM
from app.config import get_settings


def _claims(token: str) -> dict:
    settings = get_settings()
    return jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])


def test_agent_auth_returns_bearer_token(client: TestClient) -> None:
    response = client.post("/api/agent/auth", json={"agent_secret": "test-agent-shared-secret-32chars"})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["username"] == "automation"
    assert me.json()["is_automation"] is True


def test_env_secret_login_returns_a_stable_credential_id(client: TestClient, monkeypatch) -> None:
    """agt is a boolean. The credential id is a fingerprint of the secret, not the secret."""
    current_secret = "test-agent-shared-secret-32chars"
    previous_secret = "previous-agent-secret-value-ok!!"
    monkeypatch.setenv("NMR_AGENT_SECRET_PREV", previous_secret)
    first = client.post("/api/agent/auth", json={"agent_secret": current_secret})
    second = client.post("/api/agent/auth", json={"agent_secret": current_secret})
    previous = client.post("/api/agent/auth", json={"agent_secret": previous_secret})
    assert first.status_code == 200
    assert second.status_code == 200
    assert previous.status_code == 200
    assert first.json()["credential_id"] == second.json()["credential_id"] == env_credential_id(current_secret)
    assert previous.json()["credential_id"] == env_credential_id(previous_secret)
    assert previous.json()["credential_id"] != first.json()["credential_id"]
    assert current_secret not in first.json()["credential_id"]
    assert previous_secret not in previous.json()["credential_id"]
    current_claims = _claims(first.json()["access_token"])
    previous_claims = _claims(previous.json()["access_token"])
    assert current_claims[AGENT_CLAIM] is True
    assert current_claims[CREDENTIAL_CLAIM] == first.json()["credential_id"]
    assert previous_claims[CREDENTIAL_CLAIM] == previous.json()["credential_id"]


def test_agent_auth_rejects_bad_secret(client: TestClient) -> None:
    response = client.post("/api/agent/auth", json={"agent_secret": "nope"})
    assert response.status_code == 401
