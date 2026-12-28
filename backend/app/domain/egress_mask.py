"""Masking for anything that leaves NMR toward a model (Ollama prompt, remote embedder).

- Long digit runs / account-like numbers in payee, memo and free text become [acct …1234]
  style placeholders (last 4 only), so a raw account number never reaches a model.
- Exact amounts become signed magnitude bands ("-10-50"); the sign is always kept.
  ``NMR_DEPLOYMENT`` equal to the exact string ``personal`` is the exception:
  those amounts leave as exact cents. Spaces and any other case stay bands.
  Counts stay ranges either way.
Mirrors the Parse pipeline egress fix of 2026-10-21. Pure functions, no I/O.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.auth.personal_deployment import personal_deployment

# 6+ digits, optionally split by spaces/dashes/dots (cards, routing, 12-digit accounts, 20+ refs).
# Letters may sit against the run (ACCT1234567890, Ref1234567890X). A decimal
# amount under 8 whole digits stays an amount: 123456.78 is banded. In personal
# mode, 8+ whole digits, including a run that ends in .00, are an account
# number. Customer mode still bands that money and does not reveal its last 4.
_DIGIT_RUN = re.compile(r"(?<![\d])(?:\d[ \-.]?){5,}\d(?![\d])")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PLAIN_MONEY = re.compile(r"^([-\u2212]?)\$?\s?(\d{1,3}(?:,\d{3})+|\d+)\.(\d{2})$")
# Money in free text: $12, 1,234.56, -80.00
_MONEY = re.compile(r"(?<![\w.])([-\u2212]?)\$?\s?(\d{1,3}(?:,\d{3})+|\d+)\.(\d{2})(?![\d])|(?<![\w.])([-\u2212]?)\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,])")
_BANDS = [0, 10, 50, 100, 500, 1000, 5000, 10000, 50000, 100000]


def amount_band(value: object) -> str:
    """Signed band: -17.48 -> '-10-50', 762.18 -> '500-1000'. Never the figure."""
    try:
        v = Decimal(str(value).replace(",", "").replace("$", "").replace("\u2212", "-").strip())
    except (InvalidOperation, ValueError):
        return "unknown"
    sign = "-" if v < 0 else ""
    mag = abs(v)
    for lo, hi in zip(_BANDS, _BANDS[1:]):
        if mag < hi:
            return f"{sign}{lo}-{hi}"
    return f"{sign}{_BANDS[-1]}+"


def exact_cents(value: object) -> str:
    """Signed cents. -84.27 stays -84.27. A band or other junk is unknown."""
    try:
        parsed = Decimal(str(value).replace(",", "").replace("$", "").replace("\u2212", "-").strip())
        parsed = parsed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return "unknown"
    if parsed == 0:
        return "0.00"
    return f"{parsed:.2f}"


def ai_amount(value: object) -> str:
    """Exact cents on personal NMR. Dollar band on every customer deployment."""
    if personal_deployment():
        return exact_cents(value)
    return amount_band(value)


def count_band(value: object) -> str:
    """Unsigned count range. Same edges as amount_band, with the sign dropped."""
    try:
        number = abs(int(str(value).strip()))
    except (TypeError, ValueError):
        return "unknown"
    return amount_band(number)


def _long_account(whole: str) -> str | None:
    """8+ digits in the whole part are an account, even when they end in .00."""
    digits = re.sub(r"\D", "", whole)
    if len(digits) >= 8:
        return f"[acct …{digits[-4:]}]"
    return None


def _account_shaped_money(whole: str) -> str | None:
    """Personal mode masks 8+ whole digits. Customer money stays a dollar band."""
    if not personal_deployment():
        return None
    return _long_account(whole)


def _digit_sub(match: re.Match[str]) -> str:
    raw = match.group(0)
    if _ISO_DATE.match(raw):
        return raw
    money = _PLAIN_MONEY.match(raw.strip())
    if money:
        sign, whole, cents = money.group(1), money.group(2), money.group(3)
        account = _account_shaped_money(whole)
        if account:
            return account
        if not sign and match.start() > 0 and match.string[match.start() - 1] in "-−":
            sign = "-"
        return "amount " + ai_amount(sign + whole.replace(",", "") + "." + cents)
    digits = re.sub(r"\D", "", raw)
    return f"[acct …{digits[-4:]}]" if len(digits) >= 8 else "[num]"


def scrub_text(value: object) -> str:
    """Payee/memo/free text: mask digit runs first, then any money figures."""
    text = str(value or "")
    text = _DIGIT_RUN.sub(_digit_sub, text)

    def money(m: re.Match[str]) -> str:
        if m.group(2) is not None:
            sign, whole, cents = m.group(1), m.group(2), m.group(3)
        else:
            sign, whole, cents = m.group(4), m.group(5), "00"
        account = _account_shaped_money(whole)
        if account:
            return account
        return "amount " + ai_amount(("-" if sign else "") + whole.replace(",", "") + "." + cents)

    return _MONEY.sub(money, text)
