"""Statement request models. The bank is a document."""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, field_validator, model_validator

from app.domain.money import statement_money

StatementMoney = Annotated[Decimal, BeforeValidator(statement_money)]

# A household statement. 1e30 and year 1 are rejected before they reach the ledger.
MAX_RECONCILE_MONEY = Decimal("1000000000000.00")
MIN_RECONCILE_DATE = date(1990, 1, 1)
MAX_RECONCILE_DATE = date(2100, 12, 31)


class StatementReconcile(BaseModel):
    account_id: int
    period_start: date
    period_end: date
    opening_balance: StatementMoney
    closing_balance: StatementMoney
    statement: str

    @field_validator("period_start", "period_end")
    @classmethod
    def date_in_range(cls, value: date) -> date:
        if value < MIN_RECONCILE_DATE or value > MAX_RECONCILE_DATE:
            raise ValueError("date is out of range")
        return value

    @model_validator(mode="after")
    def period_is_ordered(self) -> "StatementReconcile":
        if self.period_end < self.period_start:
            raise ValueError("period_end is before period_start")
        return self


class StatementCreate(BaseModel):
    account_id: int
    period_end: date
    ending_balance: StatementMoney
    import_key: str | None = None
