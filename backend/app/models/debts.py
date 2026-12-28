"""Debt request models. Types and status match the schema CHECK."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class DebtCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: str
    current_balance: Decimal
    apr: Decimal | None = None
    minimum_payment: Decimal
    due_day: int
    first_due_on: date | None = None
    funding_account_id: int | None = None
    notes: str | None = None
    status: str = "active"


class DebtPatch(BaseModel):
    name: str | None = None
    type: str | None = None
    current_balance: Decimal | None = None
    apr: Decimal | None = None
    minimum_payment: Decimal | None = None
    due_day: int | None = None
    first_due_on: date | None = None
    funding_account_id: int | None = None
    notes: str | None = None
    status: str | None = None


class DebtPayment(BaseModel):
    amount: Decimal
    account_id: int | None = None
    occurred_on: date | None = None
    idempotency_key: str | None = Field(default=None, max_length=255)
