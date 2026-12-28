"""NMR-580: a carved editor may delete one ledger row on a carved account.

The carve-out is still username#users.id=account. Delete stays a single row.
A transfer, a planned row, and a live schedule are deleted only when every
account they touch is carved. Anything else is the uniform refusal and writes
nothing.
"""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import InternalError

from app.auth.agent_credentials import revoke_agent_credential
from app.auth.jwt import create_access_token
from app.auth.owner_write import (
    OWNER_WRITE_REFUSAL,
    _carveout_credential_id,
    _editor_carveout_allowed,
    _is_editor_agent,
)
from app.domain.balance import business_today
from client import NmrHttpClient
from tools import delete_transaction

from test_ledger_write_carveout_nmr576 import (
    PASSWORD,
    PLANNED_POST,
    _agent,
    _carve,
    _denied,
    _editor_on,
    _grant,
    _invalid_token,
    _ledger,
    _user,
)


def _mcp(client: TestClient, headers: dict[str, str]) -> NmrHttpClient:
    token = headers["Authorization"].removeprefix("Bearer ")
    return NmrHttpClient(http=client, token=token)


def _entry(client: TestClient, headers: dict[str, str], account_id: int, payee: str) -> int:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={"account_id": account_id, **PLANNED_POST, "payee": payee},
    )
    assert created.status_code == 200, created.text
    return int(created.json()["entry"]["id"])


def _link(db: Engine, source: int, dest: int) -> None:
    with db.begin() as conn:
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :dest WHERE id = :source"),
            {"source": source, "dest": dest},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :source WHERE id = :dest"),
            {"source": source, "dest": dest},
        )


def _exists(db: Engine, entry_id: int) -> bool:
    with db.connect() as conn:
        found = conn.execute(
            text("SELECT 1 FROM ledger_entries WHERE id = :id"),
            {"id": entry_id},
        ).scalar()
    return found is not None


def _delete_audits(db: Engine, entry_id: int) -> list[tuple]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT user_id, action, entity, entity_id, created_at
                FROM audit_log
                WHERE action = 'delete' AND entity_id = :id
                ORDER BY id
                """
            ),
            {"id": entry_id},
        ).all()
    return [tuple(row) for row in rows]


def test_carved_editor_deletes_one_row_through_the_api_and_mcp(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, inside, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal, inside)
    first = _entry(client, owner, personal, "API row")
    second = _entry(client, owner, inside, "MCP row")
    preview = client.delete(f"/api/ledger/{first}", headers=agent)
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True
    assert preview.json()["would_delete"] == 1
    assert _exists(db, first)

    deleted = client.delete(f"/api/ledger/{first}", headers=agent, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["entry"] is None
    assert not _exists(db, first)
    audits = _delete_audits(db, first)
    assert len(audits) == 1
    assert audits[0][0] == identity[1]
    assert audits[0][1] == "delete"
    assert audits[0][3] == first
    assert audits[0][4] is not None

    gone = delete_transaction(_mcp(client, agent), {"id": second, "confirm": True})
    assert gone["entry"] is None
    assert not _exists(db, second)
    mcp_audits = _delete_audits(db, second)
    assert len(mcp_audits) == 1
    assert mcp_audits[0][0] == identity[1]
    assert mcp_audits[0][3] == second


def test_unseen_row_is_404_on_the_api_and_mcp(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    with db.begin() as conn:
        hidden_account = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Unseen Checking', 'checking', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
    _grant(db, "house", [hidden_account])
    hidden = _entry(client, owner, hidden_account, "Hidden")
    before = _ledger(db)
    missing = client.delete("/api/ledger/999999999", headers=agent, params={"confirm": "true"})
    unseen = client.delete(f"/api/ledger/{hidden}", headers=agent, params={"confirm": "true"})
    assert missing.status_code == 404, missing.text
    assert unseen.status_code == 404, unseen.text
    assert missing.json() == unseen.json()
    with pytest.raises(httpx.HTTPStatusError) as mcp_missing:
        delete_transaction(_mcp(client, agent), {"id": 999999999, "confirm": True})
    with pytest.raises(httpx.HTTPStatusError) as mcp_unseen:
        delete_transaction(_mcp(client, agent), {"id": hidden, "confirm": True})
    assert mcp_missing.value.response.status_code == 404
    assert mcp_unseen.value.response.status_code == 404
    assert _ledger(db) == before


def test_transfer_outside_the_carveout_is_refused_on_the_api_and_mcp(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    source = _entry(client, owner, personal, "Out")
    dest = _entry(client, owner, business, "In")
    _link(db, source, dest)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                SELECT :entry_id, id, 7.00 FROM categories WHERE name = 'Transfer'
                """
            ),
            {"entry_id": dest},
        )
    before = _ledger(db)
    with db.connect() as conn:
        splits = int(conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one())
    preview = client.delete(f"/api/ledger/{source}", headers=agent)
    deleted = client.delete(f"/api/ledger/{source}", headers=agent, params={"confirm": "true"})
    _denied(preview)
    _denied(deleted)
    assert preview.content == deleted.content
    with pytest.raises(httpx.HTTPStatusError) as mcp_refused:
        delete_transaction(_mcp(client, agent), {"id": source, "confirm": True})
    assert mcp_refused.value.response.status_code == 403
    assert mcp_refused.value.response.json() == OWNER_WRITE_REFUSAL
    assert _ledger(db) == before
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one()) == splits
        assert _delete_audits(db, source) == []
        assert _delete_audits(db, dest) == []


def test_transfer_inside_the_carveout_deletes_both_legs(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, inside, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal, inside)
    source = _entry(client, owner, personal, "Out")
    dest = _entry(client, owner, inside, "In")
    _link(db, source, dest)
    deleted = client.delete(f"/api/ledger/{source}", headers=agent, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert not _exists(db, source)
    assert not _exists(db, dest)
    assert {row[3] for row in _delete_audits(db, source)} == {source}
    assert {row[3] for row in _delete_audits(db, dest)} == {dest}


def test_scheduled_row_outside_the_carveout_is_refused_and_inside_matches_the_owner(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db, username="louis")
    inside = personal
    with db.begin() as conn:
        conn.execute(
            text("UPDATE accounts SET name = 'Joint Cash' WHERE id = :id"),
            {"id": business},
        )
    _carve(monkeypatch, identity, personal)
    next_date = (business_today() + timedelta(days=4)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Transfer out",
            "amount": "-7.00",
            "cadence": "monthly",
            "next_date": next_date,
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    with db.connect() as conn:
        source = conn.execute(
            text(
                """
                SELECT id FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND account_id = :account_id
                """
            ),
            {"scheduled_id": created.json()["id"], "account_id": personal},
        ).scalar_one()
    before = _ledger(db)
    refused = client.delete(f"/api/ledger/{source}", headers=agent, params={"confirm": "true"})
    _denied(refused)
    with pytest.raises(httpx.HTTPStatusError) as mcp_refused:
        delete_transaction(_mcp(client, agent), {"id": int(source), "confirm": True})
    assert mcp_refused.value.response.status_code == 403
    assert _ledger(db) == before

    _carve(monkeypatch, identity, personal, business)
    owner_conflict = client.delete(
        f"/api/ledger/{source}", headers=owner, params={"confirm": "true"}
    )
    louis_conflict = client.delete(
        f"/api/ledger/{source}", headers=agent, params={"confirm": "true"}
    )
    assert owner_conflict.status_code == 409, owner_conflict.text
    assert louis_conflict.status_code == 409, louis_conflict.text
    assert louis_conflict.json() == owner_conflict.json()
    assert "schedule" in louis_conflict.json()["detail"]["message"]
    assert _ledger(db) == before
    assert inside == personal


def test_other_roles_and_a_dead_credential_cannot_delete(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    entry_id = _entry(client, owner, personal, "Keep")
    _user(client, "guest", "viewer", [personal])
    _grant(db, "guest", [personal])
    viewer = client.post(
        "/api/auth/login", json={"username": "guest", "password": PASSWORD}
    ).json()["access_token"]
    password_editor = client.post(
        "/api/auth/login", json={"username": "louis", "password": PASSWORD}
    ).json()["access_token"]
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active, is_automation)
                VALUES (
                    'archivist', 'archivist@example.com',
                    (SELECT password_hash FROM users WHERE username = 'louis'),
                    'arch', true, false
                )
                """
            )
        )
    arch = client.post(
        "/api/auth/login", json={"username": "archivist", "password": PASSWORD}
    ).json()["access_token"]
    automation = client.post(
        "/api/agent/auth", json={"agent_secret": "test-agent-shared-secret-32chars"}
    ).json()["access_token"]
    before = _ledger(db)
    for token in (viewer, password_editor, arch, automation):
        refused = client.delete(
            f"/api/ledger/{entry_id}",
            headers={"Authorization": f"Bearer {token}"},
            params={"confirm": "true"},
        )
        _denied(refused)
        with pytest.raises(httpx.HTTPStatusError) as mcp_refused:
            delete_transaction(
                NmrHttpClient(http=client, token=token),
                {"id": entry_id, "confirm": True},
            )
        assert mcp_refused.value.response.status_code == 403
        assert mcp_refused.value.response.json() == OWNER_WRITE_REFUSAL
    assert _ledger(db) == before

    with db.begin() as conn:
        revoke_agent_credential(conn, identity[1])
    api_preview = client.delete(f"/api/ledger/{entry_id}", headers=agent)
    api_delete = client.delete(
        f"/api/ledger/{entry_id}", headers=agent, params={"confirm": "true"}
    )
    _invalid_token(api_preview)
    _invalid_token(api_delete)
    with pytest.raises(httpx.HTTPStatusError) as mcp_dead:
        delete_transaction(_mcp(client, agent), {"id": entry_id, "confirm": True})
    assert mcp_dead.value.response.status_code == 401
    assert mcp_dead.value.response.json() == {"detail": "Invalid token"}
    assert _ledger(db) == before
    assert _delete_audits(db, entry_id) == []


def test_delete_does_not_remove_a_statement_or_an_audit_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _inside, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    entry_id = _entry(client, owner, personal, "Cleared card")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE ledger_entries
                SET status = 'cleared', posted_on = occurred_on
                WHERE id = :id
                """
            ),
            {"id": entry_id},
        )
        statement_id = conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-11-30', 10.00)
                RETURNING id
                """
            ),
            {"account_id": personal},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statement_lines (statement_id, posted_on, amount, payee_raw)
                VALUES (:statement_id, '2026-11-20', -42.18, 'Cleared card')
                """
            ),
            {"statement_id": statement_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statement_reconcile_runs (account_id, user_id, period_start, period_end, payload)
                VALUES (
                    :account_id, :user_id, '2026-11-01', '2026-11-30',
                    CAST(:payload AS jsonb)
                )
                """
            ),
            {
                "account_id": personal,
                "user_id": identity[1],
                "payload": '{"matched_count": 1}',
            },
        )
    owner_same = _entry(client, owner, personal, "Owner cleared")
    with db.begin() as conn:
        conn.execute(
            text("UPDATE ledger_entries SET statement_id = :statement_id WHERE id = :id"),
            {"statement_id": statement_id, "id": owner_same},
        )
    owner_deleted = client.delete(
        f"/api/ledger/{owner_same}", headers=owner, params={"confirm": "true"}
    )
    assert owner_deleted.status_code == 200, owner_deleted.text
    louis_deleted = client.delete(
        f"/api/ledger/{entry_id}", headers=agent, params={"confirm": "true"}
    )
    assert louis_deleted.status_code == 200, louis_deleted.text
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM statements")).scalar_one()) == 1
        assert int(conn.execute(text("SELECT COUNT(*) FROM statement_reconcile_runs")).scalar_one()) == 1
        line = conn.execute(
            text("SELECT id, matched_entry_id FROM statement_lines")
        ).one()
        assert line[0] is not None
    audit_id = _delete_audits(db, entry_id)[0]
    assert audit_id[3] == entry_id
    with pytest.raises(InternalError, match="append-only"):
        with db.begin() as conn:
            conn.execute(text("UPDATE audit_log SET action = 'edited' WHERE entity_id = :id"), {"id": entry_id})
    with pytest.raises(InternalError, match="append-only"):
        with db.begin() as conn:
            conn.execute(text("DELETE FROM audit_log WHERE entity_id = :id"), {"id": entry_id})
    for response in (
        client.delete(f"/api/audit/{entry_id}", headers=agent),
        client.patch(f"/api/audit/{entry_id}", headers=agent, json={"action": "edited"}),
    ):
        assert response.status_code in {404, 405}


def test_patch_and_other_deletes_do_not_remove_the_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    entry_id = _entry(client, owner, personal, "Stay")
    before = _ledger(db)
    patched = client.patch(
        f"/api/ledger/{entry_id}",
        headers=agent,
        json={"account_id": None},
    )
    _denied(patched)
    assert _exists(db, entry_id)
    scheduled = client.delete("/api/scheduled/1", headers=agent, params={"confirm": "true"})
    account = client.delete(f"/api/accounts/{personal}", headers=agent)
    _denied(scheduled)
    assert account.status_code in {404, 405}
    assert _ledger(db) == before
    assert _exists(db, entry_id)


def test_editor_role_automation_user_cannot_delete(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An automation user stays refused even when its role column says editor."""
    personal, _business, owner, _agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    entry_id = _entry(client, owner, personal, "Automation keep")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE users
                SET role = 'editor', is_automation = true
                WHERE username = 'automation'
                """
            )
        )
        auto_id = int(
            conn.execute(text("SELECT id FROM users WHERE username = 'automation'")).scalar_one()
        )
    _grant(db, "automation", [personal])
    _carve(monkeypatch, ("automation", auto_id), personal)
    token = client.post(
        "/api/agent/auth", json={"agent_secret": "test-agent-shared-secret-32chars"}
    ).json()["access_token"]
    before = _ledger(db)
    refused = client.delete(
        f"/api/ledger/{entry_id}",
        headers={"Authorization": f"Bearer {token}"},
        params={"confirm": "true"},
    )
    _denied(refused)
    with pytest.raises(httpx.HTTPStatusError) as mcp_refused:
        delete_transaction(
            NmrHttpClient(http=client, token=token),
            {"id": entry_id, "confirm": True},
        )
    assert json.loads(str(mcp_refused.value)) == OWNER_WRITE_REFUSAL
    assert _ledger(db) == before
    assert _exists(db, entry_id)


def test_carved_editor_must_unreconcile_before_delete(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """N580-2. Only the carve-out path refuses a statement-matched row."""
    personal, _business, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    louis_row = _entry(client, owner, personal, "Matched")
    owner_row = _entry(client, owner, personal, "Owner matched")
    with db.begin() as conn:
        statement_id = conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-11-30', 10.00)
                RETURNING id
                """
            ),
            {"account_id": personal},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statement_lines (statement_id, posted_on, amount, payee_raw, matched_entry_id)
                VALUES (:statement_id, '2026-11-20', -42.18, 'Matched', :entry_id)
                """
            ),
            {"statement_id": statement_id, "entry_id": louis_row},
        )
        conn.execute(
            text("UPDATE ledger_entries SET statement_id = :statement_id WHERE id = :id"),
            {"statement_id": statement_id, "id": owner_row},
        )
    before = _ledger(db)
    refused = client.delete(
        f"/api/ledger/{louis_row}", headers=agent, params={"confirm": "true"}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "Unreconcile this statement before deleting the row."
    assert _ledger(db) == before
    assert _exists(db, louis_row)
    owner_deleted = client.delete(
        f"/api/ledger/{owner_row}", headers=owner, params={"confirm": "true"}
    )
    assert owner_deleted.status_code == 200, owner_deleted.text
    assert not _exists(db, owner_row)
    assert _exists(db, louis_row)


def _live_schedule_row(db: Engine, account_id: int, transfer_account_id: int) -> int:
    """One planned row. Its live schedule pays a second account. The row has no counterpart."""
    occurred_on = business_today().isoformat()
    with db.begin() as conn:
        scheduled_id = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active,
                    transfer_account_id
                )
                VALUES (
                    :account_id, 'Rent transfer', -30.00, 'monthly', :day, :next_date,
                    true, :transfer_account_id
                )
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "day": int(occurred_on[8:10]),
                "next_date": occurred_on,
                "transfer_account_id": transfer_account_id,
            },
        ).scalar_one()
        entry_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -30.00, :occurred_on, 'Rent transfer', 'planned',
                    'manual', :scheduled_id
                )
                RETURNING id
                """
            ),
            {"account_id": account_id, "occurred_on": occurred_on, "scheduled_id": scheduled_id},
        ).scalar_one()
    return int(entry_id)


def test_middleware_refuses_a_transfer_counterpart_before_the_route(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G1. The carve-out account check sees the other leg. The route guard is not called."""
    from app.domain.ledger_write_carveout import editor_request_allowed

    personal, business, owner, _agent_headers, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    source = _entry(client, owner, personal, "Out")
    dest = _entry(client, owner, business, "In")
    _link(db, source, dest)
    with db.connect() as conn:
        allowed = editor_request_allowed(
            conn,
            identity[1],
            identity[0],
            "delete_ledger",
            f"/api/ledger/{source}",
            None,
            (False, None),
        )
    assert allowed is False


def test_editor_delete_scope_refuses_a_schedule_the_leg_guard_does_not_see(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G2. Direct delete. No middleware, and the row has no transfer leg to refuse."""
    from app.domain.ledger import delete_entry

    personal, business, _owner, _agent_headers, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    entry_id = _live_schedule_row(db, personal, business)
    with db.begin() as conn:
        with pytest.raises(HTTPException) as caught:
            delete_entry(conn, identity[1], entry_id)
        assert caught.value.status_code == 403
        still = conn.execute(
            text("SELECT 1 FROM ledger_entries WHERE id = :id"),
            {"id": entry_id},
        ).scalar()
    assert still is not None


def test_middleware_refuses_a_live_schedule_account_before_the_route(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G3. The carve-out account check sees the schedule. The route guard is not called."""
    from app.domain.ledger_write_carveout import editor_request_allowed

    personal, business, _owner, _agent_headers, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    entry_id = _live_schedule_row(db, personal, business)
    with db.connect() as conn:
        allowed = editor_request_allowed(
            conn,
            identity[1],
            identity[0],
            "delete_ledger",
            f"/api/ledger/{entry_id}",
            None,
            (False, None),
        )
    assert allowed is False


def test_editor_agent_role_check_refuses_a_viewer_token() -> None:
    """G4. Role half only. The route's editor check is not on this path."""
    token = create_access_token(1, agent=True, credential_id="15")
    assert _is_editor_agent({"role": "viewer", "is_automation": False}, token) is False
    assert _is_editor_agent({"role": "editor", "is_automation": False}, token) is True


def test_editor_agent_automation_check_refuses_an_editor_flag() -> None:
    """G5. Automation half only. The route's automation check is not on this path."""
    token = create_access_token(1, agent=True, credential_id="15")
    assert _is_editor_agent({"role": "editor", "is_automation": True}, token) is False
    assert _is_editor_agent({"role": "editor", "is_automation": False}, token) is True


def test_carveout_credential_id_rejects_a_revoked_login(
    client: TestClient, db: Engine
) -> None:
    """G6. The carve-out's own live check. The caller's 401 check is not on this path."""
    _personal, _business, _owner, agent, identity = _editor_on(client, db, username="louis")
    token = agent["Authorization"].removeprefix("Bearer ")
    with db.connect() as conn:
        live = _carveout_credential_id(conn, identity[1], token)
    assert live is not None
    with db.begin() as conn:
        revoke_agent_credential(conn, identity[1])
    with db.connect() as conn:
        assert _carveout_credential_id(conn, identity[1], token) is None


def test_editor_carveout_allowed_rejects_a_revoked_login(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call in _editor_carveout_allowed. deps.py's 401 is not on this path."""
    personal, _business, owner, agent, identity = _editor_on(client, db, username="louis")
    _carve(monkeypatch, identity, personal)
    entry_id = _entry(client, owner, personal, "Revoked login")
    token = agent["Authorization"].removeprefix("Bearer ")
    user = {"id": identity[1], "username": identity[0]}
    scope = {"path": f"/api/ledger/{entry_id}", "query_string": b""}
    assert _editor_carveout_allowed(user, token, "delete_ledger", scope, None) is True
    with db.begin() as conn:
        revoke_agent_credential(conn, identity[1])
    assert _editor_carveout_allowed(user, token, "delete_ledger", scope, None) is False


def _tool_text(content) -> str:
    block = content[0] if isinstance(content, list) else content[0][0]
    return block.text


def test_carved_editor_delete_of_slot_n_removes_that_database_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A real list handle, sent to DELETE /api/ledger/{id}, removes only that row."""
    import anyio

    import privacy_gate
    import server as mcp_server
    from client import NmrHttpClient

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO accounts (id, name, type, active) VALUES
                    (11, 'Personal Savings', 'savings', true),
                    (12, 'Personal Checking', 'checking', true)
                """
            )
        )
        conn.execute(
            text(
                """
                SELECT setval(
                    pg_get_serial_sequence('accounts', 'id'),
                    (SELECT MAX(id) FROM accounts)
                )
                """
            )
        )
    owner = _user(client, "house", "owner", [11, 12])
    _user(client, "louis", "editor", [11, 12])
    _grant(db, "house", [11, 12])
    _grant(db, "louis", [11, 12])
    agent, credential_id, user_id = _agent(client, "louis")
    _carve(monkeypatch, ("louis", user_id), 11)
    first = _entry(client, owner, 11, "Slot one")
    second = _entry(client, owner, 11, "Slot two")
    third = _entry(client, owner, 11, "Slot three")

    class _Egress:
        class EgressBlocked(Exception):
            def __init__(self, kinds: list[str]) -> None:
                self.kinds = kinds

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, runs_root, rows, purpose, keep, cells
            return payload

        @staticmethod
        def restore_inbound(scope, arguments, runs_root=None):
            del scope, runs_root
            return arguments

    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    http = NmrHttpClient(
        http=client,
        token=agent["Authorization"].removeprefix("Bearer "),
        credential_id=credential_id,
    )
    monkeypatch.setattr(mcp_server, "_agent_client", lambda: http)

    listed = anyio.run(mcp_server.call_tool, "read_transactions", {"account_id": 11})
    page = json.loads(_tool_text(listed))
    handles = [row["id"] for row in page["entries"]]
    privacy_gate.bind_client(http)
    opened = [privacy_gate.delete_row_id(handle) for handle in handles]
    assert opened[:3] == [third, second, first]
    assert opened[2] != opened[0]
    try:
        anyio.run(
            mcp_server.call_tool,
            "delete_transaction",
            {"id": handles[2], "confirm": True},
        )
    finally:
        privacy_gate.bind_client(None)
    assert not _exists(db, opened[2])
    assert _exists(db, opened[0])
    assert _exists(db, opened[1])
