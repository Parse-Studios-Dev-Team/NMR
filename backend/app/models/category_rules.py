"""Category rule request models."""

from decimal import Decimal

from pydantic import BaseModel


class CategoryRuleCreate(BaseModel):
    match_text: str
    match_type: str = "contains"
    category: str
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    direction: str = "any"
    priority: int = 0
    enabled: bool = True
    account_id: int | None = None
    is_global: bool = False


class CategoryRulePatch(BaseModel):
    match_text: str | None = None
    match_type: str | None = None
    category: str | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    direction: str | None = None
    priority: int | None = None
    enabled: bool | None = None


class CategoryRuleExplain(BaseModel):
    payee: str
    amount: Decimal | None = None
    account_id: int | None = None


class ApplyCategoryRules(BaseModel):
    account_id: int
    scope: str = "uncategorized"
    dry_run: bool = False
