"""One bound for money the books will store.

Absolute value at most ``MONEY_ABS_MAX``. At most two decimal places.
A third decimal is rejected. It is not rounded away.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

MONEY_ABS_MAX = Decimal("1000000.00")

_STRICT = re.compile(r"^[+-]?(?:\d+|\d+\.\d{1,2})$")
_TOO_FINE = re.compile(r"^[+-]?(?:\d+\.\d{3,})$")
_STATEMENT = re.compile(r"^[+-]?(?:\d+|\d+\.\d{1,2})$")

NOT_AN_AMOUNT = "Enter an amount like 12.34."
TOO_MANY_DECIMALS = "Use at most 2 decimal places."
OVER_CAP = "Amount must be at most 1,000,000.00."
STATEMENT_HINT = "Enter an ending balance like 2,531.51."
NAME_REQUIRED = "Enter a name."


def _text(value: object) -> str:
    if isinstance(value, bool):
        raise ValueError(NOT_AN_AMOUNT)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return format(Decimal(str(value)), "f")
    return str(value).strip()


def _bounded(text: str, *, hint: str) -> Decimal:
    if _TOO_FINE.match(text):
        raise ValueError(TOO_MANY_DECIMALS)
    if not _STRICT.match(text):
        raise ValueError(hint)
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(hint) from exc
    if not amount.is_finite() or abs(amount) > MONEY_ABS_MAX:
        raise ValueError(OVER_CAP)
    return amount


def strict_money(value: object) -> Decimal:
    """A ledger, schedule, floor, or account amount. No commas or dollar signs."""
    if value is None:
        raise ValueError(NOT_AN_AMOUNT)
    return _bounded(_text(value), hint=NOT_AN_AMOUNT)


def optional_money(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    return strict_money(value)


def statement_money(value: object) -> Decimal:
    """A statement ending balance. Commas and a leading $ are allowed."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(STATEMENT_HINT)
    text = _text(value)
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = text.replace("$", "").replace(",", "").replace(" ", "")
    if negative and text and not text.startswith("-"):
        text = f"-{text}"
    if _TOO_FINE.match(text):
        raise ValueError(TOO_MANY_DECIMALS)
    if not _STATEMENT.match(text):
        raise ValueError(STATEMENT_HINT)
    return _bounded(text, hint=STATEMENT_HINT)


def clean_name(value: object) -> str | None:
    """Collapse whitespace. A name that is only spaces is rejected."""
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    if not cleaned:
        raise ValueError(NAME_REQUIRED)
    return cleaned
