"""Budget month lifecycle: open and close."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, require_ledger_write
from app.database import get_db
from app.domain.budget_math import close_month, open_month
from app.models.budget import BudgetMonthAction

router = APIRouter(prefix="/api/budget-months")


@router.post("/open")
def post_open_month(
    payload: BudgetMonthAction,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return open_month(db, current_user["id"], payload.account_id, payload.month)


@router.post("/close")
def post_close_month(
    payload: BudgetMonthAction,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return close_month(db, current_user["id"], payload.account_id, payload.month)
