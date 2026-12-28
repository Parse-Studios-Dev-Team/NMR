"""Personal mode: the owner, and the bootstrap admin, may what-if and write.

Customer mode still refuses those agent tokens. Editors stay refused in both
modes. The documented owner agent secret is installed once, and only in
personal mode.
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.agent_credentials import (
    OWNER_AGENT_EXAMPLE,
    active_agent_credential,
    ensure_bootstrap_owner_agent,
    hash_agent_secret,
    rotate_bootstrap_owner_agent,
)
from app.rotate_owner_agent import main as rotate_owner_agent_main

PASSWORD = "EditorPassword123!"
OWNER_SECRET = "personal-owner-agent-secret-32chars!!"
REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to run what-if scenarios.",
}
PLANTED = "2310.55"


def _personal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)


def _customer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_for(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _password_user(client: TestClient, username: str, role: str) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _account(db: Engine, username: str) -> int:
    with db.begin() as conn:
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
            text("SELECT id FROM users WHERE username = :username"),
            {"username": username},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, :account_id)
                """
            ),
            {"user_id": user_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-09-30', :ending)
                """
            ),
            {"account_id": account_id, "ending": PLANTED},
        )
    return int(account_id)


def _freeze(monkeypatch: pytest.MonkeyPatch) -> None:
    frozen = lambda: date(2026, 11, 16)
    monkeypatch.setattr("app.domain.balance.business_today", frozen)
    monkeypatch.setattr("app.domain.scheduled.business_today", frozen)
    monkeypatch.setattr("app.domain.projection.business_today", frozen)


def _what_if(account_id: int) -> dict:
    return {
        "account_id": account_id,
        "horizon_date": "2026-12-31",
        "items": [
            {
                "amount": "-100.00",
                "start": "2026-12-01",
                "cadence": "once",
                "payee": "Demo Hire",
            }
        ],
    }


def _ledger(account_id: int) -> dict:
    return {
        "account_id": account_id,
        "amount": "-6.00",
        "occurred_on": "2026-09-03",
        "payee": "Market",
    }


def test_personal_owner_agent_what_if_returns_the_forecast(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    _personal(monkeypatch)
    account_id = _account(db, "admin")
    owner = _password_user(client, "house", "owner")
    with db.begin() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'house'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
    headers = _agent_for(client, owner)
    response = client.post("/api/projection/what-if", headers=headers, json=_what_if(account_id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["baseline_projected"] == PLANTED
    assert Decimal(body["what_if_projected"]) == Decimal("2210.55")


def test_personal_bootstrap_admin_agent_can_what_if_and_write(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bootstrap admin is a normal owner on a personal install."""
    _freeze(monkeypatch)
    _personal(monkeypatch)
    account_id = _account(db, "admin")
    headers = _agent_for(client, _admin_headers(client))
    forecast = client.post("/api/projection/what-if", headers=headers, json=_what_if(account_id))
    assert forecast.status_code == 200, forecast.text
    assert Decimal(forecast.json()["what_if_projected"]) == Decimal("2210.55")
    written = client.post("/api/ledger", headers=headers, json=_ledger(account_id))
    assert written.status_code == 200, written.text
    with db.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert count == 1


def test_flipping_to_personal_does_not_upgrade_a_customer_issued_admin_agent(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A credential issued in customer mode stays refused after the flip.

    A credential issued while personal still what-ifs and writes.
    """
    _freeze(monkeypatch)
    _customer(monkeypatch)
    account_id = _account(db, "admin")
    issued = client.post(
        "/api/admin/users/"
        + str(client.get("/api/auth/me", headers=_admin_headers(client)).json()["id"])
        + "/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    customer_token = {"Authorization": f"Bearer {authed.json()['access_token']}"}
    _personal(monkeypatch)
    forecast = client.post("/api/projection/what-if", headers=customer_token, json=_what_if(account_id))
    assert forecast.status_code == 403, forecast.text
    written = client.post("/api/ledger", headers=customer_token, json=_ledger(account_id))
    assert written.status_code == 403, written.text
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one() == 0
    personal = _agent_for(client, _admin_headers(client))
    forecast = client.post("/api/projection/what-if", headers=personal, json=_what_if(account_id))
    assert forecast.status_code == 200, forecast.text
    written = client.post("/api/ledger", headers=personal, json=_ledger(account_id))
    assert written.status_code == 200, written.text


def test_customer_bootstrap_admin_agent_cannot_what_if_or_write(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _customer(monkeypatch)
    account_id = _account(db, "admin")
    headers = _agent_for(client, _admin_headers(client))
    forecast = client.post("/api/projection/what-if", headers=headers, json=_what_if(account_id))
    assert forecast.status_code == 403, forecast.text
    assert forecast.json() == REFUSAL
    written = client.post("/api/ledger", headers=headers, json=_ledger(account_id))
    assert written.status_code == 403, written.text
    with db.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert count == 0


def test_personal_editor_agent_cannot_what_if_or_write(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _personal(monkeypatch)
    account_id = _account(db, "admin")
    editor = _password_user(client, "ed", "editor")
    with db.begin() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'ed'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
    headers = _agent_for(client, editor)
    forecast = client.post("/api/projection/what-if", headers=headers, json=_what_if(account_id))
    assert forecast.status_code == 403, forecast.text
    assert forecast.json() == REFUSAL
    written = client.post("/api/ledger", headers=headers, json=_ledger(account_id))
    assert written.status_code == 403, written.text
    with db.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert count == 0


def test_owner_agent_secret_installs_once_in_personal_mode_only(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    del client
    _customer(monkeypatch)
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET", OWNER_SECRET)
    ensure_bootstrap_owner_agent(db)
    refused = client_auth(db)
    assert refused is None

    _personal(monkeypatch)
    ensure_bootstrap_owner_agent(db)
    first = client_auth(db)
    assert first is not None
    ensure_bootstrap_owner_agent(db)
    second = client_auth(db)
    assert second == first

    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET", "different-owner-agent-secret-32chars!")
    ensure_bootstrap_owner_agent(db)
    assert client_auth(db) == first


def test_personal_mode_generates_an_owner_secret_when_none_is_configured(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    del client
    secret_file = tmp_path / "owner-agent-secret"
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(secret_file))
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    _personal(monkeypatch)
    ensure_bootstrap_owner_agent(db)
    generated = secret_file.read_text(encoding="utf-8").strip()
    assert generated
    assert generated != OWNER_AGENT_EXAMPLE
    assert len(generated) >= 32
    assert secret_file.stat().st_mode & 0o777 == 0o600
    with db.connect() as conn:
        first = active_agent_credential(conn, generated)
    assert first is not None
    ensure_bootstrap_owner_agent(db)
    assert secret_file.read_text(encoding="utf-8").strip() == generated
    with db.connect() as conn:
        assert active_agent_credential(conn, generated) == first


def test_customer_mode_rejects_the_example_owner_secret_and_revokes_it(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    del client
    _personal(monkeypatch)
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    with db.begin() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_agent_credentials (user_id, secret_hash)
                VALUES (:user_id, :secret_hash)
                """
            ),
            {"user_id": user_id, "secret_hash": hash_agent_secret(OWNER_AGENT_EXAMPLE)},
        )
    _customer(monkeypatch)
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET", OWNER_AGENT_EXAMPLE)
    with pytest.raises(RuntimeError, match="placeholder") as caught:
        ensure_bootstrap_owner_agent(db)
    assert OWNER_AGENT_EXAMPLE not in str(caught.value)
    with db.connect() as conn:
        assert active_agent_credential(conn, OWNER_AGENT_EXAMPLE) is None


def test_published_owner_secret_is_not_an_agent_login(client: TestClient) -> None:
    refused = client.post("/api/agent/auth", json={"agent_secret": OWNER_AGENT_EXAMPLE})
    assert refused.status_code == 401


def test_boot_heals_a_rotation_that_wrote_the_file_and_missed_the_commit(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The file is newer than the credential. The next boot installs that file."""
    del client
    secret_file = tmp_path / "owner-agent-secret"
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET", OWNER_SECRET)
    _personal(monkeypatch)
    ensure_bootstrap_owner_agent(db)
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    original_begin = db.begin

    def fail_begin(*_args, **_kwargs):
        raise RuntimeError("commit failed")

    monkeypatch.setattr(db, "begin", fail_begin)
    with pytest.raises(RuntimeError, match="commit failed"):
        rotate_bootstrap_owner_agent(db)
    monkeypatch.setattr(db, "begin", original_begin)
    rotated = secret_file.read_text(encoding="utf-8").strip()
    assert rotated != OWNER_SECRET
    with db.connect() as conn:
        assert active_agent_credential(conn, OWNER_SECRET) is not None
        assert active_agent_credential(conn, rotated) is None
    ensure_bootstrap_owner_agent(db)
    assert secret_file.read_text(encoding="utf-8").strip() == rotated
    with db.connect() as conn:
        assert active_agent_credential(conn, rotated) is not None
        assert active_agent_credential(conn, OWNER_SECRET) is None


def test_boot_leaves_a_newer_credential_when_the_owner_file_is_older(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    del client
    secret_file = tmp_path / "owner-agent-secret"
    secret_file.write_text(OWNER_SECRET + "\n", encoding="utf-8")
    secret_file.chmod(0o600)
    # Ancient mtime: a later credential is the one rotation or issue committed.
    os.utime(secret_file, (1_700_000_000, 1_700_000_000))
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(secret_file))
    monkeypatch.delenv("NMR_OWNER_AGENT_SECRET", raising=False)
    _personal(monkeypatch)
    newer = "newer-owner-agent-secret-32chars!!!"
    with db.begin() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_agent_credentials (user_id, secret_hash)
                VALUES (:user_id, :secret_hash)
                """
            ),
            {"user_id": user_id, "secret_hash": hash_agent_secret(newer)},
        )
    ensure_bootstrap_owner_agent(db)
    assert secret_file.read_text(encoding="utf-8").strip() == OWNER_SECRET
    with db.connect() as conn:
        assert active_agent_credential(conn, newer) is not None
        assert active_agent_credential(conn, OWNER_SECRET) is None


def test_rotate_keeps_the_old_credential_when_the_new_file_cannot_be_written(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A failed write leaves the previous file and the previous credential working."""
    del client
    secret_file = tmp_path / "owner-agent-secret"
    secret_file.write_text(OWNER_SECRET + "\n", encoding="utf-8")
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET", OWNER_SECRET)
    _personal(monkeypatch)
    ensure_bootstrap_owner_agent(db)

    def _boom(_secret: str):
        raise OSError("write failed")

    monkeypatch.setattr("app.auth.agent_credentials._write_owner_secret", _boom)
    with pytest.raises(OSError, match="write failed"):
        rotate_bootstrap_owner_agent(db)
    assert secret_file.read_text(encoding="utf-8").strip() == OWNER_SECRET
    with db.connect() as conn:
        assert active_agent_credential(conn, OWNER_SECRET) is not None


def test_rotate_owner_agent_replaces_the_secret_and_does_not_print_it(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path, capsys
) -> None:
    del client
    secret_file = tmp_path / "owner-agent-secret"
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("NMR_OWNER_AGENT_SECRET", OWNER_SECRET)
    _personal(monkeypatch)
    ensure_bootstrap_owner_agent(db)
    monkeypatch.setattr("app.rotate_owner_agent.get_engine", lambda: db)
    assert rotate_owner_agent_main() == 0
    rotated = secret_file.read_text(encoding="utf-8").strip()
    printed = capsys.readouterr()
    assert str(secret_file) in printed.out
    assert rotated not in printed.out
    assert rotated not in printed.err
    assert rotated != OWNER_SECRET
    with db.connect() as conn:
        assert active_agent_credential(conn, OWNER_SECRET) is None
        assert active_agent_credential(conn, rotated) is not None
    _customer(monkeypatch)
    with pytest.raises(RuntimeError, match="personal mode only"):
        rotate_bootstrap_owner_agent(db)


def client_auth(db: Engine) -> int | None:
    with db.connect() as conn:
        found = active_agent_credential(conn, OWNER_SECRET)
    if found is None:
        return None
    return found[0]
