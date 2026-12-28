"""NMR-449: ledger reads must not delete rows or write embeddings."""

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from client import NmrHttpClient
from tools import get_snapshot, list_transactions


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _count(db: Engine, table: str) -> int:
    with db.connect() as conn:
        return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def _entry_ids(db: Engine) -> set[int]:
    with db.connect() as conn:
        rows = conn.execute(text("SELECT id FROM ledger_entries")).scalars().all()
    return {int(row) for row in rows}


def _seed_retireable_ledger(db: Engine) -> dict[str, int]:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Business Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        for username in ("admin", "automation"):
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
                VALUES (:account_id, '2026-08-31', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
        category_id = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Software') RETURNING id")
        ).scalar_one()
        paused_id = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active
                )
                VALUES (
                    :account_id, 'Paused bill', -15.00, 'monthly', 28, '2026-09-28', false
                )
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        paused_entry = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -15.00, '2026-09-28', 'Paused bill', 'planned', 'manual', :scheduled_id
                )
                RETURNING id
                """
            ),
            {"account_id": account_id, "scheduled_id": paused_id},
        ).scalar_one()
        cursor_schedule = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active,
                    is_estimate, bank_payee_alias
                )
                VALUES (
                    :account_id, 'Cursor', -200.00, 'monthly', 26, '2026-09-26', true,
                    true, 'Cursor Ultra'
                )
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        cursor_planned = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -200.00, '2026-09-26', 'Cursor', 'planned', 'manual', :scheduled_id
                )
                RETURNING id
                """
            ),
            {"account_id": account_id, "scheduled_id": cursor_schedule},
        ).scalar_one()
        cleared = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (
                    :account_id, -200.00, '2026-09-24', 'Cursor Ultra', 'cleared', 'import'
                )
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, 200.00)
                """
            ),
            {"entry_id": cleared, "category_id": category_id},
        )
    return {
        "account_id": int(account_id),
        "paused_entry": int(paused_entry),
        "cursor_planned": int(cursor_planned),
        "cleared": int(cleared),
    }


def test_snapshot_and_list_reads_leave_ledger_unchanged(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setattr("app.domain.embeddings.embed_texts", lambda texts: [[0.1, 0.2, 0.3]])
    seeded = _seed_retireable_ledger(db)
    headers = _admin_headers(client)
    before_entries = _count(db, "ledger_entries")
    before_embeddings = _count(db, "ledger_embeddings")
    before_ids = _entry_ids(db)

    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": seeded["account_id"]},
    )
    assert projection.status_code == 200, projection.text
    snapshot = client.get("/api/snapshot", headers=headers)
    assert snapshot.status_code == 200, snapshot.text
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": seeded["account_id"], "limit": 100},
    )
    assert listed.status_code == 200, listed.text
    scheduled = client.get(
        "/api/scheduled",
        headers=headers,
        params={"account_id": seeded["account_id"]},
    )
    assert scheduled.status_code == 200, scheduled.text

    mcp = _agent_client(client)
    get_snapshot(mcp, as_of=date(2026, 9, 24))
    list_transactions(mcp, {"account_id": seeded["account_id"], "limit": 100})

    assert _count(db, "ledger_entries") == before_entries
    assert _entry_ids(db) == before_ids
    assert seeded["cursor_planned"] in _entry_ids(db)
    assert seeded["paused_entry"] in _entry_ids(db)
    assert _count(db, "ledger_embeddings") == before_embeddings


def test_get_transaction_reads_one_row_without_writes(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setattr("app.domain.embeddings.embed_texts", lambda texts: [[0.4, 0.5]])
    seeded = _seed_retireable_ledger(db)
    headers = _admin_headers(client)
    before_entries = _count(db, "ledger_entries")
    before_embeddings = _count(db, "ledger_embeddings")

    response = client.get(f"/api/ledger/{seeded['cursor_planned']}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == seeded["cursor_planned"]
    assert body["payee"] == "Cursor"
    assert body["status"] == "planned"

    from tools import get_transaction

    mcp_body = get_transaction(_agent_client(client), seeded["cursor_planned"])
    assert mcp_body["id"] == seeded["cursor_planned"]
    assert _count(db, "ledger_entries") == before_entries
    assert _count(db, "ledger_embeddings") == before_embeddings

    stranger = client.post(
        "/api/auth/register",
        json={"username": "outsider", "email": "out@example.com", "password": "Password123!"},
    )
    if stranger.status_code == 200:
        other = {"Authorization": f"Bearer {stranger.json()['access_token']}"}
        denied = client.get(f"/api/ledger/{seeded['cursor_planned']}", headers=other)
        assert denied.status_code == 404


def test_apply_projection_dry_run_reports_retirement_without_deleting(
    client: TestClient, db: Engine
) -> None:
    seeded = _seed_retireable_ledger(db)
    headers = _admin_headers(client)
    before_ids = _entry_ids(db)

    preview = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": seeded["account_id"]},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True
    retired_ids = {row["id"] for row in body["would_retire"]}
    assert seeded["cursor_planned"] in retired_ids
    assert seeded["paused_entry"] in retired_ids
    assert _entry_ids(db) == before_ids

    applied = client.post(
        "/api/projection/apply",
        headers=headers,
        json={
            "account_id": seeded["account_id"],
            "dry_run": False,
            "preview_token": body["preview_token"],
        },
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["dry_run"] is False
    remaining = _entry_ids(db)
    assert seeded["cursor_planned"] not in remaining
    assert seeded["paused_entry"] not in remaining
    assert seeded["cleared"] in remaining
