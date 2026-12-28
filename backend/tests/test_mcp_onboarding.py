"""Onboarding over MCP: create an account, then import a bank-feed file."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import anyio
import httpx
import privacy_gate
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import server as mcp_server
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.auth.password import hash_password
from client import NmrHttpClient
from server import list_tools
from tools import create_client_account, get_server_capabilities, import_bank_feed

PASSWORD = "HousePassword123!"
OPENING = Decimal("2500.00")
OPENING_DATE = "2026-08-31"
AS_OF = date(2026, 10, 31)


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


def _error_payload(exc: httpx.HTTPStatusError) -> dict[str, Any]:
    return json.loads(str(exc))


def _plaid_feed() -> tuple[str, Decimal, list[dict[str, Any]]]:
    """150 posted Plaid rows. Positive Plaid amounts are outflows."""
    transactions: list[dict[str, Any]] = []
    signed = Decimal("0.00")
    for index in range(150):
        if index % 4 == 0:
            plaid_amount = Decimal("-20.00")
        else:
            plaid_amount = Decimal(index + 1) + Decimal("0.25")
        signed += -plaid_amount
        day = 1 + (index % 28)
        transactions.append(
            {
                "transaction_id": f"fake-shop-{index:04d}",
                "account_id": "fake-plaid-account",
                "amount": format(plaid_amount, "f"),
                "date": f"2026-09-{day:02d}",
                "authorized_date": f"2026-09-{day:02d}",
                "name": f"FAKE VENDOR {index}",
                "merchant_name": f"Fake Vendor {index}",
                "pending": False,
                "iso_currency_code": "USD",
            }
        )
    transactions[1]["authorized_date"] = "2026-09-01"
    transactions[1]["date"] = "2026-09-02"
    ending = OPENING + signed
    feed = {
        "accounts": [
            {
                "account_id": "fake-plaid-account",
                "name": "Fake Checking",
                "balances": {"current": format(ending, "f"), "iso_currency_code": "USD"},
            }
        ],
        "transactions": transactions,
        "ending_balance": format(ending, "f"),
        "total_transactions": 150,
    }
    return json.dumps(feed), ending, transactions


def _ledger_rows(engine: Engine, account_id: int) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT client_id, amount, occurred_on, posted_on, status, payee
                FROM ledger_entries
                WHERE account_id = :account_id
                ORDER BY client_id
                """
            ),
            {"account_id": account_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def test_repeat_create_client_account_returns_the_same_account(
    client: TestClient, db: Engine
) -> None:
    agent = _agent_client(client)
    admin = _admin_client(client)
    payload = {
        "name": "Rosa Checking",
        "type": "checking",
        "opening_balance": "2500.00",
        "opening_date": OPENING_DATE,
    }
    before = _count(db, "accounts")
    _assert_mcp_write_refused(lambda: create_client_account(agent, payload))
    assert _count(db, "accounts") == before
    first = create_client_account(admin, payload)
    second = create_client_account(
        admin,
        {
            "name": "  rosa checking  ",
            "type": "savings",
            "opening_balance": "1.00",
            "opening_date": "2026-01-01",
        },
    )
    assert second["id"] == first["id"]
    assert second["created"] is False
    assert first["created"] is True
    assert second["name"] == "Rosa Checking"
    assert second["type"] == "checking"
    assert Decimal(str(second["opening_balance"])) == OPENING
    assert second["opening_date"] == OPENING_DATE

    with db.connect() as conn:
        accounts = conn.execute(
            text("SELECT id FROM accounts WHERE lower(btrim(name)) = 'rosa checking'")
        ).all()
        statement = conn.execute(
            text(
                """
                SELECT period_end, ending_balance
                FROM statements
                WHERE account_id = :account_id
                """
            ),
            {"account_id": first["id"]},
        ).mappings().one()
    assert len(accounts) == 1
    assert statement["period_end"].isoformat() == OPENING_DATE
    assert Decimal(str(statement["ending_balance"])) == OPENING

    balance = agent.get_balance(first["id"], as_of=date.fromisoformat(OPENING_DATE))
    assert Decimal(balance["available"]) == OPENING
    assert _count(db, "accounts") == before + 1


def test_create_client_account_name_is_scoped_to_the_caller(
    client: TestClient, db: Engine
) -> None:
    agent = _agent_client(client)
    admin = _admin_client(client)
    payload = {
        "name": "Shared Shop Name",
        "type": "cash",
        "opening_balance": "10.00",
        "opening_date": OPENING_DATE,
    }
    before = _count(db, "accounts")
    _assert_mcp_write_refused(lambda: create_client_account(agent, payload))
    assert _count(db, "accounts") == before
    agent_account = create_client_account(admin, payload)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('other_owner', 'other_owner@example.com', :password_hash, 'owner', true)
                """
            ),
            {"password_hash": hash_password(PASSWORD)},
        )
    token = client.post(
        "/api/auth/login",
        json={"username": "other_owner", "password": PASSWORD},
    ).json()["access_token"]
    created = client.post(
        "/api/accounts/client",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "name": "Shared Shop Name",
            "type": "cash",
            "opening_balance": "10.00",
            "opening_date": OPENING_DATE,
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["id"] != agent_account["id"]
    again = create_client_account(admin, payload)
    assert again["id"] == agent_account["id"]
    _assert_mcp_write_refused(lambda: create_client_account(agent, payload))
    assert _count(db, "accounts") == before + 2


def test_plaid_feed_import_creates_150_rows_and_ties_ending_balance(
    client: TestClient, db: Engine
) -> None:
    agent = _agent_client(client)
    admin = _admin_client(client)
    accounts_before = _count(db, "accounts")
    _assert_mcp_write_refused(
        lambda: create_client_account(
            agent,
            {
                "name": "Rosa Nails",
                "type": "checking",
                "opening_balance": format(OPENING, "f"),
                "opening_date": OPENING_DATE,
            },
        )
    )
    assert _count(db, "accounts") == accounts_before
    created_account = create_client_account(
        admin,
        {
            "name": "Rosa Nails",
            "type": "checking",
            "opening_balance": format(OPENING, "f"),
            "opening_date": OPENING_DATE,
        },
    )
    content, ending, transactions = _plaid_feed()
    feed = json.loads(content)
    assert Decimal(feed["ending_balance"]) == ending

    feed_payload = {
        "account_id": created_account["id"],
        "format": "plaid_json",
        "content": content,
    }
    rows_before = len(_ledger_rows(db, created_account["id"]))
    _assert_mcp_write_refused(lambda: import_bank_feed(agent, feed_payload))
    assert len(_ledger_rows(db, created_account["id"])) == rows_before
    imported = import_bank_feed(admin, feed_payload)
    assert imported["created"] == 150
    assert imported["skipped"] == 0
    assert imported["errors"] == 0
    assert imported["matched_existing"] == 0

    rows = _ledger_rows(db, created_account["id"])
    assert len(rows) == 150
    by_id = {row["client_id"]: row for row in rows}
    assert by_id["fake-shop-0000"]["amount"] == Decimal("20.00")
    assert by_id["fake-shop-0001"]["amount"] == Decimal("-2.25")
    assert by_id["fake-shop-0001"]["occurred_on"].isoformat() == "2026-09-01"
    assert by_id["fake-shop-0001"]["posted_on"].isoformat() == "2026-09-02"
    for source in transactions:
        stored = by_id[source["transaction_id"]]
        assert stored["amount"] == -Decimal(source["amount"])
        assert stored["status"] == "cleared"
        assert stored["payee"] == source["merchant_name"]

    balance = agent.get_balance(created_account["id"], as_of=AS_OF)
    assert Decimal(balance["available"]) == Decimal(feed["ending_balance"])

    replay = import_bank_feed(admin, feed_payload)
    assert replay["created"] == 0
    assert replay["skipped"] == 150
    assert replay["errors"] == 0
    assert replay["matched_existing"] == 0
    assert len(_ledger_rows(db, created_account["id"])) == 150
    again = agent.get_balance(created_account["id"], as_of=AS_OF)
    assert Decimal(again["available"]) == Decimal(feed["ending_balance"])
    _assert_mcp_write_refused(lambda: import_bank_feed(agent, feed_payload))
    assert len(_ledger_rows(db, created_account["id"])) == 150


def test_second_file_matches_existing_rows(client: TestClient, db: Engine) -> None:
    """A later file with the same payee, amount, and date counts as matched_existing."""
    agent = _agent_client(client)
    admin = _admin_client(client)
    account = create_client_account(
        admin,
        {
            "name": "Naive Shop",
            "type": "checking",
            "opening_balance": "100.00",
            "opening_date": OPENING_DATE,
        },
    )
    first = (
        "occurred_on,posted_on,payee,amount,client_id\n"
        "2026-09-10,2026-09-10,Fake Market,-8.00,row-a\n"
    )
    second = (
        "occurred_on,posted_on,payee,amount,client_id\n"
        "2026-09-10,2026-09-10,Fake Market,-8.00,row-b\n"
    )
    first_payload = {"account_id": account["id"], "format": "csv", "content": first}
    _assert_mcp_write_refused(lambda: import_bank_feed(agent, first_payload))
    assert len(_ledger_rows(db, account["id"])) == 0
    imported = import_bank_feed(admin, first_payload)
    assert imported["created"] == 1
    assert imported["matched_existing"] == 0
    second_payload = {
        "account_id": account["id"],
        "format": "csv",
        "content": second,
        "import_key": "second-file",
    }
    _assert_mcp_write_refused(lambda: import_bank_feed(agent, second_payload))
    assert len(_ledger_rows(db, account["id"])) == 1
    overlap = import_bank_feed(admin, second_payload)
    assert overlap["created"] == 0
    assert overlap["matched_existing"] == 1
    assert overlap["errors"] == 0
    assert len(_ledger_rows(db, account["id"])) == 1


def test_csv_import_keeps_signed_amounts_and_counts_a_bad_row(
    client: TestClient, db: Engine
) -> None:
    agent = _agent_client(client)
    admin = _admin_client(client)
    account = create_client_account(
        admin,
        {
            "name": "CSV Shop",
            "type": "checking",
            "opening_balance": "100.00",
            "opening_date": OPENING_DATE,
        },
    )
    content = (
        "date,payee,amount\n"
        "2026-09-02,Fake Supplies,-25.50\n"
        "2026-09-03,Zero Row,0.00\n"
        "2026-09-04,Fake Refund,10.00\n"
    )
    csv_payload = {"account_id": account["id"], "format": "csv", "content": content}
    _assert_mcp_write_refused(lambda: import_bank_feed(agent, csv_payload))
    assert len(_ledger_rows(db, account["id"])) == 0
    imported = import_bank_feed(admin, csv_payload)
    assert imported["created"] == 2
    assert imported["errors"] == 1
    assert imported["skipped"] == 0
    assert imported["matched_existing"] == 0
    assert imported["error_details"]
    assert "zero" in imported["error_details"][0]["detail"].lower() or "signed" in imported["error_details"][0]["detail"].lower()
    rows = _ledger_rows(db, account["id"])
    assert sorted(row["amount"] for row in rows) == [Decimal("-25.50"), Decimal("10.00")]
    balance = agent.get_balance(account["id"], as_of=AS_OF)
    assert Decimal(balance["available"]) == Decimal("84.50")
    _assert_mcp_write_refused(lambda: import_bank_feed(agent, csv_payload))
    assert len(_ledger_rows(db, account["id"])) == 2


def test_import_bank_feed_errors_carry_detail(client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    # This household's own books. Customer deployments leave NMR_DEPLOYMENT unset.
    # The privacy schema is fixed at import. This test boots as personal, so the
    # snapshot matches that mode. A later flip still fails closed.
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setattr(privacy_gate, "_PERSONAL_AT_IMPORT", privacy_gate._personal_deployment())
    mcp = _agent_client(client)
    account = create_client_account(
        mcp,
        {
            "name": "Error Shop",
            "type": "checking",
            "opening_balance": "0.00",
            "opening_date": OPENING_DATE,
        },
    )
    with pytest.raises(httpx.HTTPStatusError) as unknown:
        import_bank_feed(
            mcp,
            {"account_id": account["id"], "format": "ofx", "content": "<ofx/>"},
        )
    unknown_body = _error_payload(unknown.value)
    assert unknown_body["status"] == 400
    assert "csv" in unknown_body["detail"]
    assert "plaid_json" in unknown_body["detail"]

    with pytest.raises(httpx.HTTPStatusError) as broken:
        import_bank_feed(
            mcp,
            {"account_id": account["id"], "format": "plaid_json", "content": "{not json"},
        )
    broken_body = _error_payload(broken.value)
    assert broken_body["status"] == 400
    assert "JSON" in broken_body["detail"]

    with db.begin() as conn:
        hidden = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Hidden Shop', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    with pytest.raises(httpx.HTTPStatusError) as denied:
        import_bank_feed(
            mcp,
            {
                "account_id": hidden,
                "format": "csv",
                "content": "date,payee,amount\n2026-09-02,Fake,-1.00\n",
            },
        )
    denied_body = _error_payload(denied.value)
    assert denied_body["status"] == 403
    assert denied_body["detail"]

    monkeypatch.setattr(mcp_server, "_agent_client", lambda: mcp)

    async def _call() -> Any:
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(mcp_server.server) as session:
            return await session.call_tool(
                "import_bank_feed",
                {"account_id": account["id"], "format": "ofx", "content": "<ofx/>"},
            )

    result = anyio.run(_call)
    assert result.isError is True
    text_body = str(result.content[0].text)
    payload = json.loads(text_body)
    assert payload["status"] == 400
    assert "plaid_json" in payload["detail"]


def test_customer_mode_mcp_bank_feed_stays_refused(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    admin = _admin_client(client)
    account = create_client_account(
        admin,
        {
            "name": "Customer Shop",
            "type": "checking",
            "opening_balance": str(OPENING),
            "opening_date": OPENING_DATE,
        },
    )
    before = _count(db, "ledger_entries")
    mcp = _agent_client(client)
    monkeypatch.setattr(mcp_server, "_agent_client", lambda: mcp)

    async def _call() -> Any:
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(mcp_server.server) as session:
            return await session.call_tool(
                "import_bank_feed",
                {
                    "account_id": account["id"],
                    "format": "csv",
                    "content": "date,payee,amount\n2026-09-02,Fake Supplies,-1.00\n",
                },
            )

    result = anyio.run(_call)
    assert result.isError is True
    payload = json.loads(str(result.content[0].text))
    assert payload["status"] == 403
    assert payload["detail"] == "Access denied"
    assert _count(db, "ledger_entries") == before


def test_list_tools_equals_capabilities_with_onboarding_schemas() -> None:
    tools = anyio.run(list_tools)
    caps = get_server_capabilities()
    names = [tool.name for tool in tools]
    assert caps["tools"] == names
    assert caps["registered"] == names
    assert names.count("create_client_account") == 1
    assert names.count("import_bank_feed") == 1
    by_name = {tool.name: tool.inputSchema for tool in tools}
    created = by_name["create_client_account"]
    assert created["type"] == "object"
    assert set(created["required"]) == {"name", "type"}
    assert created["properties"]["type"]["enum"] == ["checking", "savings", "cash"]
    feed = by_name["import_bank_feed"]
    assert feed["type"] == "object"
    assert set(feed["required"]) == {"account_id", "format", "content"}
    assert feed["properties"]["format"]["enum"] == ["csv", "plaid_json"]
    assert feed["properties"]["content"]["type"] == "string"


def test_create_client_account_without_opening_records_no_statement(
    client: TestClient, db: Engine
) -> None:
    agent = _agent_client(client)
    admin = _admin_client(client)
    payload = {"name": "No Opening Shop", "type": "checking"}
    before = _count(db, "accounts")
    _assert_mcp_write_refused(lambda: create_client_account(agent, payload))
    assert _count(db, "accounts") == before
    created = create_client_account(admin, payload)
    assert created["created"] is True
    assert created["opening_balance"] is None
    assert created["opening_date"] is None
    with db.connect() as conn:
        count = conn.execute(
            text("SELECT COUNT(*) FROM statements WHERE account_id = :id"),
            {"id": created["id"]},
        ).scalar_one()
    assert count == 0


def test_opening_fields_must_be_sent_together(client: TestClient, db: Engine) -> None:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    admin = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    body = {"name": "Half Opening", "type": "checking", "opening_balance": "1.00"}
    before = _count(db, "accounts")
    half = client.post(
        "/api/accounts/client",
        headers=headers,
        json=body,
    )
    assert half.status_code == 403, half.text
    assert half.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "accounts") == before
    admin_half = client.post(
        "/api/accounts/client",
        headers={"Authorization": f"Bearer {admin}"},
        json=body,
    )
    assert admin_half.status_code == 400
    assert "together" in admin_half.json()["detail"]
    assert _count(db, "accounts") == before
