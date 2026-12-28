"""Month package and the accountant contact stored for a later handoff."""

from pydantic import BaseModel, Field


class AccountantContactWrite(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: str = Field(min_length=3, max_length=255)


class MonthPackageRequest(BaseModel):
    account_id: int
    month: str = Field(min_length=7, max_length=7, pattern=r"^\d{4}-\d{2}$")
