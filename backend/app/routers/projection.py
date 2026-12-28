"""Projection HTTP. Daily points are domain.balance.projected walked day by day."""

import json
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, StrictBool, ValidationError
from sqlalchemy.engine import Connection

from app.auth.deps import bearer_scheme, exact_owner_session, get_current_user, require_ledger_write
from app.database import get_db, get_engine
from app.domain.budget_math import parse_month
from app.domain.projection import (
    accepted_projection_today,
    account_projection,
    apply_account_projection,
    forecast_what_if,
)

router = APIRouter()


class ApplyProjection(BaseModel):
    account_id: int
    dry_run: StrictBool = True
    to: date | None = None
    preview_token: str | None = None


class WhatIfItem(BaseModel):
    amount: Decimal
    start: date
    cadence: str = "once"
    payee: str | None = None


class WhatIfRequest(BaseModel):
    account_id: int
    horizon_date: date
    items: list[WhatIfItem]


# One body for every masked caller and every payload. No ledger or projection read.
MASKED_WHAT_IF_REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to run what-if scenarios.",
}


@router.get("/api/projection")
def get_projection(
    account_id: int,
    to: date | None = None,
    date_from: date | None = Query(default=None, alias="from"),
    month: str | None = None,
    today: date | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Daily points. ``today`` is the browser calendar date from ``todayIso``.

    The history/upcoming cut uses that date when it is the business date
    (``APP_TIMEZONE``, default America/Chicago) or one day either side.
    A date further away is ignored. See ``accepted_projection_today``.
    """
    month_start = parse_month(month) if month else None
    return account_projection(
        db,
        current_user["id"],
        account_id,
        start=date_from,
        to=to,
        month=month_start,
        today=accepted_projection_today(today),
    )


@router.post("/api/projection/apply")
def post_apply_projection(
    payload: ApplyProjection,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return apply_account_projection(
        db,
        current_user["id"],
        payload.account_id,
        dry_run=payload.dry_run,
        through=payload.to,
        preview_token=payload.preview_token,
    )


@router.post("/api/projection/what-if", response_model=None)
async def post_what_if(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any] | JSONResponse:
    """Read-only forecast for an owner password session.

    Every other session gets one closed refusal before the body, the ledger,
    or the projection is read. The forecast itself writes nothing.
    """
    if not exact_owner_session(current_user, credentials):
        return JSONResponse(status_code=403, content=MASKED_WHAT_IF_REFUSAL)
    try:
        payload = WhatIfRequest.model_validate(await request.json())
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="what-if fields are required") from exc
    with get_engine().connect() as db:
        return forecast_what_if(
            db,
            current_user["id"],
            payload.account_id,
            payload.horizon_date,
            [item.model_dump() for item in payload.items],
        )
