"""NMR-428: POST /api/ledger/import-batch/remove — dry-run counts, confirm-gated delete."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, name: str = "Checking") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": name},
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance, import_key)
                VALUES (:account_id, '2026-08-31', 1000.00, 'demo-bank-checking-2026-08-stmt')
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _import(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    entries: list[dict],
    import_key: str,
    default_status: str = "cleared",
) -> dict:
    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": import_key,
            "default_status": default_status,
            "entries": entries,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _remove(client: TestClient, headers: dict[str, str], payload: dict):
    return client.post("/api/ledger/import-batch/remove", headers=headers, json=payload)


def test_dry_run_prints_counts_and_deletes_nothing(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _import(
        client,
        headers,
        account_id,
        [
            {
                "client_id": "aug-1",
                "payee": "Wawa",
                "amount": "-10.00",
                "occurred_on": "2026-08-10",
                "splits": [{"category": "Gas", "amount": "10.00"}],
            },
            {"client_id": "aug-2", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-20"},
        ],
        "demo-checking-2024-01-to-2024-12",
    )
    preview = _remove(
        client,
        headers,
        {
            "account_id": account_id,
            "import_key": "demo-checking-2024-01-to-2024-12",
            "occurred_on_to": "2026-08-31",
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True
    assert body["confirm_required"] is True
    assert body["entries"] == 2
    assert body["splits"] == 1
    assert body["linked_counterparts"] == 0
    assert body["occurred_on_min"] == "2026-08-10"
    assert body["occurred_on_max"] == "2026-08-20"
    assert body["statements_untouched"] is True
    assert "database-and-backups.md" in body["backup_docs"]

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert len(listed.json()["entries"]) == 2


def test_confirm_deletes_matching_rows_keeps_other_key_and_later_dates(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    boa_key = "demo-checking-2024-01-to-2024-12"
    _import(
        client,
        headers,
        account_id,
        [
            {"client_id": "demo-jul", "payee": "CO ID:DEMO0001111", "amount": "1600.00", "occurred_on": "2026-07-15"},
            {"client_id": "demo-aug", "payee": "CO ID:DEMO0001111", "amount": "1600.00", "occurred_on": "2026-08-07"},
            {"client_id": "demo-sep", "payee": "CO ID:DEMO0001111", "amount": "20.00", "occurred_on": "2026-09-02"},
        ],
        boa_key,
    )
    _import(
        client,
        headers,
        account_id,
        [
            {"client_id": "v1-1", "payee": "CO ID:XXXXX00111", "amount": "1600.00", "occurred_on": "2026-08-07"},
            {"client_id": "v1-2", "payee": "CO ID:XXXXX00111", "amount": "40.00", "occurred_on": "2026-08-31"},
        ],
        "v1-migrate",
    )
    _import(
        client,
        headers,
        account_id,
        [{"client_id": "day", "payee": "Cursor", "amount": "-20.00", "occurred_on": "2026-09-18"}],
        "demo-checking-2026-09-18",
    )

    deleted = _remove(
        client,
        headers,
        {
            "account_id": account_id,
            "import_key": boa_key,
            "occurred_on_to": "2026-08-31",
            "confirm": True,
        },
    )
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["dry_run"] is False
    assert body["deleted_entries"] == 2
    assert body["deleted_linked"] == 0
    assert "snapshot" in body

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "limit": 50})
    remaining = {(row["import_key"], row["occurred_on"], row["payee"]) for row in listed.json()["entries"]}
    assert remaining == {
        ("v1-migrate", "2026-08-07", "CO ID:XXXXX00111"),
        ("v1-migrate", "2026-08-31", "CO ID:XXXXX00111"),
        (boa_key, "2026-09-02", "CO ID:DEMO0001111"),
        ("demo-checking-2026-09-18", "2026-09-18", "Cursor"),
    }

    with db.connect() as conn:
        statement = conn.execute(
            text(
                """
                SELECT period_end, ending_balance, import_key
                FROM statements
                WHERE account_id = :account_id
                """
            ),
            {"account_id": account_id},
        ).mappings().one()
        assert str(statement["period_end"]) == "2026-08-31"
        assert Decimal(str(statement["ending_balance"])) == Decimal("1000.00")
        splits = conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one()
        assert splits == 0
        actions = {
            row[0]
            for row in conn.execute(
                text("SELECT action FROM audit_log WHERE action = 'delete_import_batch'")
            )
        }
    assert "delete_import_batch" in actions


def test_confirm_follows_delete_transaction_and_removes_linked_and_splits(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_account(db, "Personal Checking")
    savings = _seed_account(db, "Personal Savings")
    headers = _admin_headers(client)
    created = _import(
        client,
        headers,
        checking,
        [
            {
                "client_id": "xfer",
                "payee": "Online Banking transfer to SAV",
                "amount": "-150.00",
                "occurred_on": "2026-08-18",
                "splits": [{"category": "Transfer", "amount": "150.00"}],
            }
        ],
        "demo-checking-2024-01-to-2024-12",
    )
    entry_id = created["created"][0]["id"]
    patched = client.patch(
        f"/api/ledger/{entry_id}",
        headers=headers,
        json={"transfer_account_id": savings},
    )
    assert patched.status_code == 200, patched.text
    dest_id = patched.json()["entry"]["linked"]["id"]

    with db.begin() as conn:
        statement_id = conn.execute(
            text("SELECT id FROM statements WHERE account_id = :account_id"),
            {"account_id": checking},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statement_lines (
                    statement_id, posted_on, amount, payee_raw, matched_entry_id
                )
                VALUES (:statement_id, '2026-08-18', -150.00, 'transfer', :entry_id)
                """
            ),
            {"statement_id": statement_id, "entry_id": entry_id},
        )

    preview = _remove(
        client,
        headers,
        {
            "account_id": checking,
            "import_key": "demo-checking-2024-01-to-2024-12",
            "occurred_on_to": "2026-08-31",
        },
    )
    assert preview.json()["entries"] == 1
    assert preview.json()["linked_counterparts"] == 1
    assert savings in preview.json()["linked_counterpart_account_ids"]
    assert preview.json()["splits"] >= 1

    deleted = _remove(
        client,
        headers,
        {
            "account_id": checking,
            "import_key": "demo-checking-2024-01-to-2024-12",
            "occurred_on_to": "2026-08-31",
            "confirm": True,
        },
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_entries"] == 1
    assert deleted.json()["deleted_linked"] == 1

    checking_list = client.get("/api/ledger", headers=headers, params={"account_id": checking})
    savings_list = client.get("/api/ledger", headers=headers, params={"account_id": savings})
    assert checking_list.json()["entries"] == []
    assert savings_list.json()["entries"] == []

    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one() == 0
        matched = conn.execute(
            text("SELECT matched_entry_id FROM statement_lines WHERE statement_id = :sid"),
            {"sid": statement_id},
        ).scalar_one()
        assert matched is None
        assert conn.execute(
            text("SELECT COUNT(*) FROM statements WHERE account_id = :account_id"),
            {"account_id": checking},
        ).scalar_one() == 1
        leftover = conn.execute(
            text("SELECT id FROM ledger_entries WHERE id IN (:a, :b)"),
            {"a": entry_id, "b": dest_id},
        ).fetchall()
        assert leftover == []


def test_idor_and_viewer_cannot_remove(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _import(
        client,
        headers,
        account_id,
        [{"client_id": "keep", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"}],
        "demo-checking-2024-01-to-2024-12",
    )
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('stranger', 'stranger@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("StrangerPassword123!")},
        )
    stranger = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/login",
                json={"username": "stranger", "password": "StrangerPassword123!"},
            ).json()["access_token"]
        )
    }
    payload = {
        "account_id": account_id,
        "import_key": "demo-checking-2024-01-to-2024-12",
        "confirm": True,
    }
    denied = _remove(client, stranger, payload)
    assert denied.status_code in {403, 404}
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert len(listed.json()["entries"]) == 1


def test_empty_import_key_is_400(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    response = _remove(
        client,
        _admin_headers(client),
        {"account_id": account_id, "import_key": "   ", "confirm": True},
    )
    assert response.status_code == 400
