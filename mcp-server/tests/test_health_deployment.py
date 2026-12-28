"""The MCP deployment comes from GET /health, not from NMR_DEPLOYMENT."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
import output_schemas
import personal_mode
import pytest

_REPO = Path(__file__).resolve().parents[2]


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _IdentityEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload


class _Editor:
    token = "suite-token"
    credential_id = "suite-token"

    def me(self) -> dict:
        return {"id": "suite", "username": "suite", "role": "editor"}


class _Health:
    def __init__(self, label: str) -> None:
        self._label = label

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, str]:
        return {"status": "ok", "deployment": self._label}


def _gate(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import personal_mode
    import privacy_gate

    personal_mode.reset_health_cache()
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    return privacy_gate


def test_health_customer_bands_cents_even_when_env_says_personal(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("NMR_API_BASE_URL", "http://backend.test")
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setattr("personal_mode.httpx.get", lambda *args, **kwargs: _Health("customer"))
    gate = _gate(monkeypatch, tmp_path)
    masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-50-100"
    assert "-84.27" not in json.dumps(masked)


def test_unreachable_health_bands_cents(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("NMR_API_BASE_URL", "http://backend.test")
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")

    def _down(*args, **kwargs):
        raise httpx.ConnectError("backend unreachable")

    monkeypatch.setattr("personal_mode.httpx.get", _down)
    gate = _gate(monkeypatch, tmp_path)
    masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-50-100"


@pytest.mark.parametrize("label", ["refused", "customer", "nope", ""])
def test_non_personal_health_bands_cents(
    monkeypatch: pytest.MonkeyPatch, tmp_path, label: str
) -> None:
    monkeypatch.setenv("NMR_API_BASE_URL", "http://backend.test")
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setattr("personal_mode.httpx.get", lambda *args, **kwargs: _Health(label))
    gate = _gate(monkeypatch, tmp_path)
    masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-50-100"


def test_health_personal_sends_exact_cents_when_env_is_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("NMR_API_BASE_URL", "http://backend.test")
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setattr("personal_mode.httpx.get", lambda *args, **kwargs: _Health("personal"))
    gate = _gate(monkeypatch, tmp_path)
    masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-84.27"


class _Owner:
    token = "owner-token"
    credential_id = "owner-credential"

    def me(self) -> dict:
        return {"id": "1", "username": "admin", "role": "owner", "is_automation": False}


def test_owner_keeps_exact_cents_when_health_is_personal(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The lab MCP follows /health. A personal backend leaves the owner's cents exact."""
    monkeypatch.setenv("NMR_API_BASE_URL", "http://127.0.0.1:8010")
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setattr("personal_mode.httpx.get", lambda *args, **kwargs: _Health("personal"))
    gate = _gate(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    gate.bind_client(_Owner())
    assert gate.masks_session() is False
    masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-84.27"


def test_launchers_ignore_dotenv_deployment() -> None:
    for name in ("run-stdio", "run-stdio-owner"):
        text = (_REPO / "mcp-server/bin" / name).read_text(encoding="utf-8")
        assert text.index('source "$REPO/.env"') < text.index("unset NMR_DEPLOYMENT")
        assert "export NMR_DEPLOYMENT" not in text
        assert "NMR_DEPLOYMENT:-personal" not in text
    owner = (_REPO / "mcp-server/bin/run-stdio-owner").read_text(encoding="utf-8")
    assert "secrets/owner-agent-secret" in owner
    install = (_REPO / "INSTALL.md").read_text(encoding="utf-8")
    assert "Leave `NMR_DEPLOYMENT` unset" in install
    assert "\nNMR_DEPLOYMENT=" not in install
    assert not (_REPO / "".join((".env", ".example"))).exists()


def test_example_handle_key_is_refused_outside_personal_mode(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_API_BASE_URL", raising=False)
    monkeypatch.setenv(
        "NMR_HANDLE_KEYS",
        "k1:PxJhnyLSL4+hm0U7+f77pFW+Z2cSQ8MxwJTQHwJiCqg=",
    )
    import privacy_gate

    with pytest.raises(privacy_gate.GateError) as caught:
        privacy_gate.require_handle_key()
    assert caught.value.body["reason"] == "handle key is a committed placeholder"

    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import personal_mode

    personal_mode.reset_health_cache()
    privacy_gate.require_handle_key()
    assert "published example secret" in capsys.readouterr().err


def test_personal_to_customer_is_visible_after_the_health_ttl(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A running session drops exact cents once /health flips to customer."""
    monkeypatch.delenv("NMR_API_BASE_URL", raising=False)
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    now = {"t": 1000.0}
    label = {"value": "personal"}
    calls = {"n": 0}

    def get(url: str, timeout: float = 2.0) -> _Health:
        del timeout
        calls["n"] += 1
        assert url == "http://localhost:8010/health"
        return _Health(label["value"])

    monkeypatch.setattr("personal_mode.httpx.get", get)
    monkeypatch.setattr("personal_mode._clock", lambda: now["t"])
    import personal_mode
    import privacy_gate

    previous = privacy_gate._PERSONAL_AT_IMPORT
    gate = _gate(monkeypatch, tmp_path)
    try:
        assert personal_mode.personal_deployment() is True
        privacy_gate.capture_deployment_schema()
        label["value"] = "customer"
        now["t"] = 1001.0
        assert personal_mode.personal_deployment() is True
        assert calls["n"] == 1
        assert privacy_gate.deployment_flipped() is False
        now["t"] = 1000.0 + personal_mode.HEALTH_TTL_SECONDS + 0.1
        assert personal_mode.HEALTH_TTL_SECONDS <= 30
        assert personal_mode.personal_deployment() is False
        assert privacy_gate.deployment_flipped() is True
        masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
        assert masked["amount"] == "-50-100"
        assert "-84.27" not in json.dumps(masked)
    finally:
        privacy_gate._PERSONAL_AT_IMPORT = previous


def test_health_failure_after_personal_is_customer(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """After personal, a failed /health refresh keeps exact cents off."""
    monkeypatch.setenv("NMR_API_BASE_URL", "http://backend.test")
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    now = {"t": 50.0}
    calls = {"n": 0}

    def get(url: str, timeout: float = 2.0) -> _Health:
        del url, timeout
        calls["n"] += 1
        if calls["n"] == 1:
            return _Health("personal")
        raise httpx.ConnectError("backend unreachable")

    monkeypatch.setattr("personal_mode.httpx.get", get)
    monkeypatch.setattr("personal_mode._clock", lambda: now["t"])
    import personal_mode
    import privacy_gate

    previous = privacy_gate._PERSONAL_AT_IMPORT
    gate = _gate(monkeypatch, tmp_path)
    try:
        assert personal_mode.personal_deployment() is True
        privacy_gate.capture_deployment_schema()
        now["t"] = 50.0 + personal_mode.HEALTH_TTL_SECONDS + 0.1
        assert personal_mode.personal_deployment() is False
        assert privacy_gate.deployment_flipped() is True
        masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
        assert masked["amount"] == "-50-100"
    finally:
        privacy_gate._PERSONAL_AT_IMPORT = previous


def test_unset_api_base_uses_the_server_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Mode comes from the same base URL the MCP server calls."""
    monkeypatch.delenv("NMR_API_BASE_URL", raising=False)
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    seen: dict[str, str] = {}

    def get(url: str, timeout: float = 2.0) -> _Health:
        del timeout
        seen["url"] = url
        return _Health("customer")

    monkeypatch.setattr("personal_mode.httpx.get", get)
    import personal_mode
    import server

    personal_mode.reset_health_cache()
    gate = _gate(monkeypatch, tmp_path)
    masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert seen["url"] == "http://localhost:8010/health"
    assert personal_mode.api_base_url() == "http://localhost:8010"
    assert server._api_base_url() == personal_mode.api_base_url()
    assert masked["amount"] == "-50-100"
    previous = server.server.instructions
    try:
        server.apply_health_instructions()
        assert "not exact cents" in (server.server.instructions or "")
    finally:
        server.server.instructions = previous


def test_slow_personal_refresh_cannot_replace_a_newer_customer_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An older /health response must not overwrite a label fetched after it."""
    import personal_mode

    personal_mode.reset_health_cache()
    assign = threading.Lock()
    slots: list[int] = []
    started = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]

    def fetch() -> str:
        with assign:
            slot = len(slots)
            slots.append(slot)
        started[slot].set()
        assert release[slot].wait(timeout=2)
        return "personal" if slot == 0 else "customer"

    monkeypatch.setattr(personal_mode, "_fetch_health_deployment", fetch)

    def read() -> None:
        personal_mode.personal_deployment()

    older = threading.Thread(target=read)
    newer = threading.Thread(target=read)
    older.start()
    assert started[0].wait(timeout=2)
    newer.start()
    assert started[1].wait(timeout=2)
    release[1].set()
    newer.join(timeout=2)
    assert not newer.is_alive()
    release[0].set()
    older.join(timeout=2)
    assert not older.is_alive()
    assert personal_mode.personal_deployment() is False


def test_adopted_schema_follows_health_when_env_is_customer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset NMR_DEPLOYMENT still adopts exact cents when /health says personal."""
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_API_BASE_URL", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)

    def get(url: str, timeout: float = 2.0) -> _Health:
        del url, timeout
        return _Health("personal")

    monkeypatch.setattr("personal_mode.httpx.get", get)
    import catalog
    import output_schemas
    import personal_mode
    import privacy_gate
    import server

    personal_mode.reset_health_cache()
    previous = privacy_gate._PERSONAL_AT_IMPORT
    saved = [spec.get("outputSchema") for spec in catalog.TOOL_CATALOG]
    try:
        assert personal_mode._env_personal() is False
        privacy_gate.capture_deployment_schema()
        server.adopt_backend_schema()
        schema = server._output_schema("read_transactions")
        assert schema is not None
        amount = schema["oneOf"][1]["properties"]["entries"]["items"]["properties"]["amount"]
        assert amount["pattern"] == output_schemas.CENTS
        assert privacy_gate.deployment_flipped() is False
    finally:
        personal_mode.clear_schema_lock()
        privacy_gate._PERSONAL_AT_IMPORT = previous
        personal_mode.reset_health_cache()
        for spec, output_schema in zip(catalog.TOOL_CATALOG, saved, strict=True):
            if output_schema is None:
                spec.pop("outputSchema", None)
            else:
                spec["outputSchema"] = output_schema


def test_customer_env_schemas_stay_bands_after_health_adoption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A previous adoption of personal /health must not leave exact-cent schemas."""
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)

    personal_mode.clear_schema_lock()
    amount = output_schemas.READ_TRANSACTIONS_OUTPUT["oneOf"][1]["properties"]["entries"][
        "items"
    ]["properties"]["amount"]
    assert amount["pattern"] == output_schemas.SIGNED_BAND
    assert personal_mode.schema_personal() is False
