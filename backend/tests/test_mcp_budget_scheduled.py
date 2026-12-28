"""NMR-268: MCP budget + scheduled tools over HTTP. Agent may assign."""

import json
from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tests.test_budget_month_lifecycle import _freeze_business_today
from tests.test_leftover_rta import _seed_imported_month
from tools import (
    assign_envelope,
    close_month,
    get_ready_to_assign,
    get_snapshot,
    list_categories,
    list_envelopes,
    list_scheduled,
    merge_categories,
    stop_scheduled,
    upsert_scheduled,
)


def _seed_linked_account(engine: Engine) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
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
                text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
                {"user_id": user_id, "account_id": account_id},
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


def _paycheck(client: TestClient, headers: dict[str, str], account_id: int, *, amount: str, occurred_on: str) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": "Paycheck",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text


def test_agent_assign_then_rta_matches_http(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    before_ledger = _count(db, "ledger_entries")
    refused_ledger = client.post(
        "/api/mcp/ledger",
        headers=agent._headers,
        json={
            "account_id": account_id,
            "amount": "3000.00",
            "occurred_on": "2026-08-01",
            "payee": "Paycheck",
            "status": "cleared",
        },
    )
    assert refused_ledger.status_code == 403, refused_ledger.text
    assert refused_ledger.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "ledger_entries") == before_ledger
    _paycheck(client, admin._headers, account_id, amount="3000.00", occurred_on="2026-08-01")
    before_envelopes = _count(db, "budget_envelopes")
    _assert_mcp_write_refused(
        lambda: assign_envelope(
            agent,
            {"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "2000.00"},
        )
    )
    assert _count(db, "budget_envelopes") == before_envelopes
    assigned = assign_envelope(
        admin,
        {"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "2000.00"},
    )
    assert Decimal(str(assigned["ready_to_assign"])) == Decimal("1000.00")
    rta = get_ready_to_assign(agent, {"account_id": account_id, "month": "2026-08"})
    http = client.get(
        "/api/envelopes",
        headers=agent._headers,
        params={"account_id": account_id, "month": "2026-08"},
    )
    assert http.status_code == 200
    assert Decimal(str(rta["ready_to_assign"])) == Decimal(str(http.json()["ready_to_assign"]))
    listed = list_envelopes(agent, {"account_id": account_id, "month": "2026-08"})
    assert listed["envelopes"] == http.json()["envelopes"]
    assert "assign_envelope" in REGISTERED_TOOLS


def test_snapshot_after_assign_shows_new_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    _paycheck(client, admin._headers, account_id, amount="3000.00", occurred_on="2026-08-01")
    assign_envelope(
        admin,
        {"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "2000.00"},
    )
    snap = get_snapshot(agent, as_of=date(2026, 8, 15))
    assert Decimal(str(snap["ready_to_assign"])) == Decimal("1000.00")
    before = _count(db, "budget_envelopes")
    _assert_mcp_write_refused(
        lambda: assign_envelope(
            agent,
            {"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "50.00"},
        )
    )
    assert _count(db, "budget_envelopes") == before
    again = get_snapshot(agent, as_of=date(2026, 8, 15))
    assert Decimal(str(again["ready_to_assign"])) == Decimal("1000.00")


def test_merge_dining_out_into_dining_moves_splits_and_envelopes(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    _paycheck(client, admin._headers, account_id, amount="3000.00", occurred_on="2026-08-01")
    cafe = client.post(
        "/api/ledger",
        headers=admin._headers,
        json={
            "account_id": account_id,
            "amount": "-40.00",
            "occurred_on": "2026-08-10",
            "payee": "Cafe",
            "status": "cleared",
            "splits": [{"category": "Dining Out", "amount": "40.00"}],
        },
    )
    assert cafe.status_code == 200, cafe.text
    assign_envelope(
        admin,
        {"account_id": account_id, "month": "2026-08", "category": "Dining Out", "assigned": "100.00"},
    )
    assign_envelope(
        admin,
        {"account_id": account_id, "month": "2026-08", "category": "Dining", "assigned": "200.00"},
    )
    before_categories = _count(db, "categories")
    _assert_mcp_write_refused(lambda: merge_categories(agent, {"source": "Dining Out", "target": "Dining"}))
    assert _count(db, "categories") == before_categories
    still = {row["name"] for row in list_categories(agent)["categories"]}
    assert "Dining Out" in still
    merged = merge_categories(admin, {"source": "Dining Out", "target": "Dining"})
    assert merged.get("error") is None
    names = {row["name"] for row in list_categories(agent)["categories"]}
    assert "Dining" in names
    assert "Dining Out" not in names
    listed = list_envelopes(agent, {"account_id": account_id, "month": "2026-08"})
    dining = next(row for row in listed["envelopes"] if row["category"] == "Dining")
    assert Decimal(str(dining["assigned"])) == Decimal("300.00")
    assert Decimal(str(dining["spent"])) == Decimal("40.00")
    assert all(row["category"] != "Dining Out" for row in listed["envelopes"])
    ledger = client.get(
        "/api/mcp/ledger",
        headers=agent._headers,
        params={"account_id": account_id, "category": "Dining"},
    )
    assert ledger.status_code == 200
    assert len(ledger.json()["entries"]) == 1


def test_upsert_and_list_scheduled(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    payload = {
        "account_id": account_id,
        "payee": "Rent",
        "amount": "-2500.00",
        "cadence": "monthly",
        "day_of_month": 3,
    }
    before = _count(db, "scheduled")
    _assert_mcp_write_refused(lambda: upsert_scheduled(agent, payload))
    assert _count(db, "scheduled") == before
    created = upsert_scheduled(admin, payload)
    assert created["payee"] == "Rent"
    _assert_mcp_write_refused(lambda: upsert_scheduled(agent, {"id": created["id"], "active": False}))
    assert _count(db, "scheduled") == before + 1
    with db.connect() as conn:
        active = conn.execute(
            text("SELECT active FROM scheduled WHERE id = :id"),
            {"id": created["id"]},
        ).scalar_one()
    assert active is True
    updated = upsert_scheduled(admin, {"id": created["id"], "active": False})
    assert updated["active"] is False
    listed = list_scheduled(agent, {"account_id": account_id})
    assert [row["id"] for row in listed["scheduled"]] == [created["id"]]
    assert listed["scheduled"][0]["active"] is False


def test_stop_scheduled_requires_confirm_and_drops_planned(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    created = upsert_scheduled(
        admin,
        {
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": 3,
        },
    )
    before = _count(db, "scheduled")
    refused = stop_scheduled(agent, {"id": created["id"]})
    assert refused["code"] == "CONFIRM_REQUIRED"
    assert "confirm" in refused["detail"]
    _assert_mcp_write_refused(lambda: stop_scheduled(agent, {"id": created["id"], "confirm": True}))
    assert _count(db, "scheduled") == before
    with db.connect() as conn:
        active = conn.execute(
            text("SELECT active FROM scheduled WHERE id = :id"),
            {"id": created["id"]},
        ).scalar_one()
    assert active is True
    stopped = stop_scheduled(admin, {"id": created["id"], "confirm": True})
    assert stopped["active"] is False
    assert stopped["occurrences"] == []
    assert stopped["deleted"] >= 0
    assert "stop_scheduled" in REGISTERED_TOOLS


def test_agent_close_month_matches_http(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    _paycheck(client, admin._headers, account_id, amount="3000.00", occurred_on="2026-08-01")
    assign_envelope(
        admin,
        {"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "2000.00"},
    )
    before = _count(db, "budget_months")
    _assert_mcp_write_refused(lambda: close_month(agent, {"account_id": account_id, "month": "2026-08"}))
    assert _count(db, "budget_months") == before
    closed = close_month(admin, {"account_id": account_id, "month": "2026-08"})
    assert closed["locked"] is True
    assert Decimal(str(closed["ready_to_assign"])) == Decimal("3000.00")
    http = client.get(
        "/api/envelopes",
        headers=agent._headers,
        params={"account_id": account_id, "month": "2026-08"},
    )
    assert http.status_code == 200
    assert http.json()["locked"] is True
    assert Decimal(str(http.json()["ready_to_assign"])) == Decimal("3000.00")
    assert "close_month" in REGISTERED_TOOLS


def test_agent_close_future_history_imported_month_fails_clearly(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """NMR-420: MCP close_month must not lock a future migrate-flagged month."""
    _freeze_business_today(monkeypatch, date(2026, 9, 19))
    account_id = _seed_linked_account(db)
    agent = _agent_client(client)
    admin = _admin_client(client)
    _paycheck(client, admin._headers, account_id, amount="100.00", occurred_on="2026-10-01")
    _seed_imported_month(db, account_id, "2026-10", "40.00", locked=False)
    before = _count(db, "budget_months")
    _assert_mcp_write_refused(lambda: close_month(agent, {"account_id": account_id, "month": "2026-10"}))
    assert _count(db, "budget_months") == before
    refused = close_month(admin, {"account_id": account_id, "month": "2026-10"})
    assert refused["code"] == "MONTH_CLOSE_REFUSED"
    assert "future" in str(refused["detail"]).lower()
    http = client.get(
        "/api/envelopes",
        headers=agent._headers,
        params={"account_id": account_id, "month": "2026-10"},
    )
    assert http.status_code == 200
    groceries = next(row for row in http.json()["envelopes"] if row["category"] == "Groceries")
    assert http.json()["locked"] is False
    assert Decimal(str(groceries["assigned"])) == Decimal("40.00")
