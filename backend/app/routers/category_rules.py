"""Category rules HTTP. Explain never writes."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, require_ledger_write
from app.database import get_db
from app.domain.category_rules import (
    apply_rules,
    create_rule,
    delete_rule,
    explain_category,
    list_rules,
    update_rule,
)
from app.models.category_rules import (
    ApplyCategoryRules,
    CategoryRuleCreate,
    CategoryRuleExplain,
    CategoryRulePatch,
)

router = APIRouter(prefix="/api/category-rules")


@router.get("")
def get_category_rules(
    account_id: int | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return {"rules": list_rules(db, current_user["id"], account_id=account_id)}


@router.post("")
def post_category_rule(
    payload: CategoryRuleCreate,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return {"rule": create_rule(db, current_user["id"], payload.model_dump())}


@router.patch("/{rule_id}")
def patch_category_rule(
    rule_id: int,
    payload: CategoryRulePatch,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return {"rule": update_rule(db, current_user["id"], rule_id, payload.model_dump(exclude_unset=True))}


@router.delete("/{rule_id}")
def delete_category_rule(
    rule_id: int,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return delete_rule(db, current_user["id"], rule_id)


@router.post("/apply")
def post_apply_category_rules(
    payload: ApplyCategoryRules,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return apply_rules(
        db,
        current_user["id"],
        payload.account_id,
        scope=payload.scope,
        dry_run=payload.dry_run,
    )


@router.post("/explain")
def post_category_rule_explain(
    payload: CategoryRuleExplain,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return explain_category(
        db,
        current_user["id"],
        payload.payee,
        payload.amount,
        account_id=payload.account_id,
    )
