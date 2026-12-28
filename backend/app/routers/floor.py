"""Floor HTTP. Domain owns the reservation. Balance math stays in balance.py."""

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, require_floor_policy_write, require_ledger_write
from app.database import get_db
from app.domain.floor import create_transfer, move_transfer, policy_payload, read_floor, save_policy
from app.domain.floor_line import chart_floor_line
from app.models.floor import FloorPolicyUpdate, FloorTransferCreate, FloorTransferMove

router = APIRouter(prefix="/api/floor")


@router.get("/policy")
def get_policy(
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, str]:
    del current_user
    return policy_payload(db)


@router.put("/policy")
def put_policy(
    payload: FloorPolicyUpdate,
    current_user: dict[str, Any] = Depends(require_floor_policy_write),
    db: Connection = Depends(get_db),
) -> dict[str, str]:
    del current_user
    return save_policy(db, payload.model_dump())


@router.get("/line")
def get_floor_line(
    account_id: int,
    date_from: date = Query(alias="from"),
    date_to: date = Query(alias="to"),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return chart_floor_line(db, current_user["id"], account_id, date_from, date_to)


@router.get("")
def get_floor(
    account_id: int,
    month: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return read_floor(db, current_user["id"], account_id, month)


@router.post("/transfers")
def post_transfer(
    payload: FloorTransferCreate,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return create_transfer(db, current_user["id"], payload.model_dump())


@router.patch("/transfers/{transfer_id}")
def patch_transfer(
    transfer_id: int,
    payload: FloorTransferMove,
    month: str | None = Query(default=None),
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return move_transfer(db, current_user["id"], transfer_id, payload.model_dump(), month=month)
