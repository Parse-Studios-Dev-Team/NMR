"""Month package HTTP. Queues a handoff. Does not email."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.engine import Connection

from app.auth.deps import require_export
from app.database import get_db
from app.domain.month_package import (
    answer_cpa_followup,
    build_month_package,
    get_accountant_contact,
    queue_month_package,
    upsert_accountant_contact,
)
from app.models.month_package import AccountantContactWrite, MonthPackageRequest

router = APIRouter()


@router.put("/api/accounts/{account_id}/accountant-contact")
def put_accountant_contact(
    account_id: int,
    payload: AccountantContactWrite,
    current_user: dict[str, Any] = Depends(require_export),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return upsert_accountant_contact(db, current_user["id"], account_id, payload.name, payload.email)


@router.get("/api/accounts/{account_id}/accountant-contact")
def read_accountant_contact(
    account_id: int,
    current_user: dict[str, Any] = Depends(require_export),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return get_accountant_contact(db, current_user["id"], account_id)


@router.post("/api/export/month-package")
def post_month_package(
    payload: MonthPackageRequest,
    current_user: dict[str, Any] = Depends(require_export),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return build_month_package(db, current_user, payload.account_id, payload.month)


@router.post("/api/export/month-package/send")
def post_send_month_package(
    payload: MonthPackageRequest,
    current_user: dict[str, Any] = Depends(require_export),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return queue_month_package(db, current_user, payload.account_id, payload.month)


@router.get("/api/accounts/{account_id}/cpa-followup")
def get_cpa_followup(
    account_id: int,
    question_type: str,
    period: str,
    current_user: dict[str, Any] = Depends(require_export),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return answer_cpa_followup(db, current_user["id"], account_id, question_type, period)
