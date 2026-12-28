"""Partial Gate: in-scope exact reads/writes, out-of-scope blocked, Full Gate masked.

Fixtures are fictional. No household books or secrets.
"""

from __future__ import annotations

import base64
import importlib
import json
import re
from typing import Any

import anyio
import httpx
import pytest

import catalog
import local_read
import output_schemas
import personal_mode
import privacy_gate
import server
from client import NmrHttpClient
from http_paths import backend_path
from server import _OUTPUT_SCHEMA_ATTRS

IN_SCOPE = 21
OUT_OF_SCOPE = 23
CHECKING = "Fictional Flats Checking"
SAVINGS = "Cedar Jar Savings"
BUSINESS = "Side Counter Holdings"
PAYEE = "Pinetop Grocery"
CATEGORY = "Groceries"
TRANSFER_PAYEE = f"Transfer to {BUSINESS}"
TRANSFER_AMOUNT = "275.40"
WHEN = "2030-04-08"
POSTED = "2030-04-09"
MONTH = "2030-04"
PERIOD_END = "2030-04-01"
AMOUNT = "-18.40"
AVAILABLE = "981.60"
DENIAL = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
_GARBLED = re.compile(r"below_Text-Text-|Vendor-\d+|Category-\d+|Text-\d+")
_ACCOUNT_TOOLS = (
    "forward_runway",
    "list_scheduled",
    "assign_envelope",
    "morning_snapshot",
    "get_reconciliation",
    "read_transactions",
    "list_envelopes",
    "get_snapshot",
    "read_balances",
    "read_month_summary",
)


class _Books:
    def __init__(self, profile: dict[str, Any]) -> None:
        self.profile = profile
        self.calls: list[tuple[str, str]] = []
        self.assigned = "40.00"

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = backend_path(request.url.path)
        self.calls.append((request.method, path))
        account_id = _account_from(path, request)
        if path == "/api/auth/me":
            return httpx.Response(200, json=self.profile)
        if request.method == "GET" and path == "/api/accounts":
            return httpx.Response(
                200,
                json={
                    "accounts": [
                        {"id": IN_SCOPE, "name": CHECKING, "type": "checking", "business": False},
                        {"id": 22, "name": SAVINGS, "type": "savings", "business": False},
                        {"id": OUT_OF_SCOPE, "name": BUSINESS, "type": "checking", "business": False},
                    ]
                },
            )
        if account_id == OUT_OF_SCOPE:
            return httpx.Response(403, json={"detail": "Access denied"})
        if request.method == "GET" and path == f"/api/accounts/{IN_SCOPE}/transactions":
            return httpx.Response(200, json=_transactions())
        if request.method == "GET" and path == f"/api/accounts/{IN_SCOPE}/month-summary":
            return httpx.Response(200, json=_month_summary())
        if request.method == "GET" and path == "/api/accounts/balances":
            return httpx.Response(200, json=_balances())
        if request.method == "GET" and path == f"/api/accounts/{IN_SCOPE}/balance":
            return httpx.Response(200, json=_balance())
        if request.method == "GET" and path == f"/api/accounts/{IN_SCOPE}/morning-snapshot":
            return httpx.Response(200, json=_morning())
        if request.method == "GET" and path == "/api/runway":
            return httpx.Response(200, json=_runway())
        if request.method == "GET" and path == "/api/scheduled":
            return httpx.Response(200, json=_scheduled())
        if request.method == "GET" and path == "/api/envelopes":
            return httpx.Response(200, json=_envelopes(self.assigned))
        if request.method == "PUT" and path == "/api/envelopes":
            sent = json.loads(request.content.decode() or "{}")
            written = sent.get("account_id")
            if written == OUT_OF_SCOPE or str(written) == str(OUT_OF_SCOPE):
                return httpx.Response(403, json={"detail": "Access denied"})
            self.assigned = str(sent.get("assigned") or self.assigned)
            return httpx.Response(200, json=_envelopes(self.assigned))
        if request.method == "GET" and path == "/api/reconciliation":
            return httpx.Response(200, json=_reconciliation())
        if request.method == "GET" and path == "/api/categories":
            return httpx.Response(
                200,
                json={"categories": [{"id": 4, "name": CATEGORY}, {"id": 5, "name": "Dining"}]},
            )
        if request.method == "GET" and path == "/api/projection":
            return httpx.Response(
                200,
                json={
                    "account_id": IN_SCOPE,
                    "upcoming": [],
                    "summary": {"low_point": {"date": "2030-04-20", "projected": "40.00"}},
                },
            )
        if request.method == "GET" and path == "/api/ledger":
            return httpx.Response(200, json={"entries": _transactions()["entries"], "total": 1})
        return httpx.Response(404, json={"detail": "missing"})


def _account_from(path: str, request: httpx.Request) -> int | None:
    raw = request.url.params.get("account_id")
    if raw and str(raw).isdecimal():
        return int(raw)
    parts = path.split("/")
    if len(parts) >= 4 and parts[1:3] == ["api", "accounts"] and parts[3].isdigit():
        return int(parts[3])
    return None


def _transactions() -> dict[str, Any]:
    return {
        "account_id": IN_SCOPE,
        "account_name": CHECKING,
        "account_type": "checking",
        "entries": [
            {
                "id": 501,
                "account_id": IN_SCOPE,
                "account_name": CHECKING,
                "account_type": "checking",
                "payee": PAYEE,
                "amount": AMOUNT,
                "occurred_on": WHEN,
                "posted_on": POSTED,
                "status": "cleared",
                "planned": False,
                "category": CATEGORY,
                "categories": [CATEGORY],
                "memo": "weekly shop",
            },
            {
                "id": 502,
                "account_id": IN_SCOPE,
                "account_name": CHECKING,
                "payee": TRANSFER_PAYEE,
                "memo": f"Move to {BUSINESS}",
                "amount": f"-{TRANSFER_AMOUNT}",
                "occurred_on": WHEN,
                "posted_on": POSTED,
                "status": "cleared",
                "planned": False,
                "category": "Transfer",
                "categories": ["Transfer"],
                "linked_entry_id": 777,
                "linked": {
                    "id": 777,
                    "account_id": OUT_OF_SCOPE,
                    "account_name": BUSINESS,
                    "payee": f"Transfer from {CHECKING}",
                    "amount": TRANSFER_AMOUNT,
                },
            },
        ],
        "total": 2,
        "limit": 50,
        "offset": 0,
        "has_more": False,
    }


def _month_summary() -> dict[str, Any]:
    return {
        "account_id": IN_SCOPE,
        "account_name": CHECKING,
        "account_type": "checking",
        "month": MONTH,
        "income": "0.00",
        "planned_income": "0.00",
        "from_last_month": "0.00",
        "to_next_month": "0.00",
        "ready_to_assign_parts": {
            "from_last_month": "0.00",
            "cleared_income": "0.00",
            "planned_income": "0.00",
            "assigned_and_adjustments": "0.00",
        },
        "ready_to_assign_without_planned_income": "25.00",
        "spend_by_category": [
            {
                "category": CATEGORY,
                "amount": "18.40",
                "spent": "18.40",
                "returned": "0.00",
                "planned": "0.00",
                "budgeted": "40.00",
                "remaining": "21.60",
            }
        ],
        "ready_to_assign": "25.00",
    }


def _balances() -> dict[str, Any]:
    return {
        "as_of": WHEN,
        "accounts": [
            {
                "id": IN_SCOPE,
                "account_id": IN_SCOPE,
                "name": CHECKING,
                "account_name": CHECKING,
                "account_type": "checking",
                "available": AVAILABLE,
                "projected": "900.00",
            },
            {
                "id": 22,
                "account_id": 22,
                "name": SAVINGS,
                "account_name": SAVINGS,
                "account_type": "savings",
                "available": "200.00",
                "projected": "200.00",
            },
        ],
    }


def _balance() -> dict[str, Any]:
    return {
        "account_id": IN_SCOPE,
        "available": AVAILABLE,
        "projected": "900.00",
        "period_end": PERIOD_END,
        "ending_balance": "1000.00",
        "as_of": WHEN,
    }


def _morning() -> dict[str, Any]:
    return {
        "account_id": IN_SCOPE,
        "as_of": WHEN,
        "month": MONTH,
        "available": AVAILABLE,
        "projected": "900.00",
        "ready_to_assign": "25.00",
        "held_for_next_rent": "0.00",
        "safe_to_assign": {"amount": "25.00", "floor": "10.00"},
        "low_point": {"date": "2030-04-20", "projected": "40.00"},
        "envelopes": [
            {
                "id": 1,
                "category": CATEGORY,
                "assigned": "40.00",
                "spent": "55.00",
                "remaining": "-15.00",
                "over": "15.00",
            }
        ],
        "envelope_count": 1,
        "floor": "below_floor",
    }


def _runway() -> dict[str, Any]:
    return {
        "account_id": IN_SCOPE,
        "horizon_days": 30,
        "step": "week",
        "cash_floor": "50.00",
        "first_below_floor": None,
        "low_point": {"date": "2030-04-20", "projected": "40.00"},
        "periods": [
            {
                "start": WHEN,
                "end": "2030-04-14",
                "projected": "900.00",
                "low": "880.00",
                "label": "CALM",
            }
        ],
        "variable_spend": [{"category": CATEGORY, "weekly_average": "10.00"}],
        "envelopes": [{"category": CATEGORY, "assigned": "40.00", "remaining": "10.00", "spent": "30.00"}],
    }


def _scheduled() -> dict[str, Any]:
    return {
        "scheduled": [
            {
                "id": 31,
                "account_id": IN_SCOPE,
                "payee": "Harbor Electric",
                "amount": "-64.10",
                "cadence": "monthly",
                "next_date": "2030-04-12",
                "category": "Utilities",
            },
            {
                "id": 32,
                "account_id": IN_SCOPE,
                "payee": TRANSFER_PAYEE,
                "amount": f"-{TRANSFER_AMOUNT}",
                "cadence": "monthly",
                "next_date": "2030-04-12",
                "transfer_account_id": OUT_OF_SCOPE,
            },
        ]
    }


def _envelopes(assigned: str) -> dict[str, Any]:
    return {
        "account_id": IN_SCOPE,
        "month": MONTH,
        "ready_to_assign": "25.00",
        "account_labels": {"account_name": CHECKING, "account_type": "checking"},
        "envelopes": [
            {
                "id": 1,
                "name": CATEGORY,
                "category": CATEGORY,
                "assigned": assigned,
                "spent": "18.40",
                "remaining": "21.60",
            }
        ],
    }


def _reconciliation() -> dict[str, Any]:
    return {
        "statement_id": 9,
        "account_id": IN_SCOPE,
        "period_end": PERIOD_END,
        "ending_balance": "1000.00",
        "available": AVAILABLE,
        "gap": "0.00",
        "in_period_cleared": [
            {
                "id": 501,
                "account_id": IN_SCOPE,
                "payee": PAYEE,
                "amount": AMOUNT,
                "occurred_on": WHEN,
                "posted_on": POSTED,
                "status": "cleared",
            }
        ],
        "unmatched_planned": [],
        "post_statement_cleared": [],
        "note": None,
        "category_suggestions": [],
    }


def _agent_token() -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "15", "agt": True}).encode()).decode().rstrip("=")
    return f"header.{payload}.sig"


def _client(books: _Books) -> NmrHttpClient:
    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(books.handler))
    client = NmrHttpClient(http=http, token=_agent_token())
    client.credential_id = "agent-partial"  # type: ignore[attr-defined]
    return client


def _adopt_personal_schema() -> None:
    """Match a process that started with NMR_DEPLOYMENT=personal."""
    personal_mode.clear_schema_lock()
    personal_mode.reset_health_cache()
    privacy_gate._PERSONAL_AT_IMPORT = personal_mode._env_personal()
    rebuilt = importlib.reload(output_schemas)
    for spec in catalog.TOOL_CATALOG:
        attr = _OUTPUT_SCHEMA_ATTRS.get(spec["name"])
        if attr is not None:
            spec["outputSchema"] = getattr(rebuilt, attr)
    server.adopt_backend_schema()


def _arm_partial(monkeypatch: pytest.MonkeyPatch, tmp_path, client: NmrHttpClient) -> None:
    monkeypatch.setenv("NMR_PRIVACY_GATE", "partial")
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", f"{IN_SCOPE},22")
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "outside")
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("NMR_LOCAL_READ", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    privacy_gate.bind_client(client)
    monkeypatch.setattr(server, "_agent_client", lambda: client)
    local_read.note_transport("stdio")
    _adopt_personal_schema()


def _arm_full(monkeypatch: pytest.MonkeyPatch, tmp_path, client: NmrHttpClient) -> None:
    monkeypatch.setenv("NMR_PRIVACY_GATE", "full")
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", f"{IN_SCOPE},22")
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "outside")
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("NMR_LOCAL_READ", raising=False)
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    privacy_gate.bind_client(client)
    monkeypatch.setattr(server, "_agent_client", lambda: client)
    _adopt_personal_schema()


def _invoke(name: str, arguments: dict[str, Any]) -> tuple[str, str]:
    try:
        result = anyio.run(server.call_tool, name, arguments)
    except server._ToolCallError as exc:
        return "error", str(exc)
    content = result[0] if isinstance(result, tuple) else result
    return "ok", content[0].text


def _body(kind: str, text: str) -> dict[str, Any]:
    parsed = json.loads(text)
    assert isinstance(parsed, dict), text
    return parsed


def _assert_clean(text: str) -> None:
    assert "PRIVACY_GATE_BLOCKED" not in text
    assert "KnownValue" not in text
    assert '"Handle"' not in text
    assert "below_Text-Text-" not in text
    assert _GARBLED.search(text) is None
    assert BUSINESS not in text


def _editor() -> dict[str, Any]:
    return {"id": 15, "username": "rowan", "role": "editor", "is_automation": False}


def _in_scope_args(name: str) -> dict[str, Any]:
    if name == "forward_runway":
        return {"account_id": IN_SCOPE, "horizon_days": 30, "step": "week"}
    if name == "list_scheduled":
        return {"account_id": IN_SCOPE}
    if name == "assign_envelope":
        return {"account_id": IN_SCOPE, "month": MONTH, "category": CATEGORY, "assigned": "45.00"}
    if name == "morning_snapshot":
        return {"account_id": IN_SCOPE}
    if name == "get_reconciliation":
        return {"account_id": IN_SCOPE, "period_end": PERIOD_END}
    if name == "read_transactions":
        return {"account_id": IN_SCOPE, "from": "2030-04-01", "to": "2030-04-30"}
    if name == "list_envelopes":
        return {"account_id": IN_SCOPE, "month": MONTH}
    if name == "get_snapshot":
        return {"account_id": IN_SCOPE, "as_of": WHEN}
    if name == "read_balances":
        return {"as_of": WHEN, "account_id": IN_SCOPE}
    if name == "read_month_summary":
        return {"account_id": IN_SCOPE, "month": MONTH}
    raise AssertionError(name)


def _out_of_scope_args(name: str) -> dict[str, Any]:
    args = _in_scope_args(name)
    if "account_id" in args:
        args["account_id"] = OUT_OF_SCOPE
    return args


@pytest.fixture(autouse=True)
def _no_backend_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)


@pytest.mark.parametrize("name", _ACCOUNT_TOOLS)
def test_partial_in_scope_tools_return_exact_unmasked_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path, name: str
) -> None:
    books = _Books(_editor())
    _arm_partial(monkeypatch, tmp_path, _client(books))
    kind, text = _invoke(name, _in_scope_args(name))
    assert kind == "ok", text
    body = _body(kind, text)
    assert body.get("status") not in {403, 503}
    assert body.get("code") not in {"ACCESS_DENIED", "PRIVACY_GATE", "PRIVACY_GATE_BLOCKED"}
    _assert_clean(text)
    blob = json.dumps(body)
    if name == "forward_runway":
        assert CATEGORY in blob
        assert "900.00" in blob
        assert body.get("account_id") in {IN_SCOPE, None} or "account_id" not in body or body["account_id"] == IN_SCOPE
    elif name == "list_scheduled":
        assert "Harbor Electric" in blob
        assert "2030-04-12" in blob
        assert "-64.10" in blob
    elif name == "assign_envelope":
        assert CATEGORY in blob
        assert "45.00" in blob
        assert CHECKING in blob or body.get("account_id") == IN_SCOPE
    elif name == "morning_snapshot":
        assert body["available"] == AVAILABLE
        assert body["projected"] == "900.00"
        assert body["envelopes"][0]["category"] == CATEGORY
        assert body["envelopes"][0]["status"] == "overspent"
        floor = body.get("floor")
        assert floor in ("10.00", "below_floor") or floor == {"status": "below_floor"}
        assert body["available"] != {"status": "masked"}
    elif name == "get_reconciliation":
        assert body.get("error") != "masked"
        assert body["gap"] == "0.00"
        assert body["available"] == AVAILABLE
        assert PAYEE in blob
        assert WHEN in blob
    elif name == "read_transactions":
        assert body["entries"][0]["payee"] == PAYEE
        assert body["entries"][0]["occurred_on"] == WHEN
        assert body["entries"][0]["amount"] == AMOUNT
        assert body["account_name"] == CHECKING
    elif name == "list_envelopes":
        assert CATEGORY in blob
        assert CHECKING in blob
    elif name == "get_snapshot":
        names = [row.get("account_name") or row.get("name") for row in body["accounts"]]
        assert CHECKING in names
        assert BUSINESS not in names
    elif name == "read_balances":
        names = [row.get("account_name") or row.get("name") for row in body["accounts"]]
        assert CHECKING in names
        assert "Vendor-1" not in blob
    elif name == "read_month_summary":
        assert CATEGORY in blob
        assert "Category-1" not in blob


def test_partial_list_categories_keeps_real_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books(_editor())
    _arm_partial(monkeypatch, tmp_path, _client(books))
    kind, text = _invoke("list_categories", {})
    assert kind == "ok", text
    _assert_clean(text)
    assert CATEGORY in text
    assert "Category-1" not in text
    assert "Dining" in text


def test_partial_read_balances_keeps_real_account_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books(_editor())
    _arm_partial(monkeypatch, tmp_path, _client(books))
    kind, text = _invoke("read_balances", {"as_of": WHEN})
    assert kind == "ok", text
    _assert_clean(text)
    assert CHECKING in text
    assert SAVINGS in text
    assert "Vendor-1" not in text
    assert "Vendor-2" not in text
    assert BUSINESS not in text


@pytest.mark.parametrize("name", _ACCOUNT_TOOLS)
def test_partial_out_of_scope_tools_stay_blocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path, name: str
) -> None:
    books = _Books(_editor())
    _arm_partial(monkeypatch, tmp_path, _client(books))
    kind, text = _invoke(name, _out_of_scope_args(name))
    body = _body(kind, text)
    assert body.get("status") == 403 or body.get("code") == "ACCESS_DENIED" or body == DENIAL
    assert BUSINESS not in text
    assert CHECKING not in text or name == "read_balances"


def test_partial_redacts_out_of_scope_transfer_legs(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books(_editor())
    _arm_partial(monkeypatch, tmp_path, _client(books))
    kind, text = _invoke(
        "read_transactions",
        {"account_id": IN_SCOPE, "from": "2030-04-01", "to": "2030-04-30"},
    )
    assert kind == "ok", text
    assert BUSINESS not in text
    assert f'"amount": "{TRANSFER_AMOUNT}"' not in text
    shown = json.loads(text)
    linked = shown["entries"][1].get("linked")
    assert linked in (None, {"redacted": True})
    kind, scheduled = _invoke("list_scheduled", {"account_id": IN_SCOPE})
    assert kind == "ok", scheduled
    assert BUSINESS not in scheduled
    rows = json.loads(scheduled)["scheduled"]
    transfer = next(row for row in rows if row.get("id") == 32)
    assert transfer.get("transfer_account_id") in (None,)


@pytest.mark.parametrize("name", _ACCOUNT_TOOLS)
def test_full_gate_stays_masked_and_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path, name: str
) -> None:
    books = _Books(_editor())
    _arm_full(monkeypatch, tmp_path, _client(books))
    kind, text = _invoke(name, _in_scope_args(name))
    if name == "assign_envelope":
        body = _body(kind, text)
        leaked = CHECKING in text or (CATEGORY in text and "Category-" not in text)
        assert not leaked
        if body.get("status") == 403 or body.get("code") == "ACCESS_DENIED":
            assert ("PUT", "/api/envelopes") not in books.calls
        return
    if kind == "error":
        assert PAYEE not in text
        assert CHECKING not in text
        return
    assert PAYEE not in text
    assert CHECKING not in text
    assert SAVINGS not in text
    if name in {"list_envelopes", "read_month_summary", "morning_snapshot", "forward_runway"}:
        assert CATEGORY not in text or "Category-" in text or "masked" in text
