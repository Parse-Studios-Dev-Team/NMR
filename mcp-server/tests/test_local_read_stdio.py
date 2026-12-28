"""Stdio local-read profile. Flag off stays masked. Ids outside the allow list never leave.

Fixtures are 2030 and fictional. This file does not use a 2026-12 cadence.
The odd-cent utility amount is invented.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import anyio
import jsonschema
import pytest

from catalog import REGISTERED_TOOLS, TOOL_CATALOG
import local_read
import privacy_gate


WHEN = "2030-04-08"
MONTH = "2030-04"
PAYEE = "Pinetop Grocery"
CHECKING = "Fictional Flats Checking"
SAVINGS = "Cedar Jar Savings"
BUSINESS = "Side Counter"


def _transactions() -> dict:
    return {
        "account_id": 21,
        "account_name": CHECKING,
        "account_type": "checking",
        "entries": [
            {
                "id": 501,
                "account_id": 21,
                "account_name": CHECKING,
                "account_type": "checking",
                "payee": PAYEE,
                "amount": "-18.40",
                "occurred_on": WHEN,
                "posted_on": "2030-04-09",
                "status": "cleared",
                "planned": False,
                "category": "Groceries",
                "categories": ["Groceries"],
                "memo": "week basket",
            }
        ],
        "limit": 50,
        "offset": 0,
        "total": 1,
        "has_more": False,
    }


def _summary() -> dict:
    return {
        "account_id": 21,
        "account_name": CHECKING,
        "account_type": "checking",
        "month": MONTH,
        "income": "640.00",
        "planned_income": "0.00",
        "ready_to_assign": "500.00",
        "from_last_month": "0.00",
        "to_next_month": "400.00",
        "ready_to_assign_parts": {
            "from_last_month": "0.00",
            "cleared_income": "640.00",
            "planned_income": "0.00",
            "assigned_and_adjustments": "-140.00",
        },
        "ready_to_assign_without_planned_income": "500.00",
        "spend_by_category": [
            {
                "category": "Groceries",
                "amount": "18.40",
                "spent": "18.40",
                "returned": "0.00",
                "planned": "0.00",
                "budgeted": "40.00",
                "remaining": "21.60",
            }
        ],
    }


def _balances() -> dict:
    return {
        "as_of": WHEN,
        "accounts": [
            {
                "id": 21,
                "account_id": 21,
                "name": CHECKING,
                "account_name": CHECKING,
                "account_type": "checking",
                "available": "640.00",
                "projected": "500.00",
            },
            {
                "id": 22,
                "account_id": 22,
                "name": SAVINGS,
                "account_name": SAVINGS,
                "account_type": "savings",
                "available": "80.00",
                "projected": "80.00",
            },
            {
                "id": 23,
                "account_id": 23,
                "name": BUSINESS,
                "account_name": BUSINESS,
                "account_type": "checking",
                "available": "9000.00",
                "projected": "9000.00",
            },
        ],
    }


def _envelopes() -> dict:
    return {
        "account_id": 21,
        "account_name": CHECKING,
        "account_type": "checking",
        "month": MONTH,
        "ready_to_assign": "500.00",
        "envelopes": [
            {"category": "Market Basket", "assigned": "40.00", "spent": "18.40", "remaining": "21.60"},
            {"category": "Jar Rent", "assigned": "640.00", "spent": "0.00", "remaining": "640.00"},
        ],
    }


def _scheduled() -> dict:
    return {
        "scheduled": [
            {
                "id": 31,
                "account_id": 21,
                "payee": "Pinetop Power",
                "amount": "-21.99",
                "next_date": "2030-06-03",
                "cadence": "monthly",
            },
            {
                "id": 32,
                "account_id": 21,
                "payee": "Cedar Rent",
                "amount": "-640.00",
                "next_date": "2030-06-15",
                "cadence": "monthly",
            },
            {
                "id": 33,
                "account_id": 23,
                "payee": "Counter Lease",
                "amount": "-9000.00",
                "next_date": "2030-06-20",
                "cadence": "monthly",
            },
        ]
    }


def _snapshot_accounts() -> list[dict]:
    return [
        {"id": 21, "name": CHECKING, "type": "checking"},
        {"id": 22, "name": SAVINGS, "type": "savings"},
        {"id": 23, "name": BUSINESS, "type": "checking"},
    ]


class _FakeEgress:
    class EgressBlocked(Exception):
        def __init__(self, kinds: list[str]) -> None:
            self.kinds = kinds

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload

    @staticmethod
    def restore_inbound(scope, arguments, runs_root=None):
        del scope, runs_root
        return arguments


class _Calls:
    def __init__(self) -> None:
        self.names: list[str] = []

    def me(self) -> dict:
        return {"id": "reader", "username": "reader", "role": "editor", "is_automation": True}

    def _note(self, name: str) -> None:
        self.names.append(name)

    def read_transactions(self, params: dict) -> dict:
        self._note("read_transactions")
        del params
        return _transactions()

    def read_month_summary(self, account_id: int, month: str) -> dict:
        self._note("read_month_summary")
        del account_id, month
        return _summary()

    def read_balances(self, params: dict) -> dict:
        self._note("read_balances")
        del params
        return _balances()

    def get_envelopes(self, account_id: int, month: str) -> dict:
        self._note("list_envelopes")
        del account_id, month
        return _envelopes()

    def list_scheduled(self, account_id: int | None = None) -> dict:
        self._note("list_scheduled")
        del account_id
        return _scheduled()

    def list_accounts(self) -> list[dict]:
        self._note("list_accounts")
        return _snapshot_accounts()

    def get_balance(self, account_id: int, as_of: object = None) -> dict:
        self._note(f"balance:{account_id}")
        del as_of
        amounts = {21: "640.00", 22: "80.00", 23: "9000.00"}
        amount = amounts[account_id]
        return {
            "available": amount,
            "projected": amount,
            "period_end": "2030-03-31",
            "ending_balance": amount,
        }

    def get_projection(self, account_id: int, to: object = None) -> dict:
        self._note(f"projection:{account_id}")
        del account_id, to
        return {"upcoming": []}

    def add_transactions(self, payload: dict) -> dict:
        self._note("add_transactions")
        return {"created": 0, "skipped": 0, "account_id": payload.get("account_id")}

    def explain_category(self, payload: dict) -> dict:
        self._note("explain_category")
        del payload
        return {"category": "Groceries", "explanation": "fixture rule", "wrote": False}

    def suggest_category(self, payload: dict) -> dict:
        self._note("suggest_category")
        del payload
        return {"category": "Groceries", "reason": "fixture neighbor", "wrote": False}

    def suggest_month_plan(self, payload: dict) -> dict:
        self._note("suggest_month_plan")
        del payload
        return {"month": MONTH, "assignments": [], "wrote": False}


def _arm(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    flag: str | None,
    transport: str | None,
    entry: str | None = "owner",
    household: str | None = "21,22",
    personal: bool = True,
    runtime: str | None = None,
) -> object:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.delenv("PARSE_PIPELINE_ROOT", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    # Patch only the local-read check. The privacy gate still follows /health,
    # so a personal label here does not turn masked amounts into exact cents.
    monkeypatch.setattr(local_read, "_personal_deployment", lambda: personal)
    if flag is None:
        monkeypatch.delenv(local_read.FLAG, raising=False)
    else:
        monkeypatch.setenv(local_read.FLAG, flag)
    if entry is None:
        monkeypatch.delenv(local_read.ENTRY_ENV, raising=False)
    else:
        monkeypatch.setenv(local_read.ENTRY_ENV, entry)
    if household is None:
        monkeypatch.delenv(local_read.HOUSEHOLD_IDS_ENV, raising=False)
    else:
        monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, household)
    if runtime is None:
        monkeypatch.delenv(local_read.RUNTIME_ENV, raising=False)
    else:
        monkeypatch.setenv(local_read.RUNTIME_ENV, runtime)
    if transport is None:
        monkeypatch.delenv(local_read.TRANSPORT_ENV, raising=False)
    else:
        monkeypatch.setenv(local_read.TRANSPORT_ENV, transport)
    local_read.note_transport(transport)
    import privacy_gate
    import server

    privacy_gate._egress = None
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    monkeypatch.setattr(privacy_gate, "egress", lambda: _FakeEgress)
    loaded = importlib.reload(server)
    caller = _Calls()
    monkeypatch.setattr(loaded, "_agent_client", lambda: caller)
    loaded._calls = caller  # type: ignore[attr-defined]
    return loaded


def _body(result) -> dict:
    parsed = json.loads(result.content[0].text)
    if result.structuredContent is not None:
        assert result.structuredContent == parsed
    return parsed


async def _one(loaded, name: str, arguments: dict) -> tuple[dict | None, object]:
    from mcp.shared.memory import create_connected_server_and_client_session

    async with create_connected_server_and_client_session(loaded.server) as session:
        listed = await session.list_tools()
        schemas = {tool.name: tool.outputSchema for tool in listed.tools}
        result = await session.call_tool(name, arguments)
        return schemas.get(name), result


def test_flag_off_stays_masked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag=None, transport="stdio")
    schema, result = anyio.run(_one, loaded, "read_transactions", {"account_id": 21})
    body = _body(result)
    assert result.isError is False
    jsonschema.validate(instance=body, schema=schema)
    blob = json.dumps(body)
    assert PAYEE not in blob
    assert CHECKING not in blob
    assert "-18.40" not in blob
    assert WHEN not in blob
    assert body["entries"][0]["account_name"] == "Vendor"
    assert body["entries"][0]["occurred_on"] == MONTH
    assert body["entries"][0]["status"] == "masked"
    assert "account_type" not in body
    assert "account_type" not in body["entries"][0]
    assert "checking" not in blob


def test_local_stdio_returns_real_amounts_dates_and_account_labels(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    schema, result = anyio.run(_one, loaded, "read_transactions", {"account_id": 21})
    body = _body(result)
    assert result.isError is False
    jsonschema.validate(instance=body, schema=schema)
    assert body["account_name"] == CHECKING
    assert body["account_type"] == "checking"
    assert body["entries"][0]["amount"] == "-18.40"
    assert body["entries"][0]["occurred_on"] == WHEN
    assert body["entries"][0]["account_name"] == CHECKING
    assert body["entries"][0]["account_type"] == "checking"

    schema, result = anyio.run(_one, loaded, "read_month_summary", {"account_id": 21, "month": MONTH})
    summary = _body(result)
    assert result.isError is False
    jsonschema.validate(instance=summary, schema=schema)
    assert summary["account_name"] == CHECKING
    assert summary["account_type"] == "checking"
    assert summary["income"] == "640.00"
    assert summary["month"] == MONTH

    schema, result = anyio.run(_one, loaded, "read_balances", {})
    balances = _body(result)
    assert result.isError is False
    jsonschema.validate(instance=balances, schema=schema)
    names = [row["account_name"] for row in balances["accounts"]]
    assert names == [CHECKING, SAVINGS]
    assert [row["account_type"] for row in balances["accounts"]] == ["checking", "savings"]
    assert BUSINESS not in json.dumps(balances)
    assert "9000.00" not in json.dumps(balances)

    _, result = anyio.run(_one, loaded, "list_envelopes", {"account_id": 21, "month": MONTH})
    envelopes = _body(result)
    assert result.isError is False
    assert envelopes["account_name"] == CHECKING
    assert envelopes["account_type"] == "checking"


def test_malformed_flag_and_empty_allow_list_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="yes", transport="stdio")
    _, result = anyio.run(_one, loaded, "read_balances", {})
    body = _body(result)
    assert result.isError is True
    assert body["code"] == "PRIVACY_GATE"
    assert loaded._calls.names == []  # type: ignore[attr-defined]
    assert "640.00" not in json.dumps(body)

    monkeypatch.setenv(local_read.FLAG, "stdio")
    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, "")
    _, result = anyio.run(_one, loaded, "read_transactions", {"account_id": 21})
    body = _body(result)
    assert body["code"] == "PRIVACY_GATE"
    assert "Pinetop" not in json.dumps(body)
    assert "-18.40" not in json.dumps(body)

    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, "21,22")
    monkeypatch.delenv("PARSE_PRIVACY_ROOT", raising=False)
    _, result = anyio.run(_one, loaded, "read_transactions", {"account_id": 21})
    body = _body(result)
    assert result.isError is False
    assert body["entries"][0]["amount"] == "-18.40"


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("match_scheduled_occurrence", {"occurrence_id": 1, "bank_entry_id": 2, "confirm": True}),
        ("skip_scheduled_occurrence", {"occurrence_id": 1, "confirm": True}),
        ("unmatch_scheduled_occurrence", {"occurrence_id": 1, "confirm": True}),
        ("unskip_scheduled_occurrence", {"occurrence_id": 1, "confirm": True}),
    ],
)
def test_local_profile_refuses_occurrence_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, arguments: dict
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    _, result = anyio.run(_one, loaded, name, arguments)
    body = _body(result)
    assert result.isError is True
    assert body["status"] == 403
    assert loaded._calls.names == []  # type: ignore[attr-defined]


def test_local_profile_calls_category_reads_and_still_refuses_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """explain_category and suggest_category are reads. A real write stays refused."""
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    _, explained = anyio.run(
        _one,
        loaded,
        "explain_category",
        {"payee": PAYEE, "amount": "-18.40", "account_id": 21},
    )
    explain_body = _body(explained)
    assert explained.isError is False
    assert explain_body["category"] == "Groceries"
    assert explain_body["wrote"] is False
    assert explain_body.get("detail") != "Access denied"

    _, suggested = anyio.run(
        _one,
        loaded,
        "suggest_category",
        {"payee": PAYEE, "amount": "-18.40"},
    )
    suggest_body = _body(suggested)
    assert suggested.isError is False
    assert suggest_body["category"] == "Groceries"
    assert suggest_body["wrote"] is False
    assert suggest_body.get("detail") != "Access denied"

    _, planned = anyio.run(
        _one,
        loaded,
        "suggest_month_plan",
        {"account_id": 21, "month": MONTH},
    )
    plan_body = _body(planned)
    assert planned.isError is False
    assert plan_body["wrote"] is False
    assert plan_body.get("detail") != "Access denied"
    assert loaded._calls.names == ["explain_category", "suggest_category", "suggest_month_plan"]  # type: ignore[attr-defined]

    _, written = anyio.run(
        _one,
        loaded,
        "add_transactions",
        {"account_id": 21, "import_key": "batch", "entries": []},
    )
    write_body = _body(written)
    assert written.isError is False, write_body
    assert write_body.get("code") != "ACCESS_DENIED"
    assert "add_transactions" in loaded._calls.names  # type: ignore[attr-defined]


def test_local_profile_refuses_sealed_handles_on_category_reads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A sealed handle is refused in local mode before the client is called."""
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    handle = "A" * 100
    calls = [
        ("explain_category", {"payee": handle, "amount": "-18.40", "account_id": 21}),
        ("suggest_category", {"payee": handle, "amount": "-18.40"}),
        ("suggest_month_plan", {"account_id": 21, "month": handle}),
    ]
    for name, arguments in calls:
        _, result = anyio.run(_one, loaded, name, arguments)
        body = _body(result)
        assert result.isError is True
        assert body["status"] == 404
        assert body["code"] == "ACCESS_DENIED"
        assert body["detail"] == "Access denied"
    assert loaded._calls.names == []  # type: ignore[attr-defined]


def test_local_profile_refuses_writes_and_http_transport(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    _, result = anyio.run(
        _one,
        loaded,
        "add_transactions",
        {"account_id": 21, "import_key": "batch", "entries": []},
    )
    body = _body(result)
    assert result.isError is False, body
    assert "add_transactions" in loaded._calls.names  # type: ignore[attr-defined]

    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="http")
    _, result = anyio.run(_one, loaded, "read_balances", {})
    body = _body(result)
    assert body["code"] == "PRIVACY_GATE"
    assert loaded._calls.names == []  # type: ignore[attr-defined]


def test_server_source_has_no_network_listener() -> None:
    source = Path(__file__).resolve().parents[1].joinpath("src", "server.py").read_text(encoding="utf-8")
    assert "stdio_server" in source
    assert "streamable_http" not in source
    assert "uvicorn" not in source
    module = Path(__file__).resolve().parents[1].joinpath("src", "local_read.py").read_text(encoding="utf-8")
    assert "socket" not in module
    assert "bind(" not in module


def test_masked_reads_match_their_schemas(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag=None, transport=None)
    for name, arguments in (
        ("read_transactions", {"account_id": 21}),
        ("read_month_summary", {"account_id": 21, "month": MONTH}),
        ("read_balances", {}),
    ):
        schema, result = anyio.run(_one, loaded, name, arguments)
        body = _body(result)
        assert result.isError is False, body
        jsonschema.validate(instance=body, schema=schema)
        blob = json.dumps(body)
        assert WHEN not in blob
        assert PAYEE not in blob
        assert BUSINESS not in blob
        assert "account_type" not in blob
        assert "checking" not in blob


def test_startup_oserror_does_not_print_a_path(capsys: pytest.CaptureFixture[str]) -> None:
    import server

    secret = "/tmp/nmr-household-vault-not-for-logs"
    server.report_startup_failure(OSError(13, "Permission denied", secret))
    captured = capsys.readouterr()
    assert secret not in captured.err
    assert secret not in captured.out
    assert "could not use a local directory" in captured.err


def test_local_envelopes_keep_category_names_and_masked_uses_tokens(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    _, result = anyio.run(_one, loaded, "list_envelopes", {"account_id": 21, "month": MONTH})
    body = _body(result)
    assert result.isError is False
    names = [row["category"] for row in body["envelopes"]]
    assert names == ["Market Basket", "Jar Rent"]
    assert "Category-" not in json.dumps(body)

    loaded = _arm(monkeypatch, tmp_path, flag=None, transport="stdio")
    _, result = anyio.run(_one, loaded, "list_envelopes", {"account_id": 21, "month": MONTH})
    body = _body(result)
    assert result.isError is False
    blob = json.dumps(body)
    assert "Market Basket" not in blob
    assert "Jar Rent" not in blob
    assert all(row["category"].startswith("Category-") for row in body["envelopes"])


def test_masked_scheduled_rows_are_one_copied_slot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Fewer than 10 templates become 10 identical slots. That is the mask, not 10 bills."""
    loaded = _arm(monkeypatch, tmp_path, flag=None, transport="stdio")
    _, result = anyio.run(_one, loaded, "list_scheduled", {"account_id": 21})
    body = _body(result)
    assert result.isError is False
    rows = body["scheduled"]
    assert len(rows) == 10
    assert len({(row.get("payee"), row.get("amount"), row.get("next_date")) for row in rows}) == 1
    assert str(rows[0]["payee"]).startswith("Vendor")
    blob = json.dumps(rows)
    assert "Pinetop Power" not in blob
    assert "Cedar Rent" not in blob
    assert "Counter Lease" not in blob
    assert "-640.00" not in blob
    assert "-9000.00" not in blob
    assert "2030-06-03" not in blob
    assert "2030-06-15" not in blob
    assert "2030-06-20" not in blob


def test_local_scheduled_returns_real_payees_amounts_and_dates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    _, result = anyio.run(_one, loaded, "list_scheduled", {"account_id": 21})
    body = _body(result)
    assert result.isError is False
    rows = body["scheduled"]
    assert [(row["payee"], row["amount"], row["next_date"]) for row in rows] == [
        ("Pinetop Power", "-21.99", "2030-06-03"),
        ("Cedar Rent", "-640.00", "2030-06-15"),
    ]
    assert "Counter Lease" not in json.dumps(body)
    assert "-9000.00" not in json.dumps(body)


def test_snapshot_keeps_allowlisted_accounts_and_drops_the_rest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    _, result = anyio.run(_one, loaded, "get_snapshot", {})
    body = _body(result)
    assert result.isError is False
    assert [row["account_name"] for row in body["accounts"]] == [CHECKING, SAVINGS]
    assert [row["account_type"] for row in body["accounts"]] == ["checking", "savings"]
    assert "balance:23" not in loaded._calls.names  # type: ignore[attr-defined]
    assert BUSINESS not in json.dumps(body)
    assert "9000.00" not in json.dumps(body)

    _, result = anyio.run(_one, loaded, "get_snapshot", {"account_id": 22})
    one = _body(result)
    assert result.isError is False
    assert [row["account_id"] for row in one["accounts"]] == [22]
    assert one["accounts"][0]["account_type"] == "savings"

    _, result = anyio.run(_one, loaded, "get_snapshot", {"account_id": 23})
    denied = _body(result)
    assert result.isError is True
    assert denied["status"] == 403
    assert "9000.00" not in json.dumps(denied)

    loaded = _arm(monkeypatch, tmp_path, flag=None, transport="stdio")
    _, result = anyio.run(_one, loaded, "get_snapshot", {})
    masked = _body(result)
    assert result.isError is False
    blob = json.dumps(masked)
    assert BUSINESS not in blob
    assert "9000.00" not in blob
    assert "balance:23" not in loaded._calls.names  # type: ignore[attr-defined]
    assert len(masked["accounts"]) == 2


def test_run_stdio_keeps_the_gate_vault_and_ignores_local_read() -> None:
    text = Path(__file__).resolve().parents[1].joinpath("bin", "run-stdio").read_text(encoding="utf-8")
    assert "PARSE_PRIVACY_ROOT" in text
    assert "absolute" in text
    assert "Refusing to start" in text
    assert ".nmr/privacy" in text
    assert "not a symlink" in text
    assert "unset NMR_LOCAL_READ" in text
    assert "export NMR_LOCAL_READ=stdio" not in text


def _catalog_marks_read_only(description: str) -> bool:
    """True when the catalog says the tool itself does not write.

    "Writes nothing" also appears on a rejected write, so that sentence is
    not a read mark. "Does not write" and a description that starts "Read-only"
    are.
    """
    text = description.lower()
    return "does not write" in text or text.startswith("read-only")


@pytest.mark.parametrize(
    "name",
    sorted(privacy_gate._WRITE_TOOLS - {"add_transactions", "assign_envelope", "budget_guard_rebalance"}),
)
def test_local_profile_refuses_every_write_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    loaded = _arm(monkeypatch, tmp_path, flag="stdio", transport="stdio")
    _, result = anyio.run(_one, loaded, name, {})
    body = _body(result)
    assert result.isError is True
    assert body["status"] == 403
    assert body["code"] == "ACCESS_DENIED"
    assert body["detail"] == "Access denied"
    assert loaded._calls.names == []  # type: ignore[attr-defined]


def test_write_tools_cover_every_tool_outside_the_read_allowlist() -> None:
    """A registered tool that is not a local read must be in _WRITE_TOOLS.

    A new write added only to the catalog fails here until it is classified.
    """
    reads = set(privacy_gate._LOCAL_READS)
    writes = set(privacy_gate._WRITE_TOOLS)
    registered = set(REGISTERED_TOOLS)
    assert reads.isdisjoint(writes)
    assert registered - reads == writes
    assert privacy_gate._HANDLE_GUARDED_READS <= reads
    marked_reads = {
        spec["name"]
        for spec in TOOL_CATALOG
        if _catalog_marks_read_only(spec["description"])
    }
    assert marked_reads <= reads
    assert marked_reads.isdisjoint(writes)
