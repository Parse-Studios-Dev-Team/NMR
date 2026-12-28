"""Signed export request. Format is json (machine) or pdf (human)."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class ExportRequest(BaseModel):
    account_ids: list[int] = Field(min_length=1)
    as_of: date | None = None
    date_from: date | None = None
    date_to: date | None = None
    format: Literal["json", "pdf"] = "json"
