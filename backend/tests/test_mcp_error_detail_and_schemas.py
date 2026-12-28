"""MCP tool errors keep the backend body, and every tool schema is a real object."""

from __future__ import annotations

import json
from typing import Any

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session
from sqlalchemy import text
from sqlalchemy.engine import Engine

import server as mcp_server
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from server import list_tools
from tools import add_transactions, get_server_capabilities

_PARAMETERLESS = {
    "get_auth_status",
    "get_server_capabilities",
    "list_categories",
    "privacy_status",
}

_SIGNED_AMOUNT = "negative = money out, positive = money in"
_POSITIVE_SPLIT = "positive"


def _response(
    status_code: int,
    body: Any,
    *,
    content_type: str,
) -> httpx.Response:
    if isinstance(body, str):
        content = body.encode()
    else:
        content = json.dumps(body).encode()
    return httpx.Response(
        status_code,
        content=content,
        headers={"content-type": content_type},
        request=httpx.Request("POST", "http://nmr.test/api/ledger/batch"),
    )


class _Http:
    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
        del args, kwargs
        return self._response


def _error_payload(exc: httpx.HTTPStatusError) -> dict[str, Any]:
    message = str(exc)
    assert "Client error" not in message
    assert "Server error" not in message
    return json.loads(message)


def test_json_error_body_is_status_and_detail() -> None:
    response = _response(400, {"detail": "Max 100 entries per call"}, content_type="application/json")
    client = NmrHttpClient(http=_Http(response), token="fake-token")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        client.add_transactions({})
    assert _error_payload(caught.value) == {
        "status": 400,
        "code": "MAX_ENTRIES",
        "detail": "Max 100 entries per call",
    }


def test_plain_text_error_body_is_the_detail() -> None:
    response = _response(503, "upstream unavailable", content_type="text/plain")
    client = NmrHttpClient(http=_Http(response), token="fake-token")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        client.suggest_category({"payee": "Fake Shop", "amount": "-1.00"})
    assert _error_payload(caught.value) == {
        "status": 503,
        "code": "UNAVAILABLE",
        "detail": "upstream unavailable",
    }


def test_503_json_detail_passes_through() -> None:
    detail = "RAG unavailable (mandatory); no non-RAG fallback"
    response = _response(503, {"detail": detail}, content_type="application/json")
    client = NmrHttpClient(http=_Http(response), token="fake-token")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        client.suggest_category({"payee": "Fake Shop", "amount": "-1.00"})
    assert _error_payload(caught.value) == {"status": 503, "code": "UNAVAILABLE", "detail": detail}


def test_json_detail_list_is_not_dropped() -> None:
    detail = [{"loc": ["body", "entries"], "msg": "field required"}]
    response = _response(422, {"detail": detail}, content_type="application/json")
    client = NmrHttpClient(http=_Http(response), token="fake-token")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        client.add_transactions({})
    payload = _error_payload(caught.value)
    assert payload["status"] == 422
    assert payload["code"] == "VALIDATION_ERROR"
    assert "field required" in payload["detail"]


def _seed_account(engine: Engine) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Fake Checking', 'checking', true)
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
    return int(account_id)


def _batch(account_id: int, count: int, *, split_amount: str | None = None) -> dict[str, Any]:
    entries = []
    for index in range(count):
        entry: dict[str, Any] = {
            "client_id": f"fake-row-{index}",
            "payee": "Fake Shop",
            "amount": "-1.00",
            "occurred_on": "2026-08-10",
        }
        if split_amount is not None:
            entry["splits"] = [{"category": "Groceries", "amount": split_amount}]
        entries.append(entry)
    return {
        "account_id": account_id,
        "import_key": "fake-batch",
        "default_status": "cleared",
        "entries": entries,
    }


def _admin_mcp(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _agent_mcp(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _ledger_count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())


def test_add_transactions_101_rows_error_contains_max_100_detail(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    before = _ledger_count(db)
    with pytest.raises(httpx.HTTPStatusError) as refused:
        add_transactions(_agent_mcp(client), _batch(account_id, 101))
    assert _error_payload(refused.value) == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before
    with pytest.raises(httpx.HTTPStatusError) as caught:
        add_transactions(_admin_mcp(client), _batch(account_id, 101))
    payload = _error_payload(caught.value)
    assert payload["status"] == 400
    assert payload["code"] == "MAX_ENTRIES"
    assert payload["detail"] == "Max 100 entries per call"
    assert "100" in payload["detail"]
    assert _ledger_count(db) == before


def test_non_positive_split_detail_passes_through(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    before = _ledger_count(db)
    with pytest.raises(httpx.HTTPStatusError) as refused:
        add_transactions(_agent_mcp(client), _batch(account_id, 1, split_amount="0"))
    assert _error_payload(refused.value) == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before
    with pytest.raises(httpx.HTTPStatusError) as caught:
        add_transactions(_admin_mcp(client), _batch(account_id, 1, split_amount="0"))
    payload = _error_payload(caught.value)
    assert payload["status"] == 400
    assert payload["code"] == "SPLIT_AMOUNTS_MUST_BE_POSITIVE"
    assert payload["detail"] == "Split amounts must be positive"
    assert _ledger_count(db) == before


def test_mcp_tool_error_uses_response_body_when_status_line_omits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = httpx.Request("POST", "http://nmr.test/api/ledger/batch")
    response = httpx.Response(
        400,
        json={"detail": "Max 100 entries per call"},
        request=request,
    )

    class _Client:
        def add_transactions(self, payload: dict[str, Any]) -> dict[str, Any]:
            del payload
            raise httpx.HTTPStatusError(
                "Client error '400 Bad Request'",
                request=request,
                response=response,
            )

    monkeypatch.setattr(mcp_server, "_agent_client", lambda: _Client())
    result = anyio.run(_call_add, {"account_id": 1, "import_key": "fake", "entries": []})
    assert result.isError is True
    payload = json.loads(_text(result))
    assert payload == {
        "status": 400,
        "code": "MAX_ENTRIES",
        "detail": "Max 100 entries per call",
    }
    assert "100" in payload["detail"]


def test_mcp_tool_error_passes_503_plain_text(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("POST", "http://nmr.test/api/rag/suggest")
    response = httpx.Response(
        503,
        content=b"RAG unavailable (mandatory); no non-RAG fallback",
        headers={"content-type": "text/plain"},
        request=request,
    )

    class _Client:
        def suggest_category(self, payload: dict[str, Any]) -> dict[str, Any]:
            del payload
            raise httpx.HTTPStatusError(
                "Server error '503 Service Unavailable'",
                request=request,
                response=response,
            )

    monkeypatch.setattr(mcp_server, "_agent_client", lambda: _Client())
    result = anyio.run(_call_suggest, {"payee": "Fake Shop", "amount": "-1.00"})
    assert result.isError is True
    payload = json.loads(_text(result))
    assert payload["status"] == 503
    assert payload["code"] == "UNAVAILABLE"
    assert payload["detail"] == "RAG unavailable (mandatory); no non-RAG fallback"


def test_mcp_101_row_add_transactions_error_contains_100(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_id = _seed_account(db)
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    monkeypatch.setattr(
        mcp_server,
        "_agent_client",
        lambda: NmrHttpClient(http=client, token=token),
    )
    result = anyio.run(_call_add, _batch(account_id, 101))
    assert result.isError is True
    text = _text(result)
    assert "100" in text
    payload = json.loads(text)
    assert payload["status"] == 400
    assert payload["code"] == "MAX_ENTRIES"
    assert payload["detail"] == "Max 100 entries per call"


def test_every_tool_in_list_tools_has_a_non_empty_object_schema() -> None:
    tools = anyio.run(list_tools)
    assert tools
    for tool in tools:
        schema = tool.inputSchema
        assert isinstance(schema, dict) and schema.get("type") == "object", tool.name
        properties = schema.get("properties")
        assert isinstance(properties, dict), tool.name
        if tool.name in _PARAMETERLESS:
            assert schema.get("additionalProperties") is False, tool.name
            assert schema.get("description"), tool.name
            continue
        assert properties, tool.name

    by_name = {tool.name: tool.inputSchema for tool in tools}
    for name in _PARAMETERLESS:
        assert by_name[name]["properties"] == {}
    posted_on = by_name["add_transactions"]["properties"]["entries"]["items"]["properties"]["posted_on"]
    assert posted_on["type"] == ["string", "null"]
    entries = by_name["add_transactions"]["properties"]["entries"]
    assert entries["maxItems"] == 100
    amount = entries["items"]["properties"]["amount"]["description"].lower()
    assert "negative" in amount and "positive" in amount
    split_amount = (
        entries["items"]["properties"]["splits"]["items"]["properties"]["amount"]["description"].lower()
    )
    assert _POSITIVE_SPLIT in split_amount
    assigned = by_name["assign_envelope"]["properties"]["assigned"]["description"].lower()
    assert "assigned" in assigned
    assert "account_id" in by_name["record_statement"]["properties"]
    assert "match_text" in by_name["create_category_rule"]["properties"]
    scheduled_amount = by_name["upsert_scheduled"]["properties"]["amount"]["description"].lower()
    assert _SIGNED_AMOUNT.split(",")[0] in scheduled_amount


def test_capabilities_count_equals_list_tools_count() -> None:
    tools = anyio.run(list_tools)
    caps = get_server_capabilities()
    names = [tool.name for tool in tools]
    assert caps["tools"] == names
    assert caps["registered"] == names
    assert len(caps["tools"]) == len(tools)


def test_read_transactions_schema_includes_total_and_has_more() -> None:
    """Owner pages still declare exact paging fields. A masked page may omit them."""
    tools = anyio.run(list_tools)
    tool = next(item for item in tools if item.name == "read_transactions")
    schema = tool.outputSchema
    assert schema is not None
    owner = next(branch for branch in schema["oneOf"] if "account_id" in branch["required"])
    masked = next(branch for branch in schema["oneOf"] if "account_id" not in branch["properties"])
    assert owner["properties"]["total"]["type"] == "integer"
    assert owner["properties"]["has_more"]["type"] == "boolean"
    assert owner["properties"]["limit"]["type"] == "integer"
    assert owner["properties"]["offset"]["type"] == "integer"
    assert "total" in owner["required"]
    assert "has_more" in owner["required"]
    assert "has_more" not in masked["properties"]
    assert "limit" not in masked["properties"]
    assert "offset" not in masked["properties"]
    assert masked["properties"]["total"]["type"] == "string"
    limit = tool.inputSchema["properties"]["limit"]["description"].lower()
    assert "100" in limit


async def _call_add(payload: dict[str, Any]) -> Any:
    async with create_connected_server_and_client_session(mcp_server.server) as session:
        return await session.call_tool("add_transactions", payload)


async def _call_suggest(payload: dict[str, Any]) -> Any:
    async with create_connected_server_and_client_session(mcp_server.server) as session:
        return await session.call_tool("suggest_category", payload)


async def _call_create_rule(payload: dict[str, Any]) -> Any:
    async with create_connected_server_and_client_session(mcp_server.server) as session:
        return await session.call_tool("create_category_rule", payload)


def test_create_category_rule_without_account_id_is_an_mcp_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_server, "_agent_client", lambda: object())
    result = anyio.run(
        _call_create_rule, {"match_text": "FAKE COFFEE", "category": "Dining"}
    )
    assert result.isError is True
    payload = json.loads(_text(result))
    assert payload == {
        "status": 400,
        "code": "ACCOUNT_ID_REQUIRED",
        "detail": "account_id is required. This tool does not apply a rule to every account.",
    }


def _text(result: Any) -> str:
    assert result.content
    return str(result.content[0].text)
