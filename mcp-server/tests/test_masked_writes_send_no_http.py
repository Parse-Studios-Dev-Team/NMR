"""An owner-agent session sends household writes. Masked sessions keep their guards.

The privacy gate still refuses clear-posted, reconcile, and what-if locally for a
masked caller. An unmasked session signed in as the account owner, including
that owner's agent token, posts the write to the backend.
"""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from client import NmrHttpClient

_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def _token(*, agent: bool) -> str:
    claims = {"sub": "1"}
    if agent:
        claims["agt"] = True
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{payload}.sig"


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            self.calls.append((request.method, request.url.path))
            if request.url.path == "/api/auth/me":
                return httpx.Response(
                    200,
                    json={"id": 1, "username": "ada", "role": "owner", "is_automation": False},
                )
            if request.url.path == "/api/ledger/clear-posted":
                return httpx.Response(
                    403,
                    json={
                        "status": 403,
                        "code": "ACCESS_DENIED",
                        "detail": "Use the NMR app to clear posted lines.",
                    },
                )
            return httpx.Response(200, json={"id": 1, "entries": [], "ok": True, "rule": {"id": 1}})

        return httpx.MockTransport(handler)


def _install(monkeypatch: pytest.MonkeyPatch, token: str) -> _Recorder:
    import server

    recorder = _Recorder()
    monkeypatch.setattr(server, "_agent_client", lambda: _client(recorder, token))
    return recorder


def _client(recorder: _Recorder, token: str) -> NmrHttpClient:
    http = httpx.Client(base_url="http://nmr.invalid", transport=recorder.transport())
    return NmrHttpClient(http=http, token=token)


def test_owner_agent_session_sends_household_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    import server

    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    recorder = _install(monkeypatch, _token(agent=True))
    calls = (
        ("assign_envelope", {"account_id": 1, "month": "2026-09", "category": "Food", "assigned": "10.00"}),
        ("import_bank_feed", {"account_id": 1, "rows": []}),
        ("record_statement", {"account_id": 1, "period_end": "2026-09-30", "ending_balance": "1.00"}),
        ("categorize_rows", {"rows": [{"id": 1, "category": "Food"}]}),
        ("upsert_scheduled", {"account_id": 1, "payee": "Rent", "amount": "-1.00"}),
        ("add_transactions", {"account_id": 1, "import_key": "batch", "entries": []}),
    )
    for name, arguments in calls:
        recorder.calls.clear()
        server._call_tool(name, arguments)
        assert [method for method, _path in recorder.calls if method in _MUTATING], name


def test_masked_clear_posted_still_does_not_depend_on_a_backend_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The clear-posted tool still collapses a masked 403 to one closed body."""
    from tools import clear_posted

    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    seen = clear_posted(
        type(
            "Client",
            (),
            {
                "clear_posted": lambda self, payload: {
                    "status": 403,
                    "code": "ACCESS_DENIED",
                    "detail": "Use the NMR app to clear posted lines.",
                }
            },
        )(),
        {"account_id": 1, "items": []},
    )
    assert seen["code"] == "access_denied"
    assert "detail" not in seen
