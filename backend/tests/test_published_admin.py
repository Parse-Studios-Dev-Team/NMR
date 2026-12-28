"""A published bootstrap admin cannot sign in after a flip out of personal mode."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.agent_credentials import active_agent_credential, hash_agent_secret
from app.auth.bootstrap_admin import disable_published_bootstrap_admin
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.auth.personal_deployment import enforce_deployment
from app.committed_secrets import PUBLISHED_ADMIN_PASSWORD
from app.main import app

REAL_PASSWORD = "RealAdminPassword-not-published-99"


def _customer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")


def _personal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)


def _set_admin_password(db: Engine, password: str) -> int:
    digest = hash_password(password)
    with db.begin() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                UPDATE users
                SET password_hash = :password_hash, is_active = true, role = 'super_admin'
                WHERE id = :user_id
                """
            ),
            {"password_hash": digest, "user_id": user_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO user_agent_credentials (user_id, secret_hash)
                VALUES (:user_id, :secret_hash)
                """
            ),
            {"user_id": user_id, "secret_hash": hash_agent_secret("published-admin-agent-secret-32chars!")},
        )
    return int(user_id)


def test_customer_startup_disables_the_published_admin_without_deleting_rows(
    db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _customer(monkeypatch)
    user_id = _set_admin_password(db, PUBLISHED_ADMIN_PASSWORD)
    token = create_access_token(user_id)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('kept', 'kept@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password(REAL_PASSWORD)},
        )
        before = conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
    with TestClient(app) as client:
        refused = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": PUBLISHED_ADMIN_PASSWORD},
        )
        assert refused.status_code == 401
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 401
    with db.connect() as conn:
        row = conn.execute(
            text("SELECT username, role, is_active, password_hash FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).one()
        kept = conn.execute(text("SELECT username FROM users WHERE username = 'kept'")).one()
        after = conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
        agent = active_agent_credential(conn, "published-admin-agent-secret-32chars!")
    assert row.username == "admin"
    assert row.role == "super_admin"
    assert row.is_active is False
    assert row.password_hash.startswith("$2")
    assert kept.username == "kept"
    assert after == before
    assert agent is None


def test_customer_startup_leaves_a_replaced_admin_password_active(
    db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _customer(monkeypatch)
    _set_admin_password(db, REAL_PASSWORD)
    with TestClient(app) as client:
        signed = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": REAL_PASSWORD},
        )
        assert signed.status_code == 200, signed.text
    with db.connect() as conn:
        active = conn.execute(text("SELECT is_active FROM users WHERE username = 'admin'")).scalar_one()
    assert active is True


def test_personal_mode_does_not_disable_the_published_admin(
    db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _personal(monkeypatch)
    monkeypatch.delenv("NMR_BIND_HOST", raising=False)
    _set_admin_password(db, PUBLISHED_ADMIN_PASSWORD)
    disable_published_bootstrap_admin(db)
    with db.connect() as conn:
        active = conn.execute(text("SELECT is_active FROM users WHERE username = 'admin'")).scalar_one()
    assert active is True


def test_personal_mode_refuses_lan_bind_while_an_example_secret_is_in_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _personal(monkeypatch)
    monkeypatch.setenv("NMR_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("DEFAULT_ADMIN_PASSWORD", PUBLISHED_ADMIN_PASSWORD)
    with pytest.raises(RuntimeError, match="non-loopback") as caught:
        enforce_deployment()
    assert PUBLISHED_ADMIN_PASSWORD not in str(caught.value)


def test_personal_mode_allows_lan_bind_after_example_secrets_are_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _personal(monkeypatch)
    monkeypatch.setenv("NMR_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("DEFAULT_ADMIN_PASSWORD", REAL_PASSWORD)
    monkeypatch.setenv("SECRET_KEY", "replaced-secret-key-not-an-example-32")
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.delenv("NMR_APP_DB_PASSWORD", raising=False)
    monkeypatch.delenv("NMR_AGENT_SECRET", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.delenv("NMR_HANDLE_KEYS", raising=False)
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    enforce_deployment()


def test_personal_mode_allows_loopback_with_example_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _personal(monkeypatch)
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("DEFAULT_ADMIN_PASSWORD", PUBLISHED_ADMIN_PASSWORD)
    enforce_deployment()


def _replaced_env_secrets(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Env secrets are not the published examples. The stored hash is separate."""
    monkeypatch.setenv("DEFAULT_ADMIN_PASSWORD", REAL_PASSWORD)
    monkeypatch.setenv("SECRET_KEY", "replaced-secret-key-not-an-example-32")
    monkeypatch.setenv("NMR_AGENT_SECRET", "test-agent-shared-secret-32chars")
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.delenv("NMR_APP_DB_PASSWORD", raising=False)
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(tmp_path / "owner-agent-secret"))


def test_personal_lan_refuses_boot_while_the_stored_admin_hash_is_published(
    db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """NMR_BIND_HOST=0.0.0.0 still sees the password stored on the user row."""
    _personal(monkeypatch)
    _replaced_env_secrets(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_BIND_HOST", "0.0.0.0")
    user_id = _set_admin_password(db, PUBLISHED_ADMIN_PASSWORD)
    with db.connect() as conn:
        before = conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
    with pytest.raises(RuntimeError, match="Change that password") as caught:
        with TestClient(app):
            pass
    assert PUBLISHED_ADMIN_PASSWORD not in str(caught.value)
    with db.connect() as conn:
        active = conn.execute(
            text("SELECT is_active FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
        after = conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
    assert active is True
    assert after == before


def test_personal_lan_refuses_the_older_published_admin_password(
    db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """change-me-admin-password was the default shipped before nmr-local-admin."""
    old_password = "change-me-admin-password"
    _personal(monkeypatch)
    _replaced_env_secrets(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_BIND_HOST", "0.0.0.0")
    user_id = _set_admin_password(db, old_password)
    with pytest.raises(RuntimeError, match="Change that password") as caught:
        with TestClient(app):
            pass
    assert old_password not in str(caught.value)
    assert PUBLISHED_ADMIN_PASSWORD not in str(caught.value)
    with db.connect() as conn:
        active = conn.execute(
            text("SELECT is_active FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
        count = conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
    assert active is True
    assert count >= 1


def test_customer_startup_disables_the_older_published_admin_password(
    db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_password = "change-me-admin-password"
    _customer(monkeypatch)
    user_id = _set_admin_password(db, old_password)
    with TestClient(app) as client:
        refused = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": old_password},
        )
    assert refused.status_code == 401
    with db.connect() as conn:
        active = conn.execute(
            text("SELECT is_active FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
    assert active is False


def test_personal_lan_boots_after_the_stored_admin_password_changes(
    db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _personal(monkeypatch)
    _replaced_env_secrets(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_BIND_HOST", "0.0.0.0")
    _set_admin_password(db, REAL_PASSWORD)
    with TestClient(app) as client:
        signed = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": REAL_PASSWORD},
        )
    assert signed.status_code == 200, signed.text


def test_personal_loopback_boots_with_the_published_admin_hash(
    db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _personal(monkeypatch)
    _replaced_env_secrets(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_BIND_HOST", "127.0.0.1")
    _set_admin_password(db, PUBLISHED_ADMIN_PASSWORD)
    with TestClient(app) as client:
        signed = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": PUBLISHED_ADMIN_PASSWORD},
        )
    assert signed.status_code == 200, signed.text
