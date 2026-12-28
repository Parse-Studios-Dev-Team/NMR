"""Ledger request models. Amounts are signed: negative out, positive in."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field, model_validator

from app.domain.money import clean_name, optional_money, strict_money

Money = Annotated[Decimal, BeforeValidator(strict_money)]
OptionalMoney = Annotated[Decimal | None, BeforeValidator(optional_money)]
Name = Annotated[str | None, BeforeValidator(clean_name)]


class SplitInput(BaseModel):
    category: str
    amount: Money


class LedgerCreate(BaseModel):
    account_id: int
    amount: Money
    occurred_on: date
    posted_on: date | None = None
    payee: Name = None
    memo: str | None = None
    status: str = "planned"
    source: str = "manual"
    processing: bool = False
    splits: list[SplitInput] = Field(default_factory=list)
    transfer_account_id: int | None = None
    debt_id: int | None = None


class BatchEntry(BaseModel):
    client_id: str
    payee: Name = None
    amount: Money
    occurred_on: date | None = None
    posted_on: date | None = None
    memo: str | None = None
    splits: list[SplitInput] = Field(default_factory=list)
    expense: bool = False
    status: str | None = None
    processing: bool = False
    pending_transaction_id: str | None = None
    removed: bool = False


class LedgerBatch(BaseModel):
    account_id: int
    import_key: str
    default_status: str = "cleared"
    allow_duplicates: bool = False
    entries: list[BatchEntry] = Field(default_factory=list)
    removed_pending_ids: list[str] = Field(default_factory=list)


class LedgerPatch(BaseModel):
    amount: OptionalMoney = None
    occurred_on: date | None = None
    posted_on: date | None = None
    payee: Name = None
    memo: str | None = None
    status: str | None = None
    processing: bool | None = None
    splits: list[SplitInput] | None = None
    debt_id: int | None = None
    transfer_account_id: int | None = None
    category: str | None = None
    category_id: int | None = None


class DismissPair(BaseModel):
    id_a: int
    id_b: int


class CategorizeRow(BaseModel):
    id: int
    category_id: int | None = None
    category: str | None = None

    @model_validator(mode="after")
    def category_present(self) -> "CategorizeRow":
        if self.category_id is None and not (self.category or "").strip():
            raise ValueError("category_id or category is required")
        return self


class CategorizeRows(BaseModel):
    rows: list[CategorizeRow]


class ClearPosted(BaseModel):
    account_id: int
    items: list[dict[str, Any]] = Field(default_factory=list)


class RemoveImportBatch(BaseModel):
    account_id: int
    import_key: str
    occurred_on_to: date | None = None
    confirm: bool = False
