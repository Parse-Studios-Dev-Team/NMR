"""Write-role gate on RAG writes and server-side confirm on destructive deletes.

Findings from docs/design/agentic-account-plumbing.md (Gaps):
- POST /api/rag/confirm checked only the account grant, so a viewer with a grant
  could write splits and mint a category rule. It now needs a ledger-write role.
- DELETE /api/ledger/{id} and DELETE /api/scheduled/{id}[/future] relied on the MCP
  wrapper for confirm. The API now answers a dry-run preview unless the caller
  sends ?confirm=true, the same shape as /api/ledger/import-batch/remove.

All names and amounts are made up.
"""

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from tools import delete_transaction, stop_scheduled

PASSWORD = "EditorPassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_user(client: TestClient, username: str, role: str, account_ids: list[int]) -> int:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    return int(created.json()["id"])


def _account(engine: Engine, name: str = "Demo Checking") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES (:n, 'checking', true) RETURNING id"),
            {"n": name},
        ).scalar_one()
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
            {"u": admin, "a": account_id},
        )
    return int(account_id)


def _entry(engine: Engine, account_id: int, amount: str = "-8.50", payee: str = "Demo Cafe") -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                    VALUES (:a, :amt, '2026-09-01', :p, 'cleared', 'manual')
                    RETURNING id
                    """
                ),
                {"a": account_id, "amt": amount, "p": payee},
            ).scalar_one()
        )


def _splits_and_rules(engine: Engine, entry_id: int) -> tuple[int, int]:
    with engine.connect() as conn:
        splits = conn.execute(
            text("SELECT count(*) FROM ledger_splits WHERE entry_id = :e"), {"e": entry_id}
        ).scalar_one()
        rules = conn.execute(text("SELECT count(*) FROM category_rules")).scalar_one()
    return int(splits), int(rules)


def _exists(engine: Engine, entry_id: int) -> bool:
    with engine.connect() as conn:
        return (
            conn.execute(text("SELECT 1 FROM ledger_entries WHERE id = :e"), {"e": entry_id}).scalar()
            is not None
        )


# --- Fix 1: RAG writes need a ledger-write role ---------------------------------


def test_viewer_with_grant_cannot_confirm_rag_suggestion(client: TestClient, db: Engine) -> None:
    account_id = _account(db)
    entry_id = _entry(db, account_id)
    _create_user(client, "vera_viewer", "viewer", [account_id])
    before = _splits_and_rules(db, entry_id)

    response = client.post(
        "/api/rag/confirm",
        headers=_login(client, "vera_viewer"),
        json={"entry_id": entry_id, "category": "Dining", "mint_rule": True},
    )

    assert response.status_code == 403, response.text
    assert _splits_and_rules(db, entry_id) == before


def test_editor_like_louis_can_still_confirm(client: TestClient, db: Engine) -> None:
    """An editor password session is refused before it can confirm a category."""
    account_id = _account(db)
    entry_id = _entry(db, account_id)
    _create_user(client, "louis", "editor", [account_id])
    before = _splits_and_rules(db, entry_id)

    response = client.post(
        "/api/rag/confirm",
        headers=_login(client, "louis"),
        json={"entry_id": entry_id, "category": "Dining", "mint_rule": True},
    )

    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    assert _splits_and_rules(db, entry_id) == before


def test_editor_confirm_still_needs_the_account_grant(client: TestClient, db: Engine) -> None:
    mine = _account(db, "Mine")
    theirs = _account(db, "Theirs")
    entry_id = _entry(db, theirs)
    _create_user(client, "louis", "editor", [mine])
    before = _splits_and_rules(db, entry_id)

    response = client.post(
        "/api/rag/confirm",
        headers=_login(client, "louis"),
        json={"entry_id": entry_id, "category": "Dining", "mint_rule": False},
    )

    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    assert _splits_and_rules(db, entry_id) == before


def test_viewer_cannot_reindex(client: TestClient, db: Engine) -> None:
    account_id = _account(db)
    _create_user(client, "vera_viewer", "viewer", [account_id])
    response = client.post("/api/rag/reindex", headers=_login(client, "vera_viewer"))
    assert response.status_code == 403, response.text


def test_viewer_can_still_read_suggestions(client: TestClient, db: Engine) -> None:
    """Read-only RAG routes stay open to viewers (wrote: false, nothing committed)."""
    account_id = _account(db)
    _create_user(client, "vera_viewer", "viewer", [account_id])
    response = client.post(
        "/api/rag/categorize",
        headers=_login(client, "vera_viewer"),
        params={"use_model": "false", "fast": "true", "account_id": account_id},
        json=[{"id": "t1", "payee": "Demo Cafe", "amount": "-4.00"}],
    )
    assert response.status_code == 200, response.text


# --- Fix 2: server-side confirm on destructive deletes ---------------------------


def test_ledger_delete_without_confirm_is_a_dry_run(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _account(db)
    entry_id = _entry(db, account_id)

    preview = client.delete(f"/api/ledger/{entry_id}", headers=headers)

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True
    assert body["confirm_required"] is True
    assert body["entry_id"] == entry_id
    assert body["would_delete"] == 1
    assert body["linked"] is None
    assert _exists(db, entry_id)

    explicit_false = client.delete(f"/api/ledger/{entry_id}", headers=headers, params={"confirm": "false"})
    assert explicit_false.json()["dry_run"] is True
    assert _exists(db, entry_id)

    deleted = client.delete(f"/api/ledger/{entry_id}", headers=headers, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["entry"] is None
    assert not _exists(db, entry_id)


def test_ledger_delete_preview_keeps_404_for_unseen_rows(client: TestClient, db: Engine) -> None:
    mine = _account(db, "Mine")
    theirs = _account(db, "Theirs")
    entry_id = _entry(db, theirs)
    _create_user(client, "louis", "editor", [mine])
    with db.connect() as conn:
        before = int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())
    preview = client.delete(f"/api/ledger/{entry_id}", headers=_login(client, "louis"))
    assert preview.status_code == 403, preview.text
    assert preview.json() == OWNER_WRITE_REFUSAL
    assert _exists(db, entry_id)
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()) == before


def test_viewer_still_cannot_delete_even_with_confirm(client: TestClient, db: Engine) -> None:
    account_id = _account(db)
    entry_id = _entry(db, account_id)
    _create_user(client, "vera_viewer", "viewer", [account_id])
    response = client.delete(
        f"/api/ledger/{entry_id}", headers=_login(client, "vera_viewer"), params={"confirm": "true"}
    )
    assert response.status_code == 403, response.text
    assert _exists(db, entry_id)


def _linked_pair(engine: Engine, a: int, b: int) -> tuple[int, int]:
    source = _entry(engine, a, "-300.00", "Transfer out")
    dest = _entry(engine, b, "300.00", "Transfer in")
    with engine.begin() as conn:
        conn.execute(text("UPDATE ledger_entries SET linked_entry_id = :o WHERE id = :e"), {"o": dest, "e": source})
        conn.execute(text("UPDATE ledger_entries SET linked_entry_id = :o WHERE id = :e"), {"o": source, "e": dest})
    return source, dest


def test_linked_transfer_preview_then_confirm_deletes_both(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    a = _account(db, "Demo Checking")
    b = _account(db, "Demo Savings")
    source, dest = _linked_pair(db, a, b)

    preview = client.delete(f"/api/ledger/{source}", headers=headers)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True
    assert body["would_delete"] == 2
    assert body["linked"]["id"] == dest
    assert _exists(db, source) and _exists(db, dest)

    deleted = client.delete(f"/api/ledger/{source}", headers=headers, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_linked"]["id"] == dest
    assert not _exists(db, source)
    assert not _exists(db, dest)


def test_linked_transfer_preview_refuses_with_one_grant(client: TestClient, db: Engine) -> None:
    a = _account(db, "Demo Checking")
    b = _account(db, "Demo Savings")
    source, dest = _linked_pair(db, a, b)
    _create_user(client, "louis", "editor", [a])
    preview = client.delete(f"/api/ledger/{source}", headers=_login(client, "louis"))
    assert preview.status_code == 403, preview.text
    assert "Demo Savings" not in preview.text
    assert _exists(db, source) and _exists(db, dest)


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _grant_automation(engine: Engine, account_id: int) -> None:
    with engine.begin() as conn:
        auto = conn.execute(text("SELECT id FROM users WHERE is_automation = true LIMIT 1")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a) ON CONFLICT DO NOTHING"),
            {"u": auto, "a": account_id},
        )


def test_mcp_delete_transaction_still_deletes_with_confirm(client: TestClient, db: Engine) -> None:
    account_id = _account(db)
    _grant_automation(db, account_id)
    entry_id = _entry(db, account_id)
    mcp = _agent_client(client)

    refused = delete_transaction(mcp, {"id": entry_id})
    assert refused["code"] == "CONFIRM_REQUIRED"
    assert "confirm" in refused["detail"]
    assert _exists(db, entry_id)
    with db.connect() as conn:
        before = int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())

    with pytest.raises(httpx.HTTPStatusError) as caught:
        delete_transaction(mcp, {"id": entry_id, "confirm": True})
    assert "ACCESS_DENIED" in str(caught.value)
    assert caught.value.response.status_code == 403
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    assert _exists(db, entry_id)
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()) == before


def _template(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Demo Gym",
            "amount": "-25.00",
            "cadence": "monthly",
            "day_of_month": 3,
        },
    )
    assert created.status_code == 200, created.text
    return created.json()


def _template_state(engine: Engine, scheduled_id: int) -> tuple[bool, bool, int]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT active, archived_at FROM scheduled WHERE id = :s"), {"s": scheduled_id}
        ).mappings().one()
        planned = conn.execute(
            text("SELECT count(*) FROM ledger_entries WHERE scheduled_id = :s AND status = 'planned'"),
            {"s": scheduled_id},
        ).scalar_one()
    return bool(row["active"]), row["archived_at"] is not None, int(planned)


def test_scheduled_stop_future_without_confirm_is_a_dry_run(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _account(db)
    template = _template(client, headers, account_id)
    before = _template_state(db, template["id"])
    assert before[0] is True

    preview = client.delete(f"/api/scheduled/{template['id']}/future", headers=headers)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True
    assert body["confirm_required"] is True
    assert body["action"] == "stop_future"
    assert body["would_delete_planned"] == before[2]
    assert _template_state(db, template["id"]) == before

    stopped = client.delete(
        f"/api/scheduled/{template['id']}/future", headers=headers, params={"confirm": "true"}
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["active"] is False
    assert _template_state(db, template["id"])[0] is False


def test_scheduled_archive_without_confirm_is_a_dry_run(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _account(db)
    template = _template(client, headers, account_id)
    before = _template_state(db, template["id"])

    preview = client.delete(f"/api/scheduled/{template['id']}", headers=headers)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True
    assert body["confirm_required"] is True
    assert body["action"] == "archive"
    note = str(body.get("note") or "")
    assert "confirm=true" in note
    assert "Pass confirm=true to execute" in note
    assert "dry-run" in note.casefold() or "nothing was deleted" in note.casefold()
    assert _template_state(db, template["id"]) == before

    archived = client.delete(f"/api/scheduled/{template['id']}", headers=headers, params={"confirm": "true"})
    assert archived.status_code == 200, archived.text
    active, is_archived, planned = _template_state(db, template["id"])
    assert (active, is_archived, planned) == (False, True, 0)


def test_mcp_stop_scheduled_still_works_with_confirm(client: TestClient, db: Engine) -> None:
    account_id = _account(db)
    _grant_automation(db, account_id)
    template = _template(client, _admin_headers(client), account_id)
    before = _template_state(db, template["id"])
    mcp = _agent_client(client)
    with db.connect() as conn:
        scheduled_count = int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one())
    refused = client.post(
        "/api/scheduled",
        headers={"Authorization": f"Bearer {mcp.token}"},
        json={
            "account_id": account_id,
            "payee": "Demo Gym",
            "amount": "-25.00",
            "cadence": "monthly",
            "day_of_month": 3,
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one()) == scheduled_count
    with pytest.raises(httpx.HTTPStatusError) as caught:
        stop_scheduled(mcp, {"id": template["id"], "confirm": True})
    assert "ACCESS_DENIED" in str(caught.value)
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    assert _template_state(db, template["id"]) == before
