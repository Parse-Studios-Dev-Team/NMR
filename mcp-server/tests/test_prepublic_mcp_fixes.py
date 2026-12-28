"""Pre-public MCP, Privacy Gate, launcher, and owner-write regressions.

Fixtures are fictional. No household books or secrets.
"""

from __future__ import annotations

import importlib
import json
import os
import stat
import subprocess
from pathlib import Path

import anyio
import pytest

import local_read
import privacy_gate
from tools import forward_runway, present_morning_snapshot

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
PAYEE_A = "Harbor Lane Bakery"
PAYEE_B = "Cedar Street Market"
ACCOUNT_A = "Fictional Flats Checking"
ACCOUNT_B = "Cedar Jar Savings"
HANDLE = "A" * 100


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class _Editor:
    token = "suite-token"
    credential_id = "suite-token"

    def me(self) -> dict:
        return {"id": "suite", "username": "suite", "role": "editor", "is_automation": False}


class _Owner:
    token = "owner-token"
    credential_id = "owner-token"

    def me(self) -> dict:
        return {"id": "1", "username": "ada", "role": "owner", "is_automation": False}

    def get_runway(self, params: dict) -> dict:
        del params
        return {
            "account_id": 21,
            "variable_spend": [
                {"category": "Groceries", "weekly_average": "10.00"},
                {"category": "Dining", "weekly_average": "8.00"},
            ],
            "envelopes": [
                {"category": "Groceries", "assigned": "50.00", "remaining": "10.00", "spent": "40.00"},
                {"category": "Dining", "assigned": "40.00", "remaining": "5.00", "spent": "35.00"},
            ],
        }


def _reset_gate(monkeypatch: pytest.MonkeyPatch, *, personal: bool = True) -> object:
    monkeypatch.delenv("PARSE_PIPELINE_ROOT", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    if personal:
        monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    else:
        monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    privacy_gate._egress = None
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    privacy_gate.bind_client(_Editor())
    return privacy_gate


def test_masked_payees_and_accounts_get_distinct_stable_pseudonyms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = _reset_gate(monkeypatch)
    first = gate.mask_result(
        {
            "accounts": [
                {"account_id": 21, "account_name": ACCOUNT_A, "name": ACCOUNT_A, "available": "10.00"},
                {"account_id": 22, "account_name": ACCOUNT_B, "name": ACCOUNT_B, "available": "20.00"},
            ],
            "entries": [
                {"payee": PAYEE_A, "amount": "-12.00"},
                {"payee": PAYEE_B, "amount": "-8.00"},
                {"payee": PAYEE_A, "amount": "-3.00"},
            ],
        },
        "mcp:read_transactions",
    )
    blob = json.dumps(first)
    assert PAYEE_A not in blob
    assert PAYEE_B not in blob
    assert ACCOUNT_A not in blob
    assert ACCOUNT_B not in blob
    payees = [row["payee"] for row in first["entries"]]
    names = [row["account_name"] for row in first["accounts"]]
    assert payees[0] != payees[1]
    assert payees[0] == payees[2]
    assert names[0] != names[1]
    assert payees[0] != "Vendor"
    assert names[0] != "Vendor"
    again = gate.mask_result(
        {"entries": [{"payee": PAYEE_A, "amount": "-1.00"}]},
        "mcp:read_transactions",
    )
    assert again["entries"][0]["payee"] == payees[0]


def test_runway_masked_categories_are_distinct_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_gate(monkeypatch)
    privacy_gate.bind_client(_Editor())
    masked = forward_runway(_Owner(), {"account_id": 21})
    categories = [
        masked["variable_spend"][0]["category"],
        masked["variable_spend"][1]["category"],
        masked["envelopes"][0]["category"],
        masked["envelopes"][1]["category"],
    ]
    assert "Groceries" not in json.dumps(masked)
    assert "Dining" not in json.dumps(masked)
    assert categories[0] != categories[1]
    assert categories[0] == categories[2]
    assert categories[1] == categories[3]
    assert all(label != "masked" for label in categories)
    assert len(set(categories)) == 2


def test_morning_snapshot_owner_keeps_real_envelopes_without_padding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    privacy_gate.bind_client(_Owner())
    body = {
        "account_id": 21,
        "as_of": "2030-04-08",
        "month": "2030-04",
        "available": "100.00",
        "projected": "80.00",
        "ready_to_assign": "25.00",
        "held_for_next_rent": "0.00",
        "safe_to_assign": {"amount": "25.00", "floor": "10.00"},
        "low_point": {"date": "2030-04-20", "projected": "40.00"},
        "envelopes": [
            {"id": 1, "category": "Groceries", "status": "ok"},
            {"id": 2, "category": "Dining", "status": "ok"},
        ],
        "envelope_count": 2,
    }
    shown = present_morning_snapshot(body, caller="owner")
    categories = [row["category"] for row in shown["envelopes"]]
    assert categories == ["Groceries", "Dining"]
    assert len(shown["envelopes"]) == 2


def test_morning_snapshot_masked_does_not_pad_identical_category_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    privacy_gate.bind_client(_Editor())
    body = {
        "account_id": 21,
        "as_of": "2030-04-08",
        "month": "2030-04",
        "available": "100.00",
        "projected": "80.00",
        "ready_to_assign": "25.00",
        "held_for_next_rent": "0.00",
        "safe_to_assign": {"amount": "25.00", "floor": "10.00"},
        "low_point": {"date": "2030-04-20", "projected": "40.00"},
        "envelopes": [
            {"id": 1, "category": "Groceries", "status": "ok"},
            {"id": 2, "category": "Dining", "status": "ok"},
            {"id": 3, "category": "Rent", "status": "ok"},
        ],
        "envelope_count": 3,
    }
    shown = present_morning_snapshot(body, caller="masked")
    categories = [row["category"] for row in shown["envelopes"]]
    assert len(shown["envelopes"]) == 3
    assert len(set(categories)) == 3
    assert "Groceries" not in categories
    assert categories.count(categories[0]) == 1


def test_personal_handle_lookup_without_pipeline_is_not_503(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gate = _reset_gate(monkeypatch, personal=True)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    privacy_gate.bind_client(_Editor())
    handle = gate._mint_handle({"payee": "Vendor-1", "amount": "0-10"}, kind="ledger", real_id=9)
    opened = gate._open_handle(handle, kind="ledger")
    assert opened is not None
    assert opened.get("real_id") == 9
    masked = gate.mask_result({"id": 9, "payee": PAYEE_A, "amount": "-4.00"}, "mcp:get_transaction")
    assert PAYEE_A not in json.dumps(masked)
    restored = gate.unmask_arguments({"account_id": 21})
    assert restored["account_id"] == 21


class _WriteCalls:
    def __init__(self) -> None:
        self.names: list[str] = []
        self.payloads: list[dict] = []

    def me(self) -> dict:
        return {"id": "1", "username": "ada", "role": "owner", "is_automation": False}

    def add_transactions(self, payload: dict) -> dict:
        self.names.append("add_transactions")
        self.payloads.append(payload)
        return {"created": 1, "skipped": 0, "account_id": payload.get("account_id")}

    def assign_envelope(self, payload: dict) -> dict:
        self.names.append("assign_envelope")
        self.payloads.append(payload)
        return {"account_id": payload.get("account_id"), "assigned": payload.get("assigned")}

    def budget_guard_rebalance(self, payload: dict) -> dict:
        self.names.append("budget_guard_rebalance")
        self.payloads.append(payload)
        return {
            "proposal_id": 7,
            "account_id": payload.get("account_id"),
            "moves": [{"from_category": "Dining", "to_category": "Groceries", "amount": "10.00"}],
        }

    def rebalance_budget_guard(self, payload: dict) -> dict:
        return self.budget_guard_rebalance(payload)

    def get_transaction(self, entry_id: int) -> dict:
        self.names.append("get_transaction")
        return {"id": entry_id, "payee": PAYEE_A, "amount": "-4.00", "account_id": 21}


def _arm_owner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> object:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("PARSE_PIPELINE_ROOT", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    monkeypatch.setattr(local_read, "_personal_deployment", lambda: True)
    monkeypatch.setenv(local_read.FLAG, "stdio")
    monkeypatch.setenv(local_read.ENTRY_ENV, "owner")
    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, "21,22")
    monkeypatch.setenv(local_read.TRANSPORT_ENV, "stdio")
    monkeypatch.delenv(local_read.RUNTIME_ENV, raising=False)
    local_read.note_transport("stdio")
    privacy_gate._egress = None
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    import server

    loaded = importlib.reload(server)
    caller = _WriteCalls()
    monkeypatch.setattr(loaded, "_agent_client", lambda: caller)
    loaded._calls = caller  # type: ignore[attr-defined]
    return loaded


async def _one(loaded, name: str, arguments: dict):
    from mcp.shared.memory import create_connected_server_and_client_session

    async with create_connected_server_and_client_session(loaded.server) as session:
        return await session.call_tool(name, arguments)


def _body(result) -> dict:
    return json.loads(result.content[0].text)


def test_owner_stdio_allows_scoped_writes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded = _arm_owner(monkeypatch, tmp_path)
    for name, arguments in (
        ("add_transactions", {"account_id": 21, "import_key": "batch", "entries": []}),
        ("assign_envelope", {"account_id": 21, "month": "2030-04", "category": "Groceries", "assigned": "10.00"}),
        ("budget_guard_rebalance", {"account_id": 21, "month": "2030-04"}),
    ):
        result = anyio.run(_one, loaded, name, arguments)
        body = _body(result)
        assert result.isError is False, body
        assert body.get("code") != "ACCESS_DENIED"
        assert name in loaded._calls.names  # type: ignore[attr-defined]


def test_owner_stdio_refuses_out_of_scope_account_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm_owner(monkeypatch, tmp_path)
    result = anyio.run(
        _one,
        loaded,
        "add_transactions",
        {"account_id": 99, "import_key": "batch", "entries": []},
    )
    body = _body(result)
    assert result.isError is True
    assert body["status"] == 403
    assert body["code"] == "ACCESS_DENIED"
    assert "add_transactions" not in loaded._calls.names  # type: ignore[attr-defined]


def test_owner_sealed_handle_returns_structured_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm_owner(monkeypatch, tmp_path)
    result = anyio.run(_one, loaded, "get_transaction", {"id": HANDLE})
    body = _body(result)
    blob = json.dumps(body)
    assert "invalid literal for int()" not in blob
    assert "ValueError" not in blob
    assert result.isError is True
    assert body["status"] in {400, 403, 404}
    assert body["code"] in {"ACCESS_DENIED", "BAD_ARGUMENTS", "VALIDATION_ERROR"}
    assert "get_transaction" not in loaded._calls.names  # type: ignore[attr-defined]


def test_masked_stdio_still_refuses_writes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(local_read.FLAG, raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    local_read.note_transport(None)
    import server

    loaded = importlib.reload(server)
    caller = _WriteCalls()
    caller.me = lambda: {"id": "auto", "username": "auto", "role": "editor", "is_automation": True}  # type: ignore[method-assign]
    monkeypatch.setattr(loaded, "_agent_client", lambda: caller)
    result = anyio.run(
        _one,
        loaded,
        "add_transactions",
        {"account_id": 21, "import_key": "batch", "entries": []},
    )
    body = _body(result)
    assert result.isError is True
    assert body["code"] == "ACCESS_DENIED"
    assert caller.names == []


def test_stdio_launchers_require_venv_and_httpx(tmp_path: Path) -> None:
    fake_root = tmp_path / "mcp-server"
    (fake_root / "bin").mkdir(parents=True)
    (fake_root / "src").mkdir()
    helper = ROOT / "bin" / "_load-nmrv2-langfuse"
    (fake_root / "bin" / "_load-nmrv2-langfuse").write_text(helper.read_text(encoding="utf-8"), encoding="utf-8")
    for name in ("run-stdio", "run-stdio-owner"):
        source = (ROOT / "bin" / name).read_text(encoding="utf-8")
        target = fake_root / "bin" / name
        target.write_text(source, encoding="utf-8")
        target.chmod(target.stat().st_mode | stat.S_IEXEC)
    env = os.environ.copy()
    env["NMR_AGENT_SECRET"] = "test-agent-shared-secret-32chars"
    env["NMR_OWNER_AGENT_SECRET"] = "owner-agent-secret-for-tests-32ch"
    env["NMR_HANDLE_KEYS"] = "k1:" + ("A" * 44)
    env["HOME"] = str(tmp_path)
    missing = subprocess.run(
        ["bash", str(fake_root / "bin" / "run-stdio")],
        cwd=fake_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode != 0
    err = missing.stderr + missing.stdout
    assert ".venv" in err
    assert "httpx" in err.lower() or "requirements.txt" in err

    owner_missing = subprocess.run(
        ["bash", str(fake_root / "bin" / "run-stdio-owner")],
        cwd=fake_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert owner_missing.returncode != 0
    owner_err = owner_missing.stderr + owner_missing.stdout
    assert ".venv" in owner_err


def test_setup_docs_cover_venv_household_ids_and_owner_writes() -> None:
    docs = [
        REPO / "README.md",
        REPO / "INSTALL.md",
        ROOT / "ATTACH.md",
        REPO / "scripts" / "public-agents.md",
        ROOT / "README.md",
    ]
    for path in docs:
        text = _text(path)
        lowered = text.casefold()
        assert "mcp-server/.venv" in text or ".venv" in text, path
        assert "NMR_HOUSEHOLD_ACCOUNT_IDS" in text, path
        if path.name != "public-agents.md":
            assert "httpx" in lowered or "requirements.txt" in text, path
    owner = _text(ROOT / "bin" / "run-stdio-owner")
    readme = _text(ROOT / "README.md")
    assert "read-only" not in readme.casefold() or "owner writes" in readme.casefold()
    assert "add_transactions" in readme
    instructions = _text(ROOT / "accountant" / "INSTRUCTIONS.md")
    assert "`start`" in instructions or " start " in instructions
    exclude = _text(REPO / "scripts" / "public-export.exclude")
    assert "mcp-server/bin/run-stdio-coordinator" in exclude
    assert "NMR_HOUSEHOLD_ACCOUNT_IDS" in owner or "household" in owner.casefold()
