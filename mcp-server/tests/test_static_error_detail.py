"""Fixed, data-free error sentences stay exact. Client data in a detail does not."""

from __future__ import annotations

import json

import pytest


_MAX = "Max 100 entries per call"
_RAG = "RAG unavailable (mandatory); no non-RAG fallback"
_PAYEE_DETAIL = "payee ZELLE TO JANE QUILL is locked on account Maple Ridge Checking"


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _IdentityEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload


class _TokenizingEgress:
    """Replace prose with Text-N. Leave numbers and enums alone."""

    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells

        def walk(value):
            if isinstance(value, dict):
                return {key: walk(item) for key, item in value.items()}
            if isinstance(value, list):
                return [walk(item) for item in value]
            if isinstance(value, str) and " " in value:
                return "Text-7"
            return value

        return walk(payload)


class _NoIdentity:
    token = "suite-token"

    def me(self) -> dict:
        raise RuntimeError("lookup failed")


def _bind(monkeypatch: pytest.MonkeyPatch, tmp_path, egress) -> object:
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: egress)
    privacy_gate.bind_client(_NoIdentity())
    return privacy_gate


def test_unresolved_identity_keeps_fixed_detail_and_bands_amounts(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    privacy_gate = _bind(monkeypatch, tmp_path, _IdentityEgress)
    masked = privacy_gate.mask_result(
        {
            "detail": _MAX,
            "amount": "-84.27",
            "created": 7,
            "memo": "Jane paid 84.27",
        },
        "verify",
    )
    assert masked["detail"] == _MAX
    assert masked["amount"] == "-50-100"
    assert masked["created"] == "0-10"
    assert masked["memo"] == "masked"
    blob = json.dumps(masked)
    assert "84.27" not in blob
    assert "Jane" not in blob

    leaked = privacy_gate.mask_result({"detail": _PAYEE_DETAIL}, "verify")
    leaked_blob = json.dumps(leaked)
    assert leaked["detail"] == "masked"
    assert "JANE" not in leaked_blob
    assert "Maple Ridge" not in leaked_blob


def test_tokenizing_egress_restores_fixed_detail_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    privacy_gate = _bind(monkeypatch, tmp_path, _TokenizingEgress)
    masked = privacy_gate.mask_result(
        {
            "status": 400,
            "code": "MAX_ENTRIES",
            "detail": _MAX,
        },
        "verify",
    )
    assert masked == {"status": 400, "code": "MAX_ENTRIES", "detail": _MAX}

    prose = privacy_gate.mask_result({"detail": _PAYEE_DETAIL, "amount": "-84.27"}, "verify")
    blob = json.dumps(prose)
    assert prose["detail"] == "masked"
    assert prose["amount"] == "-50-100"
    assert "JANE" not in blob
    assert "Maple Ridge" not in blob
    assert "84.27" not in blob
    assert "Text-7" not in blob


def test_static_tool_error_clamps_status_to_http() -> None:
    import privacy_gate

    body = {"status": 400, "code": "MAX_ENTRIES", "detail": _MAX}
    assert privacy_gate.static_tool_error(body) is True
    assert privacy_gate.static_tool_error({**body, "status": 100}) is True
    assert privacy_gate.static_tool_error({**body, "status": 599}) is True
    assert privacy_gate.static_tool_error({**body, "status": 99}) is False
    assert privacy_gate.static_tool_error({**body, "status": 600}) is False
    assert privacy_gate.static_tool_error({**body, "status": 0}) is False
    assert privacy_gate.static_tool_error({**body, "status": True}) is False


def test_arguments_need_restore_catches_a_token_inside_a_longer_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PARSE_PIPELINE_ROOT", raising=False)
    import privacy_gate

    # A suite that already imported the real pipeline leaves it cached. This
    # case is the missing-pipeline path, even when an earlier module loaded it.
    monkeypatch.setattr(privacy_gate, "_egress", None)

    assert privacy_gate.arguments_need_restore("paid Vendor-1 yesterday") is True
    assert privacy_gate.arguments_need_restore({"memo": "see Text-7 in the note"}) is True
    assert privacy_gate.arguments_need_restore("amt Amt-3 today") is True
    hmac = "Vendor-" + ("ab" * 16)
    assert privacy_gate.arguments_need_restore(f"payee {hmac} end") is True
    handle = "A" * 100
    assert privacy_gate.arguments_need_restore(f"id {handle} tail") is True
    assert privacy_gate.arguments_need_restore("date,payee,amount") is False
    with pytest.raises(privacy_gate.GateError):
        privacy_gate.unmask_arguments({"content": "row Vendor-1"})


def test_plain_arguments_do_not_need_the_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    import privacy_gate

    # A suite that already imported the real pipeline leaves it cached. This
    # case is the missing-pipeline path, even when PARSE_PIPELINE_ROOT is set.
    monkeypatch.delenv("PARSE_PIPELINE_ROOT", raising=False)
    monkeypatch.setattr(privacy_gate, "_egress", None)

    arguments = {"account_id": 1, "format": "csv", "content": "date,payee,amount"}
    assert privacy_gate.unmask_arguments(arguments) == arguments
    with pytest.raises(privacy_gate.GateError):
        privacy_gate.unmask_arguments({"from": "Vendor-1"})
