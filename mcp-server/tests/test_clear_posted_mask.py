"""MCP clear_posted stays closed. Masked lists stay the dev window."""

from __future__ import annotations

import json

import pytest

import privacy_gate
from tools import clear_posted, list_transactions, present_clear_posted


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _FakeEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload


class _BodyClient:
    def __init__(self, body: object) -> None:
        self.body = body

    def clear_posted(self, payload: dict) -> object:
        del payload
        return self.body


def test_non_dict_body_is_a_closed_shell() -> None:
    shell = {"account_id": None, "results": []}
    assert clear_posted(_BodyClient(["not", "a", "dict"]), {"account_id": 11, "items": []}) == shell
    assert clear_posted(_BodyClient("nope"), {"account_id": 11, "items": []}) == shell
    assert clear_posted(_BodyClient({"account_id": 11}), [1, 2, 3]) == shell


def test_error_shaped_dict_does_not_pass_detail() -> None:
    seen = present_clear_posted(
        {
            "status": 400,
            "code": "BAD_ARGUMENTS",
            "detail": "Demo Market -18.40 was not found",
            "payee": "Demo Market",
        }
    )
    blob = json.dumps(seen)
    assert "Demo Market" not in blob
    assert "-18.40" not in blob
    assert "detail" not in seen
    assert seen["code"] == "BAD_ARGUMENTS"
    assert seen["status"] == 400


def test_status_without_amount_is_not_returned_raw() -> None:
    seen = present_clear_posted(
        {
            "account_id": 11,
            "results": [
                {"status": "-18.40", "code": "cleared", "date": "2026-09-02"},
                {"status": "posted", "code": "pending"},
            ],
        }
    )
    blob = json.dumps(seen)
    assert "-18.40" not in blob
    assert "posted" not in blob


def test_alias_row_ids_are_dropped_not_banded(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.setattr(privacy_gate, "egress", lambda: _FakeEgress)
    privacy_gate.bind_client(type("Me", (), {
        "me": lambda self: {"id": 1, "username": "louis", "role": "editor"},
        "token": "louis-token",
    })())
    raw = {
        "account_id": 11,
        "results": [
            {
                "code": "cleared",
                "entryId": 42,
                "ledger_entry_id": 99,
                "row_id": 7,
                "amount": "-2.50",
            }
        ],
    }
    try:
        seen = privacy_gate.mask_result(raw, "mcp:clear_posted")
    finally:
        privacy_gate.bind_client(None)

    def _forbidden(obj: object) -> bool:
        if isinstance(obj, dict):
            if any(key in {"entryId", "ledger_entry_id", "row_id", "entry_id"} for key in obj):
                return True
            return any(_forbidden(value) for value in obj.values())
        if isinstance(obj, list):
            return any(_forbidden(item) for item in obj)
        return obj in {42, 99, 7, "10-50", "42", "99"}

    assert _forbidden(seen) is False
    assert _forbidden(present_clear_posted(raw)) is False


def test_http_error_is_a_closed_reason_without_detail() -> None:
    import httpx

    request = httpx.Request("POST", "http://nmr.test/api/ledger/clear-posted")
    response = httpx.Response(
        422,
        json={"detail": "too many items Demo Market -18.40"},
        request=request,
    )

    class _Raises:
        def clear_posted(self, payload: dict) -> dict:
            del payload
            raise httpx.HTTPStatusError("nope", request=request, response=response)

    seen = clear_posted(_Raises(), {"account_id": 12, "items": []})
    assert seen == {"status": 422, "code": "too_many_items"}
    assert "detail" not in seen
    assert "Demo Market" not in json.dumps(seen)

    denied = present_clear_posted(
        {"status": 403, "code": "ACCESS_DENIED", "detail": "Use the NMR app to clear posted lines."}
    )
    assert denied == {"status": 403, "code": "access_denied"}
    assert "detail" not in denied


def test_masked_list_page_matches_the_dev_window(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.setattr(privacy_gate, "egress", lambda: _FakeEgress)
    privacy_gate.bind_client(type("Me", (), {
        "me": lambda self: {"id": 1, "username": "louis", "role": "editor"},
        "token": "louis-token",
    })())
    raw = {
        "entries": [
            {"id": 7, "payee": "Demo Market", "amount": "-18.40", "occurred_on": "2026-09-02"}
        ]
    }
    try:
        seen = privacy_gate.mask_result(raw, "mcp:list_transactions")
    finally:
        privacy_gate.bind_client(None)
    assert len(seen["entries"]) == 10
    assert all(row["id"] != 7 for row in seen["entries"])


def test_unbound_list_transactions_is_the_http_list() -> None:
    seen = {"entries": [{"id": 3, "payee": "Wawa"}], "limit": 50}

    class _Http:
        def list_transactions(self, params: dict) -> dict:
            assert params == {"account_id": 12, "payee": "Wawa"}
            return seen

    assert list_transactions(_Http(), {"account_id": 12, "payee": "Wawa"}) == seen
