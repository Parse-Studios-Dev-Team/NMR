"""A no-delete user cannot remove ledger rows through an update.

Unlinking a transfer, retargeting it, pausing a schedule, and a batch that
would fulfill a planned row are deletes. The closed refusal is the same
ACCESS_DENIED body as every other denied write. Unflagged users still do
those writes. Fake payees only.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.domain.balance import business_today
from client import NmrHttpClient
from tools import update_transaction

from test_ledger_write_carveout_nmr576 import (
    _accounts,
    _admin_headers,
    _agent,
    _carve,
    _grant,
    _user,
)


def _mcp(client: TestClient, headers: dict[str, str]) -> NmrHttpClient:
    token = headers["Authorization"].removeprefix("Bearer ")
    return NmrHttpClient(http=client, token=token)


def _flag(client: TestClient, user_id: int, denied: bool) -> None:
    patched = client.patch(
        f"/api/admin/users/{user_id}",
        headers=_admin_headers(client),
        json={"deny_ledger_delete": denied},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["deny_ledger_delete"] is denied


def _pair(
    client: TestClient, db: Engine, username: str, monkeypatch: pytest.MonkeyPatch, *, denied: bool
) -> tuple[int, int, dict[str, str], dict[str, str], int, int]:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    _user(client, username, "editor", [personal, business])
    _grant(db, "house", [personal, business])
    _grant(db, username, [personal, business])
    agent, _credential_id, user_id = _agent(client, username)
    _carve(monkeypatch, (username, user_id), personal, business)
    if denied:
        _flag(client, user_id, True)
    occurred = (business_today() + timedelta(days=14)).isoformat()
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-18.00",
            "occurred_on": occurred,
            "payee": "Transfer to Business Checking",
            "status": "planned",
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    entry = created.json()["entry"]
    return personal, business, owner, agent, int(entry["id"]), int(entry["linked"]["id"])


def _rows(db: Engine) -> list[tuple]:
    with db.connect() as conn:
        found = conn.execute(
            text(
                """
                SELECT id, account_id, amount, payee, status, linked_entry_id
                FROM ledger_entries
                ORDER BY id
                """
            )
        ).all()
    return [tuple(row) for row in found]


def _delete_audits(db: Engine) -> int:
    with db.connect() as conn:
        count = conn.execute(
            text("SELECT COUNT(*) FROM audit_log WHERE action = 'delete'")
        ).scalar_one()
    return int(count)


def test_flagged_agent_cannot_unlink_or_retarget_a_transfer(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, source_id, dest_id = _pair(
        client, db, "tenanta", monkeypatch, denied=True
    )
    before = _rows(db)
    audits = _delete_audits(db)

    unlinked = client.patch(
        f"/api/ledger/{source_id}",
        headers=agent,
        json={"transfer_account_id": None},
    )
    assert unlinked.status_code == 403, unlinked.text
    assert unlinked.json() == OWNER_WRITE_REFUSAL

    with pytest.raises(httpx.HTTPStatusError) as mcp_refused:
        update_transaction(
            _mcp(client, agent),
            {"id": source_id, "transfer_account_id": None},
        )
    assert mcp_refused.value.response.status_code == 403
    assert mcp_refused.value.response.json() == OWNER_WRITE_REFUSAL

    with db.begin() as conn:
        savings_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Ally Savings', 'savings', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
    _grant(db, "house", [savings_id])
    _grant(db, "tenanta", [savings_id])
    _carve(
        monkeypatch,
        ("tenanta", int(client.get("/api/auth/me", headers=agent).json()["id"])),
        personal,
        business,
        savings_id,
    )
    moved = client.patch(
        f"/api/ledger/{source_id}",
        headers=agent,
        json={"transfer_account_id": savings_id},
    )
    assert moved.status_code == 403, moved.text
    assert moved.json() == OWNER_WRITE_REFUSAL

    payee = client.patch(
        f"/api/ledger/{source_id}",
        headers=agent,
        json={"payee": "Transfer to Business Checking edited"},
    )
    assert payee.status_code == 200, payee.text
    assert payee.json()["entry"]["linked"]["id"] == dest_id
    client.patch(
        f"/api/ledger/{source_id}",
        headers=owner,
        json={"payee": "Transfer to Business Checking"},
    )
    assert _rows(db) == before
    assert _delete_audits(db) == audits
    del business


def test_unflagged_editor_can_still_unlink_a_transfer(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _personal, _business, _owner, agent, source_id, dest_id = _pair(
        client, db, "louis", monkeypatch, denied=False
    )
    patched = client.patch(
        f"/api/ledger/{source_id}",
        headers=agent,
        json={"transfer_account_id": None},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["entry"]["linked"] is None
    assert not any(row[0] == dest_id for row in _rows(db))


def test_flagged_agent_cannot_prune_planned_rows_by_pausing_a_schedule(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business = _accounts(db)
    owner = _user(client, "house", "owner", [personal])
    _user(client, "tenanta", "editor", [personal])
    _grant(db, "house", [personal])
    _grant(db, "tenanta", [personal])
    agent, _credential_id, user_id = _agent(client, "tenanta")
    _carve(monkeypatch, ("tenanta", user_id), personal)
    _flag(client, user_id, True)
    next_date = (business_today() + timedelta(days=2)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Gym",
            "amount": "-45.00",
            "cadence": "monthly",
            "next_date": next_date,
            "category": "Health",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    assert created.json()["occurrences"]
    before = _rows(db)
    assert len(before) == 1

    paused = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=agent,
        json={"active": False},
    )
    assert paused.status_code == 403, paused.text
    assert paused.json() == OWNER_WRITE_REFUSAL
    assert _rows(db) == before
    with db.connect() as conn:
        active = conn.execute(
            text("SELECT active FROM scheduled WHERE id = :id"),
            {"id": scheduled_id},
        ).scalar_one()
    assert active is True


def test_unflagged_editor_pause_still_drops_planned_rows(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business = _accounts(db)
    owner = _user(client, "house", "owner", [personal])
    _user(client, "louis", "editor", [personal])
    _grant(db, "house", [personal])
    _grant(db, "louis", [personal])
    agent, _credential_id, user_id = _agent(client, "louis")
    _carve(monkeypatch, ("louis", user_id), personal)
    next_date = (business_today() + timedelta(days=2)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Gym",
            "amount": "-45.00",
            "cadence": "monthly",
            "next_date": next_date,
            "category": "Health",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    paused = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=agent,
        json={"active": False},
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["active"] is False
    assert paused.json()["occurrences"] == []
    assert _rows(db) == []


def test_flagged_agent_batch_that_would_fulfill_a_planned_row_changes_nothing(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business = _accounts(db)
    owner = _user(client, "house", "owner", [personal])
    _user(client, "tenanta", "editor", [personal])
    _grant(db, "house", [personal])
    _grant(db, "tenanta", [personal])
    agent, _credential_id, user_id = _agent(client, "tenanta")
    _carve(monkeypatch, ("tenanta", user_id), personal)
    _flag(client, user_id, True)
    today = business_today().isoformat()
    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Device Plan North",
            "amount": "-10.00",
            "cadence": "monthly",
            "next_date": today,
        },
    )
    assert created.status_code == 200, created.text
    before = _rows(db)
    assert before
    imported = client.post(
        "/api/ledger/batch",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": "fake-device-plan",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "device-plan-alex-cleared",
                    "payee": "Device Plan North",
                    "amount": "-10.00",
                    "occurred_on": today,
                }
            ],
        },
    )
    assert imported.status_code == 403, imported.text
    assert imported.json() == OWNER_WRITE_REFUSAL
    assert _rows(db) == before
    assert _delete_audits(db) == 0


def test_unflagged_editor_batch_still_fulfills_the_matching_planned_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business = _accounts(db)
    owner = _user(client, "house", "owner", [personal])
    _user(client, "louis", "editor", [personal])
    _grant(db, "house", [personal])
    _grant(db, "louis", [personal])
    agent, _credential_id, user_id = _agent(client, "louis")
    _carve(monkeypatch, ("louis", user_id), personal)
    today = business_today().isoformat()
    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Device Plan North",
            "amount": "-10.00",
            "cadence": "monthly",
            "next_date": today,
        },
    )
    assert created.status_code == 200, created.text
    planned_ids = {row[0] for row in _rows(db)}
    assert planned_ids
    imported = client.post(
        "/api/ledger/batch",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": "fake-device-plan",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "device-plan-alex-cleared",
                    "payee": "Device Plan North",
                    "amount": "-10.00",
                    "occurred_on": today,
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    ids = {row[0] for row in _rows(db)}
    assert planned_ids - ids
    assert int(imported.json()["created"][0]["id"]) in ids


def test_flagged_owner_cannot_pause_a_funded_debt_by_dropping_planned_rows(
    client: TestClient, db: Engine
) -> None:
    with db.begin() as conn:
        account_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Personal Checking', 'checking', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
        admin_id = int(
            conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        )
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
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
            "funding_account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text
    debt_id = int(created.json()["id"])
    before = _rows(db)
    assert any(row[4] == "planned" for row in before)
    _flag(client, admin_id, True)

    paused = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={"status": "paused"},
    )
    assert paused.status_code == 403, paused.text
    assert paused.json() == OWNER_WRITE_REFUSAL
    assert _rows(db) == before
    still = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert still.status_code == 200, still.text
    assert still.json()["status"] == "active"

    rewritten = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={"minimum_payment": "110.00"},
    )
    assert rewritten.status_code == 403, rewritten.text
    assert rewritten.json() == OWNER_WRITE_REFUSAL
    assert _rows(db) == before
    again = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert again.json()["minimum_payment"] == "95.00"
    assert again.json()["status"] == "active"
