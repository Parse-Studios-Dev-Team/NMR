"""NMR-580: delete_transaction calls the backend and masks what the agent sees.

This file does not import the backend, and it does not read SECRET_KEY or
DATABASE_URL. A fake HTTP client stands in for the API.
"""

from __future__ import annotations

import json
import sys

import httpx
import pytest

import privacy_gate
import server
from client import NmrHttpClient
from http_paths import backend_path
from test_privacy_gate_partition_nmr539 import _PartitionEgress, _text
from tools import delete_transaction

_PAYEE = "QZXFAKEPAYEE"
_AMOUNT = "-42.18"
_TOTAL = "1000.00"
_LINKED = "7.00"
_UNIFORM = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}


def _absent(blob: str, needle: str) -> None:
    if needle in blob:
        raise AssertionError("agent payload still contains a backend value")


class _Hits:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def add(self, request: httpx.Request) -> None:
        self.calls.append((request.method, request.url.path, request.headers.get("authorization", "")))


def _client(hits: _Hits, *, status: int, body: dict) -> NmrHttpClient:
    def handler(request: httpx.Request) -> httpx.Response:
        hits.add(request)
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json={"id": "louis", "username": "louis", "role": "editor"})
        if request.method == "DELETE" and request.url.path == "/api/ledger/501":
            assert request.url.params.get("confirm") == "true"
            return httpx.Response(status, json=body)
        return httpx.Response(404, json={"detail": "missing"})

    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(handler))
    client = NmrHttpClient(http=http, token="louis-own-token")
    client.secret_id = "agent-louis"  # type: ignore[attr-defined]
    client.credential_id = "agent-louis"  # type: ignore[attr-defined]
    return client


def _invoke(name: str, arguments: dict) -> tuple[str, str]:
    import anyio

    try:
        result = anyio.run(server.call_tool, name, arguments)
    except server._ToolCallError as exc:
        return "error", str(exc)
    return "ok", _text(result)


@pytest.fixture(autouse=True)
def _no_backend_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    assert "app" not in sys.modules
    assert "sqlalchemy" not in sys.modules


def _arm(monkeypatch: pytest.MonkeyPatch, tmp_path, client: NmrHttpClient) -> None:
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_PRIVACY_SCOPE", "louis")
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _PartitionEgress())
    privacy_gate.bind_client(client)
    monkeypatch.setattr(server, "_agent_client", lambda: client)


def test_delete_success_is_masked_before_the_agent_sees_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    hits = _Hits()
    client = _client(
        hits,
        status=200,
        body={
            "entry": None,
            "deleted_linked": {
                "id": 777,
                "account_id": 13,
                "payee": _PAYEE,
                "amount": _LINKED,
                "account_name": "Joint Cash",
            },
            "snapshot": {
                "available": _AMOUNT,
                "projected": _AMOUNT,
                "ending_balance": _TOTAL,
                "as_of": "2026-11-23",
            },
        },
    )
    _arm(monkeypatch, tmp_path, client)
    handle = privacy_gate._mint_handle(
        {"payee": "Vendor", "amount": "-0-10"},
        kind="ledger",
        real_id=501,
    )
    kind, body = _invoke("delete_transaction", {"id": handle, "confirm": True})
    assert kind == "ok", body
    assert hits.calls
    assert any(item[0] == "DELETE" and item[1] == "/api/ledger/501" for item in hits.calls), hits.calls
    delete_call = next(item for item in hits.calls if item[0] == "DELETE")
    assert delete_call[2] == "Bearer louis-own-token"
    _absent(body, _PAYEE)
    _absent(body, _AMOUNT)
    _absent(body, _TOTAL)
    _absent(body, _LINKED)
    _absent(body, "777")
    _absent(body, "Joint Cash")
    parsed = json.loads(body)
    assert "2026-11" in json.dumps(parsed)
    assert "2026-11-23" not in json.dumps(parsed)
    blob = json.dumps(parsed)
    assert "-0-10" in blob or "-10-50" in blob or "0-10" in blob


def test_delete_refusal_reaches_the_agent_as_the_uniform_403(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    hits = _Hits()
    client = _client(
        hits,
        status=403,
        body={"status": 403, "code": "ACCESS_DENIED", "detail": f"{_PAYEE} {_AMOUNT} account 13"},
    )
    _arm(monkeypatch, tmp_path, client)
    handle = privacy_gate._mint_handle(
        {"payee": "Vendor", "amount": "-0-10"},
        kind="ledger",
        real_id=501,
    )
    kind, body = _invoke("delete_transaction", {"id": handle, "confirm": True})
    assert kind == "error", body
    assert json.loads(body) == _UNIFORM
    _absent(body, _PAYEE)
    _absent(body, _AMOUNT)
    assert any(item[0] == "DELETE" and item[1] == "/api/ledger/501" for item in hits.calls), hits.calls
    delete_call = next(item for item in hits.calls if item[0] == "DELETE")
    assert delete_call[2] == "Bearer louis-own-token"


def test_deleting_slot_n_removes_row_n_not_the_first_row(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N580-1. Each list handle seals that row. The last real slot is not row 0."""
    rows = [
        {"id": 224, "payee": "Shop", "amount": "-1.00"},
        {"id": 300, "payee": "Shop", "amount": "-1.00"},
        {"id": 401, "payee": "Shop", "amount": "-1.00"},
    ]
    deleted: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json={"id": "louis", "username": "louis", "role": "editor"})
        if backend_path(request.url.path) == "/api/accounts/12/transactions":
            return httpx.Response(
                200,
                json={"account_id": 12, "entries": rows, "total": 3, "limit": 50, "offset": 0},
            )
        if request.method == "DELETE" and request.url.path.startswith("/api/ledger/"):
            deleted.append(int(request.url.path.rsplit("/", 1)[-1]))
            return httpx.Response(200, json={"entry": None, "deleted_linked": None, "snapshot": {}})
        if request.method == "GET" and backend_path(request.url.path).startswith("/api/ledger/"):
            entry_id = int(backend_path(request.url.path).rsplit("/", 1)[-1])
            for row in rows:
                if row["id"] == entry_id and entry_id not in deleted:
                    return httpx.Response(200, json=dict(row))
            return httpx.Response(404, json={"detail": "Ledger entry not found"})
        return httpx.Response(404, json={"detail": "missing"})

    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(handler))
    client = NmrHttpClient(http=http, token="louis-own-token")
    client.credential_id = "agent-louis"  # type: ignore[attr-defined]
    _arm(monkeypatch, tmp_path, client)
    kind, body = _invoke("read_transactions", {"account_id": 12})
    assert kind == "ok", body
    page = json.loads(body)
    handles = [row["id"] for row in page["entries"]]
    opened = [privacy_gate.delete_row_id(handle) for handle in handles]
    assert opened[:3] == [224, 300, 401]
    assert all(real is None for real in opened[3:])
    kind, body = _invoke("delete_transaction", {"id": handles[2], "confirm": True})
    assert kind == "ok", body
    assert deleted == [401]
    assert 224 not in deleted


def test_tool_refuses_a_bad_id_before_any_request() -> None:
    """N580-4. The tool's own refusal. The privacy gate is not on this path."""
    hits = _Hits()
    client = _client(hits, status=200, body={})
    body = delete_transaction(client, {"id": "nope", "confirm": True})
    assert body == _UNIFORM
    assert hits.calls == []


def test_gate_refuses_a_bad_delete_id_before_the_tool() -> None:
    """N580-4. The gate's own refusal. The tool function is not called."""
    canned = privacy_gate.masked_row_result(
        "delete_transaction", {"id": "nope", "confirm": True}
    )
    assert canned == _UNIFORM


def test_tool_maps_a_backend_404_to_the_same_403() -> None:
    """N580-4. A foreign id's 404 is rewritten here, not by the privacy gate."""
    hits = _Hits()
    client = _client(hits, status=404, body={"detail": "Ledger entry not found"})
    with pytest.raises(httpx.HTTPStatusError) as caught:
        delete_transaction(client, {"id": 501, "confirm": True})
    assert json.loads(str(caught.value)) == _UNIFORM
    assert caught.value.response.status_code == 404
    assert any(item[0] == "DELETE" and item[1] == "/api/ledger/501" for item in hits.calls)
