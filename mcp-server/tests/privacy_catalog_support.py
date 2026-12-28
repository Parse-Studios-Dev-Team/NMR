"""Shared catalog privacy fixtures: markers, mock HTTP, and per-tool cases.

Synthetic values only. Every registered tool is either a success fixture or an
explicit refusal. The mock backend injects the same markers on success and
error responses so the sweep can search every egress surface.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
from typing import Any

import httpx
from cryptography.fernet import Fernet

import client as client_mod
import output_schemas
import personal_mode
import privacy_gate
import server
import tracing
from http_paths import backend_path

ACCOUNT_ID = 1
PAYEE = "ZQXSYNTHPAYEE4419"
MEMO = "ZQXSYNTHMEMO8821"
PERSON = "ZQXSYNTHPERSON7730"
ACCOUNT = "ZQXSYNTHACCT2294 Checking"
EMAIL = "zqxsynthperson7730@example.test"
USERNAME = "zqxsynthperson7730"
CENTS = ("-84.27", "1906.28", "976.28", "2001.00", "2310.55", "120.00", "400.00")
MARKERS = (PAYEE, MEMO, PERSON, ACCOUNT, EMAIL, USERNAME, "4419", "8821", "7730", "2294")

ENTRY = {
    "id": 501,
    "account_id": ACCOUNT_ID,
    "occurred_on": "2026-10-03",
    "posted_on": "2026-10-04",
    "amount": "-84.27",
    "payee": PAYEE,
    "memo": MEMO,
    "category": "Groceries",
    "categories": ["Groceries"],
    "status": "cleared",
    "planned": False,
    "source": "manual",
    "processing": False,
    "stale": False,
    "splits": [],
}
ENTRY_BANK = {
    **ENTRY,
    "id": 502,
    "amount": "1906.28",
    "payee": PAYEE,
    "memo": MEMO,
}

ACCOUNT_ROW = {"id": ACCOUNT_ID, "name": ACCOUNT, "type": "checking"}

REFUSAL_UNKNOWN = {"status": 404, "code": "ACCESS_DENIED", "detail": "Access denied"}
REFUSAL_WHAT_IF = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to run what-if scenarios.",
}
REFUSAL_SCHEDULED = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to stop or edit a scheduled item.",
}


def _success(arguments: dict[str, Any], *, setup: str | None = None) -> dict[str, Any]:
    case: dict[str, Any] = {"expect": "success", "arguments": arguments}
    if setup:
        case["setup"] = setup
    return case


def _refusal(arguments: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    return {"expect": "refusal", "arguments": arguments, "body": body}


# One case per registered tool. A new catalog name with no entry fails coverage.
TOOL_PRIVACY_CASES: dict[str, dict[str, Any]] = {
    "get_server_capabilities": _success({}),
    "get_auth_status": _success({}),
    "get_snapshot": _success({"as_of": "2026-10-27", "account_id": ACCOUNT_ID}),
    "add_transactions": _success({
        "account_id": ACCOUNT_ID,
        "import_key": "catalog-privacy",
        "entries": [{
            "client_id": "row-1",
            "payee": PAYEE,
            "amount": "-84.27",
            "occurred_on": "2026-10-03",
            "memo": MEMO,
        }],
    }),
    "get_transaction": _success({"id": 501}, setup="issued_handle"),
    "apply_projection": _success({"account_id": ACCOUNT_ID, "dry_run": True}),
    "read_transactions": _success({
        "account_id": ACCOUNT_ID, "from": "2026-10-01", "to": "2026-10-31",
    }),
    "read_month_summary": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "read_balances": _success({"as_of": "2026-10-27", "account_id": ACCOUNT_ID}),
    "list_transactions": _success({"account_id": ACCOUNT_ID}),
    "update_transaction": _refusal(
        {"id": 501, "payee": PAYEE, "memo": MEMO}, REFUSAL_UNKNOWN
    ),
    "delete_transaction": _success({"id": 501, "confirm": True}, setup="issued_handle"),
    "remove_import_batch": _success({
        "account_id": ACCOUNT_ID, "import_key": "catalog-privacy",
    }),
    "dismiss_duplicate_pair": _refusal({"id_a": 501, "id_b": 502}, REFUSAL_UNKNOWN),
    "assign_envelope": _success({
        "account_id": ACCOUNT_ID,
        "month": "2026-10",
        "category": "Groceries",
        "assigned": "400.00",
    }),
    "list_envelopes": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "list_envelope_history": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "get_ready_to_assign": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "close_month": _success({"account_id": ACCOUNT_ID, "month": "2026-09"}),
    "upsert_scheduled": _success({
        "account_id": ACCOUNT_ID, "payee": PAYEE, "amount": "-95.00",
    }),
    "list_scheduled": _success({"account_id": ACCOUNT_ID}),
    "stop_scheduled": _refusal({"id": 7, "confirm": True}, REFUSAL_SCHEDULED),
    "match_scheduled_occurrence": _success(
        {"occurrence_id": 501, "bank_entry_id": 502, "confirm": True},
        setup="issued_handles",
    ),
    "skip_scheduled_occurrence": _success(
        {"occurrence_id": 501, "confirm": True}, setup="issued_occurrence"
    ),
    "unmatch_scheduled_occurrence": _success(
        {"occurrence_id": 501, "confirm": True}, setup="issued_occurrence"
    ),
    "unskip_scheduled_occurrence": _success(
        {"occurrence_id": 501, "confirm": True}, setup="issued_occurrence"
    ),
    "list_categories": _success({}),
    "list_category_rules": _success({"account_id": ACCOUNT_ID}),
    "create_category_rule": _success({
        "match_text": PAYEE, "category": "Groceries", "account_id": ACCOUNT_ID,
    }),
    "explain_category": _success({
        "payee": PAYEE, "amount": "-84.27", "account_id": ACCOUNT_ID,
    }),
    "apply_rules": _success({"account_id": ACCOUNT_ID, "dry_run": True}),
    "categorize_rows": _refusal(
        {"rows": [{"id": 501, "category": "Groceries"}]}, REFUSAL_UNKNOWN
    ),
    "suggest_category": _success({"payee": PAYEE, "amount": "-84.27"}),
    "suggest_month_plan": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "merge_categories": _success({"source": "Dining", "target": "Groceries"}),
    "record_statement": _success({
        "account_id": ACCOUNT_ID,
        "period_end": "2026-09-30",
        "ending_balance": "2001.00",
    }),
    "get_reconciliation": _success({
        "account_id": ACCOUNT_ID, "period_end": "2026-09-30",
    }),
    "create_client_account": _success({"name": ACCOUNT, "type": "checking"}),
    "import_bank_feed": _success({
        "account_id": ACCOUNT_ID,
        "format": "csv",
        "content": f"date,amount,payee\n2026-10-03,-84.27,{PAYEE}\n",
        "import_key": "catalog-feed",
    }),
    "export_month_package": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "send_package_to_accountant": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "answer_cpa_followup": _success({
        "account_id": ACCOUNT_ID, "question_type": "1099_vendors", "period": "2026-10",
    }),
    "forecast_what_if": _refusal({
        "account_id": ACCOUNT_ID,
        "horizon_date": "2026-12-31",
        "items": [{"amount": "-40.00", "start": "2026-12-01", "payee": PAYEE}],
    }, REFUSAL_WHAT_IF),
    "forward_runway": _success({"account_id": ACCOUNT_ID, "horizon_days": 30}),
    "privacy_status": _success({}),
    "ask_owner": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "apply_owner_answers": _refusal(
        {"answers": [{"id": 501, "category": "Groceries"}]}, REFUSAL_UNKNOWN
    ),
    "budget_guard_rebalance": _success({"account_id": ACCOUNT_ID, "month": "2026-10"}),
    "morning_snapshot": _success({"account_id": ACCOUNT_ID}),
    "clear_posted": _success({
        "account_id": ACCOUNT_ID,
        "items": [{
            "date": "2026-10-03", "amount": "-84.27", "payee": PAYEE, "status": "posted",
        }],
    }),
    "reconcile_statement": _success({
        "account_id": ACCOUNT_ID,
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "opening_balance": "0.00",
        "closing_balance": "0.00",
        "statement": f"date,amount,payee\n2026-10-03,-84.27,{PAYEE}\n",
    }),
    "voice_query": _success({
        "question": "What is available?", "account_id": ACCOUNT_ID,
    }),
    "send_feedback": _success({
        "kind": "confusing",
        "tool": "list_transactions",
        "note": "The date filter is hard to find.",
    }),
}


def require_pipeline() -> None:
    root = os.environ.get("PARSE_PIPELINE_ROOT", "")
    if not Path(root, "pipeline", "privacy", "egress.py").is_file():
        raise AssertionError("real egress missing; catalog privacy sweep must run")


def error_detail() -> str:
    return (
        f"payee {PAYEE} memo {MEMO} person {PERSON} "
        f"account {ACCOUNT} amount -84.27"
    )


def _month_summary() -> dict[str, Any]:
    return {
        "account_id": ACCOUNT_ID,
        "account_name": ACCOUNT,
        "account_type": "checking",
        "month": "2026-10",
        "income": "2310.55",
        "planned_income": "0.00",
        "ready_to_assign": "120.00",
        "from_last_month": "0.00",
        "to_next_month": "976.28",
        "ready_to_assign_parts": {
            "from_last_month": "0.00",
            "cleared_income": "2310.55",
            "planned_income": "0.00",
            "assigned_and_adjustments": "-84.27",
        },
        "ready_to_assign_without_planned_income": "120.00",
        "spend_by_category": [{
            "category": "Groceries",
            "amount": "84.27",
            "spent": "84.27",
            "returned": "0.00",
            "planned": "0.00",
            "budgeted": "400.00",
            "remaining": "315.73",
        }],
    }


def _balances() -> dict[str, Any]:
    return {
        "as_of": "2026-10-27",
        "accounts": [{
            "id": ACCOUNT_ID,
            "account_id": ACCOUNT_ID,
            "name": ACCOUNT,
            "account_name": ACCOUNT,
            "account_type": "checking",
            "available": "1906.28",
            "projected": "976.28",
        }],
    }


def _reconciliation() -> dict[str, Any]:
    row = {
        "id": 501,
        "amount": "-84.27",
        "occurred_on": "2026-10-03",
        "payee": PAYEE,
        "status": "cleared",
    }
    return {
        "statement_id": 9,
        "account_id": ACCOUNT_ID,
        "period_end": "2026-09-30",
        "ending_balance": "2001.00",
        "available": "1906.28",
        "gap": "0.00",
        "in_period_cleared": [row],
        "unmatched_planned": [],
        "post_statement_cleared": [],
        "note": MEMO,
        "category_suggestions": [],
    }


def _privacy() -> dict[str, Any]:
    return {
        "facts": [{
            "topic": "login and auth",
            "status": "yes",
            "statement": f"Sign in as {PERSON}.",
            "source": "code:auth.py",
        }],
        "public_internet": False,
        "public_internet_check": "best-effort",
        "public_internet_basis": "bind host is loopback",
        "status_means": "yes means the protection holds.",
        "plain_summary": f"{PERSON} must sign in.",
    }


def _runway() -> dict[str, Any]:
    return {
        "account_id": ACCOUNT_ID,
        "starting_balance": "1906.28",
        "projected": "976.28",
        "cash_floor": "50.00",
        "weekly_average": "87.50",
        "low": "40.50",
        "periods": [{
            "label": "CALM",
            "projected": "976.28",
            "low": "40.50",
            "payee": PAYEE,
            "category": "Groceries",
        }],
        "alerts": [{"next_rent": "1650.00", "low": "-84.27", "payee": PAYEE}],
    }


def _morning() -> dict[str, Any]:
    return {
        "account_id": ACCOUNT_ID,
        "as_of": "2026-10-27",
        "date": "2026-10-27",
        "month": "2026-10",
        "available": "1906.28",
        "projected": "976.28",
        "low_point": {"date": "2026-10-30", "projected": "40.50"},
        "ready_to_assign": "120.00",
        "held_for_next_rent": "200.00",
        "safe_to_assign": {"amount": "80.00", "floor": "50.00"},
        "envelopes": [{"category": "Groceries", "assigned": "400.00", "remaining": "315.73"}],
        "envelope_count": 1,
        "account_name": ACCOUNT,
    }


def _error_response() -> httpx.Response:
    return httpx.Response(
        422, json={"detail": error_detail(), "payee": PAYEE, "memo": MEMO, "amount": "-84.27"}
    )


def backend_handler(state: dict[str, bool]):
    def handle(request: httpx.Request) -> httpx.Response:
        path, method = backend_path(request.url.path), request.method
        error_mode = bool(state.get("error_mode"))
        if path == "/api/agent/auth":
            return httpx.Response(
                200,
                json={
                    "access_token": "fake-token",
                    "token_type": "bearer",
                    "credential_id": "env:current",
                },
            )
        if path == "/api/auth/me":
            if error_mode:
                return _error_response()
            return httpx.Response(
                200,
                json={
                    "id": 9,
                    "username": USERNAME,
                    "email": EMAIL,
                    "role": "editor",
                    "is_automation": False,
                },
            )
        if error_mode and path != "/api/accounts":
            return _error_response()
        if path == "/api/accounts":
            return httpx.Response(200, json={"accounts": [ACCOUNT_ROW]})
        if path == f"/api/accounts/{ACCOUNT_ID}/balance":
            return httpx.Response(200, json={
                "available": "1906.28",
                "projected": "976.28",
                "period_end": "2026-09-30",
                "ending_balance": "2001.00",
            })
        if path == "/api/accounts/balances":
            return httpx.Response(200, json=_balances())
        if path == f"/api/accounts/{ACCOUNT_ID}/transactions":
            return httpx.Response(200, json={
                "account_id": ACCOUNT_ID,
                "account_name": ACCOUNT,
                "account_type": "checking",
                "entries": [dict(ENTRY), dict(ENTRY_BANK)],
                "limit": 50,
                "offset": 0,
                "total": 2,
                "has_more": False,
            })
        if path == f"/api/accounts/{ACCOUNT_ID}/month-summary":
            return httpx.Response(200, json=_month_summary())
        if path == f"/api/accounts/{ACCOUNT_ID}/morning-snapshot":
            return httpx.Response(200, json=_morning())
        if path == f"/api/accounts/{ACCOUNT_ID}/cpa-followup":
            return httpx.Response(200, json={
                "question_type": "1099_vendors",
                "period": "2026-10",
                "total": "2310.55",
                "rows": [dict(ENTRY)],
                "payee": PAYEE,
            })
        if path == f"/api/accounts/{ACCOUNT_ID}/owner-questions":
            return httpx.Response(200, json={
                "questions": [{
                    "id": 501,
                    "payee": PAYEE,
                    "memo": MEMO,
                    "question": f"Was {PERSON} paid?",
                }],
            })
        if path == "/api/projection":
            return httpx.Response(200, json={
                "upcoming": [{"payee": PAYEE, "amount": "2310.55", "date": "2026-11-09"}],
            })
        if path == "/api/projection/apply":
            return httpx.Response(200, json={"retired": [], "dry_run": True, "payee": PAYEE})
        if path == "/api/runway":
            return httpx.Response(200, json=_runway())
        if path == "/api/envelopes" and method == "GET":
            return httpx.Response(200, json={
                "account_id": ACCOUNT_ID,
                "account_name": ACCOUNT,
                "month": "2026-10",
                "ready_to_assign": "120.00",
                "envelopes": [{"category": "Groceries", "assigned": "400.00"}],
            })
        if path == "/api/envelopes" and method == "PUT":
            return httpx.Response(200, json={
                "account_id": ACCOUNT_ID,
                "month": "2026-10",
                "ready_to_assign": "120.00",
                "envelopes": [{"category": "Groceries", "assigned": "400.00"}],
            })
        if path == "/api/envelopes/history":
            return httpx.Response(200, json={
                "history": [{"category": "Groceries", "assigned": "400.00", "memo": MEMO}],
            })
        if path == "/api/budget-months/close":
            return httpx.Response(200, json={"closed": True, "month": "2026-09", "account_name": ACCOUNT})
        if path == "/api/budget-guard/rebalance":
            return httpx.Response(200, json={
                "proposal_id": 3,
                "moves": [{"category": "Groceries", "amount": "10.00"}],
                "payee": PAYEE,
            })
        if path == "/api/ledger" and method == "GET":
            return httpx.Response(200, json={
                "entries": [dict(ENTRY), dict(ENTRY_BANK)], "limit": 50, "capped": False,
            })
        if path == "/api/ledger/batch":
            return httpx.Response(200, json={
                "created": 1, "skipped": 0, "matched_existing": 0, "entries": [dict(ENTRY)],
            })
        if path == "/api/ledger/import-batch/remove":
            return httpx.Response(200, json={"preview": True, "count": 1, "payee": PAYEE})
        if path.startswith("/api/ledger/") and method == "GET":
            return httpx.Response(200, json=dict(ENTRY))
        if path.startswith("/api/ledger/") and method == "DELETE":
            return httpx.Response(200, json={
                "entry": None,
                "deleted_linked": {
                    "id": 777,
                    "account_id": ACCOUNT_ID,
                    "payee": PAYEE,
                    "amount": "-84.27",
                    "account_name": ACCOUNT,
                    "memo": MEMO,
                },
                "snapshot": {
                    "available": "1906.28",
                    "projected": "976.28",
                    "ending_balance": "2001.00",
                    "as_of": "2026-10-27",
                },
            })
        if path.startswith("/api/scheduled/occurrences/") and method == "POST":
            verdict = {
                "/api/scheduled/occurrences/match": "matched",
                "/api/scheduled/occurrences/skip": "skipped",
                "/api/scheduled/occurrences/unmatch": "unmatched",
                "/api/scheduled/occurrences/unskip": "unskipped",
            }.get(path, "matched")
            return httpx.Response(200, json={
                "verdict": verdict,
                "entry_id": 501,
                "bank_entry_id": 502,
                "account_id": ACCOUNT_ID,
                "occurred_on": "2026-10-03",
                "amount": "-84.27",
                "payee": PAYEE,
                "memo": MEMO,
            })
        if path == "/api/scheduled" and method == "GET":
            return httpx.Response(200, json={
                "scheduled": [{
                    "id": 7, "payee": PAYEE, "amount": "-95.00", "notes": MEMO,
                    "account_id": ACCOUNT_ID,
                }],
            })
        if path == "/api/scheduled" and method == "POST":
            return httpx.Response(200, json={"id": 8, "active": True, "payee": PAYEE, "amount": "-95.00"})
        if path == "/api/categories":
            return httpx.Response(200, json={
                "categories": [
                    {
                        "id": 1,
                        "name": "Groceries",
                        "payee": PAYEE,
                        "memo": MEMO,
                        "amount": "-84.27",
                    },
                    {"id": 2, "name": "Dining", "account_name": ACCOUNT, "person": PERSON},
                ],
            })
        if path == "/api/categories/merge":
            return httpx.Response(200, json={
                "merged": True,
                "target": "Groceries",
                "payee": PAYEE,
                "memo": MEMO,
                "amount": "400.00",
            })
        if path == "/api/category-rules" and method == "GET":
            return httpx.Response(200, json={
                "rules": [{"id": 3, "match_text": PAYEE, "category": "Groceries", "account_id": ACCOUNT_ID}],
            })
        if path == "/api/category-rules" and method == "POST":
            return httpx.Response(200, json={
                "id": 4, "match_text": PAYEE, "category": "Groceries", "account_id": ACCOUNT_ID,
            })
        if path == "/api/category-rules/explain":
            return httpx.Response(200, json={
                "payee": PAYEE, "category": "Groceries", "match_text": PAYEE, "amount": "-84.27",
            })
        if path == "/api/category-rules/apply":
            return httpx.Response(200, json={
                "changed": 1,
                "dry_run": True,
                "ids": [501],
                "payee": PAYEE,
                "memo": MEMO,
                "amount": "-84.27",
            })
        if path == "/api/rag/suggest":
            return httpx.Response(200, json={
                "ok": True, "category": "Groceries", "reason": MEMO, "payee": PAYEE,
            })
        if path == "/api/rag/suggest-month":
            return httpx.Response(200, json={
                "envelopes": [{"category": "Groceries", "assigned": "400.00"}],
                "account_name": ACCOUNT,
            })
        if path == "/api/statements":
            return httpx.Response(200, json={
                "id": 9, "account_id": ACCOUNT_ID, "period_end": "2026-09-30",
                "ending_balance": "2001.00", "account_name": ACCOUNT,
            })
        if path == "/api/statements/reconcile":
            return httpx.Response(200, json={
                "run_id": 4,
                "account_id": ACCOUNT_ID,
                "period_start": "2026-10-01",
                "period_end": "2026-10-31",
                "matched_count": 1,
                "opening": {"statement": "2001.00", "ledger": "2001.00", "ok": True},
                "closing": {"statement": "1906.28", "ledger": "1906.28", "ok": True},
                "unmatched_statement": [{
                    "handle": "Line-1",
                    "date": "2026-10-03",
                    "amount": "-84.27",
                    "payee": PAYEE,
                    "category": "Groceries",
                    "memo": MEMO,
                }],
                "unmatched_ledger": [{
                    "handle": "Ledger-1",
                    "id": 501,
                    "entry_id": 501,
                    "date": "2026-10-03",
                    "amount": "-84.27",
                    "payee": PAYEE,
                    "status": "cleared",
                    "category": "Groceries",
                }],
                "statement": f"2026-10-03 {PAYEE} -84.27 {MEMO}",
            })
        if path == "/api/reconciliation":
            return httpx.Response(200, json=_reconciliation())
        if path == "/api/accounts/client":
            return httpx.Response(200, json={"id": 2, "name": ACCOUNT, "type": "checking"})
        if path == "/api/accounts/bank-feed":
            return httpx.Response(200, json={
                "created": 1,
                "skipped": 0,
                "errors": 0,
                "matched_existing": 0,
                "payee": PAYEE,
                "memo": MEMO,
                "amount": "-84.27",
                "account_name": ACCOUNT,
            })
        if path == "/api/export/month-package":
            return httpx.Response(200, json={
                "month": "2026-10",
                "account_name": ACCOUNT,
                "income": "2310.55",
                "vendors": [{"payee": PAYEE, "paid": "2310.55"}],
            })
        if path == "/api/export/month-package/send":
            return httpx.Response(200, json={
                "status": "queued",
                "accountant": {"name": PERSON, "email": EMAIL},
            })
        if path == "/api/privacy/status":
            return httpx.Response(200, json=_privacy())
        if path == "/api/ledger/clear-posted":
            return httpx.Response(200, json={
                "account_id": ACCOUNT_ID,
                "results": [{
                    "code": "cleared",
                    "id": 501,
                    "amount": "-84.27",
                    "payee": PAYEE,
                    "memo": MEMO,
                    "status": "cleared",
                    "date": "2026-10-03",
                }],
            })
        return httpx.Response(404, json={"detail": error_detail()})

    return handle


def install_catalog_server(monkeypatch, tmp_path, *, personal: bool, error_mode: bool, recorder):
    require_pipeline()
    monkeypatch.setenv("PARSE_PIPELINE_ROOT", os.environ["PARSE_PIPELINE_ROOT"])
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "outside")
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    key = tmp_path / "catalog.key"
    key.write_bytes(Fernet.generate_key())
    key.chmod(0o600)
    monkeypatch.setenv("PARSE_VAULT_KEY_FILE", str(key))
    monkeypatch.delenv("PARSE_VAULT_KEY", raising=False)
    monkeypatch.setenv("NMR_AGENT_USER_SECRET", "fake-secret")
    monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(tmp_path / "mcp-feedback.jsonl"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    if personal:
        monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    else:
        monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)

    personal_mode.reset_health_cache()
    privacy_gate._labels.clear()
    privacy_gate._primed = False
    privacy_gate._memories.clear()
    privacy_gate._egress = None
    importlib.reload(output_schemas)
    importlib.reload(privacy_gate)
    loaded = importlib.reload(server)
    tracing.reset_for_tests()
    monkeypatch.setattr(tracing, "get_client", lambda: recorder)
    loaded.adopt_backend_schema()
    privacy_gate.capture_deployment_schema()
    flags = {"error_mode": error_mode}
    loaded._privacy_catalog_flags = flags

    def fake_client():
        http = httpx.Client(
            base_url="http://fake-nmr",
            transport=httpx.MockTransport(backend_handler(flags)),
        )
        body = http.post("/api/agent/auth", json={"agent_secret": "x"}).json()
        return client_mod.NmrHttpClient(
            http=http, token=body["access_token"], credential_id=body["credential_id"]
        )

    monkeypatch.setattr(loaded, "_agent_client", fake_client)
    return loaded


def result_blob(result) -> str:
    parts = [result.model_dump_json()]
    if result.content:
        parts.append(result.content[0].text)
    if result.structuredContent is not None:
        parts.append(json.dumps(result.structuredContent))
    return "\n".join(parts)


def assert_no_markers(blob: str) -> None:
    leaked = [marker for marker in MARKERS if marker in blob]
    if leaked:
        raise AssertionError(f"masked egress still contains synthetic markers: {leaked}")


def assert_customer_bands(blob: str) -> None:
    leaked = [cents for cents in CENTS if cents in blob]
    if leaked:
        raise AssertionError(f"customer egress still contains exact cents: {leaked}")


def walk_personal_cents(node: Any, key: str | None, allowed: set[str]) -> None:
    if isinstance(node, dict):
        for child_key, child in node.items():
            walk_personal_cents(child, str(child_key), allowed)
        return
    if isinstance(node, list):
        for child in node:
            walk_personal_cents(child, key, allowed)
        return
    text = _leaf_text(node)
    if text is not None and any(cents in text for cents in CENTS):
        if key not in allowed:
            raise AssertionError(
                f"personal exact cents left an unapproved field {key!r}: {node}"
            )


def _leaf_text(node: Any) -> str | None:
    if isinstance(node, bool) or node is None:
        return None
    if isinstance(node, int):
        return f"{node:.2f}"
    if isinstance(node, float):
        return f"{node:.2f}"
    if isinstance(node, str):
        return node
    return None
