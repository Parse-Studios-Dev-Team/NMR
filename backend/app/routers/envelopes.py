"""Envelope HTTP. Ready to Assign lives in domain.budget_math only."""

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, raw_json_object, require_envelope_write, require_ledger_write
from app.auth.owner_write import editor_envelope_accounts_linked
from app.database import get_db
from app.domain.budget_math import (
    assign_envelope,
    budget_envelope_id,
    list_assignment_history,
    month_budget,
    record_budget_audit,
    remove_envelope,
)
from app.domain.payday import build_payday, mask_payday
from app.domain.safe_to_assign import account_safe_to_assign, agent_hold_view, held_for_next_rent
from app.models.budget import EnvelopePut
from app.utils.account_access import agent_hides_business

router = APIRouter(prefix="/api/envelopes")


def _with_safe_to_assign(
    db: Connection,
    current_user: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    safe = account_safe_to_assign(
        db,
        current_user["id"],
        int(payload["account_id"]),
        list(payload.get("envelopes") or []),
        month=str(payload.get("month") or "") or None,
    )
    hold = held_for_next_rent(
        Decimal(str(payload.get("ready_to_assign") or "0")),
        Decimal(safe["amount"]),
    )
    if current_user.get("is_automation"):
        viewed = agent_hold_view(safe, hold)
        hold = str(viewed.pop("held_for_next_rent"))
        safe = viewed
    payload["safe_to_assign"] = safe
    payday = build_payday(db, int(current_user["id"]), int(payload["account_id"]))
    if current_user.get("is_automation"):
        payday = mask_payday(payday)
    payload["payday"] = payday
    payload["held_for_next_rent"] = hold
    return payload


@router.get("/history")
def get_envelope_history(
    account_id: int,
    month: str,
    category: str | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return list_assignment_history(db, current_user["id"], account_id, month, category)


@router.get("")
def get_envelopes(
    account_id: int,
    month: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return _with_safe_to_assign(
        db,
        current_user,
        month_budget(
            db,
            current_user["id"],
            account_id,
            month,
            persist=False,
            hide_business=agent_hides_business(current_user),
        ),
    )


def _envelope_check_body(payload: dict[str, Any], raw: dict | None) -> dict[str, Any]:
    body = dict(payload)
    if not isinstance(raw, dict):
        return body
    for key, value in raw.items():
        if key in {"account_id", "envelope_id"} or str(key).endswith("_account_id"):
            body[key] = value
    return body


@router.put("")
def put_envelopes(
    payload: EnvelopePut,
    request: Request,
    current_user: dict[str, Any] = Depends(require_envelope_write),
    db: Connection = Depends(get_db),
    raw: dict | None = Depends(raw_json_object),
) -> dict[str, Any]:
    body = payload.model_dump()
    check = _envelope_check_body(body, raw)
    if current_user.get("role") == "editor" and not editor_envelope_accounts_linked(
        db, int(current_user["id"]), "put_envelopes", check, request.scope
    ):
        raise HTTPException(status_code=403, detail="Access denied")
    result = assign_envelope(db, current_user["id"], body)
    if current_user.get("role") == "editor":
        record_budget_audit(
            db,
            int(current_user["id"]),
            "assign",
            "budget_envelope",
            budget_envelope_id(db, int(body["account_id"]), str(body["month"]), str(body["category"])),
            {
                "account_id": int(body["account_id"]),
                "month": str(body["month"]),
                "category": str(body["category"]),
                "assigned": str(body["assigned"]),
            },
        )
    return _with_safe_to_assign(db, current_user, result)


@router.delete("")
def delete_envelopes(
    account_id: int,
    month: str,
    category: str,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    result = remove_envelope(db, current_user["id"], account_id, month, category)
    return _with_safe_to_assign(db, current_user, result)
