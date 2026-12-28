"""NMR-540 re-test r4. Vic's probes at 3cb58cf. Fake values only.

A confirmed non-owner session sees Category-N and Envelope-N, not the real names.
"""

from __future__ import annotations

import importlib
import json

import httpx
import pytest

from catalog import REGISTERED_TOOLS


_FAKE_CLIENT_ID = "QZXFAKE_PAYEE_8427"


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _FakeEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload


class _Caller:
    secret_id = "agent-a"
    credential_id = "agent-a"
    token = "suite-token"

    def me(self) -> dict:
        return {"id": "suite", "username": "suite", "role": "editor"}


class _Unavailable:
    secret_id = "agent-a"
    credential_id = "agent-a"
    token = "suite-token"

    def me(self) -> dict:
        request = httpx.Request("GET", "http://nmr.invalid/api/auth/me")
        response = httpx.Response(503, json={"detail": "unavailable"}, request=request)
        raise httpx.HTTPStatusError("503", request=request, response=response)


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


def test_client_id_is_masked_in_a_confirmed_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N1: add_transactions echoes a user-written client_id. It does not come back raw."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    masked = privacy_gate.mask_result(
        {
            "created": 1,
            "entries": [
                {
                    "id": 7,
                    "payee": "Shop",
                    "amount": "-1.00",
                    "category": "Groceries",
                    "client_id": _FAKE_CLIENT_ID,
                }
            ],
        },
        "mcp:add_transactions",
    )
    assert _FAKE_CLIENT_ID not in json.dumps(masked)
    assert masked["entries"][0]["client_id"] == "masked"
    assert masked["entries"][0]["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["entries"][0]["category"].startswith("Category-")
    assert "Groceries" not in json.dumps(masked)


def test_unconfirmed_identity_masks_labels_and_client_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N2: me() 503. Category, envelope, and client_id are user-written."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    confirmed = privacy_gate.mask_result(
        {
            "category": "Groceries",
            "categories": ["Dining Out"],
            "envelope": "Emergency Fund",
            "envelopes": ["Rent"],
            "client_id": _FAKE_CLIENT_ID,
        },
        "verify",
    )
    assert confirmed["category"].startswith("Category-")
    assert confirmed["categories"][0].startswith("Category-")
    assert confirmed["category"] != confirmed["categories"][0]
    assert confirmed["envelope"].startswith("Envelope-")
    assert confirmed["envelopes"][0].startswith("Envelope-")
    assert confirmed["envelope"] != confirmed["envelopes"][0]
    assert "Groceries" not in json.dumps(confirmed)
    assert "Dining Out" not in json.dumps(confirmed)
    assert "Emergency Fund" not in json.dumps(confirmed)
    assert "Rent" not in json.dumps(confirmed)
    assert confirmed["client_id"] == "masked"

    privacy_gate.bind_client(_Unavailable())
    masked = privacy_gate.mask_result(
        {
            "category": "Groceries",
            "categories": ["Dining Out"],
            "envelope": "Emergency Fund",
            "envelopes": ["Rent"],
            "client_id": _FAKE_CLIENT_ID,
            "payee": "Shop",
        },
        "verify",
    )
    blob = json.dumps(masked)
    assert "Groceries" not in blob
    assert "Dining Out" not in blob
    assert "Emergency Fund" not in blob
    assert "Rent" not in blob
    assert _FAKE_CLIENT_ID not in blob
    assert "Shop" not in blob
    assert masked["category"].startswith("Category-")
    assert masked["categories"][0].startswith("Category-")
    assert masked["envelope"].startswith("Envelope-")
    assert masked["envelopes"][0].startswith("Envelope-")
    assert masked["client_id"] == "masked"


def test_structured_error_detail_masks_nested_keys_and_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N3: a dict detail keeps schema keys and hides raw nested keys and values."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    masked = privacy_gate.mask_result(
        {
            "detail": {
                "code": "BAD_REQUEST",
                _FAKE_CLIENT_ID: "nested-raw",
                "inner": {
                    "secret_key": "also-raw",
                    "client_id": _FAKE_CLIENT_ID,
                    "payee": "Shop",
                },
                "loc": ["body", _FAKE_CLIENT_ID],
                "msg": "Max 100 entries per call",
            }
        },
        "verify",
    )
    blob = json.dumps(masked)
    assert _FAKE_CLIENT_ID not in blob
    assert "nested-raw" not in blob
    assert "also-raw" not in blob
    assert "secret_key" not in blob
    assert "inner" not in blob
    assert "Shop" not in blob
    detail = masked["detail"]
    assert detail["code"] == "BAD_REQUEST"
    assert detail["msg"] == "Max 100 entries per call"
    nested = detail["masked"]
    assert isinstance(nested, list)
    inner = next(item for item in nested if isinstance(item, dict))
    assert inner["client_id"] == "masked"
    assert inner["payee"].startswith(("Vendor", "Acct", "Person"))
    assert "secret_key" not in inner


def test_token_shaped_free_text_is_masked(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N4: Text-N in a memo is still free text. A payee token stays a payee token."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    masked = privacy_gate.mask_result(
        {
            "memo": "Text-8427",
            "notes": "Vendor-9",
            "detail": "Text-8427",
            "payee": "Vendor-3",
            "category": "Groceries",
        },
        "verify",
    )
    assert masked["memo"] == "masked"
    assert masked["notes"] == "masked"
    assert masked["detail"] == "masked"
    assert "Text-8427" not in json.dumps(masked)
    assert "Vendor-9" not in json.dumps(masked)
    assert masked["payee"] == "Vendor-3"
    assert masked["category"].startswith("Category-")
    assert "Groceries" not in json.dumps(masked)


def test_capability_names_mode_and_write_scope_stay(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Server tool names, auth mode, and write_scope are allow-listed server text."""
    privacy_gate = _gate(monkeypatch, tmp_path)
    from tools import get_server_capabilities

    caps = privacy_gate.mask_result(get_server_capabilities(), "mcp:get_server_capabilities")
    assert caps["tools"] == list(REGISTERED_TOOLS)
    assert caps["registered"] == list(REGISTERED_TOOLS)
    assert "add_transactions" in caps["tools"]
    assert caps["balance"] == "get_snapshot"
    auth = privacy_gate.mask_result(
        {
            "authenticated": True,
            "username": "suite",
            "mode": "agent",
            "can_write": True,
            "write_scope": "reconciliation",
            "memo": "agent",
            "notes": "reconciliation",
            "detail": "get_snapshot",
        },
        "mcp:get_auth_status",
    )
    assert auth["mode"] == "agent"
    assert auth["write_scope"] == "reconciliation"
    assert auth["memo"] == "masked"
    assert auth["notes"] == "masked"
    assert auth["detail"] == "masked"
    assert auth["username"].startswith(("Vendor", "Acct", "Person"))
