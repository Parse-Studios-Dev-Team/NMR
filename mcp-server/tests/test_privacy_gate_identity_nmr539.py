"""NMR-539: a transient or invalid me() fails closed, and callers do not share bind state.

Vic's re-test of PR 264. Fake payees only. The real dispatcher and NmrHttpClient
are used for the timeout repro. No ledger is contacted.
"""

from __future__ import annotations

import importlib
import json
import threading

import httpx
import pytest

from client import NmrHttpClient


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _Egress:
    """Returns the payload unchanged and restores a per-scope token map."""

    EgressBlocked = _Blocked

    def __init__(self) -> None:
        self.partitions: dict[str, dict[str, str]] = {}

    def mask_outbound(self, scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload

    def restore_inbound(self, scope, arguments, runs_root=None):
        del runs_root
        mapping = self.partitions.get(scope, {})

        def walk(obj):
            if isinstance(obj, dict):
                return {key: walk(value) for key, value in obj.items()}
            if isinstance(obj, list):
                return [walk(item) for item in obj]
            if isinstance(obj, str) and obj in mapping:
                return mapping[obj]
            return obj

        return walk(arguments)


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path, egress: _Egress):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_PRIVACY_SCOPE", "louis")
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: egress)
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


class _CountingMe:
    """me() succeeds except on one chosen call, which times out."""

    def __init__(self, fail_on: int) -> None:
        self.fail_on = fail_on
        self.calls = 0
        self.secret_id = "agent-a"
        self.credential_id = "agent-a"

    def me(self) -> dict:
        self.calls += 1
        if self.calls == self.fail_on:
            request = httpx.Request("GET", "http://nmr.invalid/api/auth/me")
            raise httpx.ReadTimeout("timed out", request=request)
        return {"id": "user-a", "username": "user-a", "role": "editor"}


def test_transient_me_timeout_on_the_fourth_lookup_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A later successful me() must not undo an earlier timeout."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path, _Egress())
    caller = _CountingMe(fail_on=0)
    privacy_gate.bind_client(caller)
    privacy_gate.note_payees(["acme"], "1")
    assert "acme" in privacy_gate.known_payees("1")
    caller.calls = 0
    caller.fail_on = 4
    masked = privacy_gate.mask_result({"detail": "acme recorded"}, "verify", account="1")
    assert "acme" not in json.dumps(masked)
    assert masked["detail"] == "masked"


class _FakeHttp:
    def __init__(self, fail_on: int) -> None:
        self.fail_on = fail_on
        self.me_calls = 0
        self.ledger: dict | None = None

    def get(self, url, headers=None, params=None):
        del headers, params
        if url == "/api/auth/me":
            self.me_calls += 1
            request = httpx.Request("GET", "http://nmr.invalid/api/auth/me")
            if self.me_calls == self.fail_on:
                raise httpx.ReadTimeout("timed out", request=request)
            return httpx.Response(200, json={"id": "user-a", "role": "editor"}, request=request)
        if str(url).endswith("/transactions"):
            request = httpx.Request("GET", "http://nmr.invalid/transactions")
            if self.ledger is not None:
                return httpx.Response(200, json=self.ledger, request=request)
            return httpx.Response(400, text="acme recorded", request=request)
        raise AssertionError(url)


def _http_client(fake: _FakeHttp) -> NmrHttpClient:
    client = NmrHttpClient(fake, token="invented-agent-token")
    client.secret_id = "agent-secret-a"  # type: ignore[attr-defined]
    client.credential_id = "agent-secret-a"  # type: ignore[attr-defined]
    return client


def test_fifth_me_timeout_does_not_return_the_known_payee_in_a_400(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Real dispatcher: the 5th me() times out and later lookups succeed."""
    import anyio

    egress = _Egress()
    loaded, privacy_gate = _server(monkeypatch, tmp_path, egress)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    fake = _FakeHttp(fail_on=0)
    client = _http_client(fake)
    privacy_gate.bind_client(client)
    privacy_gate.note_payees(["acme"], "1")
    fake.me_calls = 0
    fake.fail_on = 5
    monkeypatch.setattr(loaded, "_agent_client", lambda: client)
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    body = str(caught.value)
    assert "acme" not in body
    assert "masked" in body
    assert fake.me_calls >= 5


def test_stable_me_still_scrubs_a_known_payee(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A lookup that never fails still replaces the known payee. It is not blanket-masked.

    Free text is the placeholder either way. The structured payee is Vendor only
    when the caller resolved.
    """
    import anyio

    loaded, privacy_gate = _server(monkeypatch, tmp_path, _Egress())
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    fake = _FakeHttp(fail_on=0)
    fake.ledger = {
        "account_id": 1,
        "payee": "acme",
        "detail": "acme recorded",
        "amount": "-84.27",
    }
    client = _http_client(fake)
    privacy_gate.bind_client(client)
    privacy_gate.note_payees(["acme"], "1")
    fake.me_calls = 0
    monkeypatch.setattr(loaded, "_agent_client", lambda: client)
    masked = privacy_gate.mask_result(dict(fake.ledger), "mcp:read_transactions")
    assert "acme" not in json.dumps(masked)
    assert "84.27" not in json.dumps(masked)
    assert masked["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["payee"] != "masked"
    assert masked["detail"] == "masked"
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    body = str(caught.value)
    assert json.loads(body) == {
        "status": 503,
        "code": "PRIVACY_GATE",
        "detail": "Access denied",
    }
    assert "acme" not in body
    assert "84.27" not in body
    assert privacy_gate._identity_unresolved() is False


_INVALID_PROFILES = (
    {"id": " "},
    {"username": "\t"},
    {"id": []},
    {"id": {}},
)


def test_invalid_identity_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Whitespace-only and non-scalar identities are failures, not user ids."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path, _Egress())
    leaks: list[str] = []
    for profile in _INVALID_PROFILES:
        class _Who:
            secret_id = "agent-a"
            credential_id = "agent-a"

            def me(self) -> dict:
                return profile

        privacy_gate.bind_client(_Who())
        privacy_gate._memories.clear()
        masked = privacy_gate.mask_result({"detail": "acme recorded"}, "verify")
        if masked.get("detail") != "masked" or "acme" in json.dumps(masked):
            leaks.append(f"{profile!r} -> {masked!r}")
    assert leaks == []


def test_role_only_profile_stays_masked_and_username_resolves(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Role-only is unresolved. A non-blank username is a real caller."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path, _Egress())

    class _Role:
        secret_id = "agent-a"
        credential_id = "agent-a"

        def me(self) -> dict:
            return {"role": "editor"}

    privacy_gate.bind_client(_Role())
    role_masked = privacy_gate.mask_result(
        {"detail": "acme recorded", "payee": "acme"}, "verify"
    )
    assert role_masked["detail"] == "masked"
    assert role_masked["payee"] == "masked"
    assert "acme" not in json.dumps(role_masked)

    class _Named:
        secret_id = "agent-a"
        credential_id = "agent-a"

        def me(self) -> dict:
            return {"username": "ada"}

    privacy_gate.bind_client(_Named())
    privacy_gate._memories.clear()
    named = privacy_gate.mask_result(
        {"detail": "acme recorded", "payee": "acme", "code": "BAD_REQUEST"}, "verify"
    )
    # A real username is resolved. Free text is still the placeholder.
    # The structured payee is the stable Vendor label, not the fail-closed token.
    assert named["code"] == "BAD_REQUEST"
    assert named["detail"] == "masked"
    assert named["payee"].startswith(("Vendor", "Acct", "Person"))
    assert named["payee"] != "masked"
    assert "acme" not in json.dumps(named)
    assert privacy_gate._identity_unresolved() is False


def test_interleaved_threads_restore_the_callers_own_partition(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Caller A's unmask does not see caller B's vault while B is inside mask."""
    egress = _Egress()
    _loaded, privacy_gate = _server(monkeypatch, tmp_path, egress)

    class _Who:
        def __init__(self, secret: str, user: str) -> None:
            self.secret_id = secret
            self.credential_id = secret
            self.token = f"{secret}.not.jwt"
            self.user = user

        def me(self) -> dict:
            return {"id": self.user, "username": self.user, "role": "editor"}

    caller_a = _Who("agent-a", "user-a")
    caller_b = _Who("agent-b", "user-b")
    privacy_gate.bind_client(caller_a)
    scope_a = privacy_gate.vault_scope()
    privacy_gate.bind_client(caller_b)
    scope_b = privacy_gate.vault_scope()
    assert scope_a != scope_b
    egress.partitions[scope_a] = {"Vendor-1": "acme"}
    egress.partitions[scope_b] = {"Vendor-1": "bravo"}
    privacy_gate.bind_client(caller_a)

    started = threading.Event()
    release = threading.Event()
    original = egress.mask_outbound

    def blocking(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        started.set()
        assert release.wait(3)
        return original(scope, payload, runs_root, rows, purpose, keep, cells)

    egress.mask_outbound = blocking  # type: ignore[method-assign]
    errors: list[BaseException] = []

    def in_b() -> None:
        try:
            privacy_gate.bind_client(caller_b)
            privacy_gate.mask_result({"payee": "bravo", "amount": "-1.00"}, "mask-b")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=in_b)
    worker.start()
    assert started.wait(3)
    try:
        restored = privacy_gate.unmask_arguments({"from": "Vendor-1"})
    finally:
        release.set()
        worker.join(3)
    assert errors == []
    assert worker.is_alive() is False
    assert restored == {"from": "acme"}
