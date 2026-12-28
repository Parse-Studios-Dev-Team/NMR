"""Personal mode masks with the in-repo gate when the pipeline checkout is absent.

Customer mode still refuses that read. A personal process that is not a lab
environment stays on the customer path and still requires the pipeline.
"""

from __future__ import annotations

import json

import pytest


class _Editor:
    token = "suite-token"
    credential_id = "suite-token"

    def me(self) -> dict:
        return {"id": "suite", "username": "suite", "role": "editor", "is_automation": False}


def _reset(monkeypatch: pytest.MonkeyPatch, *, personal: bool, environment: str = "test") -> object:
    monkeypatch.delenv("PARSE_PIPELINE_ROOT", raising=False)
    monkeypatch.delenv("PARSE_PRIVACY_ROOT", raising=False)
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", environment)
    if personal:
        monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    else:
        monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    import privacy_gate

    privacy_gate._egress = None
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    privacy_gate.bind_client(_Editor())
    return privacy_gate


def test_personal_mode_masks_exact_cents_without_a_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = _reset(monkeypatch, personal=True)
    masked = gate.mask_result(
        {"amount": "-84.27", "payee": "Harbor Lane Bakery", "total": 6},
        "mcp:read_balances",
    )
    blob = json.dumps(masked)
    assert masked["amount"] == "-84.27"
    assert masked["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["total"] == "0-10"
    assert "Harbor Lane Bakery" not in blob
    assert "-84.27" in blob
    assert "-50-100" not in blob


def test_customer_mode_still_requires_the_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = _reset(monkeypatch, personal=False)
    with pytest.raises(gate.GateError) as caught:
        gate.mask_result({"amount": "-84.27", "payee": "Harbor Lane Bakery"}, "mcp:read_balances")
    assert caught.value.body["reason"] == "PARSE_PIPELINE_ROOT not set"
    assert "Harbor Lane Bakery" not in json.dumps(caught.value.body)


def test_personal_value_outside_a_lab_environment_still_requires_the_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = _reset(monkeypatch, personal=True, environment="staging")
    with pytest.raises(gate.GateError) as caught:
        gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert caught.value.body["reason"] == "PARSE_PIPELINE_ROOT not set"
    assert gate._personal_deployment() is False
