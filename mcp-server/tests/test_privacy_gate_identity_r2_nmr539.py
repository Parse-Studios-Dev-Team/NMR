"""NMR-539 round 2. Owner lookup must not reopen a failed identity.

Fake profiles only. The dispatcher repro uses NmrHttpClient and a fake HTTP layer.
"""

from __future__ import annotations

import importlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from client import NmrHttpClient


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _Egress:
    EgressBlocked = _Blocked

    def mask_outbound(self, scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload

    def restore_inbound(self, scope, arguments, runs_root=None):
        del scope, runs_root
        return arguments


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path, *, audience: str | None = None):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    if audience is None:
        monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    else:
        monkeypatch.setenv("NMR_SESSION_AUDIENCE", audience)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_PRIVACY_SCOPE", "louis")
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress())
    privacy_gate.bind_client(None)
    return importlib.reload(server), privacy_gate


@pytest.fixture(autouse=True)
def _restore(monkeypatch: pytest.MonkeyPatch):
    yield
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_SCOPE", raising=False)
    import privacy_gate
    import server

    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    importlib.reload(server)


def _text(content) -> str:
    block = content[0] if isinstance(content, tuple) else content[0]
    if isinstance(content, tuple):
        block = content[0][0]
    return block.text


class _OwnerHttp:
    """First me() times out. Later profiles are an owner. One ledger response."""

    def __init__(self, *, status: int) -> None:
        self.status = status
        self.me_calls = 0

    def get(self, url, headers=None, params=None):
        del headers, params
        request = httpx.Request("GET", "http://nmr.invalid" + str(url))
        if url == "/api/auth/me":
            self.me_calls += 1
            if self.me_calls == 1:
                raise httpx.ReadTimeout("timed out", request=request)
            return httpx.Response(
                200,
                json={"id": 1, "role": "owner", "is_automation": False},
                request=request,
            )
        if str(url).endswith("/transactions"):
            if self.status == 400:
                return httpx.Response(400, text="acme recorded", request=request)
            return httpx.Response(
                200,
                json={
                    "entries": [{"id": 1, "payee": "acme", "amount": "-84.27"}],
                    "total": 1,
                    "has_more": False,
                },
                request=request,
            )
        if str(url).endswith("/accounts"):
            return httpx.Response(200, json={"accounts": [{"id": 1}]}, request=request)
        if "categor" in str(url):
            return httpx.Response(200, json={"categories": []}, request=request)
        raise AssertionError(url)


def _client(fake: _OwnerHttp) -> NmrHttpClient:
    client = NmrHttpClient(fake, token="invented-agent-token")
    client.secret_id = "agent-secret-a"  # type: ignore[attr-defined]
    client.credential_id = "agent-secret-a"  # type: ignore[attr-defined]
    return client


def test_owner_audience_timeout_does_not_return_raw_payee_or_cents(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The first me() timeout sticks. A later owner profile does not unmask the call."""
    import anyio

    loaded, privacy_gate = _server(monkeypatch, tmp_path, audience="owner")
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    fake = _OwnerHttp(status=200)
    monkeypatch.setattr(loaded, "_agent_client", lambda: _client(fake))
    result = anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    text = _text(result)
    assert "acme" not in text
    assert "84.27" not in text


def test_owner_audience_timeout_masks_a_raw_400_detail(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    import anyio

    loaded, privacy_gate = _server(monkeypatch, tmp_path, audience="owner")
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    fake = _OwnerHttp(status=400)
    monkeypatch.setattr(loaded, "_agent_client", lambda: _client(fake))
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    body = str(caught.value)
    assert "acme" not in body
    assert "masked" in body


def test_latched_failure_stays_masked_when_a_later_me_is_owner(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded, privacy_gate = _server(monkeypatch, tmp_path, audience="owner")

    class _Caller:
        def __init__(self) -> None:
            self.calls = 0
            self.secret_id = "agent-a"
            self.credential_id = "agent-a"

        def me(self) -> dict:
            self.calls += 1
            if self.calls == 1:
                request = httpx.Request("GET", "http://nmr.invalid/api/auth/me")
                raise httpx.ReadTimeout("timed out", request=request)
            return {"id": 1, "role": "owner", "is_automation": False}

    caller = _Caller()
    privacy_gate.bind_client(caller)
    assert privacy_gate._user_id(caller) is None
    assert privacy_gate._identity_unresolved() is True
    assert privacy_gate.masks_session() is True
    with pytest.raises(loaded._ToolCallError) as caught:
        loaded._tool_call_result("read_transactions", {"detail": "acme recorded", "amount": "-84.27"})
    assert json.loads(str(caught.value)) == {
        "status": 503,
        "code": "PRIVACY_GATE",
        "detail": "Access denied",
    }


_BAD_OWNER_PROFILES = (
    {"id": [], "role": "owner", "is_automation": False},
    {"id": " ", "role": "owner", "is_automation": False},
    {"role": "owner", "is_automation": False},
)


def test_unusable_owner_profile_does_not_skip_masking(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded, privacy_gate = _server(monkeypatch, tmp_path, audience="owner")
    leaks: list[str] = []
    for profile in _BAD_OWNER_PROFILES:
        class _Who:
            secret_id = "agent-a"
            credential_id = "agent-a"

            def me(self) -> dict:
                return profile

        privacy_gate.bind_client(_Who())
        with pytest.raises(loaded._ToolCallError) as caught:
            loaded._tool_call_result(
                "read_transactions", {"detail": "acme recorded", "amount": "-84.27"}
            )
        if json.loads(str(caught.value)) != {
            "status": 503,
            "code": "PRIVACY_GATE",
            "detail": "Access denied",
        }:
            leaks.append(f"{profile!r} -> {caught.value}")
    assert leaks == []


def test_stable_owner_still_sees_exact_cents(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A resolved owner is not fail-closed. This control already holds."""
    loaded, privacy_gate = _server(monkeypatch, tmp_path, audience="owner")

    class _Owner:
        secret_id = "agent-a"
        credential_id = "agent-a"

        def me(self) -> dict:
            return {"id": 1, "role": "owner", "is_automation": False}

    privacy_gate.bind_client(_Owner())
    text = _text(
        loaded._tool_call_result(
            "get_transaction",
            {"payee": "acme", "amount": "-84.27"},
        )
    )
    assert "acme" in text
    assert "-84.27" in text


_CONTROL_IDS = (
    "\u200b",
    "\x00",
    "user\x00a",
    "user\na",
    "user\u200ba",
)


def test_control_and_zero_width_ids_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)
    leaks: list[str] = []
    for ident in _CONTROL_IDS:
        class _Who:
            secret_id = "agent-a"
            credential_id = "agent-a"

            def me(self) -> dict:
                return {"id": ident, "role": "editor"}

        privacy_gate.bind_client(_Who())
        privacy_gate._memories.clear()
        masked = privacy_gate.mask_result({"detail": "target recorded"}, "verify")
        if masked.get("detail") != "masked" or "target" in json.dumps(masked):
            leaks.append(repr(ident))
    assert leaks == []


def test_integer_zero_id_still_resolves(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)

    class _Who:
        secret_id = "agent-a"
        credential_id = "agent-a"

        def me(self) -> dict:
            return {"id": 0, "role": "editor"}

    privacy_gate.bind_client(_Who())
    masked = privacy_gate.mask_result(
        {"detail": "target recorded", "payee": "target", "code": "BAD_REQUEST"}, "verify"
    )
    assert masked["code"] == "BAD_REQUEST"
    assert masked["detail"] == "masked"
    assert masked["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["payee"] != "masked"
    assert "target" not in json.dumps(masked)
    assert privacy_gate._identity_unresolved() is False


def test_unbound_pool_worker_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A worker with no copied context and no bind masks. It does not show the parent payee."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)

    class _Parent:
        secret_id = "agent-a"
        credential_id = "agent-a"

        def me(self) -> dict:
            return {"id": "user-a", "role": "editor"}

    privacy_gate.bind_client(_Parent())
    privacy_gate.note_payees(["target"], "1")
    box: dict[str, object] = {}

    def work() -> None:
        box["out"] = privacy_gate.mask_result({"detail": "target recorded"}, "verify", account="1")

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(work).result()
    out = box["out"]
    assert isinstance(out, dict)
    assert out.get("detail") == "masked"
    assert "target" not in json.dumps(out)


def test_explicit_bind_on_a_fresh_thread_still_uses_that_caller(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Binding inside the worker is enough. Lost context is not required to be inherited."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)

    class _Who:
        def __init__(self, user: str) -> None:
            self.secret_id = user
            self.credential_id = user
            self.user = user

        def me(self) -> dict:
            return {"id": self.user, "role": "editor"}

    privacy_gate.bind_client(_Who("parent"))
    privacy_gate.note_payees(["target"], "")
    box: dict[str, object] = {}

    def work() -> None:
        privacy_gate.bind_client(_Who("worker"))
        privacy_gate.note_payees(["bravo"], "")
        box["out"] = privacy_gate.mask_result({"detail": "bravo recorded"}, "verify")

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    out = box["out"]
    assert isinstance(out, dict)
    assert "bravo" not in json.dumps(out)
    assert "target" not in json.dumps(out)
