"""NMR-588: Louis can match, skip, and unskip through MCP without seeing the books.

The tool opens sealed handles and posts integer ids to HTTP. The body he gets
back is a verdict. Amounts, payees, dates, and raw ids stay on the server.
"""

from __future__ import annotations

import json
import sys

import httpx
import pytest

import privacy_gate
import server
from client import NmrHttpClient
from tools import (
    match_scheduled_occurrence,
    skip_scheduled_occurrence,
    unmatch_scheduled_occurrence,
    unskip_scheduled_occurrence,
)
from test_privacy_gate_partition_nmr539 import _PartitionEgress, _text

PAYEE = "Demo Payroll"
BANK_PAYEE = "DEMO PAYROLL CREDIT"
AMOUNT = "1250.00"
PLANNED = "1000.00"
WHEN = "2026-11-26"
_FORBIDDEN_STRINGS = frozenset({PAYEE, BANK_PAYEE, AMOUNT, PLANNED, WHEN, "17276", "80", "11", "12"})
_FORBIDDEN_INTS = frozenset({17276, 80, 11, 12})


def _absent(blob: str) -> None:
    """Fail when a backend value is its own token. Short ids must not be substrings.

    A sealed handle can contain the digits 11 or 80. That is not a leaked id.
    """
    parsed = json.loads(blob)

    def walk(value: object) -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, int):
            if value in _FORBIDDEN_INTS:
                raise AssertionError("agent payload still contains a backend value")
            return
        if isinstance(value, str):
            if value in _FORBIDDEN_STRINGS:
                raise AssertionError("agent payload still contains a backend value")
            return
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
            return
        if isinstance(value, list):
            for item in value:
                walk(item)

    walk(parsed)


class _Hits:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, bytes]] = []

    def add(self, request: httpx.Request) -> None:
        self.calls.append((request.method, request.url.path, request.content))


def _client(hits: _Hits, *, status: int = 200, body: dict | None = None) -> NmrHttpClient:
    payload = {
        "verdict": "matched",
        "entry_id": 17276,
        "bank_entry_id": 80,
        "scheduled_id": 11,
        "account_id": 12,
        "occurred_on": WHEN,
        "status": "cleared",
        "amount": AMOUNT,
        "payee": PAYEE,
        "snapshot": {"available": AMOUNT, "projected": PLANNED},
    }
    if body is not None:
        payload = body

    def handler(request: httpx.Request) -> httpx.Response:
        hits.add(request)
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json={"id": 7, "username": "louis", "role": "editor"})
        if request.method == "POST" and request.url.path.startswith("/api/scheduled/occurrences/"):
            answered = dict(payload)
            if request.url.path.endswith("/skip"):
                answered["verdict"] = "skipped"
            elif request.url.path.endswith("/unskip"):
                answered["verdict"] = "unskipped"
            return httpx.Response(status, json=answered)
        return httpx.Response(404, json={"detail": PAYEE})

    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(handler))
    client = NmrHttpClient(http=http, token="louis-own-token", credential_id="agent-louis")
    return client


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


def _invoke(name: str, arguments: dict) -> tuple[str, str]:
    import anyio

    try:
        result = anyio.run(server.call_tool, name, arguments)
    except server._ToolCallError as exc:
        return "error", str(exc)
    return "ok", _text(result)


def _handle(real_id: int) -> str:
    return privacy_gate._mint_handle({"payee": "Vendor", "amount": "1000-5000"}, kind="ledger", real_id=real_id)


@pytest.fixture(autouse=True)
def _no_backend_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    assert "app" not in sys.modules
    assert "sqlalchemy" not in sys.modules


def test_masked_match_skip_and_unskip_return_a_verdict_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    hits = _Hits()
    client = _client(hits)
    _arm(monkeypatch, tmp_path, client)
    occurrence = _handle(17276)
    bank = _handle(80)

    kind, body = _invoke(
        "match_scheduled_occurrence",
        {"occurrence_id": occurrence, "bank_entry_id": bank, "confirm": True},
    )
    assert kind == "ok", body
    parsed = json.loads(body)
    assert parsed["verdict"] == "matched"
    assert parsed["occurrence_id"] == occurrence
    assert parsed["bank_entry_id"] == bank
    _absent(body)
    assert not any(isinstance(value, int) for value in parsed.values())
    match = next(item for item in hits.calls if item[1] == "/api/scheduled/occurrences/match")
    sent = json.loads(match[2])
    assert sent == {"entry_id": 17276, "bank_entry_id": 80}

    hits.calls.clear()
    kind, body = _invoke(
        "skip_scheduled_occurrence",
        {"occurrence_id": occurrence, "confirm": True},
    )
    assert kind == "ok", body
    assert json.loads(body)["verdict"] == "skipped"
    _absent(body)
    skip = next(item for item in hits.calls if item[1] == "/api/scheduled/occurrences/skip")
    assert json.loads(skip[2]) == {"entry_id": 17276}

    hits.calls.clear()
    kind, body = _invoke(
        "unskip_scheduled_occurrence",
        {"occurrence_id": occurrence, "confirm": True},
    )
    assert kind == "ok", body
    assert json.loads(body)["verdict"] == "unskipped"
    _absent(body)
    restore = next(item for item in hits.calls if item[1] == "/api/scheduled/occurrences/unskip")
    assert json.loads(restore[2]) == {"entry_id": 17276}


def test_raw_ids_and_missing_confirm_do_not_call_the_backend(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    hits = _Hits()
    client = _client(hits, body={"detail": f"{PAYEE} {AMOUNT}"})
    _arm(monkeypatch, tmp_path, client)

    kind, body = _invoke(
        "match_scheduled_occurrence",
        {"occurrence_id": 17276, "bank_entry_id": 80, "confirm": True},
    )
    assert kind == "error", body
    parsed = json.loads(body)
    assert parsed["status"] == 403
    assert parsed["code"] == "ACCESS_DENIED"
    _absent(body)
    assert not any(path.startswith("/api/scheduled") for _method, path, _raw in hits.calls)

    hits.calls.clear()
    occurrence = _handle(17276)
    kind, body = _invoke(
        "skip_scheduled_occurrence",
        {"occurrence_id": occurrence},
    )
    assert kind == "error", body
    assert json.loads(body)["code"] == "CONFIRM_REQUIRED"
    _absent(body)
    assert not any(path.startswith("/api/scheduled") for _method, path, _raw in hits.calls)


def test_backend_refusal_does_not_forward_its_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    hits = _Hits()
    client = _client(hits, status=409, body={"detail": f"Unreconcile {PAYEE} {AMOUNT} first"})
    _arm(monkeypatch, tmp_path, client)
    kind, body = _invoke(
        "match_scheduled_occurrence",
        {"occurrence_id": _handle(17276), "bank_entry_id": _handle(80), "confirm": True},
    )
    assert kind == "error", body
    parsed = json.loads(body)
    assert parsed["status"] == 409
    assert parsed["code"] == "not_applied"
    _absent(body)
    assert "Unreconcile" not in body


class _Ok:
    status_code = 200

    def __init__(self, verdict: str) -> None:
        self.verdict = verdict

    def json(self) -> dict:
        return {"verdict": self.verdict}


class _LiteralClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def unmatch_scheduled_occurrence(self, entry_id: int) -> _Ok:
        self.calls.append(("unmatch", entry_id))
        return _Ok("unmatched")

    def match_scheduled_occurrence(self, entry_id: int, bank_entry_id: int, *, override: bool = False) -> _Ok:
        self.calls.append(("match", override))
        return _Ok("matched")

    def skip_scheduled_occurrence(self, entry_id: int) -> _Ok:
        self.calls.append(("skip", entry_id))
        return _Ok("skipped")

    def unskip_scheduled_occurrence(self, entry_id: int) -> _Ok:
        self.calls.append(("unskip", entry_id))
        return _Ok("unskipped")


def test_confirm_and_override_accept_only_literal_true(monkeypatch: pytest.MonkeyPatch) -> None:
    """A removed confirm check, or a truthy 1 or "true", would call the backend."""
    monkeypatch.setattr(privacy_gate, "masks_session", lambda *_args, **_kwargs: False)
    client = _LiteralClient()
    truthy = (1, "true", "yes", "True", 1.0, False)
    for confirm in (None, *truthy):
        payload: dict = {"occurrence_id": 4}
        if confirm is not None:
            payload["confirm"] = confirm
        for fn in (
            unmatch_scheduled_occurrence,
            skip_scheduled_occurrence,
            unskip_scheduled_occurrence,
        ):
            body = fn(client, payload)
            assert body.get("code") == "CONFIRM_REQUIRED"
            assert client.calls == []
        match_payload = {"occurrence_id": 4, "bank_entry_id": 5, **payload}
        body = match_scheduled_occurrence(client, match_payload)
        assert body.get("code") == "CONFIRM_REQUIRED"
        assert client.calls == []
        probed = privacy_gate._occurrence_probe("unmatch_scheduled_occurrence", payload)
        assert probed is not None
        assert probed["code"] == "CONFIRM_REQUIRED"

    unmatch_scheduled_occurrence(client, {"occurrence_id": 4, "confirm": True})
    assert client.calls == [("unmatch", 4)]
    client.calls.clear()

    for override in truthy:
        match_scheduled_occurrence(
            client,
            {
                "occurrence_id": 4,
                "bank_entry_id": 5,
                "confirm": True,
                "override": override,
            },
        )
        assert client.calls == [("match", False)]
        client.calls.clear()
    match_scheduled_occurrence(
        client,
        {"occurrence_id": 4, "bank_entry_id": 5, "confirm": True, "override": True},
    )
    assert client.calls == [("match", True)]
