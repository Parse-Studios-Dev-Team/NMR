"""NMR-459: tools that declare outputSchema must return structuredContent.

Unit tests call the HTTP wrapper directly, so they never see the MCP server
drop structured output and replace it with an output validation error.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

import anyio
import jsonschema
import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session
from sqlalchemy import text
from sqlalchemy.engine import Engine

import server as mcp_server
from client import NmrHttpClient
from test_activity_read import PASSWORD, _admin_headers, _fingerprint, _hides_business, _louis, _seed
from test_budget_month_lifecycle import _freeze_business_today

# Read-only arguments for every tool that declares an outputSchema.
# A new schema without an entry fails the call-path test on purpose.
_READ_ONLY_ARGUMENTS: dict[str, dict[str, Any]] = {
    "read_month_summary": {"account_id": 12, "month": "2026-09"},
    "read_transactions": {"account_id": 12, "from": "2026-09-01", "to": "2026-09-30"},
    "read_balances": {"as_of": "2026-09-30"},
    "list_transactions": {"account_id": 12},
    "get_reconciliation": {"account_id": 12, "period_end": "2026-09-30"},
    "forecast_what_if": {
        "account_id": 12,
        "horizon_date": "2026-12-31",
        "items": [
            {"amount": "-4000.00", "start": "2026-12-01", "cadence": "once", "payee": "Hire"}
        ],
    },
    "privacy_status": {},
    "reconcile_statement": {
        "account_id": 12,
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "opening_balance": "0.00",
        "closing_balance": "0.00",
        "statement": "date,amount,payee\n",
    },
}


def test_read_month_summary_output_schema_allows_null_money_fields() -> None:
    schema = anyio.run(_output_schema, "read_month_summary")
    assert schema is not None
    jsonschema.validate(
        instance={
            "account_id": 11,
            "month": "2026-09",
            "income": "0.00",
            "planned_income": "0.00",
            "ready_to_assign": "0.00",
            "from_last_month": "0.00",
            "to_next_month": "0.00",
            "spend_by_category": [
                {
                    "category": None,
                    "amount": "0.00",
                    "spent": None,
                    "returned": "0.00",
                    "planned": "0.00",
                    "budgeted": None,
                    "remaining": None,
                }
            ],
        },
        schema=schema,
    )


_BAND = (
    "0-10|10-50|50-100|100-500|500-1000|1000-5000|"
    "5000-10000|10000-50000|50000-100000|100000\\+"
)
_SIGNED_BAND = rf"^-?(?:{_BAND})$"
_COUNT_BAND = rf"^(?:{_BAND})$"
_MONTH = r"^\d{4}-\d{2}$"


def _statement(db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance, import_key)
                VALUES (12, '2026-09-30', 1950.00, 'schema-call-path')
                ON CONFLICT (account_id, period_end) DO NOTHING
                """
            )
        )


def _owner(client: TestClient) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "ada-owner",
            "email": "ada-owner@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [11, 12],
        },
    )
    assert created.status_code == 200, created.text
    issued = client.post(
        f"/api/admin/users/{created.json()['id']}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def test_mcp_call_path_validates_declared_output_against_schema(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Louis stays an editor. Masked reads are ranges, and account 13 stays hidden."""
    _freeze_business_today(monkeypatch, date(2026, 9, 25))
    _seed(db)
    _statement(db)
    headers = _louis(client)
    token = headers["Authorization"].removeprefix("Bearer ")
    monkeypatch.setattr(
        mcp_server,
        "_agent_client",
        lambda: NmrHttpClient(http=client, token=token),
    )
    before = _fingerprint(db)
    anyio.run(_exercise_declared_tools, False)
    assert _fingerprint(db) == before


def test_owner_call_path_keeps_exact_cents(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner session still sees the cents. Louis's editor fixture stays masked."""
    _freeze_business_today(monkeypatch, date(2026, 9, 25))
    _seed(db)
    _statement(db)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    headers = _owner(client)
    token = headers["Authorization"].removeprefix("Bearer ")
    monkeypatch.setattr(
        mcp_server,
        "_agent_client",
        lambda: NmrHttpClient(http=client, token=token),
    )
    before = _fingerprint(db)
    anyio.run(_exercise_declared_tools, True)
    assert _fingerprint(db) == before


async def _output_schema(name: str) -> dict[str, Any] | None:
    async with create_connected_server_and_client_session(mcp_server.server) as session:
        listed = await session.list_tools()
    match = next(tool for tool in listed.tools if tool.name == name)
    return match.outputSchema


def _band(value: object) -> None:
    assert isinstance(value, str)
    assert re.fullmatch(_SIGNED_BAND, value), value


def _count(value: object) -> None:
    assert isinstance(value, str)
    assert re.fullmatch(_COUNT_BAND, value), value


def _no_cents(body: Any) -> None:
    encoded = json.dumps(body)
    for cents in ("2000.00", "1930.00", "1850.00", "1950.00", "1650.00", "10.00", "40.00", "100.00", "0.00"):
        assert cents not in encoded


async def _exercise_declared_tools(owner: bool) -> None:
    async with create_connected_server_and_client_session(mcp_server.server) as session:
        listed = await session.list_tools()
        schemas = {
            tool.name: tool.outputSchema
            for tool in listed.tools
            if tool.outputSchema is not None
        }
        assert "read_month_summary" in schemas
        uncovered = sorted(set(schemas) - set(_READ_ONLY_ARGUMENTS))
        assert uncovered == [], f"add a read-only MCP call for {uncovered}"

        for name, schema in schemas.items():
            result = await session.call_tool(name, _READ_ONLY_ARGUMENTS[name])
            if name == "forecast_what_if":
                assert result.isError is True, _text(result)
                assert json.loads(_text(result)) == {
                    "status": 403,
                    "code": "ACCESS_DENIED",
                    "detail": "Use the NMR app to run what-if scenarios.",
                }
                assert "Output validation error" not in _text(result)
                continue
            if name == "reconcile_statement":
                assert result.isError is True, _text(result)
                assert json.loads(_text(result)) == {
                    "status": 403,
                    "code": "ACCESS_DENIED",
                    "detail": "Use the NMR app to reconcile statements.",
                }
                assert "Output validation error" not in _text(result)
                continue
            assert result.isError is False, _text(result)
            assert result.structuredContent is not None
            jsonschema.validate(instance=result.structuredContent, schema=schema)
            assert json.loads(_text(result)) == result.structuredContent

        summary = await _month_summary(session, schemas["read_month_summary"], 12)
        savings = await _month_summary(session, schemas["read_month_summary"], 11)
        transactions = await session.call_tool("read_transactions", _READ_ONLY_ARGUMENTS["read_transactions"])
        assert transactions.isError is False, _text(transactions)
        listed_body = json.loads(_text(transactions))
        balances = await session.call_tool("read_balances", _READ_ONLY_ARGUMENTS["read_balances"])
        assert balances.isError is False, _text(balances)
        balance_body = balances.structuredContent
        assert balance_body is not None

        denied = await session.call_tool(
            "read_month_summary",
            {"account_id": 13, "month": "2026-09"},
        )
        assert denied.isError is True
        denied_body = json.loads(_text(denied))
        assert denied_body == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
        _hides_business(denied_body)

        hidden_rows = await session.call_tool("read_transactions", {"account_id": 13})
        hidden_body = json.loads(_text(hidden_rows))
        assert hidden_body == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
        assert "Output validation error" not in _text(hidden_rows)
        _hides_business(hidden_body)

        hidden_balances = await session.call_tool("read_balances", {"account_id": 13, "as_of": "2026-09-30"})
        assert hidden_balances.isError is True
        hidden_balance_body = json.loads(_text(hidden_balances))
        assert hidden_balance_body == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
        assert "Output validation error" not in _text(hidden_balances)
        _hides_business(hidden_balance_body)

        if owner:
            assert summary["income"] == "2000.00"
            assert summary["planned_income"] == "0.00"
            assert summary["ready_to_assign"] == "1930.00"
            assert summary["from_last_month"] == "0.00"
            assert summary["to_next_month"] == "1850.00"
            household = next(row for row in summary["spend_by_category"] if row["category"] == "Household")
            assert household["spent"] == "10.00"
            assert household["budgeted"] is None
            assert household["remaining"] is None
            groceries = next(row for row in summary["spend_by_category"] if row["category"] == "Groceries")
            assert groceries["budgeted"] == "40.00"
            assert groceries["remaining"] == "0.00"
            assert savings["income"] == "100.00"
            assert savings["planned_income"] == "0.00"
            assert savings["ready_to_assign"] == "100.00"
            assert savings["from_last_month"] == "0.00"
            assert savings["to_next_month"] == "100.00"
            assert savings["spend_by_category"] == []
            assert listed_body["total"] == 6
            assert balance_body["as_of"] == "2026-09-30"
            assert [row["id"] for row in balance_body["accounts"]] == [11, 12]
            checking = next(row for row in balance_body["accounts"] if row["id"] == 12)
            assert checking["available"] == "1950.00"
            savings_balance = next(row for row in balance_body["accounts"] if row["id"] == 11)
            assert savings_balance["available"] == "100.00"
        else:
            assert summary["month"] == "masked"
            _band(summary["income"])
            _band(summary["planned_income"])
            _band(summary["ready_to_assign"])
            _band(savings["income"])
            _count(listed_body["total"])
            assert listed_body["total"] != 6
            assert re.fullmatch(_MONTH, balance_body["as_of"])
            assert balance_body["as_of"] != "2026-09-30"
            assert all("id" not in row for row in balance_body["accounts"])
            for row in balance_body["accounts"]:
                _band(row["available"])
            _no_cents(summary)
            _no_cents(savings)
            _no_cents(listed_body)
            _no_cents(balance_body)
            assert "Household" not in json.dumps(summary)
            assert "Groceries" not in json.dumps(summary)
        _hides_business(summary)
        _hides_business(savings)
        _hides_business(listed_body)
        _hides_business(balance_body)


async def _month_summary(session: Any, schema: dict[str, Any], account_id: int) -> dict[str, Any]:
    result = await session.call_tool(
        "read_month_summary",
        {"account_id": account_id, "month": "2026-09"},
    )
    assert result.isError is False, _text(result)
    assert result.structuredContent is not None
    assert json.loads(_text(result)) == result.structuredContent
    jsonschema.validate(instance=result.structuredContent, schema=schema)
    return result.structuredContent


def _text(result: Any) -> str:
    assert result.content
    return str(result.content[0].text)
