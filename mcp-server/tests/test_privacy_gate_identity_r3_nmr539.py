"""NMR-539 round 3. The first successful identity sticks for the bind.

Fake profiles only. A later me() that names someone else, or upgrades the role,
fails closed. Invisible marks and negative or huge ids are not user ids.
"""

from __future__ import annotations

import importlib
import json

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
    block = content[0][0] if isinstance(content, tuple) else content[0]
    return block.text


class _Switching:
    """First calls are user-a. One later call is user-b. Both are editors."""

    def __init__(self, switch_on: int) -> None:
        self.switch_on = switch_on
        self.calls = 0
        self.secret_id = "agent-a"
        self.credential_id = "agent-a"

    def me(self) -> dict:
        self.calls += 1
        user = "user-b" if self.calls >= self.switch_on else "user-a"
        return {"id": user, "role": "editor", "is_automation": False}


def test_fourth_successful_lookup_cannot_switch_callers(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A later successful profile for someone else does not drop A's known payee."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)
    caller = _Switching(switch_on=10_000)
    privacy_gate.bind_client(caller)
    privacy_gate.note_payees(["target"], "1")
    assert "target" in privacy_gate.known_payees("1")
    caller.calls = 0
    caller.switch_on = 4
    masked = privacy_gate.mask_result({"detail": "target recorded"}, "verify", account="1")
    assert caller.calls >= 4
    assert masked["detail"] == "masked"
    assert "target" not in str(masked)


class _SwitchHttp:
    def __init__(self) -> None:
        self.me_calls = 0

    def get(self, url, headers=None, params=None):
        del headers, params
        request = httpx.Request("GET", "http://nmr.invalid" + str(url))
        if url == "/api/auth/me":
            self.me_calls += 1
            user = "user-b" if self.me_calls >= 5 else "user-a"
            return httpx.Response(
                200,
                json={"id": user, "role": "editor", "is_automation": False},
                request=request,
            )
        if str(url).endswith("/transactions"):
            return httpx.Response(400, text="target recorded", request=request)
        raise AssertionError(url)


def test_fifth_http_profile_switch_does_not_return_the_known_payee(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Real dispatcher: the 5th me() is a different editor. The 400 detail is masked."""
    import anyio

    loaded, privacy_gate = _server(monkeypatch, tmp_path)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    fake = _SwitchHttp()
    client = NmrHttpClient(fake, token="invented-agent-token")
    client.secret_id = "agent-secret-a"  # type: ignore[attr-defined]
    client.credential_id = "agent-secret-a"  # type: ignore[attr-defined]
    privacy_gate.bind_client(client)
    privacy_gate.note_payees(["target"], "1")
    fake.me_calls = 0
    monkeypatch.setattr(loaded, "_agent_client", lambda: client)
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    body = str(caught.value)
    assert fake.me_calls >= 5
    assert "target" not in body
    assert "masked" in body


def test_editor_then_owner_does_not_unmask(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A later owner profile does not turn this bind into an owner session."""
    loaded, privacy_gate = _server(monkeypatch, tmp_path, audience="owner")

    class _Flip:
        def __init__(self) -> None:
            self.calls = 0
            self.secret_id = "agent-a"
            self.credential_id = "agent-a"

        def me(self) -> dict:
            self.calls += 1
            role = "owner" if self.calls > 1 else "editor"
            return {"id": "user-a", "role": role, "is_automation": False}

    privacy_gate.bind_client(_Flip())
    with pytest.raises(loaded._ToolCallError) as caught:
        loaded._tool_call_result(
            "read_transactions",
            {"detail": "target recorded", "payee": "target", "amount": "-84.27"},
        )
    assert privacy_gate.masks_session() is True
    assert json.loads(str(caught.value)) == {
        "status": 503,
        "code": "PRIVACY_GATE",
        "detail": "Access denied",
    }


def test_stable_editor_still_scrubs_the_known_payee(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Every lookup agreeing on user-a still scrubs. It is not blanket-masked."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)
    caller = _Switching(switch_on=10_000)
    privacy_gate.bind_client(caller)
    privacy_gate.note_payees(["target"], "1")
    masked = privacy_gate.mask_result(
        {"detail": "target recorded", "payee": "target"}, "verify", account="1"
    )
    assert "target" not in str(masked)
    assert masked["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["payee"] != "masked"
    assert masked["detail"] == "masked"


_INVISIBLE_IDS = (
    "\ufe0f",
    "\u034f",
    "\u180b",
    "user\u034fa",
)


def test_invisible_marks_in_ids_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)
    leaks: list[str] = []
    for ident in _INVISIBLE_IDS:
        class _Who:
            secret_id = "agent-a"
            credential_id = "agent-a"

            def me(self) -> dict:
                return {"id": ident, "role": "editor"}

        privacy_gate.bind_client(_Who())
        privacy_gate._memories.clear()
        masked = privacy_gate.mask_result({"detail": "target recorded"}, "verify")
        if masked.get("detail") != "masked" or "target" in str(masked):
            leaks.append(ascii(ident))
    assert leaks == []


def test_decomposed_accent_still_resolves(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A letter plus a real combining accent is an id. An invisible selector is not."""
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)

    class _Who:
        secret_id = "agent-a"
        credential_id = "agent-a"

        def me(self) -> dict:
            return {"id": "e\u0301", "role": "editor"}

    privacy_gate.bind_client(_Who())
    masked = privacy_gate.mask_result(
        {"detail": "target recorded", "payee": "target"}, "verify"
    )
    assert masked["detail"] == "masked"
    assert masked["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["payee"] != "masked"
    assert "target" not in json.dumps(masked)
    assert privacy_gate._identity_unresolved() is False


def test_negative_integer_id_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)

    class _Who:
        secret_id = "agent-a"
        credential_id = "agent-a"

        def me(self) -> dict:
            return {"id": -7, "role": "editor"}

    privacy_gate.bind_client(_Who())
    masked = privacy_gate.mask_result({"detail": "target recorded"}, "verify")
    assert masked["detail"] == "masked"
    assert "target" not in str(masked)


def test_overlong_string_id_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _loaded, privacy_gate = _server(monkeypatch, tmp_path)

    class _Who:
        def __init__(self, ident: str) -> None:
            self.ident = ident
            self.secret_id = "agent-a"
            self.credential_id = "agent-a"

        def me(self) -> dict:
            return {"id": self.ident, "role": "editor"}

    privacy_gate.bind_client(_Who("u" * 10000))
    masked = privacy_gate.mask_result(
        {"detail": "target recorded", "payee": "target"}, "verify"
    )
    assert masked["detail"] == "masked"
    assert masked["payee"] == "masked"
    assert "target" not in str(masked)

    privacy_gate.bind_client(_Who("u" * 256))
    privacy_gate._memories.clear()
    kept = privacy_gate.mask_result(
        {"detail": "target recorded", "payee": "target"}, "verify"
    )
    assert kept["detail"] == "masked"
    assert kept["payee"].startswith(("Vendor", "Acct", "Person"))
    assert kept["payee"] != "masked"
    assert "target" not in str(kept)
    assert privacy_gate._identity_unresolved() is False
