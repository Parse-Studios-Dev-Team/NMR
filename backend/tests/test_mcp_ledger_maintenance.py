"""NMR-265: MCP list / update / delete + dismiss_duplicate_pair."""

import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import (
    add_transactions,
    delete_transaction,
    dismiss_duplicate_pair,
    list_transactions,
    update_transaction,
)


def _seed_linked_account(engine: Engine, name: str = "Checking") -> int:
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
        for username in ("admin", "automation"):
            user_id = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username},
            ).scalar_one()
            conn.execute(
                text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
                {"user_id": user_id, "account_id": account_id},
            )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _admin_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _count(db: Engine, table: str) -> int:
    with db.connect() as conn:
        return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def _assert_mcp_write_refused(call) -> None:
    with pytest.raises(httpx.HTTPStatusError) as caught:
        call()
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL


def _import_rows(
    mcp: NmrHttpClient,
    account_id: int,
    entries: list[dict],
    import_key: str,
    allow_duplicates: bool = False,
) -> dict:
    payload: dict = {
        "account_id": account_id,
        "import_key": import_key,
        "default_status": "cleared",
        "entries": entries,
    }
    if allow_duplicates:
        payload["allow_duplicates"] = True
    return add_transactions(mcp, payload)


def test_list_filters_and_idor(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    other_id = _seed_linked_account(db, name="Savings")
    agent = _agent_client(client)
    admin = _admin_client(client)
    rows = [
        {
            "client_id": "wawa",
            "payee": "Wawa",
            "amount": "-10.00",
            "occurred_on": "2026-08-10",
            "splits": [{"category": "Gas", "amount": "10.00"}],
        },
        {"client_id": "apple", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-12"},
        {"client_id": "planned", "payee": "Rent", "amount": "-800.00", "occurred_on": "2026-08-20"},
    ]
    before = _count(db, "ledger_entries")
    _assert_mcp_write_refused(lambda: _import_rows(agent, account_id, rows, "acct-a"))
    assert _count(db, "ledger_entries") == before
    _import_rows(admin, account_id, rows, "acct-a")
    # planned status for the rent row
    listed = list_transactions(agent, {"account_id": account_id})
    rent = next(row for row in listed["entries"] if row["payee"] == "Rent")
    _assert_mcp_write_refused(lambda: update_transaction(agent, {"id": rent["id"], "status": "planned"}))
    with db.connect() as conn:
        status = conn.execute(
            text("SELECT status FROM ledger_entries WHERE id = :id"),
            {"id": rent["id"]},
        ).scalar_one()
    assert status == "cleared"
    update_transaction(admin, {"id": rent["id"], "status": "planned"})

    _import_rows(
        admin,
        other_id,
        [{"client_id": "other", "payee": "Secret", "amount": "-1.00", "occurred_on": "2026-08-10"}],
        "acct-b",
    )

    filtered = list_transactions(
        agent,
        {
            "account_id": account_id,
            "date_from": "2026-08-10",
            "date_to": "2026-08-12",
            "payee": "Wawa",
            "category": "Gas",
            "status": "cleared",
        },
    )
    assert filtered["limit"] == 50
    assert "50" in str(filtered.get("note") or filtered.get("limit"))
    assert len(filtered["entries"]) == 1
    row = filtered["entries"][0]
    assert row["payee"] == "Wawa"
    assert row["ref"] == f"[ID: {row['id']}]"
    assert Decimal(str(row["amount"])) == Decimal("-10.00")
    assert row["occurred_on"] == "2026-08-10"
    assert row["splits"][0]["category"] == "Gas"

    scoped = list_transactions(agent, {"account_id": account_id})
    assert {item["payee"] for item in scoped["entries"]} == {"Wawa", "Apple", "Rent"}
    assert all(item["ref"] == f"[ID: {item['id']}]" for item in scoped["entries"])

    with db.begin() as conn:
        conn.execute(text("DELETE FROM user_accounts WHERE user_id = (SELECT id FROM users WHERE username = 'automation')"))
    denied = list_transactions(_agent_client(client), {"account_id": account_id})
    assert denied.get("code") == "ACCESS_DENIED"


def test_list_is_capped_at_fifty(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    entries = [
        {
            "client_id": f"row-{i}",
            "payee": f"Payee {i}",
            "amount": "-1.00",
            "occurred_on": "2026-08-10",
        }
        for i in range(51)
    ]
    before = _count(db, "ledger_entries")
    _assert_mcp_write_refused(lambda: _import_rows(agent, account_id, entries, "fifty-one"))
    assert _count(db, "ledger_entries") == before
    _import_rows(admin, account_id, entries, "fifty-one")
    listed = list_transactions(agent, {"account_id": account_id})
    assert listed["limit"] == 50
    assert len(listed["entries"]) == 50
    assert listed.get("capped") is True or listed.get("truncated") is True
    assert _count(db, "ledger_entries") == before + 51


def test_update_amount_splits_and_snapshot(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    created = _import_rows(
        admin,
        account_id,
        [
            {
                "client_id": "costco",
                "payee": "Costco",
                "amount": "-12.50",
                "occurred_on": "2026-08-10",
                "splits": [{"category": "Groceries", "amount": "12.50"}],
            }
        ],
        "one",
    )
    entry_id = created["created"][0]["id"]
    assert Decimal(str(created["snapshot"]["available"])) == Decimal("987.50")
    before = _count(db, "ledger_entries")
    _assert_mcp_write_refused(
        lambda: update_transaction(
            agent,
            {
                "id": entry_id,
                "amount": "-20.00",
                "splits": [
                    {"category": "Groceries", "amount": "15.00"},
                    {"category": "Household", "amount": "5.00"},
                ],
            },
        )
    )
    assert _count(db, "ledger_entries") == before
    with db.connect() as conn:
        amount = conn.execute(
            text("SELECT amount FROM ledger_entries WHERE id = :id"),
            {"id": entry_id},
        ).scalar_one()
    assert Decimal(str(amount)) == Decimal("-12.50")

    patched = update_transaction(
        admin,
        {
            "id": entry_id,
            "amount": "-20.00",
            "splits": [
                {"category": "Groceries", "amount": "15.00"},
                {"category": "Household", "amount": "5.00"},
            ],
        },
    )
    entry = patched["entry"]
    assert Decimal(str(entry["amount"])) == Decimal("-20.00")
    assert {(s["category"], str(Decimal(str(s["amount"])))) for s in entry["splits"]} == {
        ("Groceries", "15.00"),
        ("Household", "5.00"),
    }
    assert Decimal(str(patched["snapshot"]["available"])) == Decimal("980.00")


def test_delete_without_confirm_leaves_row(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    created = _import_rows(
        admin,
        account_id,
        [{"client_id": "keep", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"}],
        "keep",
    )
    entry_id = created["created"][0]["id"]
    before = _count(db, "ledger_entries")
    refused = delete_transaction(agent, {"id": entry_id})
    assert refused["code"] == "CONFIRM_REQUIRED"
    assert "confirm" in str(refused["detail"]).lower()
    _assert_mcp_write_refused(lambda: delete_transaction(agent, {"id": entry_id, "confirm": True}))
    assert _count(db, "ledger_entries") == before
    listed = list_transactions(agent, {"account_id": account_id})
    assert [row["id"] for row in listed["entries"]] == [entry_id]


def test_delete_with_confirm_removes_row_and_is_audited(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    created = _import_rows(
        admin,
        account_id,
        [{"client_id": "gone", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"}],
        "gone",
    )
    entry_id = created["created"][0]["id"]
    before = _count(db, "ledger_entries")
    _assert_mcp_write_refused(lambda: delete_transaction(agent, {"id": entry_id, "confirm": True}))
    assert _count(db, "ledger_entries") == before
    deleted = delete_transaction(admin, {"id": entry_id, "confirm": True})
    assert deleted.get("error") is None
    listed = list_transactions(agent, {"account_id": account_id})
    assert listed["entries"] == []
    with db.connect() as conn:
        actions = {
            row[0]
            for row in conn.execute(
                text("SELECT action FROM audit_log WHERE entity = 'ledger_entry' AND entity_id = :id"),
                {"id": entry_id},
            )
        }
    assert "delete" in actions


def test_dismiss_pair_stops_duplicate_flag_on_second_add(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    first = _import_rows(
        admin,
        account_id,
        [{"client_id": "apple-1", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-10"}],
        "apple-a",
    )
    # A genuine same-day repeat. Without allow_duplicates the import match skips it.
    second = _import_rows(
        admin,
        account_id,
        [{"client_id": "apple-2", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-10"}],
        "apple-b",
        allow_duplicates=True,
    )
    id_a = first["created"][0]["id"]
    id_b = second["created"][0]["id"]
    flagged = {(min(p["id_a"], p["id_b"]), max(p["id_a"], p["id_b"])) for p in second["possible_duplicates"]}
    assert (min(id_a, id_b), max(id_a, id_b)) in flagged

    before_pairs = _count(db, "dismissed_pairs")
    before_rows = _count(db, "ledger_entries")
    _assert_mcp_write_refused(lambda: dismiss_duplicate_pair(agent, {"id_a": id_a, "id_b": id_b}))
    assert _count(db, "dismissed_pairs") == before_pairs
    assert _count(db, "ledger_entries") == before_rows

    dismissed = dismiss_duplicate_pair(admin, {"id_a": id_a, "id_b": id_b})
    assert dismissed.get("error") is None

    replay = _import_rows(
        admin,
        account_id,
        [{"client_id": "apple-2", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-10"}],
        "apple-b",
    )
    replayed = {(min(p["id_a"], p["id_b"]), max(p["id_a"], p["id_b"])) for p in replay["possible_duplicates"]}
    assert (min(id_a, id_b), max(id_a, id_b)) not in replayed

    assert "list_transactions" in REGISTERED_TOOLS
    assert "update_transaction" in REGISTERED_TOOLS
    assert "delete_transaction" in REGISTERED_TOOLS
    assert "dismiss_duplicate_pair" in REGISTERED_TOOLS
