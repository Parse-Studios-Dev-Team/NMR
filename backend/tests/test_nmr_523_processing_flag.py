"""NMR-523: hand-entered rows pending at the bank can be flagged as Processing.

Past due stays the list for planned rows that never happened. Import-key
Processing does not require the flag. Clearing or posting a row clears it.
"""

from __future__ import annotations

import importlib
import json
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import httpx
import pytest
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.domain.balance import business_today, is_processing_row, unposted_counts
from client import NmrHttpClient
from tools import add_transactions, list_transactions, update_transaction


def test_flagged_manual_row_is_processing_and_import_rows_stay_on_the_old_rule() -> None:
    flagged = {
        "status": "planned",
        "source": "manual",
        "posted_on": None,
        "import_key": None,
        "processing": True,
    }
    assert is_processing_row(flagged) is True
    assert is_processing_row({**flagged, "processing": False}) is False
    assert (
        is_processing_row(
            {
                "status": "planned",
                "source": "import",
                "posted_on": None,
                "import_key": "demo-checking-sync",
                "processing": False,
            }
        )
        is True
    )
    assert (
        is_processing_row(
            {
                "status": "planned",
                "source": "import",
                "posted_on": None,
                "import_key": "v1-migrate",
                "processing": False,
            }
        )
        is False
    )
    assert is_processing_row({**flagged, "status": "cleared"}) is False
    assert is_processing_row({**flagged, "posted_on": date(2026, 11, 9)}) is False


def test_flagged_manual_inflow_counts_while_processing() -> None:
    today = date(2026, 11, 9)
    row = {
        "amount": Decimal("25.00"),
        "status": "planned",
        "source": "manual",
        "posted_on": None,
        "import_key": None,
        "processing": True,
        "occurred_on": today,
    }
    assert unposted_counts(row, today) is True
    assert unposted_counts({**row, "processing": False}, today) is True


def _agent_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _admin_client(client: TestClient) -> NmrHttpClient:
    token = _admin_headers(client)["Authorization"].removeprefix("Bearer ")
    return NmrHttpClient(http=client, token=token)


def _ledger_count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())


def _assert_agent_post_refused(client: TestClient, account_id: int, db: Engine, **extra: object) -> None:
    before = _ledger_count(db)
    body = {
        "account_id": account_id,
        "amount": "-18.00",
        "occurred_on": _past().isoformat(),
        "payee": "Demo Cafe",
        "status": "planned",
        "source": "manual",
    }
    body.update(extra)
    refused = client.post("/api/ledger", headers=_agent_headers(client), json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = _agent_headers(client)["Authorization"].removeprefix("Bearer ")
    return NmrHttpClient(http=client, token=token)


def _seed_account(engine: Engine) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Demo Checking', 'checking', true)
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
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return int(account_id)


def _past(days: int = 5):
    return business_today() - timedelta(days=days)


def _create(client: TestClient, headers: dict[str, str], account_id: int, **extra: object):
    body = {
        "account_id": account_id,
        "amount": "-18.00",
        "occurred_on": _past().isoformat(),
        "payee": "Demo Cafe",
        "status": "planned",
        "source": "manual",
    }
    body.update(extra)
    response = client.post("/api/ledger", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _projection(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (business_today() + timedelta(days=14)).isoformat()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _payees(rows: list[dict]) -> list[str]:
    return [row["payee"] for row in rows]


def test_agent_sets_processing_on_create(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    _assert_agent_post_refused(client, account_id, db, processing=True)
    headers = _admin_headers(client)
    created = _create(client, headers, account_id, processing=True)
    entry = created["entry"]
    assert entry["processing"] is True
    assert entry["source"] == "manual"
    assert entry["status"] == "planned"
    assert entry["posted_on"] is None
    stored = client.get(f"/api/ledger/{entry['id']}", headers=headers)
    assert stored.status_code == 200, stored.text
    assert stored.json()["processing"] is True


def test_agent_sets_processing_on_update_and_can_clear_it(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = _create(client, headers, account_id, payee="Demo Haircut", processing=False)
    entry_id = created["entry"]["id"]
    assert created["entry"]["processing"] is False
    before = _ledger_count(db)
    refused = client.patch(
        f"/api/ledger/{entry_id}",
        headers=_agent_headers(client),
        json={"processing": True},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before
    stored = client.get(f"/api/ledger/{entry_id}", headers=headers)
    assert stored.json()["processing"] is False

    flagged = client.patch(
        f"/api/ledger/{entry_id}",
        headers=headers,
        json={"processing": True},
    )
    assert flagged.status_code == 200, flagged.text
    assert flagged.json()["entry"]["processing"] is True
    assert flagged.json()["entry"]["source"] == "manual"

    cleared = client.patch(
        f"/api/ledger/{entry_id}",
        headers=headers,
        json={"processing": False},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["entry"]["processing"] is False
    assert cleared.json()["entry"]["status"] == "planned"


def test_flagged_manual_past_row_is_processing_not_past_due(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    _assert_agent_post_refused(client, account_id, db, payee="Demo Cafe", processing=True)
    headers = _admin_headers(client)
    _create(client, headers, account_id, payee="Demo Cafe", processing=True)
    body = _projection(client, _agent_headers(client), account_id)
    assert "Demo Cafe" in _payees(body["processing"])
    assert "Demo Cafe" not in _payees(body["overdue"])
    assert "Demo Cafe" not in _payees(body["upcoming"])


def test_clearing_or_posting_clears_the_processing_flag(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    agent = _agent_headers(client)
    cleared_row = _create(client, headers, account_id, payee="Demo Cafe", processing=True)
    before = _ledger_count(db)
    refused_clear = client.patch(
        f"/api/ledger/{cleared_row['entry']['id']}",
        headers=agent,
        json={"status": "cleared", "processing": True},
    )
    assert refused_clear.status_code == 403, refused_clear.text
    assert refused_clear.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before
    still = client.get(f"/api/ledger/{cleared_row['entry']['id']}", headers=headers)
    assert still.json()["processing"] is True
    cleared = client.patch(
        f"/api/ledger/{cleared_row['entry']['id']}",
        headers=headers,
        json={"status": "cleared", "processing": True},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["entry"]["status"] == "cleared"
    assert cleared.json()["entry"]["processing"] is False

    posted_row = _create(client, headers, account_id, payee="Demo Distro", amount="-12.00", processing=True)
    refused_post = client.patch(
        f"/api/ledger/{posted_row['entry']['id']}",
        headers=agent,
        json={"posted_on": business_today().isoformat()},
    )
    assert refused_post.status_code == 403, refused_post.text
    assert refused_post.json() == OWNER_WRITE_REFUSAL
    assert client.get(f"/api/ledger/{posted_row['entry']['id']}", headers=headers).json()["processing"] is True
    posted = client.patch(
        f"/api/ledger/{posted_row['entry']['id']}",
        headers=headers,
        json={"posted_on": business_today().isoformat()},
    )
    assert posted.status_code == 200, posted.text
    assert posted.json()["entry"]["posted_on"] == business_today().isoformat()
    assert posted.json()["entry"]["processing"] is False
    assert posted.json()["entry"]["status"] == "planned"

    body = _projection(client, agent, account_id)
    assert "Demo Cafe" not in _payees(body["processing"])
    assert "Demo Cafe" not in _payees(body["overdue"])
    assert "Demo Distro" not in _payees(body["processing"])


def test_unflagged_manual_planned_past_row_stays_past_due(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    _assert_agent_post_refused(client, account_id, db, payee="Demo Electric", processing=False)
    headers = _admin_headers(client)
    _create(client, headers, account_id, payee="Demo Electric", processing=False)
    body = _projection(client, _agent_headers(client), account_id)
    assert "Demo Electric" in _payees(body["overdue"])
    assert "Demo Electric" not in _payees(body["processing"])
    assert "Demo Electric" not in _payees(body["upcoming"])


def test_import_rows_stay_processing_without_the_flag(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    agent = _agent_headers(client)
    past = _past(3).isoformat()
    batch = {
        "account_id": account_id,
        "import_key": "demo-checking-sync",
        "default_status": "planned",
        "entries": [
            {
                "client_id": "demo-hold",
                "payee": "Demo Import Hold",
                "amount": "-7.00",
                "occurred_on": past,
            }
        ],
    }
    before = _ledger_count(db)
    refused = client.post("/api/ledger/batch", headers=agent, json=batch)
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-sync",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "demo-hold",
                    "payee": "Demo Import Hold",
                    "amount": "-7.00",
                    "occurred_on": past,
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    entry_id = imported.json()["created"][0]["id"]
    stored = client.get(f"/api/ledger/{entry_id}", headers=headers)
    assert stored.json()["processing"] is False
    assert stored.json()["source"] == "import"
    assert stored.json()["import_key"] == "demo-checking-sync"

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -9.00, :occurred_on, 'Demo V1 Bill', 'planned', 'import',
                    'v1-migrate', 'demo-v1'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": past},
        )

    body = _projection(client, headers, account_id)
    assert "Demo Import Hold" in _payees(body["processing"])
    assert "Demo Import Hold" not in _payees(body["overdue"])
    assert "Demo V1 Bill" not in _payees(body["processing"])
    assert "Demo V1 Bill" in _payees(body["overdue"])


def test_mcp_create_update_and_projection_buckets(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    agent = _agent_client(client)
    admin = _admin_client(client)
    past = _past().isoformat()
    payload = {
        "account_id": account_id,
        "import_key": "demo-mcp-sync",
        "default_status": "planned",
        "entries": [
            {
                "client_id": "demo-mcp-hold",
                "payee": "Demo MCP Hold",
                "amount": "-6.00",
                "occurred_on": past,
                "processing": True,
            },
            {
                "client_id": "demo-mcp-plain",
                "payee": "Demo MCP Import",
                "amount": "-4.00",
                "occurred_on": past,
            },
        ],
    }
    before = _ledger_count(db)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        add_transactions(agent, payload)
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before

    created = add_transactions(admin, payload)
    assert created.get("error") is None
    listed = list_transactions(agent, {"account_id": account_id})
    by_payee = {row["payee"]: row for row in listed["entries"]}
    assert by_payee["Demo MCP Hold"]["processing"] is True
    assert by_payee["Demo MCP Import"]["processing"] is False

    manual = _create(client, headers, account_id, payee="Demo Cafe", amount="-18.00")
    with pytest.raises(httpx.HTTPStatusError) as update_refused:
        update_transaction(agent, {"id": manual["entry"]["id"], "processing": True})
    assert json.loads(str(update_refused.value)) == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before + 3
    assert client.get(f"/api/ledger/{manual['entry']['id']}", headers=headers).json()["processing"] is False
    flagged = update_transaction(admin, {"id": manual["entry"]["id"], "processing": True})
    assert flagged["entry"]["processing"] is True
    assert flagged["entry"]["source"] == "manual"

    projection = agent.get_projection(account_id, to=business_today() + timedelta(days=14))
    assert "Demo Cafe" in _payees(projection["processing"])
    assert "Demo Cafe" not in _payees(projection["overdue"])
    assert "Demo MCP Import" in _payees(projection["processing"])
    assert "Demo MCP Import" not in _payees(projection["overdue"])

    electric = _create(client, headers, account_id, payee="Demo Electric", amount="-40.00", processing=False)
    again = agent.get_projection(account_id, to=business_today() + timedelta(days=14))
    assert "Demo Electric" in _payees(again["overdue"])
    assert "Demo Electric" not in _payees(again["processing"])

    settled = update_transaction(admin, {"id": manual["entry"]["id"], "status": "cleared"})
    assert settled["entry"]["processing"] is False
    assert settled["entry"]["status"] == "cleared"
    posted = update_transaction(
        admin,
        {"id": electric["entry"]["id"], "processing": True, "posted_on": business_today().isoformat()},
    )
    assert posted["entry"]["processing"] is False


def test_migration_defaults_existing_rows_to_unflagged(db: Engine) -> None:
    migration = importlib.import_module("app.migrations.processing_flag")
    account_id = _seed_account(db)
    with db.begin() as conn:
        conn.execute(text("ALTER TABLE ledger_entries DROP COLUMN IF EXISTS processing_flag"))
        entry_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -4.00, :occurred_on, 'Demo Legacy', 'planned', 'manual')
                RETURNING id
                """
            ),
            {"account_id": account_id, "occurred_on": _past().isoformat()},
        ).scalar_one()
        for statement in migration.UPGRADE_STATEMENTS:
            conn.execute(text(statement))
        row = conn.execute(
            text(
                """
                SELECT payee, amount, processing_flag AS processing
                FROM ledger_entries
                WHERE id = :entry_id
                """
            ),
            {"entry_id": entry_id},
        ).mappings().one()
    assert row["payee"] == "Demo Legacy"
    assert Decimal(row["amount"]) == Decimal("-4.00")
    assert row["processing"] is False

    with db.begin() as conn:
        for statement in migration.DOWNGRADE_STATEMENTS:
            conn.execute(text(statement))
        columns = {
            name
            for (name,) in conn.execute(
                text(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'ledger_entries'
                    """
                )
            )
        }
        survived = conn.execute(
            text("SELECT payee FROM ledger_entries WHERE id = :entry_id"),
            {"entry_id": entry_id},
        ).scalar_one()
        for statement in migration.UPGRADE_STATEMENTS:
            conn.execute(text(statement))
    assert "processing_flag" not in columns
    assert survived == "Demo Legacy"
