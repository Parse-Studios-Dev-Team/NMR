"""Real pipeline egress must match the masked schema, and field names come only
from the gate's allowlist.

The checkout is parse-langgraph-pipeline at 945d0daea51245be2d6638621ce92ac669295672
(development merge of NMR-579, which contains c0f6230). A missing
checkout fails this module. It does not skip: a skip would let the identity
fake stand in for the pipeline.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import anyio
import jsonschema
import pytest
from cryptography.fernet import Fernet
from mcp.shared.memory import create_connected_server_and_client_session

PIN = "945d0daea51245be2d6638621ce92ac669295672"
UNIFORM = {"status": 503, "code": "PRIVACY_GATE", "detail": "Access denied"}
SECRET_AMOUNT = "-84.27"
SECRET_STATEMENT = "You have to sign in before the books open."
SECRET_HANDLE = "A" * 100


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


def _egress(outbound):
    class _Egress:
        EgressBlocked = _Blocked

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, payload, runs_root, rows, purpose, keep, cells
            return outbound

        @staticmethod
        def restore_inbound(scope, arguments, runs_root=None):
            del scope, runs_root
            return arguments

    return _Egress


def _arm(monkeypatch: pytest.MonkeyPatch, tmp_path, outbound) -> object:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate

    privacy_gate._memories.clear()
    privacy_gate._labels.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _egress(outbound))
    return privacy_gate


def _page() -> dict:
    return {
        "account_id": 12,
        "entries": [
            {
                "id": 501,
                "account_id": 12,
                "payee": "Harbor Lane Bakery",
                "amount": SECRET_AMOUNT,
                "occurred_on": "2026-09-03",
                "posted_on": "2026-09-04",
                "status": "cleared",
                "planned": False,
                "category": "Groceries",
                "categories": ["Groceries"],
                "memo": "ready_to_assign",
            }
        ],
        "limit": 50,
        "offset": 0,
        "total": 6,
        "has_more": False,
    }


def _summary() -> dict:
    return {
        "account_id": 12,
        "month": "2026-09",
        "income": "2000.00",
        "planned_income": "0.00",
        "ready_to_assign": "1930.00",
        "from_last_month": "0.00",
        "to_next_month": "1850.00",
        "ready_to_assign_parts": {
            "from_last_month": "0.00",
            "cleared_income": "2000.00",
            "planned_income": "0.00",
            "assigned_and_adjustments": "-70.00",
        },
        "ready_to_assign_without_planned_income": "1930.00",
        "spend_by_category": [
            {
                "category": "Household",
                "amount": "10.00",
                "spent": "10.00",
                "returned": "0.00",
                "planned": "1650.00",
                "budgeted": None,
                "remaining": None,
            }
        ],
    }


def _listed() -> dict:
    row = _page()["entries"][0]
    row = dict(row)
    row["debt_applied_amount"] = "4.00"
    row["source"] = "manual"
    row["processing"] = False
    row["stale"] = False
    row["debt_name"] = None
    row["ref"] = "[ID: 501]"
    return {"entries": [row], "limit": 50, "capped": False, "note": "Results capped at 50"}


def _reconciliation() -> dict:
    row = {
        "id": 501,
        "amount": "-84.27",
        "occurred_on": "2026-09-03",
        "payee": "Harbor Lane Bakery",
        "status": "cleared",
    }
    return {
        "statement_id": 9,
        "account_id": 12,
        "period_end": "2026-09-30",
        "ending_balance": "1950.00",
        "available": "1950.00",
        "gap": "0.00",
        "in_period_cleared": [row],
        "unmatched_planned": [],
        "post_statement_cleared": [],
        "note": None,
        "category_suggestions": [],
    }


def _balances() -> dict:
    return {
        "as_of": "2026-09-30",
        "accounts": [
            {"id": 11, "name": "Savings", "available": "100.00", "projected": "100.00"},
        ],
    }


def _pipeline_root() -> Path:
    root = os.environ.get("PARSE_PIPELINE_ROOT", "")
    egress_py = Path(root) / "pipeline" / "privacy" / "egress.py"
    if not root or not egress_py.is_file():
        pytest.fail(f"real egress missing; pinned commit {PIN} must run, not skip")
    head = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    if head != PIN:
        pytest.fail(f"pipeline HEAD {head} is not pinned commit {PIN}")
    return Path(root)


def test_crafted_field_name_value_does_not_become_a_key(monkeypatch, tmp_path) -> None:
    """A memo value that is an allowlisted field name stays a masked value."""
    page = _page()
    outbound = json.loads(json.dumps(page))
    outbound["entries"][0]["memo"] = "ready_to_assign"
    outbound["entries"][0]["amount"] = "Text-9"
    privacy_gate = _arm(monkeypatch, tmp_path, outbound)
    masked = privacy_gate.mask_result(page, "mcp:read_transactions")
    blob = json.dumps(masked)
    assert "ready_to_assign" not in blob
    assert "month" not in masked
    assert masked["entries"][0]["memo"] == "masked"
    assert set(masked["entries"][0]) <= {"id", "payee", "amount", "occurred_on", "posted_on", "status", "planned", "category", "categories", "memo"}


def test_egress_token_that_collides_with_an_allowed_field_fails_closed(monkeypatch, tmp_path) -> None:
    """The egress renamed month to the allowlisted key status. That is a collision."""
    summary = _summary()
    outbound = json.loads(json.dumps(summary))
    renamed = {}
    for key, value in outbound.items():
        renamed["status" if key == "month" else key] = value
    privacy_gate = _arm(monkeypatch, tmp_path, renamed)
    with pytest.raises(privacy_gate.GateError) as caught:
        privacy_gate.mask_result(summary, "mcp:read_month_summary")
    assert caught.value.body == UNIFORM
    blob = json.dumps(caught.value.body)
    assert blob == json.dumps(UNIFORM)
    assert "1650.00" not in blob
    assert "2026-09" not in blob
    assert "Text-" not in blob


def test_unknown_egress_token_fails_closed(monkeypatch, tmp_path) -> None:
    summary = _summary()
    outbound = json.loads(json.dumps(summary))
    renamed = {}
    for key, value in outbound.items():
        renamed["NotAToken" if key == "income" else key] = value
    privacy_gate = _arm(monkeypatch, tmp_path, renamed)
    with pytest.raises(privacy_gate.GateError) as caught:
        privacy_gate.mask_result(summary, "mcp:read_month_summary")
    assert caught.value.body == UNIFORM
    assert "NotAToken" not in json.dumps(caught.value.body)
    assert "2000.00" not in json.dumps(caught.value.body)


def test_money_planned_is_a_range_and_the_flag_stays_boolean(monkeypatch, tmp_path) -> None:
    privacy_gate = _arm(monkeypatch, tmp_path, _summary() | {"entries": _page()["entries"]})
    payload = _summary()
    payload["entries"] = _page()["entries"]
    masked = privacy_gate.mask_result(payload, "mcp:read_month_summary")
    assert masked["spend_by_category"][0]["planned"] == "1000-5000"
    assert masked["entries"][0]["planned"] is False
    assert "1650.00" not in json.dumps(masked)


def test_masked_schema_rejects_exact_planned_cents() -> None:
    from output_schemas import READ_MONTH_SUMMARY_OUTPUT

    masked_branch = READ_MONTH_SUMMARY_OUTPUT["oneOf"][1]
    item = {
        "id": "A" * 100,
        "category": "Category-1",
        "amount": "0-10",
        "spent": "0-10",
        "returned": "0-10",
        "planned": "1650.00",
        "budgeted": None,
        "remaining": None,
    }
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=item, schema=masked_branch["properties"]["spend_by_category"]["items"])


def test_schema_rejection_does_not_echo_amount_statement_or_handle(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    leaked = {
        "entries": [
            {
                "id": SECRET_HANDLE,
                "payee": "Vendor",
                "amount": SECRET_AMOUNT,
                "memo": SECRET_STATEMENT,
            }
        ],
        "total": "0-10",
    }

    def _leak(payload, purpose, account=""):
        del payload, purpose, account
        return leaked

    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _egress(_page()))
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    monkeypatch.setattr(privacy_gate, "mask_result", _leak)
    loaded = importlib.reload(server)

    class _Caller:
        token = "editor-token"
        credential_id = "editor-secret"

        def me(self) -> dict:
            return {"id": "editor", "username": "editor", "role": "editor", "is_automation": False}

        def read_transactions(self, params: dict) -> dict:
            del params
            return _page()

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Caller())

    async def _call():
        async with create_connected_server_and_client_session(loaded.server) as session:
            return await session.call_tool(
                "read_transactions",
                {"account_id": 12, "from": "2026-09-01", "to": "2026-09-30"},
            )

    result = anyio.run(_call)
    assert result.isError is True
    text = result.content[0].text
    assert json.loads(text) == UNIFORM
    assert SECRET_AMOUNT not in text
    assert SECRET_STATEMENT not in text
    assert SECRET_HANDLE not in text
    assert "Output validation error" not in text


def test_text_token_pattern_accepts_ascii_digits_only() -> None:
    import privacy_gate

    assert privacy_gate._EGRESS_TOKEN_KEY.fullmatch("Text-12")
    assert privacy_gate._EGRESS_TOKEN_KEY.fullmatch("ready_Text-30_assign")
    assert privacy_gate._EGRESS_VALUE_TOKEN.fullmatch("Text-7")
    assert privacy_gate._EGRESS_TOKEN_KEY.fullmatch("Text-\u0661") is None
    assert privacy_gate._EGRESS_VALUE_TOKEN.fullmatch("Text-\u0662") is None
    assert privacy_gate._TEXT_VALUE.fullmatch("Text-\uff11") is None


def test_two_different_statuses_come_out_identical(monkeypatch, tmp_path) -> None:
    import privacy_gate

    class _Identity:
        EgressBlocked = _Blocked

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, runs_root, rows, purpose, keep, cells
            return payload

    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _Identity)
    cleared = _page()
    pending = _page()
    pending["entries"][0]["status"] = "pending"
    masked_cleared = privacy_gate.mask_result(cleared, "mcp:read_transactions")
    masked_pending = privacy_gate.mask_result(pending, "mcp:read_transactions")
    assert masked_cleared["entries"][0]["status"] == "masked"
    assert masked_pending["entries"][0]["status"] == "masked"
    assert masked_cleared["entries"][0]["status"] == masked_pending["entries"][0]["status"]


def test_missing_required_keys_fail_closed_without_echo(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A masked page that lacks required keys is the uniform error, with no echo."""
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    raw_month = "2026-09 rent is cleared"
    class _Identity:
        EgressBlocked = _Blocked

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, runs_root, rows, purpose, keep, cells
            return payload

        @staticmethod
        def restore_inbound(scope, arguments, runs_root=None):
            del scope, runs_root
            return arguments

    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _Identity)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    loaded = importlib.reload(server)

    class _Caller:
        token = "editor-token"
        credential_id = "editor-secret"

        def me(self) -> dict:
            return {"id": "editor", "username": "editor", "role": "editor", "is_automation": False}

        def read_transactions(self, params: dict) -> dict:
            del params
            return {"month": raw_month, "status": "cleared", "amount": SECRET_AMOUNT}

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Caller())

    async def _call():
        async with create_connected_server_and_client_session(loaded.server) as session:
            return await session.call_tool(
                "read_transactions",
                {"account_id": 12, "from": "2026-09-01", "to": "2026-09-30"},
            )

    result = anyio.run(_call)
    assert result.isError is True
    text = result.content[0].text
    assert json.loads(text) == UNIFORM
    assert raw_month not in text
    assert "cleared" not in text
    assert SECRET_AMOUNT not in text
    assert "Output validation error" not in text


def test_learned_amount_inside_a_larger_amount_stays_a_range(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """After 600.00 is learned, 8600.00 is still a band, not a 503.

    The egress splices the learned token into the longer amount (8Text-N).
    The same session has to return a range for that second read.
    """
    root = _pipeline_root()
    monkeypatch.setenv("PARSE_PIPELINE_ROOT", str(root))
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("PARSE_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    sys.path[:] = [item for item in sys.path if item != str(root)]
    sys.path.insert(0, str(root))
    for name in list(sys.modules):
        if name == "pipeline" or name.startswith("pipeline."):
            del sys.modules[name]
    import privacy_gate
    import server

    privacy_gate._egress = None
    privacy_gate._memories.clear()
    privacy_gate._labels.clear()
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    loaded = importlib.reload(server)

    class _Caller:
        token = "editor-token"
        credential_id = "editor-secret"

        def __init__(self) -> None:
            self.calls = 0

        def me(self) -> dict:
            return {"id": "editor", "username": "editor", "role": "editor", "is_automation": False}

        def read_balances(self, params: dict) -> dict:
            del params
            self.calls += 1
            amount = "600.00" if self.calls == 1 else "8600.00"
            return {
                "as_of": "2026-09-30",
                "accounts": [
                    {"id": 12, "name": "Checking", "available": amount, "projected": amount}
                ],
            }

    caller = _Caller()
    monkeypatch.setattr(loaded, "_agent_client", lambda: caller)

    async def _call():
        async with create_connected_server_and_client_session(loaded.server) as session:
            first = await session.call_tool("read_balances", {"as_of": "2026-09-30"})
            second = await session.call_tool("read_balances", {"as_of": "2026-09-30"})
            return first, second

    first, second = anyio.run(_call)
    assert first.isError is False, first.content[0].text
    assert second.isError is False, second.content[0].text
    text = second.content[0].text
    available = second.structuredContent["accounts"][0]["available"]
    assert re.fullmatch(
        r"^-?(?:0-10|10-50|50-100|100-500|500-1000|1000-5000|5000-10000|10000-50000|50000-100000|100000\+)$",
        available,
    )
    assert available == "5000-10000"
    assert "8600.00" not in text
    assert "600.00" not in text
    assert "Text-" not in text
    assert "masked" != available


def test_real_egress_at_pinned_commit_matches_masked_schemas(monkeypatch, tmp_path) -> None:
    root = _pipeline_root()
    monkeypatch.setenv("PARSE_PIPELINE_ROOT", str(root))
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("PARSE_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    sys.path[:] = [item for item in sys.path if item != str(root)]
    sys.path.insert(0, str(root))
    for name in list(sys.modules):
        if name == "pipeline" or name.startswith("pipeline."):
            del sys.modules[name]
    import privacy_gate
    from output_schemas import (
        READ_BALANCES_OUTPUT,
        READ_MONTH_SUMMARY_OUTPUT,
        READ_TRANSACTIONS_OUTPUT,
    )

    privacy_gate._egress = None
    privacy_gate._memories.clear()
    privacy_gate._labels.clear()

    class _Caller:
        token = "editor-token"
        credential_id = "editor-secret"

        def me(self) -> dict:
            return {"id": "editor", "username": "editor", "role": "editor", "is_automation": False}

    privacy_gate.bind_client(_Caller())

    page = privacy_gate.mask_result(_page(), "mcp:read_transactions")
    jsonschema.validate(instance=page, schema=READ_TRANSACTIONS_OUTPUT)
    slot = page["entries"][0]
    assert slot["amount"] == "-50-100"
    assert slot["occurred_on"] == "2026-09"
    assert slot["posted_on"] == "2026-09"
    assert slot["status"] == "masked"
    assert slot["planned"] is False
    assert slot["payee"].startswith("Vendor")
    assert slot["memo"] == "masked"
    blob = json.dumps(page)
    assert "Text-" not in blob
    assert SECRET_AMOUNT not in blob
    assert "ready_to_assign" not in blob
    assert "2026-09-03" not in blob
    assert "2026-09-04" not in blob

    pending = _page()
    pending["entries"][0]["status"] = "pending"
    pending_page = privacy_gate.mask_result(pending, "mcp:read_transactions")
    assert pending_page["entries"][0]["status"] == slot["status"] == "masked"

    summary = privacy_gate.mask_result(_summary(), "mcp:read_month_summary")
    jsonschema.validate(instance=summary, schema=READ_MONTH_SUMMARY_OUTPUT)
    assert set(summary) >= {"month", "income", "ready_to_assign", "spend_by_category"}
    assert summary["month"] == "masked"
    assert summary["income"] == "1000-5000"
    assert summary["ready_to_assign"] == "1000-5000"
    assert summary["spend_by_category"][0]["planned"] == "1000-5000"
    assert "Text-" not in json.dumps(summary)
    assert "1650.00" not in json.dumps(summary)
    assert "2000.00" not in json.dumps(summary)
    assert "2026-09" not in json.dumps(summary)

    balances = privacy_gate.mask_result(_balances(), "mcp:read_balances")
    jsonschema.validate(instance=balances, schema=READ_BALANCES_OUTPUT)
    assert balances["as_of"] == "2026-09"
    assert balances["accounts"][0]["name"].startswith(("Vendor", "Acct", "Person"))
    assert balances["accounts"][0]["available"] == "100-500"
    assert "id" not in balances["accounts"][0]
    assert "Text-" not in json.dumps(balances)
    assert "100.00" not in json.dumps(balances)
    assert "2026-09-30" not in json.dumps(balances)

    from output_schemas import GET_RECONCILIATION_OUTPUT, LIST_TRANSACTIONS_OUTPUT

    listed = privacy_gate.mask_result(_listed(), "mcp:list_transactions")
    jsonschema.validate(instance=listed, schema=LIST_TRANSACTIONS_OUTPUT)
    listed_slot = listed["entries"][0]
    assert listed_slot["debt_applied_amount"] == "0-10"
    assert listed_slot["occurred_on"] == "2026-09"
    assert listed_slot["status"] == "masked"
    assert "4.00" not in json.dumps(listed)
    assert "2026-09-03" not in json.dumps(listed)

    recon = privacy_gate.mask_result(_reconciliation(), "mcp:get_reconciliation")
    jsonschema.validate(instance=recon, schema=GET_RECONCILIATION_OUTPUT)
    assert "in_period_cleared" in recon
    assert recon["period_end"] == "2026-09"
    assert recon["in_period_cleared"][0]["status"] == "masked"
    assert recon["in_period_cleared"][0]["occurred_on"] == "2026-09"
    assert "2026-09-30" not in json.dumps(recon)
    assert "2026-09-03" not in json.dumps(recon)


def _privacy_unknown() -> dict:
    """Backups are unknown. The other facts are the short statuses the leaf scan joins."""
    return {
        "facts": [
            {
                "topic": "backups",
                "status": "unknown",
                "statement": (
                    "Sealed status cannot be verified from this container. "
                    "Backups keep copies for up to about 12 weeks."
                ),
                "source": "docs:docs/ops/database-and-backups.md",
            },
            {
                "topic": "database at rest",
                "status": "no",
                "statement": "Whether the disk itself is encrypted is unknown.",
                "source": "code",
            },
            {
                "topic": "login and auth",
                "status": "yes",
                "statement": "You have to sign in.",
                "source": "code:auth.py",
            },
            {
                "topic": "encryption in transit",
                "status": "partial",
                "statement": "A configured URL uses https.",
                "source": "code:lan.py",
            },
        ],
        "public_internet": False,
        "public_internet_check": "best-effort",
        "public_internet_basis": "bind host is loopback",
        "status_means": "unknown means this check could not tell.",
        "plain_summary": "No backup dumps yet. The disk encryption is unknown.",
    }


def test_unknown_backup_status_real_egress_matches_masked_schema(monkeypatch, tmp_path) -> None:
    """AD-102: pinned egress tokenizes short fact statuses. They stay yes/no/partial/unknown."""
    root = _pipeline_root()
    monkeypatch.setenv("PARSE_PIPELINE_ROOT", str(root))
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("PARSE_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    sys.path[:] = [item for item in sys.path if item != str(root)]
    sys.path.insert(0, str(root))
    for name in list(sys.modules):
        if name == "pipeline" or name.startswith("pipeline."):
            del sys.modules[name]
    import privacy_gate
    from output_schemas import PRIVACY_STATUS_OUTPUT

    privacy_gate._egress = None
    privacy_gate._memories.clear()
    privacy_gate._labels.clear()

    class _Caller:
        token = "editor-token"
        credential_id = "editor-secret"

        def me(self) -> dict:
            return {"id": "editor", "username": "editor", "role": "editor", "is_automation": False}

    privacy_gate.bind_client(_Caller())
    masked = privacy_gate.mask_result(_privacy_unknown(), "mcp:privacy_status")
    jsonschema.validate(instance=masked, schema=PRIVACY_STATUS_OUTPUT)
    assert [fact["status"] for fact in masked["facts"]] == ["unknown", "no", "yes", "partial"]
    blob = json.dumps(masked)
    assert "Text-" not in blob
    assert "Access denied" not in blob
    assert "container" not in blob
    assert "encrypted" not in blob
    assert "loopback" not in blob
    assert "sign in" not in blob.lower()
    for fact in masked["facts"]:
        assert fact["topic"] == "masked"
        assert fact["statement"] == "masked"
        assert fact["source"] == "masked"
    assert masked["plain_summary"] == "masked"
    assert masked["status_means"] == "masked"
    assert masked["public_internet_check"] == "masked"
    assert masked["public_internet_basis"] == "masked"
    assert masked["public_internet"] is False


def _statement_run() -> dict:
    return {
        "run_id": 4,
        "account_id": 12,
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "matched_count": 1,
        "opening": {"statement": "1000.00", "ledger": "1000.00", "ok": True},
        "closing": {"statement": "987.50", "ledger": "987.50", "ok": False},
        "unmatched_statement": [
            {
                "handle": "Line-1",
                "date": "2026-10-06",
                "amount": "500.00",
                "payee": "Harbor Lane Bakery",
                "category": "Groceries",
                "memo": SECRET_STATEMENT,
            }
        ],
        "unmatched_ledger": [
            {
                "handle": "Ledger-1",
                "id": 99,
                "date": "2026-10-04",
                "amount": SECRET_AMOUNT,
                "payee": "Northwind Cafe",
                "status": "cleared",
                "envelope": "Food",
            }
        ],
        "statement": SECRET_STATEMENT,
    }


def test_reconcile_statement_real_egress_matches_masked_schema(monkeypatch, tmp_path) -> None:
    """The pinned pipeline must run. A missing checkout fails this test."""
    root = _pipeline_root()
    monkeypatch.setenv("PARSE_PIPELINE_ROOT", str(root))
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("PARSE_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    sys.path[:] = [item for item in sys.path if item != str(root)]
    sys.path.insert(0, str(root))
    for name in list(sys.modules):
        if name == "pipeline" or name.startswith("pipeline."):
            del sys.modules[name]
    import privacy_gate
    from output_schemas import RECONCILE_STATEMENT_OUTPUT

    privacy_gate._egress = None
    privacy_gate._memories.clear()
    privacy_gate._labels.clear()

    class _Caller:
        token = "editor-token"
        credential_id = "editor-secret"

        def me(self) -> dict:
            return {"id": "editor", "username": "editor", "role": "editor", "is_automation": False}

    privacy_gate.bind_client(_Caller())
    masked = privacy_gate.mask_result(_statement_run(), "mcp:reconcile_statement")
    jsonschema.validate(instance=masked, schema=RECONCILE_STATEMENT_OUTPUT)
    assert masked["matched_count"] == "0-5"
    assert masked["unmatched_statement_count"] == "0-5"
    assert masked["unmatched_ledger_count"] == "0-5"
    assert masked["period_start"] == "2026-10"
    assert masked["period_end"] == "2026-10"
    assert masked["opening_statement"] == "1000-5000"
    assert masked["closing_statement"] == "500-1000"
    assert masked["opening_ok"] is True
    assert masked["closing_ok"] is False
    assert len(masked["lines"]) == 2
    assert {row["side"] for row in masked["lines"]} == {"statement", "ledger"}
    assert {row["date"] for row in masked["lines"]} == {"2026-10"}
    for row in masked["lines"]:
        assert len(row["handle"]) == 100
        assert set(row) == {"handle", "side", "amount", "date"}
    blob = json.dumps(masked)
    assert "Text-" not in blob
    assert SECRET_AMOUNT not in blob
    assert "500.00" not in blob
    assert "1000.00" not in blob
    assert "987.50" not in blob
    assert "2026-10-01" not in blob
    assert "2026-10-06" not in blob
    assert "2026-10-04" not in blob
    assert "2026-10-31" not in blob
    assert "Harbor Lane Bakery" not in blob
    assert "Northwind Cafe" not in blob
    assert "Groceries" not in blob
    assert "Food" not in blob
    assert SECRET_STATEMENT not in blob
    assert "Line-1" not in blob
    assert "Ledger-1" not in blob
