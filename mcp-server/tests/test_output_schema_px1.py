"""PX-1: masked and owner output schemas for the four read tools.

The MCP server validates structured output. A non-owner page must validate.
A page that still carries an exact amount, a raw id, or real free text must not.
"""

from __future__ import annotations

import importlib
import json

import anyio
import jsonschema
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _FakeEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload

    @staticmethod
    def restore_inbound(scope, arguments, runs_root=None):
        del scope, runs_root
        return arguments


def _transactions() -> dict:
    return {
        "account_id": 12,
        "entries": [
            {
                "id": 501,
                "account_id": 12,
                "payee": "Harbor Lane Bakery",
                "amount": "-84.27",
                "occurred_on": "2026-09-03",
                "posted_on": "2026-09-04",
                "status": "cleared",
                "planned": False,
                "category": "Groceries",
                "categories": ["Groceries"],
                "memo": "cake for Jane",
            }
        ],
        "limit": 50,
        "offset": 0,
        "total": 6,
        "has_more": False,
    }


def _summary() -> dict:
    return {
        "account_id": 12,
        "month": "2026-09",
        "income": "2000.00",
        "planned_income": "0.00",
        "ready_to_assign": "1930.00",
        "from_last_month": "0.00",
        "to_next_month": "1850.00",
        "ready_to_assign_parts": {
            "from_last_month": "0.00",
            "cleared_income": "2000.00",
            "planned_income": "0.00",
            "assigned_and_adjustments": "-70.00",
        },
        "ready_to_assign_without_planned_income": "1930.00",
        "spend_by_category": [
            {
                "category": "Household",
                "amount": "10.00",
                "spent": "10.00",
                "returned": "0.00",
                "planned": "0.00",
                "budgeted": None,
                "remaining": None,
            },
            {
                "category": "Groceries",
                "amount": "40.00",
                "spent": "40.00",
                "returned": "0.00",
                "planned": "0.00",
                "budgeted": "40.00",
                "remaining": "0.00",
            },
        ],
    }


def _balances() -> dict:
    return {
        "as_of": "2026-09-30",
        "accounts": [
            {"id": 11, "name": "Savings", "available": "100.00", "projected": "100.00"},
            {"id": 12, "name": "Checking", "available": "1950.00", "projected": "1850.00"},
        ],
    }


def _privacy() -> dict:
    return {
        "facts": [
            {
                "topic": "login and auth",
                "status": "yes",
                "statement": "You have to sign in.",
                "source": "code:auth.py",
            }
        ],
        "public_internet": False,
        "public_internet_check": "best-effort",
        "public_internet_basis": "bind host is loopback",
        "status_means": "yes means the protection holds.",
        "plain_summary": "You have to sign in before anyone can open these books.",
    }


class _Caller:
    def __init__(self, role: str) -> None:
        self.role = role
        self.token = role + "-token"
        self.credential_id = role + "-secret"

    def me(self) -> dict:
        return {"id": self.role, "username": self.role, "role": self.role, "is_automation": False}

    def read_transactions(self, params: dict) -> dict:
        del params
        return _transactions()

    def read_month_summary(self, account_id: int, month: str) -> dict:
        del account_id, month
        return _summary()

    def read_balances(self, params: dict) -> dict:
        del params
        return _balances()

    def privacy_status(self) -> dict:
        return _privacy()


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path, *, owner: bool):
    if owner:
        monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    else:
        monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _FakeEgress)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    loaded = importlib.reload(server)
    role = "owner" if owner else "editor"
    monkeypatch.setattr(loaded, "_agent_client", lambda: _Caller(role))
    return loaded


async def _calls(loaded) -> dict[str, object]:
    async with create_connected_server_and_client_session(loaded.server) as session:
        listed = await session.list_tools()
        schemas = {tool.name: tool.outputSchema for tool in listed.tools}
        found = {}
        for name, arguments in (
            ("read_transactions", {"account_id": 12, "from": "2026-09-01", "to": "2026-09-30"}),
            ("read_month_summary", {"account_id": 12, "month": "2026-09"}),
            ("read_balances", {"as_of": "2026-09-30"}),
            ("privacy_status", {}),
        ):
            result = await session.call_tool(name, arguments)
            found[name] = (schemas[name], result)
        return found


def _body(result) -> dict:
    assert result.isError is False, result.content[0].text
    assert result.structuredContent is not None
    parsed = json.loads(result.content[0].text)
    assert parsed == result.structuredContent
    return result.structuredContent


def test_owner_call_path_matches_the_owner_schema(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    loaded = _server(monkeypatch, tmp_path, owner=True)
    found = anyio.run(_calls, loaded)
    body = _body(found["read_transactions"][1])
    jsonschema.validate(instance=body, schema=found["read_transactions"][0])
    assert body["account_id"] == 12
    assert body["total"] == 6
    assert body["entries"][0]["amount"] == "-84.27"
    assert body["entries"][0]["id"] == 501

    summary = _body(found["read_month_summary"][1])
    jsonschema.validate(instance=summary, schema=found["read_month_summary"][0])
    assert summary["income"] == "2000.00"
    assert summary["spend_by_category"][1]["category"] == "Groceries"

    balances = _body(found["read_balances"][1])
    jsonschema.validate(instance=balances, schema=found["read_balances"][0])
    assert balances["as_of"] == "2026-09-30"
    assert [row["id"] for row in balances["accounts"]] == [11, 12]
    assert balances["accounts"][1]["available"] == "1950.00"

    privacy = _body(found["privacy_status"][1])
    jsonschema.validate(instance=privacy, schema=found["privacy_status"][0])
    assert privacy["public_internet_check"] == "best-effort"
    assert privacy["facts"][0]["statement"] == "You have to sign in."


def test_non_owner_call_path_matches_the_masked_schema(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, owner=False)
    found = anyio.run(_calls, loaded)

    page = _body(found["read_transactions"][1])
    jsonschema.validate(instance=page, schema=found["read_transactions"][0])
    assert "account_id" not in page
    assert page["total"] == "0-10"
    assert page["entries"][0]["payee"].startswith(("Vendor", "Acct", "Person"))
    assert page["entries"][0]["amount"] == "-50-100"
    assert page["entries"][0]["category"] == "Category-1"
    assert page["entries"][0]["memo"] == "masked"
    assert isinstance(page["entries"][0]["id"], str)
    assert "Harbor" not in json.dumps(page)
    assert "84.27" not in json.dumps(page)

    summary = _body(found["read_month_summary"][1])
    jsonschema.validate(instance=summary, schema=found["read_month_summary"][0])
    assert "account_id" not in summary
    assert summary["income"] == "1000-5000"
    assert summary["spend_by_category"][0]["category"].startswith("Category-")
    assert "Groceries" not in json.dumps(summary)
    assert "Household" not in json.dumps(summary)
    assert "2000.00" not in json.dumps(summary)

    balances = _body(found["read_balances"][1])
    jsonschema.validate(instance=balances, schema=found["read_balances"][0])
    assert balances["as_of"] == "2026-09"
    assert "2026-09-30" not in json.dumps(balances)
    assert balances["accounts"][0]["name"].startswith(("Vendor", "Acct", "Person"))
    assert "id" not in balances["accounts"][0]
    assert balances["accounts"][1]["available"] == "1000-5000"
    assert "Checking" not in json.dumps(balances)
    assert "1950.00" not in json.dumps(balances)

    privacy = _body(found["privacy_status"][1])
    jsonschema.validate(instance=privacy, schema=found["privacy_status"][0])
    assert privacy["facts"][0]["statement"] == "masked"
    assert privacy["facts"][0]["status"] == "yes"
    assert privacy["plain_summary"] == "masked"
    assert privacy["public_internet_check"] == "masked"
    assert "sign in" not in json.dumps(privacy).lower()


def _reject(schema: dict, payload: dict) -> None:
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=payload, schema=schema)


def test_masked_schemas_reject_raw_amount_id_and_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, owner=False)
    found = anyio.run(_calls, loaded)

    page = json.loads(json.dumps(_body(found["read_transactions"][1])))
    schema = found["read_transactions"][0]
    tainted = json.loads(json.dumps(page))
    tainted["entries"][0]["amount"] = "-84.27"
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(page))
    tainted["entries"][0]["id"] = 501
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(page))
    tainted["entries"][0]["payee"] = "Harbor Lane Bakery"
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(page))
    tainted["entries"][0]["memo"] = "cake for Jane"
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(page))
    tainted["account_id"] = 12
    _reject(schema, tainted)

    summary = json.loads(json.dumps(_body(found["read_month_summary"][1])))
    schema = found["read_month_summary"][0]
    tainted = json.loads(json.dumps(summary))
    tainted["income"] = "2000.00"
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(summary))
    tainted["account_id"] = 12
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(summary))
    tainted["spend_by_category"][0]["category"] = "Groceries"
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(summary))
    tainted["spend_by_category"][0]["id"] = 501
    _reject(schema, tainted)

    balances = json.loads(json.dumps(_body(found["read_balances"][1])))
    schema = found["read_balances"][0]
    tainted = json.loads(json.dumps(balances))
    tainted["accounts"][0]["available"] = "1950.00"
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(balances))
    tainted["accounts"][0]["id"] = 12
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(balances))
    tainted["accounts"][0]["name"] = "Checking"
    _reject(schema, tainted)

    privacy = json.loads(json.dumps(_body(found["privacy_status"][1])))
    schema = found["privacy_status"][0]
    tainted = json.loads(json.dumps(privacy))
    tainted["plain_summary"] = "The balance is 1950.00 exactly."
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(privacy))
    tainted["id"] = 12
    _reject(schema, tainted)
    tainted = json.loads(json.dumps(privacy))
    tainted["facts"][0]["statement"] = "You have to sign in."
    _reject(schema, tainted)
