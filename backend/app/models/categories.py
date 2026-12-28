"""Category merge request."""

from pydantic import BaseModel


class CategoryMerge(BaseModel):
    source: str
    target: str
