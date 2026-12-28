"""NMR-358: automation can date-patch debt-linked ledger and scheduled rows."""

from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.auth.password import hash_password
from client import NmrHttpClient
from tools import update_transaction, upsert_scheduled


PASSWORD = "RolePassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_token(client: TestClient) -> str:
    return client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]


def _agent_headers(client: TestClient) -> dict[str, str]:
    return {"Authorization": f"Bearer {_agent_token(client)}"}


def _agent_client(client: TestClient) -> NmrHttpClient:
    return NmrHttpClient(http=client, token=_agent_token(client))


def _freeze_today(monkeypatch, day: date) -> None:
    monkeypatch.setattr("app.domain.balance.business_today", lambda: day)
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: day)
    monkeypatch.setattr("app.domain.debt_schedule.business_today", lambda: day)


def _seed_funded_debt(client: TestClient, monkeypatch) -> dict[str, object]:
    _freeze_today(monkeypatch, date(2026, 9, 1))
    admin = _admin_headers(client)
    created_account = client.post(
        "/api/accounts",
        headers=admin,
        json={"name": "Personal Checking", "type": "checking"},
    )
    assert created_account.status_code == 200, created_account.text
    account_id = created_account.json()["id"]
    statement = client.post(
        "/api/statements",
        headers=admin,
        json={
            "account_id": account_id,
            "period_end": "2026-08-01",
            "ending_balance": "2000.00",
        },
    )
    assert statement.status_code == 200, statement.text
    created_debt = client.post(
        "/api/debts",
        headers=admin,
        json={
            "name": "BoA Balance Assist",
            "type": "credit_card",
            "current_balance": "4200.00",
            "apr": "0.00",
            "minimum_payment": "68.32",
            "due_day": 8,
            "funding_account_id": account_id,
        },
    )
    assert created_debt.status_code == 200, created_debt.text
    debt = created_debt.json()
    listed = client.get(
        "/api/ledger",
        headers=admin,
        params={"account_id": account_id, "limit": 100},
    )
    assert listed.status_code == 200, listed.text
    planned = next(
        row
        for row in listed.json()["entries"]
        if row["debt_id"] == debt["id"] and row["occurred_on"] == "2026-09-08"
    )
    return {
        "account_id": account_id,
        "debt_id": debt["id"],
        "scheduled_id": debt["scheduled_id"],
        "entry_id": planned["id"],
        "admin": admin,
    }


def _automation_has_debt(engine: Engine, debt_id: int) -> bool:
    with engine.connect() as conn:
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM user_debts ud
                INNER JOIN users u ON u.id = ud.user_id
                WHERE ud.debt_id = :debt_id AND u.is_automation = true
                """
            ),
            {"debt_id": debt_id},
        ).scalar()
    return granted == 1


def test_create_debt_grants_automation_user(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Chase Sapphire",
            "type": "credit_card",
            "current_balance": "4200.00",
            "apr": "22.90",
            "minimum_payment": "95.00",
            "due_day": 18,
        },
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    assert _automation_has_debt(db, debt_id)

    listed = client.get("/api/debts", headers=_agent_headers(client))
    assert listed.status_code == 200
    assert any(row["id"] == debt_id for row in listed.json()["debts"])


def test_automation_updates_debt_linked_occurred_on_and_day_of_month(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    seeded = _seed_funded_debt(client, monkeypatch)
    mcp = _agent_client(client)
    with db.connect() as conn:
        before_ledger = int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())
        before_scheduled = int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one())

    with pytest.raises(httpx.HTTPStatusError) as moved:
        update_transaction(mcp, {"id": seeded["entry_id"], "occurred_on": "2026-09-15"})
    assert "ACCESS_DENIED" in str(moved.value)
    assert moved.value.response.json() == OWNER_WRITE_REFUSAL

    with pytest.raises(httpx.HTTPStatusError) as updated:
        upsert_scheduled(mcp, {"id": seeded["scheduled_id"], "day_of_month": 15})
    assert "ACCESS_DENIED" in str(updated.value)
    assert updated.value.response.json() == OWNER_WRITE_REFUSAL

    still = client.get(
        "/api/ledger",
        headers=seeded["admin"],
        params={"account_id": seeded["account_id"], "limit": 100},
    )
    planned = next(row for row in still.json()["entries"] if row["id"] == seeded["entry_id"])
    assert planned["occurred_on"] == "2026-09-08"
    scheduled = client.get("/api/scheduled", headers=seeded["admin"])
    template = next(row for row in scheduled.json()["scheduled"] if row["id"] == seeded["scheduled_id"])
    assert template["day_of_month"] == 8
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()) == before_ledger
        assert int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one()) == before_scheduled


def test_editor_without_user_debts_cannot_patch_debt_linked_dates(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    seeded = _seed_funded_debt(client, monkeypatch)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('books', 'books@example.com', :password_hash, 'editor', true)
                """
            ),
            {"password_hash": hash_password(PASSWORD)},
        )
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                SELECT id, :account_id FROM users WHERE username = 'books'
                """
            ),
            {"account_id": seeded["account_id"]},
        )

    editor = _login(client, "books")
    moved = client.patch(
        f"/api/ledger/{seeded['entry_id']}",
        headers=editor,
        json={"occurred_on": "2026-09-15"},
    )
    assert moved.status_code == 403

    scheduled = client.patch(
        f"/api/scheduled/{seeded['scheduled_id']}",
        headers=editor,
        json={"day_of_month": 15},
    )
    assert scheduled.status_code == 403

    still = client.get(
        "/api/ledger",
        headers=seeded["admin"],
        params={"account_id": seeded["account_id"], "limit": 100},
    )
    planned = next(row for row in still.json()["entries"] if row["id"] == seeded["entry_id"])
    assert planned["occurred_on"] == "2026-09-08"
