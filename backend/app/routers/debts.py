"""Debt HTTP CRUD. Paid-off is a quiet archive, not a delete."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, require_ledger_write
from app.database import get_db
from app.domain.debt_schedule import decorate_debt, decorate_debts, ensure_min_schedule
from app.domain.debts import create_debt, get_debt, list_debts, record_payment, update_debt
from app.models.debts import DebtCreate, DebtPatch, DebtPayment

router = APIRouter(prefix="/api/debts")


@router.get("")
def get_debts(
    view: str = "active",
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return {"debts": decorate_debts(db, list_debts(db, current_user["id"], view=view))}


@router.post("")
def post_debt(
    payload: DebtCreate,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    debt = create_debt(db, current_user["id"], payload.model_dump())
    ensure_min_schedule(db, current_user["id"], debt)
    return decorate_debt(db, debt)


@router.get("/{debt_id}")
def get_one_debt(
    debt_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return decorate_debt(db, get_debt(db, current_user["id"], debt_id))


@router.patch("/{debt_id}")
def patch_debt(
    debt_id: int,
    payload: DebtPatch,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    debt = update_debt(db, current_user["id"], debt_id, payload.model_dump(exclude_unset=True))
    ensure_min_schedule(db, current_user["id"], debt)
    return decorate_debt(db, debt)


@router.post("/{debt_id}/payments")
def post_debt_payment(
    debt_id: int,
    payload: DebtPayment,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return decorate_debt(
        db,
        record_payment(
            db,
            current_user["id"],
            debt_id,
            payload.amount,
            account_id=payload.account_id,
            occurred_on=payload.occurred_on,
            idempotency_key=payload.idempotency_key,
        ),
    )
