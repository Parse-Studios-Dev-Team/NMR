"""Floor transfer requests. Amounts are positive: money reserved into the floor."""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator

from app.domain.money import optional_money, strict_money

Money = Annotated[Decimal, BeforeValidator(strict_money)]
OptionalMoney = Annotated[Decimal | None, BeforeValidator(optional_money)]


class FloorTransferCreate(BaseModel):
    account_id: int
    amount: Money
    scheduled_on: date
    label: str
    payee: str
    bank_payee_alias: str | None = None


class FloorTransferMove(BaseModel):
    scheduled_on: date
    note: str | None = None


class FloorPolicyUpdate(BaseModel):
    emergency_floor: Money
    checking_threshold: Money
    sweep_step: Money
    opening_amount: OptionalMoney = None
    opening_on: date | None = None
    cash_floor: OptionalMoney = None
