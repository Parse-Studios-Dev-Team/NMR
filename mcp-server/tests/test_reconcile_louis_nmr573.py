"""NMR-573: MCP forwards reconcile to the backend and masks the success.

The backend decides the editor, the live credential, and the carve-out.
This process has no backend package, no SECRET_KEY, and no DATABASE_URL.
A masked success is bands, months, and sealed handles. Every refusal is one body.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
from typing import Any

import anyio
import httpx
import jsonschema
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

import privacy_gate
from client import NmrHttpClient
from output_schemas import RECONCILE_STATEMENT_OUTPUT
from tools import reconcile_statement

LOUIS = "louis"
LOUIS_ID = 7
OTHER = "other"
CLOSED = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to reconcile statements.",
}
EXACT = {
    "run_id": 4,
    "account_id": 12,
    "period_start": "2026-10-01",
    "period_end": "2026-10-31",
    "matched_count": 1,
    "opening": {"statement": "1000.00", "ledger": "1000.00", "ok": True},
    "closing": {"statement": "987.50", "ledger": "987.50", "ok": False},
    "unmatched_statement": [
        {
            "handle": "Line-1",
            "date": "2026-10-06",
            "amount": "500.00",
            "payee": "Demo Pay",
            "category": "Groceries",
            "envelope": "Food",
            "memo": "October rent note",
        }
    ],
    "unmatched_ledger": [
        {
            "handle": "Ledger-1",
            "id": 99,
            "entry_id": 99,
            "date": "2026-10-04",
            "amount": "-3.25",
            "payee": "Demo Cafe",
            "status": "cleared",
            "category": "Dining",
            "envelope": "Eat",
        }
    ],
    "statement": "10/06/2026 Demo Pay 500.00",
}
CANARIES = (
    "Demo Pay",
    "Demo Cafe",
    "Groceries",
    "Food",
    "Dining",
    "Eat",
    "October rent note",
    "Line-1",
    "Ledger-1",
    "500.00",
    "987.50",
    "1000.00",
    "-3.25",
    "3.25",
)


class _Agent:
    def __init__(self, username: str, user_id: int, body: object = None) -> None:
        self.username = username
        self.user_id = user_id
        self.credential_id = "not-a-key"
        self.token = "louis-session-token"
        self.body = EXACT if body is None else body
        self.payloads: list[object] = []

    def me(self) -> dict[str, Any]:
        return {"id": self.user_id, "username": self.username, "role": "editor"}

    def reconcile_statement(self, payload: dict) -> object:
        self.payloads.append(payload)
        return self.body


def _bind(agent: _Agent) -> None:
    privacy_gate.bind_client(agent)


def _ints(value: object) -> list[int]:
    found: list[int] = []
    if type(value) is int:
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_ints(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_ints(item))
    return found


def _success(account_id: int) -> dict[str, Any]:
    agent = _Agent(LOUIS, LOUIS_ID)
    _bind(agent)
    payload = {
        "account_id": account_id,
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "opening_balance": "1000.00",
        "closing_balance": "987.50",
        "statement": "10/06/2026 Demo Pay 500.00",
        "username": "louis",
        "cid": OTHER,
        "credential_id": OTHER,
    }
    seen = reconcile_statement(agent, payload)
    assert agent.payloads == [payload]
    assert isinstance(seen, dict)
    return seen


@pytest.fixture(autouse=True)
def _clear_gate():
    privacy_gate.bind_client(None)
    yield
    privacy_gate.bind_client(None)


def test_louis_on_account_11_and_12_receives_the_masked_shape() -> None:
    for account_id in (11, 12):
        seen = _success(account_id)
        assert seen["matched_count"] == "0-5"
        assert seen["unmatched_statement_count"] == "0-5"
        assert seen["unmatched_ledger_count"] == "0-5"
        assert seen["opening_ok"] is True
        assert seen["closing_ok"] is False
        assert seen["opening_statement"] == "1000-5000"
        assert seen["opening_ledger"] == "1000-5000"
        assert seen["closing_statement"] == "500-1000"
        assert seen["closing_ledger"] == "500-1000"
        assert seen["period_start"] == "2026-10"
        assert seen["period_end"] == "2026-10"
        assert _ints(seen) == []
        lines = seen["lines"]
        assert len(lines) == 2
        statement, ledger = lines
        assert statement["side"] == "statement"
        assert statement["amount"] == "500-1000"
        assert statement["date"] == "2026-10"
        assert ledger["side"] == "ledger"
        assert ledger["amount"] == "-0-10"
        assert ledger["date"] == "2026-10"
        assert privacy_gate.looks_like_sealed_handle(statement["handle"])
        assert privacy_gate.looks_like_sealed_handle(ledger["handle"])
        assert statement["handle"] != ledger["handle"]
        blob = json.dumps(seen)
        for canary in CANARIES:
            assert canary not in blob
        assert "category" not in blob
        assert "envelope" not in blob
        assert "payee" not in blob
        assert "memo" not in blob
        assert "2026-10-01" not in blob
        assert "2026-10-06" not in blob
        assert "2026-10-04" not in blob
        assert "2026-10-31" not in blob
        assert "Text-" not in blob
        jsonschema.validate(instance=seen, schema=RECONCILE_STATEMENT_OUTPUT)
        opened = privacy_gate._open_handle(ledger["handle"], kind="ledger")
        assert opened is not None and opened["real_id"] == 99
        assert privacy_gate._open_handle(statement["handle"], kind="ledger") is None
        assert privacy_gate._open_handle(statement["handle"], kind="line") is not None


def test_lowest_count_band_is_0_through_5() -> None:
    body = dict(EXACT)
    body["matched_count"] = 0
    body["unmatched_statement"] = []
    body["unmatched_ledger"] = []
    agent = _Agent(LOUIS, LOUIS_ID, body)
    _bind(agent)
    seen = reconcile_statement(agent, {"account_id": 11})
    assert seen["matched_count"] == "0-5"
    assert seen["unmatched_statement_count"] == "0-5"
    assert seen["unmatched_ledger_count"] == "0-5"
    assert seen["lines"] == []
    body["matched_count"] = 6
    agent = _Agent(LOUIS, LOUIS_ID, body)
    _bind(agent)
    assert reconcile_statement(agent, {"account_id": 12})["matched_count"] == "6-10"


def test_backend_refusals_are_one_body_and_each_one_hits_the_route() -> None:
    agent = _Agent(LOUIS, LOUIS_ID, CLOSED)
    _bind(agent)
    shapes = (
        {"account_id": 13, "statement": "10/06/2026 Demo Pay 500.00"},
        {"account_id": 11, "statement": "secret prose"},
        {"account_id": 12, "username": "louis", "cid": "15"},
        {},
    )
    seen = [reconcile_statement(agent, payload) for payload in shapes]
    assert seen == [CLOSED] * len(shapes)
    assert agent.payloads == list(shapes)
    blob = json.dumps(seen)
    assert "Demo Pay" not in blob
    assert "secret prose" not in blob


def test_second_mask_keeps_the_shape_and_does_not_restore_cents(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)

    class _Identity:
        class EgressBlocked(Exception):
            def __init__(self, kinds: list[str]) -> None:
                self.kinds = kinds

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, runs_root, rows, purpose, keep, cells
            return payload

    monkeypatch.setattr(privacy_gate, "egress", lambda: _Identity)
    seen = _success(12)
    again = privacy_gate.mask_result(seen, "mcp:reconcile_statement")
    assert again == seen
    raw = privacy_gate.mask_result(dict(EXACT), "mcp:reconcile_statement", "12")
    blob = json.dumps(raw)
    for canary in CANARIES:
        assert canary not in blob
    assert "2026-10-06" not in blob
    assert "2026-10-01" not in blob
    assert raw["matched_count"] == "0-5"
    assert raw["lines"][0]["date"] == "2026-10"
    assert _ints(raw) == []
    jsonschema.validate(instance=raw, schema=RECONCILE_STATEMENT_OUTPUT)


UNIFORM = {"status": 503, "code": "PRIVACY_GATE", "detail": "Access denied"}
SECRET_LINE = "Harbor Lane Bakery must not be echoed"


def _valid_masked() -> dict[str, Any]:
    return {
        "period_start": "2026-10",
        "period_end": "2026-10",
        "matched_count": "0-5",
        "unmatched_statement_count": "0-5",
        "unmatched_ledger_count": "0-5",
        "opening_ok": True,
        "closing_ok": False,
        "opening_statement": "1000-5000",
        "opening_ledger": "1000-5000",
        "closing_statement": "500-1000",
        "closing_ledger": "500-1000",
        "lines": [
            {
                "handle": "A" * 100,
                "side": "statement",
                "amount": "500-1000",
                "date": "2026-10",
            }
        ],
    }


@pytest.mark.parametrize(
    "mutate,echoes",
    [
        (lambda body: body.__setitem__("opening_statement", "-84.27"), ("-84.27", SECRET_LINE)),
        (lambda body: body.__setitem__("matched_count", 17), ("17", SECRET_LINE)),
        (lambda body: body["lines"][0].__setitem__("date", "2026-10-06"), ("2026-10-06", SECRET_LINE)),
    ],
)
def test_masked_schema_rejects_exact_count_and_day_without_echo(
    monkeypatch: pytest.MonkeyPatch, tmp_path, mutate, echoes
) -> None:
    """An exact cent, an integer count, or a day-level date is the uniform 503."""
    leaked = _valid_masked()
    leaked["memo"] = SECRET_LINE
    mutate(leaked)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import server

    class _Egress:
        class EgressBlocked(Exception):
            def __init__(self, kinds: list[str]) -> None:
                self.kinds = kinds

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, runs_root, rows, purpose, keep, cells
            return payload

        @staticmethod
        def restore_inbound(scope, arguments, runs_root=None):
            del scope, runs_root
            return arguments

    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    monkeypatch.setattr(privacy_gate, "mask_result", lambda payload, purpose, account="": leaked)
    loaded = importlib.reload(server)

    class _Caller:
        credential_id = "not-a-key"
        token = "louis-session-token"

        def me(self) -> dict[str, Any]:
            return {"id": LOUIS_ID, "username": LOUIS, "role": "editor", "is_automation": False}

        def reconcile_statement(self, payload: dict) -> dict:
            del payload
            return dict(EXACT)

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Caller())

    async def _call():
        async with create_connected_server_and_client_session(loaded.server) as session:
            return await session.call_tool(
                "reconcile_statement",
                {
                    "account_id": 12,
                    "period_start": "2026-10-01",
                    "period_end": "2026-10-31",
                    "opening_balance": "1000.00",
                    "closing_balance": "987.50",
                    "statement": SECRET_LINE,
                },
            )

    result = anyio.run(_call)
    assert result.isError is True
    text = result.content[0].text
    assert json.loads(text) == UNIFORM
    for echo in echoes:
        assert echo not in text
    assert "Output validation error" not in text
    assert "Text-" not in text


def _http(handler) -> NmrHttpClient:
    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport, base_url="http://nmr.test")
    return NmrHttpClient(http=http, token="louis-session-token", credential_id="not-a-key")


def test_route_receives_louis_token_and_a_403_passes_through_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    assert importlib.util.find_spec("sqlalchemy") is None
    assert os.environ.get("SECRET_KEY") is None
    assert os.environ.get("DATABASE_URL") is None
    posted: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append(request)
        return httpx.Response(403, json=dict(CLOSED))

    client = _http(handler)
    payload = {"account_id": 11, "statement": "Demo Pay 500.00"}
    seen = reconcile_statement(client, payload)
    assert seen == CLOSED
    assert len(posted) == 1
    assert posted[0].url.path == "/api/statements/reconcile"
    assert posted[0].headers["authorization"] == "Bearer louis-session-token"
    assert json.loads(posted[0].content) == payload
    assert "Demo Pay" not in json.dumps(seen)


@pytest.mark.parametrize(
    "payload",
    [
        {"account_id": 11, "statement": "Demo Pay 500.00"},
        {"account_id": 12, "statement": "secret prose"},
        {"account_id": 13},
        {},
    ],
)
def test_each_backend_refusal_is_the_same_body(payload: dict) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        leak = dict(CLOSED)
        leak["payee"] = "Demo Pay"
        leak["amount"] = "500.00"
        return httpx.Response(403, json=leak)

    seen = reconcile_statement(_http(handler), payload)
    assert seen == CLOSED
    assert "Demo Pay" not in json.dumps(seen)
    assert "500.00" not in json.dumps(seen)


def test_masked_success_from_the_route_has_no_cents_or_payees() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer louis-session-token"
        if request.url.path == "/api/auth/me":
            return httpx.Response(
                200,
                json={"id": LOUIS_ID, "username": LOUIS, "role": "editor", "is_automation": False},
            )
        assert request.url.path == "/api/statements/reconcile"
        return httpx.Response(200, json=dict(EXACT))

    client = _http(handler)
    privacy_gate.bind_client(client)
    try:
        seen = reconcile_statement(client, {"account_id": 12, "statement": "Demo Pay 500.00"})
    finally:
        privacy_gate.bind_client(None)
    assert seen["matched_count"] == "0-5"
    assert seen["period_start"] == "2026-10"
    assert seen["period_end"] == "2026-10"
    assert seen["opening_statement"] == "1000-5000"
    assert privacy_gate.looks_like_sealed_handle(seen["lines"][0]["handle"])
    blob = json.dumps(seen)
    for canary in CANARIES:
        assert canary not in blob
    assert "payee" not in blob
    jsonschema.validate(instance=seen, schema=RECONCILE_STATEMENT_OUTPUT)


def test_other_backend_errors_pass_through_unchanged() -> None:
    detail = {"detail": "period_end is not a date"}

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(422, json=detail)

    with pytest.raises(httpx.HTTPStatusError) as raised:
        reconcile_statement(_http(handler), {"account_id": 11, "period_end": "nope"})
    assert "period_end is not a date" in str(raised.value)
    assert "Use the NMR app to reconcile statements." not in str(raised.value)
