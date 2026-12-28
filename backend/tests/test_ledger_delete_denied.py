"""A flagged user may create, read, and update ledger rows, and may not delete them.

The flag is per user and defaults to false. Louis's carved editor, an owner,
and an admin keep delete. Fake accounts and payees only.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from client import NmrHttpClient
from tools import delete_transaction

from app.migrations.deny_ledger_delete import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS
from test_ledger_write_carveout_nmr576 import (
    BATCH_POST,
    OWNER_WRITE_REFUSAL,
    PASSWORD,
    PLAID_BOOKING,
    PLANNED_POST,
    _accounts,
    _admin_headers,
    _agent,
    _carve,
    _grant,
    _user,
)

DELETE_REFUSAL = OWNER_WRITE_REFUSAL


def _mcp(client: TestClient, headers: dict[str, str]) -> NmrHttpClient:
    token = headers["Authorization"].removeprefix("Bearer ")
    return NmrHttpClient(http=client, token=token)


def _exists(db: Engine, entry_id: int) -> bool:
    with db.connect() as conn:
        found = conn.execute(
            text("SELECT 1 FROM ledger_entries WHERE id = :id"),
            {"id": entry_id},
        ).scalar()
    return found is not None


def _delete_audits(db: Engine, entry_id: int) -> int:
    with db.connect() as conn:
        count = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM audit_log
                WHERE action = 'delete' AND entity_id = :id
                """
            ),
            {"id": entry_id},
        ).scalar_one()
    return int(count)


def _flag(client: TestClient, user_id: int, denied: bool) -> dict:
    patched = client.patch(
        f"/api/admin/users/{user_id}",
        headers=_admin_headers(client),
        json={"deny_ledger_delete": denied},
    )
    assert patched.status_code == 200, patched.text
    return patched.json()


def _editor(
    client: TestClient, db: Engine, username: str
) -> tuple[int, int, dict[str, str], dict[str, str], tuple[str, int]]:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    _user(client, username, "editor", [personal, business])
    _grant(db, "house", [personal, business])
    _grant(db, username, [personal, business])
    agent, _credential_id, user_id = _agent(client, username)
    return personal, business, owner, agent, (username, user_id)


def test_flagged_editor_creates_reads_and_updates_scoped_rows_but_delete_is_forbidden(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor(client, db, "tenanta")
    _carve(monkeypatch, identity, personal)
    assert _flag(client, identity[1], True)["deny_ledger_delete"] is True

    created = client.post(
        "/api/mcp/ledger",
        headers=agent,
        json={"account_id": personal, **PLANNED_POST, "payee": "Corner cafe"},
    )
    assert created.status_code == 200, created.text
    entry_id = int(created.json()["entry"]["id"])

    listed = client.get("/api/mcp/ledger", headers=agent, params={"account_id": personal})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["entries"]] == [entry_id]

    patched = client.patch(
        f"/api/mcp/ledger/{entry_id}",
        headers=agent,
        json={"payee": "Corner cafe updated"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["entry"]["payee"] == "Corner cafe updated"

    batched = client.post(
        "/api/mcp/ledger/batch",
        headers=agent,
        json={"account_id": personal, **BATCH_POST},
    )
    assert batched.status_code == 200, batched.text
    assert len(batched.json()["created"]) == 1
    batch_id = int(batched.json()["created"][0]["id"])

    booked = client.post(
        "/api/mcp/accounts/bank-feed",
        headers=agent,
        json={"account_id": personal, **PLAID_BOOKING},
    )
    assert booked.status_code == 200, booked.text
    assert booked.json()["created"] == 1

    outside = client.post(
        "/api/mcp/ledger",
        headers=agent,
        json={"account_id": business, **PLANNED_POST, "payee": "Other books"},
    )
    assert outside.status_code == 403, outside.text
    assert outside.json() == OWNER_WRITE_REFUSAL

    preview = client.delete(f"/api/mcp/ledger/{entry_id}", headers=agent)
    confirmed = client.delete(
        f"/api/mcp/ledger/{entry_id}", headers=agent, params={"confirm": "true"}
    )
    assert preview.status_code == 403, preview.text
    assert confirmed.status_code == 403, confirmed.text
    assert preview.json() == DELETE_REFUSAL
    assert confirmed.json() == DELETE_REFUSAL
    assert _exists(db, entry_id)
    assert _delete_audits(db, entry_id) == 0

    with pytest.raises(httpx.HTTPStatusError) as mcp_refused:
        delete_transaction(_mcp(client, agent), {"id": entry_id, "confirm": True})
    assert mcp_refused.value.response.status_code == 403
    assert _exists(db, entry_id)
    assert _exists(db, batch_id)

    owner_deleted = client.delete(
        f"/api/ledger/{batch_id}", headers=owner, params={"confirm": "true"}
    )
    assert owner_deleted.status_code == 200, owner_deleted.text
    assert not _exists(db, batch_id)
    assert _exists(db, entry_id)


def test_flagged_editor_cannot_delete_through_import_batch_or_a_removing_batch(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, agent, identity = _editor(client, db, "tenanta")
    _carve(monkeypatch, identity, personal)
    _flag(client, identity[1], True)

    batched = client.post(
        "/api/mcp/ledger/batch",
        headers=agent,
        json={"account_id": personal, **BATCH_POST},
    )
    assert batched.status_code == 200, batched.text
    entry_id = int(batched.json()["created"][0]["id"])

    removed = client.post(
        "/api/mcp/ledger/import-batch/remove",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": BATCH_POST["import_key"],
            "confirm": True,
        },
    )
    assert removed.status_code == 403, removed.text
    assert removed.json() == DELETE_REFUSAL
    assert _exists(db, entry_id)

    dropping = client.post(
        "/api/mcp/ledger/batch",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": BATCH_POST["import_key"],
            "entries": [
                {
                    "client_id": "fake-batch-1",
                    "payee": "FAKE MARKET",
                    "amount": "-8.40",
                    "occurred_on": "2026-11-21",
                    "removed": True,
                }
            ],
        },
    )
    assert dropping.status_code == 403, dropping.text
    assert dropping.json() == DELETE_REFUSAL
    assert _exists(db, entry_id)

    feed = client.post(
        "/api/mcp/accounts/bank-feed",
        headers=agent,
        json={
            "account_id": personal,
            "format": "plaid_json",
            "import_key": BATCH_POST["import_key"],
            "content": '{"removed":["fake-batch-1"]}',
        },
    )
    assert feed.status_code == 403, feed.text
    assert feed.json() == DELETE_REFUSAL
    assert _exists(db, entry_id)
    assert _delete_audits(db, entry_id) == 0


def test_unflagged_louis_agent_and_owner_still_delete(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, owner, agent, identity = _editor(client, db, "louis")
    _carve(monkeypatch, identity, personal)
    listed = client.get(f"/api/admin/users/{identity[1]}", headers=_admin_headers(client))
    assert listed.status_code == 200, listed.text
    assert listed.json()["deny_ledger_delete"] is False

    louis_row = client.post(
        "/api/ledger",
        headers=owner,
        json={"account_id": personal, **PLANNED_POST, "payee": "Louis keeps delete"},
    )
    assert louis_row.status_code == 200, louis_row.text
    louis_id = int(louis_row.json()["entry"]["id"])
    deleted = client.delete(
        f"/api/mcp/ledger/{louis_id}", headers=agent, params={"confirm": "true"}
    )
    assert deleted.status_code == 200, deleted.text
    assert not _exists(db, louis_id)

    house_id = int(client.get("/api/auth/me", headers=owner).json()["id"])
    assert _flag(client, house_id, True)["deny_ledger_delete"] is True
    owned = client.post(
        "/api/ledger",
        headers=owner,
        json={"account_id": personal, **PLANNED_POST, "payee": "Owner flagged"},
    )
    assert owned.status_code == 200, owned.text
    owned_id = int(owned.json()["entry"]["id"])
    refused = client.delete(
        f"/api/ledger/{owned_id}", headers=owner, params={"confirm": "true"}
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == DELETE_REFUSAL
    assert _exists(db, owned_id)
    edited = client.patch(
        f"/api/ledger/{owned_id}",
        headers=owner,
        json={"payee": "Owner can still edit"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["entry"]["payee"] == "Owner can still edit"

    still = client.post(
        "/api/ledger",
        headers=owner,
        json={"account_id": personal, **PLANNED_POST, "payee": "Louis still deletes"},
    )
    still_id = int(still.json()["entry"]["id"])
    louis_again = client.delete(
        f"/api/mcp/ledger/{still_id}", headers=agent, params={"confirm": "true"}
    )
    assert louis_again.status_code == 200, louis_again.text
    assert not _exists(db, still_id)


def test_admin_create_defaults_the_flag_off_and_credential_issue_can_set_it(
    client: TestClient, db: Engine
) -> None:
    personal, _business = _accounts(db)
    _user(client, "house", "owner", [personal])
    _grant(db, "house", [personal])
    headers = _admin_headers(client)
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "tenanta",
            "email": "tenanta@example.com",
            "password": PASSWORD,
            "role": "editor",
            "account_ids": [personal],
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["deny_ledger_delete"] is False
    user_id = int(created.json()["id"])

    explicit = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "tenanta2",
            "email": "tenanta2@example.com",
            "password": PASSWORD,
            "role": "editor",
            "account_ids": [personal],
            "deny_ledger_delete": True,
        },
    )
    assert explicit.status_code == 200, explicit.text
    assert explicit.json()["deny_ledger_delete"] is True

    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=headers,
        params={"deny_ledger_delete": "true"},
    )
    assert issued.status_code == 200, issued.text
    assert "agent_secret" in issued.json()
    after = client.get(f"/api/admin/users/{user_id}", headers=headers)
    assert after.json()["deny_ledger_delete"] is True

    again = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=headers,
    )
    assert again.status_code == 200, again.text
    stayed = client.get(f"/api/admin/users/{user_id}", headers=headers)
    assert stayed.json()["deny_ledger_delete"] is True

    cleared = _flag(client, user_id, False)
    assert cleared["deny_ledger_delete"] is False


def test_deny_ledger_delete_migration_leaves_existing_users_able_to_delete(db: Engine) -> None:
    with db.begin() as conn:
        user_id = conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('kept', 'kept@example.com', 'x', 'editor', true)
                RETURNING id
                """
            )
        ).scalar_one()
        conn.execute(text("ALTER TABLE users DROP COLUMN IF EXISTS deny_ledger_delete"))

    with db.begin() as conn:
        for statement in UPGRADE_STATEMENTS:
            conn.execute(text(statement))
        value = conn.execute(
            text("SELECT deny_ledger_delete FROM users WHERE id = :id"),
            {"id": user_id},
        ).scalar_one()
        nullable = conn.execute(
            text(
                """
                SELECT is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'users'
                  AND column_name = 'deny_ledger_delete'
                """
            )
        ).scalar_one()
    assert value is False
    assert nullable == "NO"

    with db.begin() as conn:
        for statement in DOWNGRADE_STATEMENTS:
            conn.execute(text(statement))
        gone = conn.execute(
            text(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'users'
                  AND column_name = 'deny_ledger_delete'
                """
            )
        ).scalar()
    assert gone is None

    with db.begin() as conn:
        for statement in UPGRADE_STATEMENTS:
            conn.execute(text(statement))
            conn.execute(text(statement))
        restored = conn.execute(
            text("SELECT deny_ledger_delete FROM users WHERE id = :id"),
            {"id": user_id},
        ).scalar_one()
    assert restored is False
