"""Propose-then-confirm changes for Qwen.

A propose call stores one row and does not touch the ledger, envelopes,
schedules, or the cash floor. Confirm is the only path that calls the
domain write functions, and it does that once.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.budget_math import assign_envelope, parse_month, record_budget_audit
from app.domain.money import strict_money
from app.domain.ledger import create_entry
from app.domain.egress_mask import scrub_text
from app.domain.occurrence_reconcile import skip_occurrence
from app.domain.scheduled import update_scheduled
from app.utils.account_access import household_account_ids, require_owned_account

PROPOSAL_TTL = timedelta(minutes=10)
_OWNER_ROLES = frozenset({"owner", "admin", "super_admin"})
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PAYEE_LIMIT = 80
_MEMO_LIMIT = 140
_CATEGORY_LIMIT = 60
_WRITE_FIELDS = {
    "assign": {"account_id", "month", "category", "assigned", "observed"},
    "move": {
        "account_id",
        "month",
        "from_category",
        "to_category",
        "from_assigned",
        "to_assigned",
        "observed_from",
        "observed_to",
    },
    "add_transaction": {"account_id", "amount", "occurred_on", "payee", "memo", "status", "source"},
    "edit_scheduled": {"scheduled_id", "amount", "observed"},
    "skip_scheduled": {"scheduled_id", "observed"},
    "skip_occurrence": {"entry_id", "observed"},
    "set_floor": {"account_id", "cash_floor", "observed"},
    "budget": {"account_id", "month", "assignments"},
}
_BUDGET_LINE = {"category", "assigned", "observed"}
_MAX_BUDGET_LINES = 24
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_STALE = "This proposal is stale. The books changed."
_MISMATCH = "This proposal does not match the stored fields."


def book_text(value: object, limit: int) -> str:
    """Book text with control characters and markup removed, then capped."""
    cleaned: list[str] = []
    for char in str(value or ""):
        if char in "\r\n\t" or not char.isprintable() or char in "<>":
            cleaned.append(" ")
        else:
            cleaned.append(char)
    return " ".join("".join(cleaned).split())[:limit]


def personal_accounts(db: Connection, user_id: int) -> list[dict[str, Any]]:
    """Owned accounts on NMR_HOUSEHOLD_ACCOUNT_IDS.

    An unset or empty allow list names nothing. Reads and writes both fail closed.
    """
    allowed = household_account_ids()
    if not allowed:
        return []
    rows = db.execute(
        text(
            """
            SELECT a.id, a.name, a.type
            FROM accounts a
            INNER JOIN user_accounts ua ON ua.account_id = a.id
            WHERE ua.user_id = :user_id
            ORDER BY a.id
            """
        ),
        {"user_id": user_id},
    ).mappings().all()
    return [
        {"id": int(row["id"]), "name": row["name"], "type": row["type"]}
        for row in rows
        if int(row["id"]) in allowed
    ]


def account_line(accounts: list[dict[str, Any]]) -> str:
    """The sentence Qwen is given. No example digits."""
    if not accounts:
        return (
            "Your accounts: none. Do not guess an account id. If unsure, call balances."
        )
    pairs = ", ".join(f"{row['id']} = {row['name']}" for row in accounts)
    return (
        f"Your accounts: {pairs}. Use only these account_id values. "
        "If unsure, call balances."
    )


def refused_account(accounts: list[dict[str, Any]]) -> dict[str, str]:
    return {"error": f"That account is not available. {account_line(accounts)}"}


def propose(db: Connection, user_id: int, action: str, args: dict[str, Any]) -> dict[str, Any]:
    """Store a proposal. Ledger tables are not written."""
    if not _is_owner(db, user_id):
        return {"error": "Only the owner can propose a change."}
    if action == "assign":
        return _propose_assign(db, user_id, args)
    if action == "move":
        return _propose_move(db, user_id, args)
    if action == "add_transaction":
        return _propose_add_transaction(db, user_id, args)
    if action == "edit_scheduled":
        return _propose_edit_scheduled(db, user_id, args)
    if action == "skip_scheduled":
        return _propose_skip_scheduled(db, user_id, args)
    if action == "set_floor":
        return _propose_set_floor(db, user_id, args)
    if action == "budget":
        return _propose_budget(db, user_id, args)
    return {"error": "That change is not available."}


def confirm_proposal(db: Connection, user_id: int, proposal_id: int) -> dict[str, Any]:
    """Apply one unexpired proposal through the domain write for that action."""
    row = _load(db, proposal_id)
    if row is None or int(row["user_id"]) != int(user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    _reject_closed(row)
    account_id = int(row["account_id"])
    if account_id not in household_account_ids():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    require_owned_account(db, user_id, account_id)
    payload = _json_dict(row["payload"])
    summary = _json_dict(row["summary"])
    _reject_steering(str(row["action"]), payload)
    _reject_stale(db, str(row["action"]), payload)
    _reject_target_account(db, account_id, str(row["action"]), payload)
    claimed = db.execute(
        text(
            """
            UPDATE qwen_proposals
            SET applied_at = NOW()
            WHERE id = :id
              AND user_id = :user_id
              AND applied_at IS NULL
              AND cancelled_at IS NULL
            RETURNING id
            """
        ),
        {"id": proposal_id, "user_id": user_id},
    ).first()
    if claimed is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This proposal was already used.",
        )
    _apply(db, user_id, str(row["action"]), payload)
    record_budget_audit(
        db,
        user_id,
        "qwen_confirmed",
        "qwen_proposal",
        int(proposal_id),
        {
            "proposal_id": int(proposal_id),
            "action": str(row["action"]),
            "result": "applied",
            "before": summary.get("before"),
            "after": summary.get("after"),
            "account_id": int(row["account_id"]),
        },
    )
    return {
        "reply": _result_reply(summary),
        "applied": True,
        "proposal_id": int(proposal_id),
    }


def cancel_proposal(db: Connection, user_id: int, proposal_id: int) -> dict[str, Any]:
    """Drop a proposal. The books stay as they are."""
    row = _load(db, proposal_id)
    if row is None or int(row["user_id"]) != int(user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    _reject_closed(row)
    claimed = db.execute(
        text(
            """
            UPDATE qwen_proposals
            SET cancelled_at = NOW()
            WHERE id = :id
              AND user_id = :user_id
              AND applied_at IS NULL
              AND cancelled_at IS NULL
            RETURNING id
            """
        ),
        {"id": proposal_id, "user_id": user_id},
    ).first()
    if claimed is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This proposal was already used.",
        )
    return {"cancelled": True, "proposal_id": int(proposal_id)}


def _propose_assign(db: Connection, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    account, error = _require_personal(db, user_id, args.get("account_id"))
    if error is not None or account is None:
        return error or {"error": "account_id is required"}
    month = _month(args.get("month"))
    if month is None:
        return {"error": "month must be YYYY-MM"}
    category = book_text(args.get("category"), _CATEGORY_LIMIT)
    if not category:
        return {"error": "category is required"}
    assigned, money_error = _take_money(args.get("assigned"))
    if money_error is not None:
        return {"error": money_error}
    if assigned is None or Decimal(assigned) < 0:
        return {"error": "assigned must be zero or more, to the cent"}
    before = _assigned(db, account["id"], month, category)
    month_text = month.strftime("%Y-%m")
    return _store(
        db,
        user_id,
        account["id"],
        "assign",
        {
            "account_id": account["id"],
            "month": month_text,
            "category": category,
            "assigned": assigned,
            "observed": before,
        },
        _card(
            account,
            label=category,
            before=before,
            after=assigned,
            amount=assigned,
            month=month_text,
        ),
    )


def _propose_move(db: Connection, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    account, error = _require_personal(db, user_id, args.get("account_id"))
    if error is not None or account is None:
        return error or {"error": "account_id is required"}
    month = _month(args.get("month"))
    if month is None:
        return {"error": "month must be YYYY-MM"}
    source = book_text(args.get("from_category"), _CATEGORY_LIMIT)
    target = book_text(args.get("to_category"), _CATEGORY_LIMIT)
    if not source or not target or source == target:
        return {"error": "from_category and to_category must be two different envelopes"}
    amount, money_error = _take_money(args.get("amount"))
    if money_error is not None:
        return {"error": money_error}
    if amount is None or Decimal(amount) <= 0:
        return {"error": "amount must be more than zero, to the cent"}
    source_before = Decimal(_assigned(db, account["id"], month, source))
    target_before = Decimal(_assigned(db, account["id"], month, target))
    moved = Decimal(amount)
    if source_before - moved < 0:
        return {"error": "That envelope does not have enough to move."}
    source_after = f"{(source_before - moved).quantize(Decimal('0.01'))}"
    target_after = f"{(target_before + moved).quantize(Decimal('0.01'))}"
    source_text = f"{source_before.quantize(Decimal('0.01'))}"
    target_text = f"{target_before.quantize(Decimal('0.01'))}"
    return _store(
        db,
        user_id,
        account["id"],
        "move",
        {
            "account_id": account["id"],
            "month": month.strftime("%Y-%m"),
            "from_category": source,
            "to_category": target,
            "from_assigned": source_after,
            "to_assigned": target_after,
            "observed_from": source_text,
            "observed_to": target_text,
        },
        _card(
            account,
            label=source,
            before=source_text,
            after=source_after,
            to_label=target,
            to_before=target_text,
            to_after=target_after,
            amount=amount,
            month=month.strftime("%Y-%m"),
        ),
    )


def _propose_add_transaction(db: Connection, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    account, error = _require_personal(db, user_id, args.get("account_id"))
    if error is not None or account is None:
        return error or {"error": "account_id is required"}
    amount, money_error = _take_money(args.get("amount"))
    if money_error is not None:
        return {"error": money_error}
    if amount is None or Decimal(amount) == 0:
        return {"error": "amount must be signed cents and not zero"}
    occurred = str(args.get("occurred_on") or "")
    if _DAY.fullmatch(occurred) is None:
        return {"error": "occurred_on must be YYYY-MM-DD"}
    payee = book_text(scrub_text(str(args.get("payee") or "")), _PAYEE_LIMIT) or "Manual"
    memo = book_text(scrub_text(str(args.get("memo") or "")), _MEMO_LIMIT)
    return _store(
        db,
        user_id,
        account["id"],
        "add_transaction",
        {
            "account_id": account["id"],
            "amount": amount,
            "occurred_on": occurred,
            "payee": payee,
            "memo": memo,
            "status": "planned",
            "source": "manual",
        },
        _card(
            account,
            label=payee,
            before="0.00",
            after=amount,
            amount=amount,
            date=occurred,
            payee=payee,
            memo=memo,
        ),
    )


def _propose_edit_scheduled(db: Connection, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    row, error = _schedule(db, user_id, args.get("scheduled_id"))
    if error is not None or row is None:
        return error or {"error": "scheduled_id is required"}
    amount, money_error = _take_money(args.get("amount"))
    if money_error is not None:
        return {"error": money_error}
    if amount is None or Decimal(amount) == 0:
        return {"error": "amount must be signed cents and not zero"}
    before = f"{Decimal(row['amount']).quantize(Decimal('0.01'))}"
    return _store(
        db,
        user_id,
        int(row["account_id"]),
        "edit_scheduled",
        {"scheduled_id": int(row["id"]), "amount": amount, "observed": before},
        _card(
            {"id": int(row["account_id"]), "name": row["account_name"]},
            label=book_text(row["payee"], _PAYEE_LIMIT) or "Scheduled",
            before=before,
            after=amount,
            amount=amount,
            payee=book_text(row["payee"], _PAYEE_LIMIT) or "Scheduled",
        ),
    )


def _propose_skip_scheduled(db: Connection, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    if args.get("entry_id") is not None:
        return _propose_skip_occurrence(db, user_id, args.get("entry_id"))
    row, error = _schedule(db, user_id, args.get("scheduled_id"))
    if error is not None or row is None:
        return error or {"error": "scheduled_id or entry_id is required"}
    amount = f"{Decimal(row['amount']).quantize(Decimal('0.01'))}"
    return _store(
        db,
        user_id,
        int(row["account_id"]),
        "skip_scheduled",
        {"scheduled_id": int(row["id"]), "observed": "active" if row["active"] else "inactive"},
        _card(
            {"id": int(row["account_id"]), "name": row["account_name"]},
            label=book_text(row["payee"], _PAYEE_LIMIT) or "Scheduled",
            before="active",
            after="skipped",
            amount=amount,
            payee=book_text(row["payee"], _PAYEE_LIMIT) or "Scheduled",
        ),
    )


def _propose_skip_occurrence(db: Connection, user_id: int, entry_id: object) -> dict[str, Any]:
    row = _entry(db, user_id, entry_id)
    if row is None:
        return {"error": "That payment is not available."}
    if not _personal(db, user_id, int(row["account_id"])):
        return refused_account(_writable_accounts(db, user_id))
    if row["status"] != "planned":
        return {"error": "Only a planned occurrence can be skipped."}
    amount = f"{Decimal(row['amount']).quantize(Decimal('0.01'))}"
    return _store(
        db,
        user_id,
        int(row["account_id"]),
        "skip_occurrence",
        {"entry_id": int(row["id"]), "observed": "planned"},
        _card(
            {"id": int(row["account_id"]), "name": row["account_name"]},
            label=book_text(row["payee"], _PAYEE_LIMIT) or "Scheduled",
            before="planned",
            after="skipped",
            amount=amount,
            payee=book_text(row["payee"], _PAYEE_LIMIT) or "Scheduled",
        ),
    )


def _propose_set_floor(db: Connection, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    account, error = _require_personal(db, user_id, args.get("account_id"))
    if error is not None or account is None:
        return error or {"error": "account_id is required"}
    target, money_error = _take_money(args.get("cash_floor"))
    if money_error is not None:
        return {"error": money_error}
    if target is None or Decimal(target) < 0:
        return {"error": "cash_floor must be zero or more, to the cent"}
    before = _reader_cash_floor(db)
    if before is None:
        return {"error": "The cash floor is not set up yet."}
    notice = _floor_notice(db, target)
    if notice is not None:
        return {"error": notice}
    return _store(
        db,
        user_id,
        account["id"],
        "set_floor",
        {"account_id": account["id"], "cash_floor": target, "observed": before},
        _card(
            account,
            label="Cash floor",
            before=before,
            after=target,
            amount=target,
            notice=notice,
        ),
    )


def _propose_budget(db: Connection, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    account, error = _require_personal(db, user_id, args.get("account_id"))
    if error is not None or account is None:
        return error or {"error": "account_id is required"}
    month = _month(args.get("month"))
    if month is None:
        return {"error": "month must be YYYY-MM"}
    raw_lines = args.get("assignments")
    if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > _MAX_BUDGET_LINES:
        return {"error": "assignments must list each category and assigned amount"}
    month_text = month.strftime("%Y-%m")
    lines: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_lines:
        if not isinstance(item, dict):
            return {"error": "each assignment needs a category and an assigned amount"}
        category = book_text(item.get("category"), _CATEGORY_LIMIT)
        assigned, money_error = _take_money(item.get("assigned"))
        if money_error is not None:
            return {"error": money_error}
        if not category or assigned is None or Decimal(assigned) < 0:
            return {"error": "assigned must be zero or more, to the cent"}
        booked = _booked_category(db, category)
        if booked is None:
            return {"error": f"No category named {category}."}
        if booked in seen:
            return {"error": "each category is listed once"}
        seen.add(booked)
        before = _assigned(db, account["id"], month, booked)
        lines.append({"category": booked, "assigned": assigned, "observed": before})
    card_lines = [
        {"category": line["category"], "before": line["observed"], "after": line["assigned"]}
        for line in lines
    ]
    total_before = _sum_cents(line["before"] for line in card_lines)
    total_after = _sum_cents(line["after"] for line in card_lines)
    return _store(
        db,
        user_id,
        account["id"],
        "budget",
        {"account_id": account["id"], "month": month_text, "assignments": lines},
        _card(
            account,
            label="Budget",
            before=card_lines[0]["before"],
            after=card_lines[0]["after"],
            month=month_text,
            lines=card_lines,
            total_before=total_before,
            total_after=total_after,
            confirm=f"Apply {_month_label(month)} budget to {account['name']}",
        ),
    )


def _apply(db: Connection, user_id: int, action: str, payload: dict[str, Any]) -> None:
    if action == "assign":
        assign_envelope(
            db,
            user_id,
            {
                "account_id": payload["account_id"],
                "month": payload["month"],
                "category": payload["category"],
                "assigned": payload["assigned"],
            },
        )
        return
    if action == "move":
        assign_envelope(
            db,
            user_id,
            {
                "account_id": payload["account_id"],
                "month": payload["month"],
                "category": payload["from_category"],
                "assigned": payload["from_assigned"],
            },
        )
        assign_envelope(
            db,
            user_id,
            {
                "account_id": payload["account_id"],
                "month": payload["month"],
                "category": payload["to_category"],
                "assigned": payload["to_assigned"],
            },
        )
        return
    if action == "add_transaction":
        create_entry(
            db,
            user_id,
            {
                "account_id": int(payload["account_id"]),
                "amount": payload["amount"],
                "occurred_on": payload["occurred_on"],
                "payee": payload["payee"],
                "memo": payload.get("memo") or "",
                "status": "planned",
                "source": "manual",
            },
        )
        return
    if action == "edit_scheduled":
        update_scheduled(db, user_id, int(payload["scheduled_id"]), {"amount": payload["amount"]})
        return
    if action == "skip_scheduled":
        update_scheduled(db, user_id, int(payload["scheduled_id"]), {"active": False})
        return
    if action == "skip_occurrence":
        skip_occurrence(db, user_id, int(payload["entry_id"]))
        return
    if action == "set_floor":
        notice = _floor_notice(db, str(payload["cash_floor"]))
        if notice is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=notice)
        db.execute(
            text("UPDATE floor_opening SET amount = :amount WHERE id = 1"),
            {"amount": Decimal(str(payload["cash_floor"]))},
        )
        return
    if action == "budget":
        for line in payload["assignments"]:
            assign_envelope(
                db,
                user_id,
                {
                    "account_id": payload["account_id"],
                    "month": payload["month"],
                    "category": line["category"],
                    "assigned": line["assigned"],
                },
            )
        return
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That change is not available.")


def _card(account: dict[str, Any], **fields: object) -> dict[str, Any]:
    card: dict[str, Any] = {"account_name": account["name"], "account_id": account["id"]}
    for key, value in fields.items():
        if value is None:
            continue
        card[key] = value
    return card


def _floor_notice(db: Connection, requested: str) -> str | None:
    """Say when the request cannot lower the effective floor past emergency."""
    emergency_row = db.execute(
        text("SELECT emergency_floor FROM floor_policy WHERE id = 1")
    ).scalar()
    if emergency_row is None:
        return None
    emergency = Decimal(str(emergency_row))
    if Decimal(requested) >= emergency:
        return None
    held = f"{emergency.quantize(Decimal('0.01'))}"
    return f"The effective floor stays at the emergency floor, {held}."


def _row_account(db: Connection, action: str, payload: dict[str, Any]) -> int | None:
    if action in {"edit_scheduled", "skip_scheduled"}:
        found = db.execute(
            text("SELECT account_id FROM scheduled WHERE id = :id"),
            {"id": int(payload["scheduled_id"])},
        ).scalar()
        return None if found is None else int(found)
    if action == "skip_occurrence":
        found = db.execute(
            text("SELECT account_id FROM ledger_entries WHERE id = :id"),
            {"id": int(payload["entry_id"])},
        ).scalar()
        return None if found is None else int(found)
    return None


def _reject_target_account(
    db: Connection, stored_account_id: int, action: str, payload: dict[str, Any]
) -> None:
    """The row we would write must still be the stored account, and on the list."""
    allowed = household_account_ids()
    if "account_id" in payload:
        named = int(payload["account_id"])
        if named not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
        if named != int(stored_account_id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
    current = _row_account(db, action, payload)
    if action in {"edit_scheduled", "skip_scheduled", "skip_occurrence"} and current is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
    if current is None:
        return
    if current not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    if current != int(stored_account_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)


def _reader_cash_floor(db: Connection) -> str | None:
    """The cash_floor GET /api/floor/policy returns. Does not write."""
    from app.domain.floor import cash_floor_amount

    stored = db.execute(text("SELECT id FROM floor_policy WHERE id = 1")).scalar()
    if stored is None:
        return None
    return f"{cash_floor_amount(db).quantize(Decimal('0.01'))}"


def _reject_steering(action: str, payload: dict[str, Any]) -> None:
    allowed = _WRITE_FIELDS.get(action)
    if allowed is None or set(payload) - allowed:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
    if action == "add_transaction":
        payee = str(payload.get("payee") or "")
        memo = str(payload.get("memo") or "")
        if (
            payload.get("status") not in (None, "planned")
            or payload.get("source") not in (None, "manual")
            or book_text(payee, _PAYEE_LIMIT) != payee
            or book_text(memo, _MEMO_LIMIT) != memo
            or _money(payload.get("amount")) != str(payload.get("amount") or "")
            or _DAY.fullmatch(str(payload.get("occurred_on") or "")) is None
        ):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
    if action == "assign":
        category = str(payload.get("category") or "")
        if book_text(category, _CATEGORY_LIMIT) != category or _money(payload.get("assigned")) is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
    if action == "set_floor" and _money(payload.get("cash_floor")) != str(payload.get("cash_floor") or ""):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
    if action == "budget":
        lines = payload.get("assignments")
        if not isinstance(lines, list) or not lines or len(lines) > _MAX_BUDGET_LINES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
        seen: set[str] = set()
        for line in lines:
            if not isinstance(line, dict) or set(line) != _BUDGET_LINE:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
            category = str(line.get("category") or "")
            if (
                category in seen
                or book_text(category, _CATEGORY_LIMIT) != category
                or _money(line.get("assigned")) != str(line.get("assigned") or "")
                or _money(line.get("observed")) != str(line.get("observed") or "")
            ):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MISMATCH)
            seen.add(category)


def _reject_stale(db: Connection, action: str, payload: dict[str, Any]) -> None:
    if action == "assign":
        month = _month(payload.get("month"))
        current = _assigned(db, int(payload["account_id"]), month, str(payload["category"]))
        if current != str(payload.get("observed")):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_STALE)
        return
    if action == "move":
        month = _month(payload.get("month"))
        account_id = int(payload["account_id"])
        source = _assigned(db, account_id, month, str(payload["from_category"]))
        target = _assigned(db, account_id, month, str(payload["to_category"]))
        if source != str(payload.get("observed_from")) or target != str(payload.get("observed_to")):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_STALE)
        return
    if action == "set_floor":
        if _reader_cash_floor(db) != str(payload.get("observed")):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_STALE)
        return
    if action == "edit_scheduled":
        current = _scheduled_amount(db, int(payload["scheduled_id"]))
        if current != str(payload.get("observed")):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_STALE)
        return
    if action == "skip_scheduled":
        active = _scheduled_active(db, int(payload["scheduled_id"]))
        if active != str(payload.get("observed")):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_STALE)
        return
    if action == "skip_occurrence":
        status_value = _entry_status(db, int(payload["entry_id"]))
        if status_value != str(payload.get("observed")):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_STALE)
        return
    if action == "budget":
        month = _month(payload.get("month"))
        account_id = int(payload["account_id"])
        for line in payload["assignments"]:
            current = _assigned(db, account_id, month, str(line["category"]))
            if current != str(line.get("observed")):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_STALE)


def _scheduled_amount(db: Connection, scheduled_id: int) -> str:
    row = db.execute(
        text("SELECT amount FROM scheduled WHERE id = :id"),
        {"id": scheduled_id},
    ).scalar()
    if row is None:
        return ""
    return f"{Decimal(str(row)).quantize(Decimal('0.01'))}"


def _scheduled_active(db: Connection, scheduled_id: int) -> str:
    row = db.execute(
        text("SELECT active FROM scheduled WHERE id = :id"),
        {"id": scheduled_id},
    ).scalar()
    return "active" if row else "inactive"


def _entry_status(db: Connection, entry_id: int) -> str:
    row = db.execute(
        text("SELECT status FROM ledger_entries WHERE id = :id"),
        {"id": entry_id},
    ).scalar()
    return str(row or "")


def _store(
    db: Connection,
    user_id: int,
    account_id: int,
    action: str,
    payload: dict[str, Any],
    summary: dict[str, Any],
) -> dict[str, Any]:
    expires_at = datetime.now(timezone.utc) + PROPOSAL_TTL
    row = db.execute(
        text(
            """
            INSERT INTO qwen_proposals (
                user_id, account_id, action, payload, summary, expires_at
            )
            VALUES (
                :user_id, :account_id, :action,
                CAST(:payload AS jsonb), CAST(:summary AS jsonb), :expires_at
            )
            RETURNING id, expires_at
            """
        ),
        {
            "user_id": user_id,
            "account_id": account_id,
            "action": action,
            "payload": json.dumps(payload),
            "summary": json.dumps(summary),
            "expires_at": expires_at,
        },
    ).mappings().one()
    card = {
        **summary,
        "proposal_id": int(row["id"]),
        "action": action,
        "account_id": account_id,
        "expires_at": row["expires_at"].isoformat(),
        "status": "waiting_for_confirm",
    }
    db.execute(
        text("UPDATE qwen_proposals SET summary = CAST(:summary AS jsonb) WHERE id = :id"),
        {"id": int(row["id"]), "summary": json.dumps(card)},
    )
    return {"proposal": card}


def _result_reply(summary: dict[str, Any]) -> str:
    lines = summary.get("lines")
    if isinstance(lines, list) and lines:
        parts = [
            f"{line.get('category')}: {line.get('before')} → {line.get('after')}"
            for line in lines
            if isinstance(line, dict)
        ]
        return "Confirmed. " + ". ".join(parts) + "."
    sentence = f"Confirmed. {summary.get('label')}: {summary.get('before')} → {summary.get('after')}."
    if summary.get("to_label"):
        sentence += (
            f" {summary['to_label']}: {summary.get('to_before')} → {summary.get('to_after')}."
        )
    if summary.get("amount") and str(summary.get("amount")) != str(summary.get("after")):
        sentence += f" Amount {summary['amount']}."
    if summary.get("notice"):
        sentence += f" {summary['notice']}"
    return sentence


def _load(db: Connection, proposal_id: int) -> Any:
    return db.execute(
        text(
            """
            SELECT id, user_id, account_id, action, payload, summary,
                   expires_at, applied_at, cancelled_at
            FROM qwen_proposals
            WHERE id = :id
            """
        ),
        {"id": proposal_id},
    ).mappings().first()


def _reject_closed(row: Any) -> None:
    if row["applied_at"] is not None or row["cancelled_at"] is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This proposal was already used.",
        )
    expires_at = row["expires_at"]
    if isinstance(expires_at, datetime) and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if not isinstance(expires_at, datetime) or expires_at <= datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This proposal expired.",
        )


def _writable_accounts(db: Connection, user_id: int) -> list[dict[str, Any]]:
    allowed = household_account_ids()
    if not allowed:
        return []
    return [row for row in personal_accounts(db, user_id) if row["id"] in allowed]


def _personal(db: Connection, user_id: int, account_id: int) -> bool:
    if int(account_id) not in household_account_ids():
        return False
    return any(row["id"] == int(account_id) for row in personal_accounts(db, user_id))


def _require_personal(
    db: Connection, user_id: int, raw: object
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    accounts = personal_accounts(db, user_id)
    try:
        account_id = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None, {"error": "account_id is required"}
    match = next((row for row in accounts if row["id"] == account_id), None)
    writable = _writable_accounts(db, user_id)
    if match is None or account_id not in household_account_ids():
        return None, refused_account(writable)
    try:
        require_owned_account(db, user_id, account_id)
    except HTTPException:
        return None, refused_account(writable)
    return match, None


def _is_owner(db: Connection, user_id: int) -> bool:
    role = db.execute(
        text("SELECT role FROM users WHERE id = :id"),
        {"id": user_id},
    ).scalar()
    return role in _OWNER_ROLES


def _take_money(value: object) -> tuple[str | None, str | None]:
    text_value = str(value if value is not None else "").replace(",", "").replace("$", "").strip()
    try:
        amount = strict_money(text_value)
    except ValueError as exc:
        return None, str(exc)
    return f"{amount.quantize(Decimal('0.01'))}", None


def _money(value: object) -> str | None:
    amount, _error = _take_money(value)
    return amount


def _month_label(month: Any) -> str:
    return f"{_MONTH_NAMES[month.month - 1]} {month.year}"


def _sum_cents(values) -> str:
    total = sum((Decimal(value) for value in values), Decimal("0.00"))
    return f"{total.quantize(Decimal('0.01')):.2f}"


def _booked_category(db: Connection, name: str) -> str | None:
    """Existing category, matched without case, in its booked spelling."""
    rows = db.execute(
        text(
            """
            SELECT name
            FROM categories
            WHERE lower(name) = lower(:name)
            ORDER BY CASE WHEN name = :name THEN 0 ELSE 1 END, id
            """
        ),
        {"name": name},
    ).scalars().all()
    if not rows:
        return None
    return str(rows[0])


def _month(value: object) -> Any:
    try:
        return parse_month(str(value or ""))
    except HTTPException:
        return None


def _assigned(db: Connection, account_id: int, month: Any, category: str) -> str:
    row = db.execute(
        text(
            """
            SELECT be.assigned
            FROM budget_envelopes be
            JOIN budget_months bm ON bm.id = be.budget_month_id
            JOIN categories c ON c.id = be.category_id
            WHERE bm.account_id = :account_id
              AND bm.month = :month
              AND c.name = :category
            LIMIT 1
            """
        ),
        {"account_id": account_id, "month": month, "category": category},
    ).first()
    if row is None:
        return "0.00"
    return f"{Decimal(row[0]).quantize(Decimal('0.01'))}"


def _schedule(
    db: Connection, user_id: int, raw: object
) -> tuple[Any, dict[str, str] | None]:
    try:
        scheduled_id = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None, {"error": "scheduled_id is required"}
    row = db.execute(
        text(
            """
            SELECT s.id, s.account_id, s.payee, s.amount, s.active, s.archived_at,
                   a.name AS account_name
            FROM scheduled s
            JOIN accounts a ON a.id = s.account_id
            JOIN user_accounts ua ON ua.account_id = s.account_id
            WHERE s.id = :id AND ua.user_id = :user_id
            """
        ),
        {"id": scheduled_id, "user_id": user_id},
    ).mappings().first()
    if row is None:
        return None, {"error": "That schedule is not available."}
    if row["archived_at"] is not None:
        return None, {"error": "Archived schedules are read-only."}
    if not _personal(db, user_id, int(row["account_id"])):
        return None, refused_account(_writable_accounts(db, user_id))
    return row, None


def _entry(db: Connection, user_id: int, raw: object) -> Any:
    try:
        entry_id = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return db.execute(
        text(
            """
            SELECT e.id, e.account_id, e.amount, e.payee, e.status, a.name AS account_name
            FROM ledger_entries e
            JOIN accounts a ON a.id = e.account_id
            JOIN user_accounts ua ON ua.account_id = e.account_id
            WHERE e.id = :id AND ua.user_id = :user_id
            """
        ),
        {"id": entry_id, "user_id": user_id},
    ).mappings().first()


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        loaded = json.loads(value)
        return loaded if isinstance(loaded, dict) else {}
    if isinstance(value, dict):
        return value
    return {}
