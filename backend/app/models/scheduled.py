"""Scheduled template request models. Amounts are signed: negative out, positive in."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator

from app.domain.money import clean_name, optional_money, strict_money

IncomeType = Literal["payroll", "bonus", "shared_bill", "transfer", "other"]
Money = Annotated[Decimal, BeforeValidator(strict_money)]
OptionalMoney = Annotated[Decimal | None, BeforeValidator(optional_money)]
RequiredName = Annotated[str, BeforeValidator(clean_name)]
OptionalName = Annotated[str | None, BeforeValidator(clean_name)]


class ScheduledCreate(BaseModel):
    account_id: int
    payee: RequiredName
    amount: Money
    cadence: str = "monthly"
    day_of_month: int | None = None
    next_date: date | None = None
    active: bool = True
    category: str | None = None
    transfer_account_id: int | None = None
    debt_id: int | None = None
    is_estimate: bool = False
    bank_payee_alias: str | None = None
    source_entry_id: int | None = None
    income_type: IncomeType | None = None


class OccurrenceMatch(BaseModel):
    entry_id: int
    bank_entry_id: int
    override: bool = False


class OccurrenceEntry(BaseModel):
    entry_id: int


class ScheduledPatch(BaseModel):
    payee: OptionalName = None
    amount: OptionalMoney = None
    cadence: str | None = None
    day_of_month: int | None = None
    next_date: date | None = None
    active: bool | None = None
    category: str | None = None
    transfer_account_id: int | None = None
    debt_id: int | None = None
    is_estimate: bool | None = None
    bank_payee_alias: str | None = None
    income_type: IncomeType | None = None
    keep_planned: bool | None = None
