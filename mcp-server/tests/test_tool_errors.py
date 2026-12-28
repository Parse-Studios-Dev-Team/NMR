"""Every MCP tool error is {status, code, detail} with a stable code."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from client import NmrHttpClient, api_error_payload
from tools import ask_owner, create_category_rule, delete_transaction, stop_scheduled


def _response(status_code: int, body: Any, *, content_type: str = "application/json") -> httpx.Response:
    if isinstance(body, str):
        content = body.encode()
    else:
        content = json.dumps(body).encode()
    return httpx.Response(
        status_code,
        content=content,
        headers={"content-type": content_type},
        request=httpx.Request("GET", "http://nmr.test/x"),
    )


class _Http:
    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    def get(self, *args: Any, **kwargs: Any) -> httpx.Response:
        del args, kwargs
        return self._response

    def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
        del args, kwargs
        return self._response


def _client(response: httpx.Response) -> NmrHttpClient:
    return NmrHttpClient(http=_Http(response), token="fake-token")


def test_max_entries_error_has_stable_code() -> None:
    response = _response(400, {"detail": "Max 100 entries per call"})
    client = _client(response)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        client.add_transactions({})
    assert json.loads(str(caught.value)) == {
        "status": 400,
        "code": "MAX_ENTRIES",
        "detail": "Max 100 entries per call",
    }
    assert api_error_payload(response)["code"] == "MAX_ENTRIES"


def test_plain_text_unavailable_has_stable_code() -> None:
    response = _response(503, "upstream unavailable", content_type="text/plain")
    client = _client(response)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        client.suggest_category({"payee": "Fake Shop", "amount": "-1.00"})
    assert json.loads(str(caught.value)) == {
        "status": 503,
        "code": "UNAVAILABLE",
        "detail": "upstream unavailable",
    }


@pytest.mark.parametrize("status_code", [403, 404])
def test_get_transaction_denied_is_one_shape(status_code: int) -> None:
    client = _client(_response(status_code, {"detail": "nope"}))
    assert client.get_transaction(9) == {
        "status": status_code,
        "code": "ACCESS_DENIED",
        "detail": "Access denied",
    }


@pytest.mark.parametrize("status_code", [403, 404])
def test_read_transactions_denied_is_one_shape(status_code: int) -> None:
    client = _client(_response(status_code, {"detail": "nope"}))
    assert client.read_transactions({"account_id": 9}) == {
        "status": status_code,
        "code": "ACCESS_DENIED",
        "detail": "Access denied",
    }


def test_global_category_rule_error_is_one_shape() -> None:
    body = create_category_rule(object(), {"is_global": True, "match_text": "FAKE", "category": "Dining"})
    assert body == {
        "status": 400,
        "code": "GLOBAL_RULES_HTTP_ONLY",
        "detail": "global rules are an admin HTTP action; this tool requires account_id",
    }


def test_category_rule_without_account_id_is_one_shape() -> None:
    body = create_category_rule(object(), {"match_text": "FAKE COFFEE", "category": "Dining"})
    assert body == {
        "status": 400,
        "code": "ACCOUNT_ID_REQUIRED",
        "detail": "account_id is required. This tool does not apply a rule to every account.",
    }
    assert "error" not in body


def test_delete_without_confirm_is_one_shape() -> None:
    body = delete_transaction(object(), {"id": 1})
    assert body == {
        "status": 400,
        "code": "CONFIRM_REQUIRED",
        "detail": "confirm: true is required. Ask the user before deleting.",
    }


def test_stop_scheduled_without_confirm_is_one_shape() -> None:
    body = stop_scheduled(object(), {"id": 1})
    assert body == {
        "status": 400,
        "code": "CONFIRM_REQUIRED",
        "detail": "confirm: true is required. Ask the user before stopping future planned rows.",
    }


@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.read_month_summary(9, "2026-08"),
        lambda client: client.read_balances({"account_id": 9}),
        lambda client: client.list_transactions({"account_id": 9}),
        lambda client: client.owner_questions(9),
    ],
)
def test_other_denied_reads_use_the_same_shape(call) -> None:
    body = call(_client(_response(403, {"detail": "nope"})))
    assert body == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
    assert set(body) == {"status", "code", "detail"}


def test_close_month_conflict_is_one_shape() -> None:
    client = _client(_response(409, {"detail": "cannot close a future budget month"}))
    assert client.close_month({"account_id": 1, "month": "2026-10"}) == {
        "status": 409,
        "code": "MONTH_CLOSE_REFUSED",
        "detail": "cannot close a future budget month",
    }


def test_apply_rules_http_error_drops_the_error_key() -> None:
    client = _client(_response(400, {"detail": "Account not found"}))
    body = client.apply_rules({"account_id": 1})
    assert body == {"status": 400, "code": "BAD_REQUEST", "detail": "Account not found"}
    assert "error" not in body


def test_ask_owner_missing_account_is_one_shape() -> None:
    assert ask_owner(object(), {}) == {
        "status": 400,
        "code": "BAD_ARGUMENTS",
        "detail": "account_id is required",
    }


def test_unknown_tool_is_one_shape(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    import privacy_gate

    class _Blocked(Exception):
        def __init__(self, kinds: list[str]) -> None:
            self.kinds = kinds

    class _Egress:
        EgressBlocked = _Blocked

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, runs_root, rows, purpose, keep, cells
            return payload

    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path))
    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress)
    import server

    with pytest.raises(server._ToolCallError) as caught:
        server._call_tool("not-a-real-tool", {})
    assert json.loads(str(caught.value)) == {
        "status": 501,
        "code": "NOT_IMPLEMENTED",
        "detail": "not implemented",
    }
