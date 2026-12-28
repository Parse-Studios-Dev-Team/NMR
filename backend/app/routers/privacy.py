"""Sourced privacy facts. Auth required. Does not read ledger rows."""

from typing import Any

from fastapi import APIRouter, Depends

from app.auth.deps import get_current_user
from app.domain.privacy import privacy_status_for_request

router = APIRouter()


@router.get("/api/privacy/status")
async def get_privacy_status(
    _current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await privacy_status_for_request()
