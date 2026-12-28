"""Forward runway HTTP. Read-only: the handler does not write ledger or budget rows."""

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user
from app.database import get_db
from app.domain.runway import DEFAULT_HORIZON_DAYS, account_runway

router = APIRouter()


@router.get("/api/runway")
def get_runway(
    account_id: int,
    horizon_days: int = Query(default=DEFAULT_HORIZON_DAYS),
    step: str = Query(default="week"),
    goal_date: date | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return account_runway(
        db,
        current_user["id"],
        account_id,
        horizon_days=horizon_days,
        step=step,
        goal_date=goal_date,
    )
