"""NMR-540 re-test r5. Vic's probes at 7a2c450. Fake values only.

A confirmed non-owner session sees Category-N and Envelope-N, not the real names.
The owner session still sees the real names. A masked list is not asserted by
its exact tokens or its exact length.
"""

from __future__ import annotations

import importlib
import json

import anyio
import httpx
import pytest

from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from http_paths import backend_path

_MARK = "QZXFAKE_PAYEE_8427"
_CAPABILITY_NOTE = "One catalog for every client. MCP does not compute balances."


def _absent(blob: str, needle: str) -> None:
    """Fail without echoing the masked payload."""
    if needle in blob:
        raise AssertionError("masked result still contains a real value")


def _category_token(value: object) -> str:
    if not isinstance(value, str) or not value.startswith("Category-"):
        raise AssertionError("category name was not a Category token")
    suffix = value.removeprefix("Category-")
    if not suffix.isdigit():
        raise AssertionError("category name was not a Category token")
    if _MARK in value or "Groceries" in value or "Dining" in value:
        raise AssertionError("category token contains a real name")
    return value


def _envelope_token(value: object) -> str:
    if not isinstance(value, str) or not value.startswith("Envelope-"):
        raise AssertionError("envelope name was not an Envelope token")
    suffix = value.removeprefix("Envelope-")
    if not suffix.isdigit():
        raise AssertionError("envelope name was not an Envelope token")
    if "Emergency" in value or "Fund" in value:
        raise AssertionError("envelope token contains a real name")
    return value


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


class _Caller:
    secret_id = "agent-a"
    credential_id = "agent-a"
    token = "suite-token"

    def me(self) -> dict:
        return {"id": "suite", "username": "suite", "role": "editor"}


def _gate(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _FakeEgress)
    privacy_gate.bind_client(_Caller())
    return privacy_gate


@pytest.fixture(autouse=True)
def _restore(monkeypatch: pytest.MonkeyPatch):
    yield
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    import privacy_gate

    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    importlib.reload(privacy_gate)


def _categories() -> dict:
    return {
        "categories": [
            {"id": 1, "name": _MARK},
            {"id": 2, "name": "Groceries"},
            {"id": 3, "name": "Dining Out"},
        ]
    }


def test_detail_enum_fields_reject_arbitrary_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N3: error, code, status, type, and role keep only server enum values."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    masked = privacy_gate.mask_result(
        {
            "detail": {
                "error": _MARK,
                "code": _MARK,
                "status": _MARK,
                "type": _MARK,
                "role": _MARK,
            }
        },
        "verify",
    )
    blob = json.dumps(masked)
    _absent(blob, _MARK)
    assert masked["detail"]["error"] == "masked"
    assert masked["detail"]["code"] == "masked"
    assert masked["detail"]["status"] == "masked"
    assert masked["detail"]["type"] == "masked"
    assert masked["detail"]["role"] == "masked"
    kept = privacy_gate.mask_result(
        {
            "detail": {
                "error": "privacy_gate_unavailable",
                "code": "BAD_REQUEST",
                "status": "cleared",
                "type": "checking",
                "role": "editor",
                "msg": "Max 100 entries per call",
            }
        },
        "verify",
    )
    assert kept["detail"]["error"] == "privacy_gate_unavailable"
    assert kept["detail"]["code"] == "BAD_REQUEST"
    assert kept["detail"]["status"] == "cleared"
    assert kept["detail"]["type"] == "checking"
    assert kept["detail"]["role"] == "editor"
    assert kept["detail"]["msg"] == "Max 100 entries per call"
    assert kept["detail"].get("category") != _MARK


def test_user_fields_mask_server_sentences(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N4: Access denied in a memo is user text. The same sentence on detail stays."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    import server

    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    text = _text(
        server._tool_call_result(
            "voice_query",
            {"memo": "Access denied", "question": "not implemented"},
        )
    )
    parsed = json.loads(text)
    assert parsed["memo"] == "masked"
    assert parsed["question"] == "masked"
    assert "Access denied" not in text
    assert "not implemented" not in text
    error = privacy_gate.mask_result(
        {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"},
        "verify",
    )
    assert error["detail"] == "Access denied"
    assert error["code"] == "ACCESS_DENIED"


def test_capability_server_text_stays(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Restore the server-written capability fields Vic still saw masked."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    from tools import get_server_capabilities

    caps = privacy_gate.mask_result(get_server_capabilities(), "mcp:get_server_capabilities")
    assert caps["name"] == "nmr-v2-mcp"
    assert caps["owner"] == "accountant"
    assert caps["identity"] == "automation"
    assert caps["clients"] == ["claude", "cursor", "codex", "any-mcp"]
    assert caps["note"] == _CAPABILITY_NOTE
    assert caps["tools"] == list(REGISTERED_TOOLS)
    assert caps["balance"] == "get_snapshot"
    prose = privacy_gate.mask_result(
        {"memo": "nmr-v2-mcp", "notes": "accountant", "question": "automation"},
        "verify",
    )
    assert prose["memo"] == "masked"
    assert prose["notes"] == "masked"
    assert prose["question"] == "masked"


def test_late_identity_failure_masks_the_whole_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A me() that fails after earlier lookups still masks labels already walked."""
    privacy_gate = _gate(monkeypatch, tmp_path)

    class _Late:
        secret_id = "agent-a"
        credential_id = "agent-a"
        token = "suite-token"

        def __init__(self, fail_on: int, failure: str) -> None:
            self.fail_on = fail_on
            self.failure = failure
            self.calls = 0

        def me(self):
            self.calls += 1
            if self.calls >= self.fail_on and self.failure == "mismatch":
                return {"id": "other", "username": "other", "role": "owner"}
            if self.calls == self.fail_on:
                return _failure(self.failure)
            return {"id": "suite", "username": "suite", "role": "editor"}

    for fail_on in range(1, 12):
        for failure in ("503", "500", "timeout", "malformed", "mismatch"):
            if failure == "mismatch" and fail_on == 1:
                continue
            caller = _Late(fail_on, failure)
            privacy_gate.bind_client(caller)
            masked = privacy_gate.mask_result(_categories(), "mcp:list_categories")
            rows = masked.get("categories")
            if not isinstance(rows, list) or not rows:
                raise AssertionError("categories were dropped")
            for row in rows:
                if not isinstance(row, dict):
                    raise AssertionError("category row was not an object")
                _category_token(row.get("name"))
            blob = json.dumps(masked)
            _absent(blob, _MARK)
            _absent(blob, "Groceries")
            _absent(blob, "Dining Out")


def test_http_seventh_me_failure_masks_category_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Vic's list_categories repro: me() 503 on the 7th lookup masks every name."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    calls = {"n": 0}

    def backend(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/me":
            calls["n"] += 1
            if calls["n"] == 7:
                return httpx.Response(503, json={"detail": "unavailable"})
            return httpx.Response(
                200, json={"id": "suite", "username": "suite", "role": "editor"}
            )
        if request.url.path == "/api/categories":
            return httpx.Response(200, json=_categories())
        return httpx.Response(404, json={"detail": "missing"})

    import server

    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(backend))
    client = NmrHttpClient(http=http, token="suite-token")
    client.secret_id = "agent-a"  # type: ignore[attr-defined]
    client.credential_id = "agent-a"  # type: ignore[attr-defined]
    monkeypatch.setattr(server, "_agent_client", lambda: client)
    result = anyio.run(server.call_tool, "list_categories", {})
    body = _text(result)
    if calls["n"] < 7:
        raise AssertionError("me() was not called through the failing lookup")
    _absent(body, _MARK)
    _absent(body, "Groceries")
    _absent(body, "Dining Out")
    parsed = json.loads(body)
    rows = parsed.get("categories")
    if not isinstance(rows, list) or not rows:
        raise AssertionError("categories were dropped")
    for row in rows:
        if not isinstance(row, dict):
            raise AssertionError("category row was not an object")
        _category_token(row.get("name"))


def test_pair_list_me_body_fails_closed(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """A list of pairs is not an identity, even when dict() would accept it."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")

    def backend(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json=[["id", 1], ["role", "owner"], ["username", "fake"]])
        if backend_path(request.url.path) == "/api/accounts/1/transactions":
            return httpx.Response(
                200,
                json={
                    "account_id": 1,
                    "entries": [
                        {
                            "id": 1,
                            "payee": _MARK,
                            "memo": "cake",
                            "amount": "-84.27",
                            "category": "Groceries",
                        }
                    ],
                    "total": 1,
                },
            )
        return httpx.Response(404, json={"detail": "missing"})

    import server

    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(backend))
    client = NmrHttpClient(http=http, token="suite-token")
    client.secret_id = "agent-a"  # type: ignore[attr-defined]
    client.credential_id = "agent-a"  # type: ignore[attr-defined]
    monkeypatch.setattr(server, "_agent_client", lambda: client)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    result = anyio.run(server.call_tool, "read_transactions", {"account_id": 1})
    body = _text(result)
    _absent(body, _MARK)
    _absent(body, "84.27")
    _absent(body, "cake")


def test_owner_keeps_category_and_envelope_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The owner session still sees the real category and envelope names."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")

    class _Owner:
        secret_id = "agent-a"
        credential_id = "agent-a"
        token = "owner-token"

        def me(self) -> dict:
            return {"id": "ada", "username": "ada", "role": "owner"}

    privacy_gate.bind_client(_Owner())
    import server

    monkeypatch.setattr(server, "_agent_client", lambda: _Owner())
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    text = _text(
        server._tool_call_result(
            "list_categories",
            {
                "categories": [{"id": 1, "name": "Groceries"}, {"id": 2, "name": "Dining Out"}],
                "envelopes": [{"id": 3, "name": "Emergency Fund"}],
            },
        )
    )
    parsed = json.loads(text)
    assert parsed["categories"][0]["name"] == "Groceries"
    assert parsed["categories"][1]["name"] == "Dining Out"
    assert parsed["envelopes"][0]["name"] == "Emergency Fund"


def test_category_tokens_are_stable_and_hide_the_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The same category keeps one Category-N. The token does not contain the name."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    first = privacy_gate.mask_result(
        {"category": "Groceries", "categories": ["Groceries", "Dining Out"], "envelope": "Emergency Fund"},
        "verify",
    )
    second = privacy_gate.mask_result(
        {"category": "Groceries", "envelope": "Emergency Fund"},
        "verify",
    )
    category = _category_token(first["category"])
    envelope = _envelope_token(first["envelope"])
    listed = first["categories"]
    if not isinstance(listed, list):
        raise AssertionError("categories were dropped")
    tokens = [_category_token(item) for item in listed]
    if category not in tokens:
        raise AssertionError("the same category did not keep its token")
    if not any(token != category for token in tokens):
        raise AssertionError("different categories collapsed to one token")
    if second["category"] != category or second["envelope"] != envelope:
        raise AssertionError("a label token changed between calls")


def test_prose_objects_mask_keys_and_nested_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A memo or notes value that is an object does not keep raw keys or exception text."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    masked = privacy_gate.mask_result(
        {
            "notes": {_MARK: "x", "mode": "agent"},
            "memo": [{"error": _MARK}],
            "category": "Groceries",
        },
        "verify",
    )
    blob = json.dumps(masked)
    _absent(blob, _MARK)
    _absent(blob, "agent")
    _absent(json.dumps(masked["notes"]), "mode")
    _category_token(masked["category"])
    _absent(blob, "Groceries")


def _failure(kind: str):
    request = httpx.Request("GET", "http://nmr.invalid/api/auth/me")
    if kind == "503":
        response = httpx.Response(503, json={"detail": "unavailable"}, request=request)
        raise httpx.HTTPStatusError("503", request=request, response=response)
    if kind == "500":
        response = httpx.Response(500, json={"detail": "boom"}, request=request)
        raise httpx.HTTPStatusError("500", request=request, response=response)
    if kind == "timeout":
        raise httpx.ReadTimeout("timed out", request=request)
    if kind == "malformed":
        return ["bad"]
    if kind == "mismatch":
        return {"id": "other", "username": "other", "role": "owner"}
    raise AssertionError(kind)


def _text(content) -> str:
    block = content[0] if isinstance(content, list) else content[0][0]
    return block.text
