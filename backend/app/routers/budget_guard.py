"""Budget Guard HTTP. Dry-run proposes envelope moves; apply uses that proposal id."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.engine import Connection

from app.auth.deps import raw_json_object, require_envelope_write
from app.auth.owner_write import editor_envelope_accounts_linked
from app.database import get_db
from app.domain.budget_guard import apply_rebalance, propose_rebalance
from app.domain.budget_math import record_budget_audit

router = APIRouter(prefix="/api/budget-guard")


class RebalanceRequest(BaseModel):
    account_id: int
    month: str | None = None


class ApplyRebalance(BaseModel):
    proposal_id: int


def _check_body(payload: dict[str, Any], raw: dict | None) -> dict[str, Any]:
    body = dict(payload)
    if not isinstance(raw, dict):
        return body
    for key, value in raw.items():
        if key in {"account_id", "envelope_id", "proposal_id"} or str(key).endswith("_account_id"):
            body[key] = value
    return body


@router.post("/rebalance")
def post_rebalance(
    payload: RebalanceRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(require_envelope_write),
    db: Connection = Depends(get_db),
    raw: dict | None = Depends(raw_json_object),
) -> dict[str, Any]:
    body = payload.model_dump()
    check = _check_body(body, raw)
    if current_user.get("role") == "editor" and not editor_envelope_accounts_linked(
        db, int(current_user["id"]), "post_rebalance", check, request.scope
    ):
        raise HTTPException(status_code=403, detail="Access denied")
    result = propose_rebalance(db, current_user["id"], payload.account_id, payload.month)
    if current_user.get("role") == "editor":
        record_budget_audit(
            db,
            int(current_user["id"]),
            "propose",
            "household_proposal",
            int(result["proposal_id"]),
            {"account_id": int(result["account_id"]), "month": str(result["month"])},
        )
    return result


@router.post("/apply")
def post_apply(
    payload: ApplyRebalance,
    request: Request,
    current_user: dict[str, Any] = Depends(require_envelope_write),
    db: Connection = Depends(get_db),
    raw: dict | None = Depends(raw_json_object),
) -> dict[str, Any]:
    check = _check_body(payload.model_dump(), raw)
    if current_user.get("role") == "editor" and not editor_envelope_accounts_linked(
        db, int(current_user["id"]), "post_apply", check, request.scope
    ):
        raise HTTPException(status_code=403, detail="Access denied")
    result = apply_rebalance(db, current_user["id"], payload.proposal_id)
    if current_user.get("role") == "editor":
        record_budget_audit(
            db,
            int(current_user["id"]),
            "apply",
            "household_proposal",
            int(result["proposal_id"]),
            {"account_id": int(result["account_id"]), "month": str(result["month"])},
        )
    return result
