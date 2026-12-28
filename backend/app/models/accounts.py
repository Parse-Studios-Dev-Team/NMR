"""Account create models. Types match the schema CHECK."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field

from app.domain.money import optional_money

OptionalMoney = Annotated[Decimal | None, BeforeValidator(optional_money)]


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: str
    # Parsed in the route so a bad amount is the shared money error, not a 422.
    opening_balance: Any = None
    opening_as_of: date | None = None


class AccountPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    type: str | None = None
    opening_balance: Any = None
    opening_as_of: date | None = None


class ClientAccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: str
    opening_balance: OptionalMoney = None
    opening_date: date | None = None


# CSV/JSON body cap. About 5 MiB of text; oversized uploads are a 422.
MAX_BANK_FEED_CONTENT_CHARS = 5_000_000


class BankFeedImport(BaseModel):
    account_id: int
    format: str
    content: str = Field(max_length=MAX_BANK_FEED_CONTENT_CHARS)
    import_key: str | None = None
