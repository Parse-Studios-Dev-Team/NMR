"""Envelope and budget-month request models."""

from decimal import Decimal

from pydantic import BaseModel


class EnvelopePut(BaseModel):
    account_id: int
    month: str
    category: str
    assigned: Decimal


class BudgetMonthAction(BaseModel):
    account_id: int
    month: str
