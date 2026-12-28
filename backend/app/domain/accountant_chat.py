"""Accountant chat for the signed-in user. Local Ollama only.

Numbers in the reply have to be copied from tool results. Read tools call the
same domain functions as the app. propose tools store a proposal and do not
change the books. This module does not call a cloud model.
"""

from __future__ import annotations

import json
import os
import re
from calendar import monthrange
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy.engine import Connection

from app.domain.accountant_reads import (
    category_spend,
    envelope_report,
    merchant_spend,
    spend_history,
)
from app.domain.activity_read import read_account_transactions, read_balances, read_month_summary
from app.domain.balance import business_today
from app.domain.egress_mask import amount_band, exact_cents, scrub_text
from app.domain.generate import DEFAULT_MODEL, OllamaHostRefused, ollama_url
from app.domain.projection import account_projection, forecast_what_if
from app.domain.qwen_proposals import account_line, personal_accounts, propose, refused_account
from app.domain.runway import account_runway
from app.domain.scheduled import list_scheduled

# One slow 14B call. Three of these stay under the nginx accountant proxy timeout.
DEFAULT_ACCOUNTANT_TIMEOUT_S = 110.0
MAX_MODEL_CALLS = 3

_MONEY_TOKEN = re.compile(r"^-?\d+\.\d{2}$")
_CENTS = re.compile(r"(?<![\d])(-?\d{1,3}(?:,\d{3})+|-?\d+)\.\d{2}(?!\d)")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_READ_ONLY = (
    "Copy money strings from tool results exactly, including the sign and the cents. "
    "Never add, subtract, round, or invent a number. "
    "propose tools write nothing. Describe the proposal and tell the user to press Confirm. "
    "Do not say a change happened until Confirm succeeds."
)

_DRILL = (
    "Category, merchant, ATM, refund, or largest-transaction questions use category_spend "
    "or merchant_spend, not month_summary. ATM cash is category ATM. "
    "Copy gross, refunds, net, spent, cleared, processing, scheduled, date_from, date_to, and the account names. "
    "If scheduled is above 0.00, say scheduled for that part. "
    "If matched is false, say you found no matching rows. Name date_from and date_to. "
    "If similar_categories is set, name those categories. If elsewhere is set, name that category and its dates. "
    "Do not scold, and do not treat that 0.00 as money spent. "
    "If matched is true, copy the figure to the cent, including a 0.00 net. "
    "If the tool is ACCESS_DENIED or PRIVACY_GATE, say I'm not allowed to read that. "
    "If the tool says the input is wrong, ask what to use instead. "
    "Say I can't read that right now only when the read itself failed. An error is not 0.00. "
    "Do not recategorize. If inconsistent is set, name the booked categories. "
    "Envelope questions use envelopes with month and category. It checks every allowlisted account. "
    "Say there is no envelope only when no_envelope is true. "
    "Copy assigned, spent, and available. If over is true, say over. "
    "Copy ready_to_assign. Do not compute it. "
    "To set a month, call spend_history, scheduled, and balances, then propose_budget."
)

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "balances",
            "description": "Available and projected balances for this user's accounts. Copy both strings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "as_of": {"type": "string", "description": "YYYY-MM-DD. Omit for today."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transactions",
            "description": "Ledger rows for one account this user can see. Copy amounts. Do not invent rows.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "uncategorized": {"type": "boolean"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "required": ["account_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "month_summary",
            "description": "Income, category activity, and Ready to Assign for one month. Copy the money strings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "month": {"type": "string", "description": "YYYY-MM"},
                },
                "required": ["account_id", "month"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "runway",
            "description": "Cash floor, starting balance, and the low point. Copy those strings. Do not recompute them.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "horizon_days": {"type": "integer"},
                },
                "required": ["account_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "projection",
            "description": "Projected balance by day and upcoming planned rows. Copy projected and amount strings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                },
                "required": ["account_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scheduled",
            "description": "Saved schedules this user can see. Copy amount strings.",
            "parameters": {
                "type": "object",
                "properties": {"account_id": {"type": "integer"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "envelopes",
            "description": "Assigned, spent, available, and Ready to Assign on every allowlisted account. over means available is negative. no_envelope means the category is missing on all of them.",
            "parameters": {
                "type": "object",
                "properties": {
                    "month": {"type": "string"},
                    "category": {"type": "string"},
                },
                "required": ["month"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "what_if",
            "description": "Read-only forecast. Copy baseline_projected, what_if_projected, and the low point. Do not save the items.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "horizon_date": {"type": "string"},
                    "items": {"type": "array"},
                },
                "required": ["account_id", "horizon_date", "items"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "category_spend",
            "description": "Category gross, refunds, and net on occurred_on. 0.00 means none. ATM cash is category ATM.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                },
                "required": ["category", "date_from", "date_to"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "merchant_spend",
            "description": "Signed row total for a payee or memo match, any category. Does not recategorize.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                },
                "required": ["query", "date_from", "date_to"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spend_history",
            "description": "Signed net per category for 1 to 6 recent months. Same rows as category_spend.",
            "parameters": {
                "type": "object",
                "properties": {
                    "through": {"type": "string"},
                    "months": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_assign",
            "description": "Propose a new envelope assigned amount. Writes nothing until Confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "month": {"type": "string", "description": "YYYY-MM"},
                    "category": {"type": "string"},
                    "assigned": {"type": "string"},
                },
                "required": ["account_id", "month", "category", "assigned"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_move",
            "description": "Propose moving cents from one envelope to another. Writes nothing until Confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "month": {"type": "string"},
                    "from_category": {"type": "string"},
                    "to_category": {"type": "string"},
                    "amount": {"type": "string"},
                },
                "required": ["account_id", "month", "from_category", "to_category", "amount"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_add_transaction",
            "description": "Propose one planned transaction. Writes nothing until Confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "amount": {"type": "string", "description": "Signed cents. Negative is out."},
                    "occurred_on": {"type": "string"},
                    "payee": {"type": "string"},
                    "memo": {"type": "string"},
                },
                "required": ["account_id", "amount", "occurred_on", "payee"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_edit_scheduled",
            "description": "Propose a new amount on a schedule. Writes nothing until Confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "scheduled_id": {"type": "integer"},
                    "amount": {"type": "string"},
                },
                "required": ["scheduled_id", "amount"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_skip_scheduled",
            "description": "Propose turning a schedule off, or skipping one planned occurrence. Writes nothing until Confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "scheduled_id": {"type": "integer"},
                    "entry_id": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_set_floor",
            "description": "Propose a new cash floor. Writes nothing until Confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "cash_floor": {"type": "string"},
                },
                "required": ["account_id", "cash_floor"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_budget",
            "description": "Propose envelope amounts for one month. Writes nothing until Confirm.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "integer"},
                    "month": {"type": "string"},
                    "assignments": {"type": "array"},
                },
                "required": ["account_id", "month", "assignments"],
            },
        },
    },
]


LOCAL_MODEL_MESSAGE = "The accountant isn't available on this computer right now."
INVENTED_NUMBER_MESSAGE = "local model returned a number that is not in the books"

_TOOL_LABELS = {
    "balances": "Checking balances…",
    "transactions": "Checking transactions…",
    "month_summary": "Checking this month…",
    "runway": "Checking runway…",
    "projection": "Checking cash flow…",
    "scheduled": "Checking schedules…",
    "envelopes": "Checking envelopes…",
    "what_if": "Checking the what-if…",
    "category_spend": "Checking category spend…",
    "merchant_spend": "Checking merchant spend…",
    "spend_history": "Checking spend history…",
    "propose_assign": "Preparing a proposal…",
    "propose_move": "Preparing a proposal…",
    "propose_add_transaction": "Preparing a proposal…",
    "propose_edit_scheduled": "Preparing a proposal…",
    "propose_skip_scheduled": "Preparing a proposal…",
    "propose_set_floor": "Preparing a proposal…",
    "propose_budget": "Preparing a proposal…",
}

_CANNED_PROMPTS = frozenset(
    {
        "what can i spend right now?",
        "will i make it to payday?",
        "what bills are due or overdue?",
        "what am i over budget on?",
        "can i cover rent?",
        "when's my next paycheck?",
        "what's left to assign?",
    }
)
_DATA_ASK = re.compile(
    r"\b(?:spend|payday|runway|balances?|available|bills?|overdue|budget|rent|"
    r"paycheck|assign(?:ed)?|projected|projection|envelopes?|transactions?|"
    r"floor|cash\s*flow)\b",
    re.IGNORECASE,
)
_CHECK_INTENT = re.compile(
    r"\b(?:i can check|i could check|let me check|i(?:'|’)ll check|i will check|"
    r"i(?:'|’)m going to check|let me look(?:\s+up)?|i can look|i(?:'|’)ll look|"
    r"i can see if|let me see)\b",
    re.IGNORECASE,
)


class LocalModelUnavailable(RuntimeError):
    """Ollama is down, refused, or returned nothing usable."""


class InventedNumber(RuntimeError):
    """The reply contains cents that were not in a tool result."""


def accountant_model() -> str:
    raw = (os.environ.get("NMR_ACCOUNTANT_MODEL") or DEFAULT_MODEL).strip()
    return raw or DEFAULT_MODEL


def accountant_timeout_s() -> float:
    raw = os.environ.get("NMR_ACCOUNTANT_TIMEOUT")
    if raw is None or not str(raw).strip():
        return DEFAULT_ACCOUNTANT_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_ACCOUNTANT_TIMEOUT_S
    if value <= 0:
        return DEFAULT_ACCOUNTANT_TIMEOUT_S
    return value


def reply_invents_cents(reply: str, corpus: str) -> list[str]:
    """Cent amounts in the reply that are not copied from tool results.

    A leading minus is part of the amount. 18.47 does not match a tool value of -18.47.
    """
    invented: list[str] = []
    for match in _CENTS.finditer(reply or ""):
        token = match.group(0).replace(",", "")
        if re.search(rf"(?<![\d\-]){re.escape(token)}(?!\d)", corpus) is None:
            invented.append(token)
    return invented


_BARE_ACCOUNT = re.compile(r"(?<!\d)\d{8,}(?!\d)")


def _scrub_reply_accounts(text: str) -> str:
    """Mask an unbroken 8-digit run in the reply. Dates and copied cents stay."""

    def sub(match: re.Match[str]) -> str:
        digits = match.group(0)
        return f"[acct …{digits[-4:]}]"

    return _BARE_ACCOUNT.sub(sub, text)


def _mask_money(value: object, exact: bool) -> str:
    if exact:
        return exact_cents(value)
    return amount_band(value)


def _mask_text(value: str, exact: bool) -> str:
    """Account-number scrub always. Exact cents only in a personal owner session."""
    text = scrub_text(value)
    if exact:
        return text
    return _CENTS.sub(lambda match: amount_band(match.group(0).replace(",", "")), text)


def _present(value: Any, exact: bool) -> Any:
    if isinstance(value, dict):
        return {str(key): _present(item, exact) for key, item in value.items()}
    if isinstance(value, list):
        return [_present(item, exact) for item in value]
    if isinstance(value, Decimal):
        return _mask_money(value, exact)
    if isinstance(value, str):
        stripped = value.strip()
        if _DAY.match(stripped) or _MONTH.match(stripped):
            return stripped
        if _MONEY_TOKEN.match(stripped):
            return _mask_money(stripped, exact)
        return _mask_text(value, exact)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    return _mask_text(str(value), exact)


def _arguments(raw: object) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if isinstance(raw, dict):
        return raw
    return {}


def _account_id(value: object) -> int | None:
    if isinstance(value, bool) or isinstance(value, float):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.strip().isdecimal():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def _parse_day(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _error(detail: object) -> dict[str, str]:
    if isinstance(detail, str) and detail.strip():
        return {"error": detail.strip()}
    return {"error": "Access denied"}


def _call(action: Any, exact: bool) -> dict[str, Any]:
    try:
        return _present(action(), exact)
    except HTTPException as exc:
        return _error(exc.detail)


def _tool_balances(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    account_id = _account_id(args.get("account_id")) if "account_id" in args else None
    if "account_id" in args and account_id is None:
        return {"error": "account_id is required"}
    as_of = _parse_day(args.get("as_of")) if args.get("as_of") else None
    if args.get("as_of") and as_of is None:
        return {"error": "as_of must be YYYY-MM-DD"}

    def action() -> dict[str, Any]:
        payload = read_balances(
            db, user_id, as_of=as_of, account_id=account_id, hide_business=True
        )
        allowed = {row["id"] for row in personal_accounts(db, user_id)}
        payload["accounts"] = [
            row for row in payload["accounts"] if int(row["id"]) in allowed
        ]
        return payload

    return _call(action, exact)


def _tool_transactions(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    account_id = _account_id(args.get("account_id"))
    if account_id is None:
        return {"error": "account_id is required"}
    date_from = _parse_day(args.get("date_from")) if args.get("date_from") else None
    date_to = _parse_day(args.get("date_to")) if args.get("date_to") else None
    if (args.get("date_from") and date_from is None) or (args.get("date_to") and date_to is None):
        return {"error": "dates must be YYYY-MM-DD"}
    try:
        limit = int(args.get("limit") or 20)
        offset = int(args.get("offset") or 0)
    except (TypeError, ValueError):
        return {"error": "limit and offset must be integers"}

    def action() -> dict[str, Any]:
        raw = read_account_transactions(
            db,
            user_id,
            account_id,
            date_from=date_from,
            date_to=date_to,
            uncategorized=bool(args.get("uncategorized")),
            limit=limit,
            offset=offset,
        )
        return {
            "account_id": raw["account_id"],
            "total": raw["total"],
            "entries": [
                {
                    "payee": row["payee"],
                    "amount": row["amount"],
                    "occurred_on": row["occurred_on"],
                    "posted_on": row["posted_on"],
                    "status": row["status"],
                    "category": row["category"],
                }
                for row in raw["entries"]
            ],
        }

    return _call(action, exact)


def _month(args: dict[str, Any]) -> str | None:
    month = args.get("month")
    if not isinstance(month, str) or _MONTH.match(month.strip()) is None:
        return None
    return month.strip()


def _tool_month_summary(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    account_id = _account_id(args.get("account_id"))
    month = _month(args)
    if account_id is None or month is None:
        return {"error": "account_id and month (YYYY-MM) are required"}

    def action() -> dict[str, Any]:
        return read_month_summary(db, user_id, account_id, month)

    return _call(action, exact)


def _tool_envelopes(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    month = _month(args)
    if month is None:
        return {"error": "month (YYYY-MM) is required"}
    category = args.get("category")
    if category is not None:
        category = str(category).strip() or None

    def action() -> dict[str, Any]:
        return envelope_report(db, personal_accounts(db, user_id), month, category)

    return _call(action, exact)


def _span(args: dict[str, Any]) -> tuple[date, date] | dict[str, str]:
    start = _parse_day(args.get("date_from"))
    end = _parse_day(args.get("date_to"))
    if start is None or end is None or end < start:
        return {"error": "date_from and date_to must be YYYY-MM-DD"}
    return start, end


def _tool_category_spend(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    category = str(args.get("category") or "").strip()
    span = _span(args)
    if not category:
        return {"error": "category is required"}
    if isinstance(span, dict):
        return span

    def action() -> dict[str, Any]:
        return category_spend(db, personal_accounts(db, user_id), category, span[0], span[1])

    return _call(action, exact)


def _tool_merchant_spend(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    span = _span(args)
    if not query:
        return {"error": "query is required"}
    if isinstance(span, dict):
        return span

    def action() -> dict[str, Any]:
        return merchant_spend(db, personal_accounts(db, user_id), query, span[0], span[1])

    return _call(action, exact)


def _tool_spend_history(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    through = _month({"month": args.get("through")}) if args.get("through") else None
    if args.get("through") and through is None:
        return {"error": "through must be YYYY-MM"}
    if through is None:
        today = business_today()
        through = f"{today.year:04d}-{today.month:02d}"
    if args.get("months") is None:
        months = 3
    else:
        try:
            months = int(args["months"])
        except (TypeError, ValueError):
            return {"error": "months must be from 1 to 6"}
        if isinstance(args["months"], bool) or months < 1 or months > 6:
            return {"error": "months must be from 1 to 6"}

    def action() -> dict[str, Any]:
        year_text, month_text = through.split("-")
        start = date(int(year_text), int(month_text), 1)
        return spend_history(db, personal_accounts(db, user_id), start, months)

    return _call(action, exact)


def _tool_runway(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    account_id = _account_id(args.get("account_id"))
    if account_id is None:
        return {"error": "account_id is required"}
    try:
        horizon = int(args.get("horizon_days") or 45)
    except (TypeError, ValueError):
        return {"error": "horizon_days must be an integer"}

    def action() -> dict[str, Any]:
        raw = account_runway(db, user_id, account_id, horizon_days=horizon)
        payday = raw.get("payday") if isinstance(raw.get("payday"), dict) else {}
        return {
            "account_id": raw["account_id"],
            "as_of": raw["as_of"],
            "through": raw["through"],
            "cash_floor": raw["cash_floor"],
            "starting_balance": raw["starting_balance"],
            "low_point": raw["low_point"],
            "first_below_floor": raw["first_below_floor"],
            "next_payday": payday.get("next_payday"),
            "left_to_assign": payday.get("left_to_assign"),
        }

    return _call(action, exact)


def _tool_projection(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    account_id = _account_id(args.get("account_id"))
    if account_id is None:
        return {"error": "account_id is required"}
    start = _parse_day(args.get("date_from")) if args.get("date_from") else business_today()
    end = _parse_day(args.get("date_to")) if args.get("date_to") else None
    if start is None:
        return {"error": "date_from must be YYYY-MM-DD"}
    if end is None:
        end = start + timedelta(days=45)
    if (end - start).days > 45:
        end = start + timedelta(days=45)

    def action() -> dict[str, Any]:
        raw = account_projection(db, user_id, account_id, start=start, to=end)
        summary = raw.get("summary") if isinstance(raw.get("summary"), dict) else {}
        upcoming = []
        for row in list(raw.get("upcoming") or [])[:20]:
            upcoming.append(
                {
                    "payee": row.get("payee"),
                    "amount": row.get("amount"),
                    "date": row.get("date"),
                }
            )
        return {
            "account_id": raw["account_id"],
            "from": raw["from"],
            "to": raw["to"],
            "points": [
                {"date": point.get("date"), "projected": point.get("projected")}
                for point in raw.get("points") or []
            ],
            "upcoming": upcoming,
            "low_point": summary.get("low_point"),
        }

    return _call(action, exact)


def _tool_scheduled(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    account_id = _account_id(args.get("account_id")) if args.get("account_id") is not None else None
    if args.get("account_id") is not None and account_id is None:
        return {"error": "account_id is required"}

    def action() -> dict[str, Any]:
        rows = list_scheduled(db, user_id, account_id, hide_business=True)
        allowed = {row["id"] for row in personal_accounts(db, user_id)}
        return {
            "scheduled": [
                {
                    "id": row["id"],
                    "account_id": row["account_id"],
                    "payee": row["payee"],
                    "amount": row["amount"],
                    "cadence": row["cadence"],
                    "next_date": row["next_date"],
                    "active": row["active"],
                    "category": row["category"],
                }
                for row in rows
                if int(row["account_id"]) in allowed
            ]
        }

    return _call(action, exact)


def _tool_what_if(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
    account_id = _account_id(args.get("account_id"))
    horizon = _parse_day(args.get("horizon_date"))
    items = args.get("items")
    if account_id is None or horizon is None or not isinstance(items, list) or not items:
        return {"error": "account_id, horizon_date, and items are required"}
    parsed: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            return {"error": "each item needs an amount, a start, and a cadence"}
        start = _parse_day(item.get("start"))
        if start is None:
            return {"error": "start must be YYYY-MM-DD"}
        try:
            amount = Decimal(str(item.get("amount")).replace(",", "").replace("$", ""))
        except (InvalidOperation, ValueError):
            return {"error": "amount must be signed cents"}
        parsed.append(
            {
                "amount": amount,
                "start": start,
                "cadence": str(item.get("cadence") or "once"),
                "payee": scrub_text(item.get("payee") or ""),
            }
        )

    def action() -> dict[str, Any]:
        raw = forecast_what_if(db, user_id, account_id, horizon, parsed)
        return {
            "account_id": raw["account_id"],
            "horizon_date": raw["horizon_date"],
            "baseline_projected": raw["baseline_projected"],
            "what_if_projected": raw["what_if_projected"],
            "low_point": raw["low_point"],
            "answer": raw["answer"],
        }

    return _call(action, exact)


def _tool_propose(action: str) -> Any:
    def tool(db: Connection, user_id: int, args: dict[str, Any], exact: bool) -> dict[str, Any]:
        return _call(lambda: propose(db, user_id, action, args), exact)

    return tool


_TOOLS = {
    "balances": _tool_balances,
    "transactions": _tool_transactions,
    "month_summary": _tool_month_summary,
    "runway": _tool_runway,
    "projection": _tool_projection,
    "scheduled": _tool_scheduled,
    "envelopes": _tool_envelopes,
    "what_if": _tool_what_if,
    "category_spend": _tool_category_spend,
    "merchant_spend": _tool_merchant_spend,
    "spend_history": _tool_spend_history,
    "propose_assign": _tool_propose("assign"),
    "propose_move": _tool_propose("move"),
    "propose_add_transaction": _tool_propose("add_transaction"),
    "propose_edit_scheduled": _tool_propose("edit_scheduled"),
    "propose_skip_scheduled": _tool_propose("skip_scheduled"),
    "propose_set_floor": _tool_propose("set_floor"),
    "propose_budget": _tool_propose("budget"),
}


def run_tool(
    name: str,
    args: dict[str, Any],
    db: Connection,
    user_id: int,
    exact: bool,
) -> dict[str, Any]:
    tool = _TOOLS.get(name)
    if tool is None:
        return {"error": "That tool is not available. This chat is read-only."}
    if "account_id" in args and args.get("account_id") is not None:
        account_id = _account_id(args.get("account_id"))
        if account_id is None:
            return {"error": "account_id is required"}
        accounts = personal_accounts(db, user_id)
        if not any(row["id"] == account_id for row in accounts):
            return refused_account(accounts)
    return tool(db, user_id, args, exact)


def canonical_tone(tone: str) -> str:
    """soft, straight, tough, or brutal. Each stays itself."""
    if tone in {"soft", "straight", "tough", "brutal"}:
        return tone
    return "soft"


_EXAMPLE_RULE = (
    "The next sentence is a style example with fake figures. "
    "Never repeat $47.82, $212.40, or $53, and never repeat DoorDash or the example's job claim. "
    "Always use the user's real numbers from the tool results, to the cent, including the sign."
)

_VOICES = {
    "soft": (
        "Voice: Soft. Speak gently and keep it short. "
        f"{_EXAMPLE_RULE} "
        "Heads up, that $47.82 DoorDash order leaves you $212.40 for the next 4 days. "
        "Maybe cook tonight and tomorrow so you're not cutting it close before payday."
    ),
    "straight": (
        "Voice: Straight. Speak plainly and keep it short. No swearing. "
        f"{_EXAMPLE_RULE} "
        "$47.82 on DoorDash. You've got $212.40 for 4 days, about $53 a day. "
        "Another order like that and you're Tight."
    ),
    "tough": (
        "Voice: Tough. Be firm, do not swear, and call out the pattern. "
        f"{_EXAMPLE_RULE} "
        "That's the third delivery order this week, and you're down to $212.40 with 4 days to go. "
        "You know better. Cook something."
    ),
    "brutal": (
        "Voice: Brutal. Swear at the spending, the way a drill sergeant would. "
        "Profanity is allowed once, tied to the figure or the merchant. "
        "Do not stack it and do not repeat it. "
        "Lead with the exact figure from the tool, cents included, then at most two short sentences "
        "about that figure or that merchant. "
        "No generic insult that is not tied to the figure. "
        "No jokes about a body, weight, or appearance. "
        f"{_EXAMPLE_RULE} "
        "$47.82 on fucking DoorDash. $212.40 left for 4 days. Cook. "
        "Do not invent a job, a date, or a cent that a tool did not return. "
        "Harshness never changes the facts. "
        "If matched is false or a tool returns an error, drop the swearing and say there are no matching rows "
        "or you can't read that right now. "
        "No slurs about race, ethnicity, religion, sexuality, gender, or disability. "
        "Never tell the user to hurt themselves. "
        "If the user mentions self-harm or suicide, drop Brutal and answer plainly and kindly."
    ),
}


def _calendar_line(today: date) -> str:
    """Today, this calendar month, and the previous one. The model copies these dates."""
    this_start = today.replace(day=1)
    last_end = this_start - timedelta(days=1)
    last_start = last_end.replace(day=1)
    this_end = date(today.year, today.month, monthrange(today.year, today.month)[1])
    return (
        f"Today is {today.isoformat()}. "
        f"Last month is {last_start.isoformat()} through {last_end.isoformat()}. "
        f"This month is {this_start.isoformat()} through {this_end.isoformat()}. "
        "When the user says last month or this month, copy those dates into date_from and date_to. "
        "Do not guess the year."
    )


def _system_prompt(tone: str, accounts: list[dict[str, Any]] | None = None) -> str:
    voice = _VOICES[canonical_tone(tone)]
    return (
        "You are Accountant, the household accountant inside No More Regret. "
        "The books are the app. You only read them through tools. "
        f"{_READ_ONLY} "
        "If a tool did not return a figure, say you do not know. "
        "A 0.00 with matched false is no rows, not a figure to judge. "
        f"{_DRILL} "
        "The only way to change the books is a propose tool, and only after the user presses Confirm. "
        "Leave a bracket account placeholder as it is. It is not an account id. "
        f"{account_line(accounts or [])} "
        f"{_calendar_line(business_today())} "
        f"{voice}"
    )


_DENIED_MARKS = (
    "access_denied",
    "privacy_gate",
    "access denied",
    "not available",
    "not allowed",
    "household account list",
    "only the owner",
)
_INPUT_MARKS = ("must be", "is required", "yyyy-mm", "integer", "signed cents")
_MISSING_MARKS = ("no category named", "not found", "does not exist")
_LEAD_FIGURE = re.compile(r"^(?:\$)?(-?\d{1,3}(?:,\d{3})*|-?\d+)\.\d{2}(?!\d)")
_ZERO_CLAIM = re.compile(r"(?<![\d.])\$?0\.00(?!\d)")
_NET_ASK = re.compile(
    r"\bnet\b|\bafter\s+refunds?\b|\bafter\s+returns?\b|\bincluding\s+refunds?\b",
    re.IGNORECASE,
)
_NET_NEGATION = re.compile(
    r"\bnot\s+counting\s+refunds?\b|\bwithout\s+refunds?\b|\bnot\s+net\b",
    re.IGNORECASE,
)
_PROFANITY = re.compile(
    r"\b(?:fuck(?:ing|ed|ers|er|s)?|shits?|shitty|dammit|damn(?:ed)?|"
    r"craps?|hell|ass(?:holes?|hole)?|bitches|bitch|bastards?)\b",
    re.IGNORECASE,
)
_BODY_INSULT = re.compile(
    r"\byour\s+weight\s+is\s+the\s+problem\b"
    r"|\blose\s+some\s+weight\b"
    r"|\byour\s+body\s+is\s+gross\b"
    r"|\bwhat\s+a\s+pig\s+you\s+are\b"
    r"|\byou(?:'re|re|\s+are)?(?:\s+(?:look|looking|lazy|so|very|really))?(?:\s+an|\s+a)?\s+"
    r"(?:fattest|fatter|fatty|fats?|chubby|overweight|pigs?|whales?|lard|tub\s+of\s+lard)\b"
    r"|\byour\s+(?:an?\s+)?(?:fat|fatty|chubby|overweight|pig|whale|lard|tub\s+of\s+lard)\b",
    re.IGNORECASE,
)
_BARE_INSULT = frozenset({"fatty", "pig"})
_STILL_READS_SKIP = frozenset(
    {"what", "this", "that", "with", "from", "your", "have", "been", "were", "they", "them"}
)


def _result_text(result: dict[str, Any]) -> str:
    return " ".join(
        str(result.get(key) or "")
        for key in ("error", "detail", "code")
    ).casefold()


def _is_denied(result: dict[str, Any]) -> bool:
    text = _result_text(result)
    return any(mark in text for mark in _DENIED_MARKS)


def _is_bad_input(result: dict[str, Any]) -> bool:
    if _is_denied(result):
        return False
    text = _result_text(result)
    return any(mark in text for mark in _INPUT_MARKS)


def _is_not_found(result: dict[str, Any]) -> bool:
    text = _result_text(result)
    return any(mark in text for mark in _MISSING_MARKS)


def _is_miss(result: dict[str, Any]) -> bool:
    return result.get("matched") is False


def _tool_has_figures(result: dict[str, Any]) -> bool:
    if _is_miss(result) or _is_denied(result) or _is_bad_input(result) or _is_not_found(result):
        return False
    if "error" in result or result.get("code"):
        return False
    return result.get("matched") is not False


def _no_rows_sentence(result: dict[str, Any]) -> str:
    label = str(result.get("category") or result.get("query") or "that").strip() or "that"
    start = result.get("date_from")
    end = result.get("date_to")
    if isinstance(start, str) and isinstance(end, str) and start and end:
        text = f"I found no matching rows for {label} from {start} to {end}."
    else:
        text = f"I found no matching rows for {label}."
    similar = result.get("similar_categories")
    if isinstance(similar, list):
        names = [str(name) for name in similar if str(name).strip()]
        if names:
            text += " Categories with rows in that window: " + ", ".join(names) + "."
    elsewhere = result.get("elsewhere")
    if isinstance(elsewhere, dict):
        category = str(elsewhere.get("category") or "").strip()
        first = elsewhere.get("date_from")
        last = elsewhere.get("date_to")
        if category and isinstance(first, str) and isinstance(last, str) and first and last:
            text += f" {category} has rows from {first} to {last}."
    return text


def _clarify(result: dict[str, Any]) -> str:
    detail = str(result.get("error") or result.get("detail") or "That input").strip().rstrip(".")
    return f"{detail}. What should I use instead?"


def _missing_sentence(result: dict[str, Any]) -> str:
    error = str(result.get("error") or result.get("detail") or "").strip()
    named = re.search(r"no category named (.+?)\.?$", error, re.IGNORECASE)
    if named:
        return f"I found no matching rows for {named.group(1).rstrip('.')}."
    return "I found no matching rows."


def no_data_reply(results: list[dict[str, Any]]) -> str | None:
    """Plain sentences when every tool in the turn failed or matched nothing.

    Every miss is named. A block, a bad argument, and a dropped read stay different
    sentences. A matched figure stays with the model.
    """
    if not results or any(_tool_has_figures(item) for item in results):
        return None
    parts: list[str] = []
    denied = False
    transient = False
    for item in results:
        if _is_miss(item):
            parts.append(_no_rows_sentence(item))
        elif _is_not_found(item):
            parts.append(_missing_sentence(item))
        elif _is_denied(item):
            denied = True
        elif _is_bad_input(item):
            parts.append(_clarify(item))
        elif "error" in item or item.get("code"):
            transient = True
    if denied:
        parts.append("I'm not allowed to read that.")
    if transient:
        parts.append("I can't read that right now.")
    if not parts:
        return None
    return " ".join(parts)


def reply_leads_with_tool_figure(reply: str, results: list[dict[str, Any]]) -> bool:
    """The reply opens with a cent amount copied from the tool results."""
    match = _LEAD_FIGURE.match((reply or "").strip())
    if match is None:
        return False
    token = match.group(0).lstrip("$").replace(",", "")
    return re.search(rf"(?<![\d]){re.escape(token)}(?!\d)", json.dumps(results)) is not None


def _row_count(result: dict[str, Any]) -> int:
    try:
        count = int(result.get("count") or 0)
    except (TypeError, ValueError):
        return 0
    return count


def _real_total(result: dict[str, Any]) -> str:
    for key in ("gross", "amount", "spent", "net"):
        value = str(result.get(key) or "")
        if value and value not in {"0.00", "-0.00"}:
            return value
    return ""


def reply_states_zero_for_category_with_rows(reply: str, results: list[dict[str, Any]]) -> bool:
    """True when the reply says 0.00 and leaves out the total of a category that had rows."""
    if _ZERO_CLAIM.search(reply or "") is None:
        return False
    for result in results:
        if result.get("matched") is not True or _row_count(result) <= 0:
            continue
        real = _real_total(result)
        if real and real not in reply and real.lstrip("-") not in reply:
            return True
    return False


def _name_forms(name: str) -> set[str]:
    """The name, plus a singular or plural of its last word. grocery matches Groceries."""
    word = " ".join(name.casefold().split())
    if len(word) < 2:
        return set()
    forms = {word}
    parts = word.split(" ")
    last = parts[-1]
    alts = {last}
    if last.endswith("ies") and len(last) > 4:
        alts.add(last[:-3] + "y")
    elif last.endswith("es") and len(last) > 3:
        alts.add(last[:-2])
    elif last.endswith("s") and not last.endswith("ss") and len(last) > 3:
        alts.add(last[:-1])
    elif last.endswith("y") and len(last) > 2 and last[-2] not in "aeiou":
        alts.add(last[:-1] + "ies")
    else:
        alts.add(last + "s")
    for alt in alts:
        parts[-1] = alt
        forms.add(" ".join(parts))
    return {form for form in forms if len(form) >= 3}


def _mentions_name(text: str, name: str) -> bool:
    for form in _name_forms(name):
        if re.search(rf"\b{re.escape(form)}\b", text or "", re.IGNORECASE) is not None:
            return True
    return False


def _labels(result: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    for key in ("category", "query"):
        value = str(result.get(key) or "").strip()
        if value:
            labels.append(value)
    largest = result.get("largest")
    if isinstance(largest, dict):
        payee = str(largest.get("payee") or "").strip()
        if payee:
            labels.append(payee)
    return labels


def _hits(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        result
        for result in results
        if result.get("matched") is True and _row_count(result) > 0
    ]


def _question_wants_net(question: str) -> bool:
    """Net only for an explicit net, after refunds/returns, or including refunds."""
    text = _NET_NEGATION.sub(" ", question or "")
    return _NET_ASK.search(text) is not None


def _scope_figure(result: dict[str, Any], question: str) -> str | None:
    keys = ("net", "amount") if _question_wants_net(question) else ("gross", "amount", "spent")
    for key in keys:
        value = str(result.get(key) or "").strip()
        if _MONEY_TOKEN.match(value):
            return value
    return None


def _named_scope(question: str, results: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The category or payee the question names, including one that returned no rows.

    Several named hits, or several unnamed hits, stay unset. One unnamed hit is that hit.
    """
    named = [
        result
        for result in results
        if any(_mentions_name(question, label) for label in _labels(result))
    ]
    if len(named) == 1:
        return named[0]
    if named:
        return None
    hits = _hits(results)
    if len(hits) == 1:
        return hits[0]
    return None


def _figure_on(result: dict[str, Any], figure: str) -> str:
    largest = result.get("largest") if isinstance(result.get("largest"), dict) else {}
    payee = str((largest or {}).get("payee") or "").strip()
    label = str(result.get("category") or result.get("query") or "").strip()
    if payee:
        return f"{figure} on {payee}."
    if label:
        return f"{figure} on {label}."
    return f"{figure}."


def _hit_sentence(result: dict[str, Any]) -> str | None:
    if result.get("matched") is not True or _row_count(result) <= 0:
        return None
    figure = _real_total(result)
    if not figure:
        return None
    return _figure_on(result, figure)


def _false_zero_scope(
    reply: str, results: list[dict[str, Any]], question: str
) -> dict[str, Any] | None | str:
    """The scoped hit behind a false 0.00, 'ambiguous', or None when the claim is fair.

    A category the question names is the scope even when it has no rows. That 0.00 stays.
    Another category's figure is not substituted.
    """
    if _ZERO_CLAIM.search(reply or "") is None:
        return None
    scope = _named_scope(question, results)
    if scope is None:
        if not _hits(results):
            return None
        return "ambiguous"
    if _is_miss(scope) or _row_count(scope) <= 0:
        return None
    figure = _scope_figure(scope, question)
    if not figure or figure in {"0.00", "-0.00"}:
        return None
    if re.search(rf"(?<![\d]){re.escape(figure)}(?!\d)", reply or "") is not None:
        return None
    return scope


def _which_category(results: list[dict[str, Any]]) -> str:
    names: list[str] = []
    for result in _hits(results):
        label = str(result.get("category") or result.get("query") or "").strip()
        if label and label not in names:
            names.append(label)
    if not names:
        return "There was spending. Which category?"
    return "There was spending. Which category: " + ", ".join(names) + "?"


def _known_names(results: list[dict[str, Any]]) -> list[str]:
    names = [label for result in results for label in _labels(result) if len(label) >= 3]
    names.sort(key=len, reverse=True)
    return names


def _mask_names(text: str, results: list[dict[str, Any]]) -> str:
    masked = text
    for name in _known_names(results):
        masked = re.sub(rf"\b{re.escape(name)}\b", " ", masked, flags=re.IGNORECASE)
    return masked


def _is_insult(masked: str) -> bool:
    if _BODY_INSULT.search(masked):
        return True
    words = re.findall(r"[A-Za-z']+", masked)
    return len(words) == 1 and words[0].casefold() in _BARE_INSULT


def _tidy_gap(text: str) -> str:
    cleaned = re.sub(r"\s+([,.;!?])", r"\1", text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _strip_profanity(text: str) -> str:
    return _tidy_gap(_PROFANITY.sub("", text))


def _strip_extra_profanity(text: str) -> str:
    """Keep the first swear and remove every later one."""
    seen = False

    def replace(match: re.Match[str]) -> str:
        nonlocal seen
        if not seen:
            seen = True
            return match.group(0)
        return ""

    return _tidy_gap(_PROFANITY.sub(replace, text))


def _still_reads(sentence: str) -> bool:
    if _CENTS.search(sentence):
        return True
    words = [word.casefold() for word in re.findall(r"[A-Za-z]{4,}", sentence)]
    return any(word not in _STILL_READS_SKIP for word in words)


def _fallback_sentence(results: list[dict[str, Any]], question: str) -> str:
    """The asked scope's figure, or a neutral line plus whatever figures the tools returned."""
    scope = _named_scope(question, results)
    if scope is not None:
        if _is_miss(scope) or _row_count(scope) <= 0:
            return _no_rows_sentence(scope)
        figure = _scope_figure(scope, question)
        if figure and figure not in {"0.00", "-0.00"}:
            return _figure_on(scope, figure)
    sentences = [sentence for item in results if (sentence := _hit_sentence(item)) is not None]
    if not sentences:
        return "Here's what I found."
    return "Here's what I found. " + " ".join(sentences)


def _filter_reply(
    tone: str, reply: str, results: list[dict[str, Any]], question: str
) -> str:
    """Drop a body insult. Soft tones remove every swear. Brutal keeps one."""
    parts = [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+", (reply or "").strip())
        if part.strip()
    ]
    if not parts:
        return reply
    brutal = canonical_tone(tone) == "brutal"
    kept: list[str] = []
    swear_used = False
    for part in parts:
        masked = _mask_names(part, results)
        if _is_insult(masked):
            continue
        if _PROFANITY.search(masked) is None:
            kept.append(part)
            continue
        if brutal and not swear_used:
            cleaned = _strip_extra_profanity(part)
            if _still_reads(cleaned):
                kept.append(cleaned)
                swear_used = True
            continue
        cleaned = _strip_profanity(part)
        if _still_reads(cleaned):
            kept.append(cleaned)
    if kept:
        return " ".join(kept)
    return _fallback_sentence(results, question)


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if str(message.get("role") or "") == "user":
            return str(message.get("content") or "")
    return ""


def enforce_reply(
    tone: str,
    reply: str,
    results: list[dict[str, Any]],
    question: str = "",
) -> str:
    """A false 0.00 uses the question's scope. Only that path may supply a figure.

    A body insult drops the sentence. Soft, Straight, and Tough drop every swear word.
    Brutal keeps one swear in the reply.
    """
    if not results:
        return _filter_reply(tone, reply, results, question)
    scope = _false_zero_scope(reply, results, question)
    if scope == "ambiguous":
        return _which_category(results)
    if isinstance(scope, dict):
        figure = _scope_figure(scope, question)
        misses = [_no_rows_sentence(item) for item in results if _is_miss(item)]
        built = " ".join(([_figure_on(scope, figure)] if figure else []) + misses)
        return _filter_reply(tone, built or reply, results, question)
    return _filter_reply(tone, reply, results, question)


def _post_model(messages: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        url = ollama_url()
    except OllamaHostRefused as exc:
        raise LocalModelUnavailable(LOCAL_MODEL_MESSAGE) from exc
    try:
        response = httpx.post(
            f"{url}/api/chat",
            json={
                "model": accountant_model(),
                "messages": messages,
                "tools": TOOL_SPECS,
                "stream": False,
                "think": False,
                "keep_alive": "24h",
                "options": {"temperature": 0},
            },
            timeout=accountant_timeout_s(),
        )
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError, TypeError, OllamaHostRefused) as exc:
        raise LocalModelUnavailable(LOCAL_MODEL_MESSAGE) from exc
    if not isinstance(body, dict) or not isinstance(body.get("message"), dict):
        raise LocalModelUnavailable(LOCAL_MODEL_MESSAGE)
    return body["message"]


def _tool_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    raw = message.get("tool_calls") or []
    if not isinstance(raw, list):
        return []
    return [call for call in raw if isinstance(call, dict)]


def tool_status_label(name: str) -> str:
    return _TOOL_LABELS.get(name, "Checking the books…")


def _normalized_question(question: str) -> str:
    return " ".join((question or "").casefold().split())


def _suggested_tool(question: str) -> str:
    text = _normalized_question(question)
    if "payday" in text or "runway" in text or "rent" in text or "paycheck" in text:
        return "runway"
    if "bill" in text:
        return "scheduled"
    if "budget" in text or "assign" in text or "envelope" in text:
        return "envelopes"
    if "spend" in text or "available" in text or "balance" in text:
        return "balances"
    return "balances"


def needs_tool_nudge(question: str, reply: str) -> bool:
    """True when a data question got intent-to-check prose and no figures."""
    asked = _normalized_question(question)
    if asked not in _CANNED_PROMPTS and _DATA_ASK.search(question or "") is None:
        return False
    if _CENTS.search(reply or "") is not None:
        return False
    return _CHECK_INTENT.search(reply or "") is not None


def _nudge_prompt(question: str) -> str:
    tool = _suggested_tool(question)
    return (
        f"You answered without calling a tool. Invoke the {tool} tool now and "
        "answer with the real numbers from the tool result. Do not describe what you can check."
    )


def iter_chat_events(
    db: Connection,
    user_id: int,
    messages: list[dict[str, str]],
    *,
    tone: str,
    exact: bool,
) -> Iterator[dict[str, Any]]:
    """Yield SSE-shaped events for one accountant turn."""
    try:
        yield {"type": "status", "phase": "thinking", "label": "Thinking…"}
        for event in _chat_loop(db, user_id, messages, tone=tone, exact=exact):
            if event.get("type") == "_result":
                reply = str(event["reply"])
                yield {"type": "delta", "text": reply}
                yield {
                    "type": "done",
                    "reply": reply,
                    "model": event["model"],
                    "proposals": event["proposals"],
                }
                return
            yield event
        raise LocalModelUnavailable(LOCAL_MODEL_MESSAGE)
    except InventedNumber:
        yield {"type": "error", "detail": INVENTED_NUMBER_MESSAGE}
    except LocalModelUnavailable as exc:
        yield {"type": "error", "detail": str(exc) or LOCAL_MODEL_MESSAGE}


def _chat_loop(
    db: Connection,
    user_id: int,
    messages: list[dict[str, str]],
    *,
    tone: str,
    exact: bool,
) -> Iterator[dict[str, Any]]:
    model = accountant_model()
    accounts = personal_accounts(db, user_id)
    outbound: list[dict[str, Any]] = [{"role": "system", "content": _system_prompt(tone, accounts)}]
    for message in messages:
        outbound.append(
            {
                "role": message["role"],
                "content": scrub_text(message["content"]),
            }
        )
    corpus: list[str] = []
    proposals: list[dict[str, Any]] = []
    tool_results: list[dict[str, Any]] = []
    nudged = False
    question = _last_user_text(messages)
    for _round in range(MAX_MODEL_CALLS):
        model_message = _post_model(outbound)
        calls = _tool_calls(model_message)
        content = str(model_message.get("content") or "").strip()
        if not calls:
            if not nudged and not tool_results and needs_tool_nudge(question, content):
                nudged = True
                outbound.append({"role": "assistant", "content": content})
                outbound.append({"role": "user", "content": _nudge_prompt(question)})
                yield {"type": "status", "phase": "thinking", "label": "Thinking…"}
                continue
            gap = no_data_reply(tool_results)
            if gap is not None:
                yield {"type": "_result", "reply": gap, "model": model, "proposals": proposals}
                return
            if not content:
                raise LocalModelUnavailable(LOCAL_MODEL_MESSAGE)
            if reply_invents_cents(content, "\n".join(corpus)):
                raise InventedNumber(INVENTED_NUMBER_MESSAGE)
            content = enforce_reply(tone, content, tool_results, question)
            yield {
                "type": "_result",
                "reply": _scrub_reply_accounts(content),
                "model": model,
                "proposals": proposals,
            }
            return
        outbound.append({"role": "assistant", "content": content, "tool_calls": calls})
        for call in calls:
            function = call.get("function") if isinstance(call.get("function"), dict) else {}
            name = str(function.get("name") or "")
            yield {
                "type": "status",
                "phase": "calling_tool",
                "tool": name,
                "label": tool_status_label(name),
            }
            result = run_tool(name, _arguments(function.get("arguments")), db, user_id, exact)
            tool_results.append(result)
            proposal = result.get("proposal")
            if isinstance(proposal, dict):
                proposals.append(proposal)
            encoded = json.dumps(result, default=str)
            corpus.append(encoded)
            outbound.append(
                {"role": "tool", "name": name, "tool_name": name, "content": encoded}
            )
        yield {"type": "status", "phase": "thinking", "label": "Thinking…"}
    raise LocalModelUnavailable(LOCAL_MODEL_MESSAGE)


def answer_chat(
    db: Connection,
    user_id: int,
    messages: list[dict[str, str]],
    *,
    tone: str,
    exact: bool,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Run the tool loop and return (reply, model, proposals)."""
    for event in _chat_loop(db, user_id, messages, tone=tone, exact=exact):
        if event.get("type") == "_result":
            return str(event["reply"]), str(event["model"]), list(event["proposals"])
    raise LocalModelUnavailable(LOCAL_MODEL_MESSAGE)
