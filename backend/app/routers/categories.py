"""Category list and merge. Merge reassigns splits and envelopes."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user
from app.auth.roles import ADMIN_ROLES, require_write
from app.database import get_db
from app.domain.categories import list_categories, merge_categories
from app.models.categories import CategoryMerge

router = APIRouter(prefix="/api/categories")


@router.get("")
def get_categories(
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return {"categories": list_categories(db, current_user["id"])}


@router.post("/merge")
def post_category_merge(
    payload: CategoryMerge,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    require_write(current_user, ADMIN_ROLES)
    return merge_categories(db, payload.source, payload.target)
