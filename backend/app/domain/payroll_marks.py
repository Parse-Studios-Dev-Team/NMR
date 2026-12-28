"""Shared payroll token and whitespace contract.

Payee and category text is lowercased, each non-alphanumeric run becomes a
separator, and paycheck, payroll, salary, and the phrase direct deposit match
as whole tokens. Salaryman is not salary. Repeated spaces and tabs still
leave DIRECT DEPOSIT as two tokens.

Non-payroll inflows (roommate/housemate rent splits, reimbursements, refunds,
and transfers) are excluded even when categorized under generic Income.
"""

from __future__ import annotations

import re

_NON_ALNUM = re.compile(r"[^0-9a-z]+")
_PAYROLL_TOKENS = ("paycheck", "payroll", "salary")
_PAYROLL_PHRASES = ("direct deposit",)
_PAYROLL_CATEGORIES = frozenset({"income", "paycheck", "payroll"})
_NON_PAYROLL_TOKENS = (
    "roommate",
    "housemate",
    "rent",
    "split",
    "share",
    "payback",
    "reimbursement",
    "reimburse",
    "repayment",
    "refund",
    "rebate",
    "cashback",
    "utilities",
    "utility",
)
_NON_PAYROLL_PHRASES = ("shared bill",)
_TRANSFER_TOKENS = ("transfer",)


def folded_label(value: object) -> str:
    """Lowercase and collapse whitespace, keeping punctuation."""
    return " ".join(str(value or "").lower().split())


def normalize_payroll_text(value: object) -> str:
    """Lowercase and treat punctuation or repeated whitespace as token breaks."""
    return _NON_ALNUM.sub(" ", str(value or "").lower()).strip()


def _has_phrase(normalized: str, phrase: str) -> bool:
    if not normalized:
        return False
    return f" {phrase} " in f" {normalized} "


def text_marks_payroll(value: object) -> bool:
    """True when paycheck, payroll, salary, or direct deposit appears as tokens."""
    normalized = normalize_payroll_text(value)
    return any(_has_phrase(normalized, token) for token in _PAYROLL_TOKENS) or any(
        _has_phrase(normalized, phrase) for phrase in _PAYROLL_PHRASES
    )


def text_marks_non_payroll(value: object) -> bool:
    """True when payee/category explicitly indicates a non-payroll inflow (rent split, refund, reimbursement)."""
    normalized = normalize_payroll_text(value)
    return any(_has_phrase(normalized, token) for token in _NON_PAYROLL_TOKENS) or any(
        _has_phrase(normalized, phrase) for phrase in _NON_PAYROLL_PHRASES
    )


def text_marks_transfer(value: object) -> bool:
    """True when payee/category explicitly indicates a transfer."""
    normalized = normalize_payroll_text(value)
    return any(_has_phrase(normalized, token) for token in _TRANSFER_TOKENS)


def specific_payroll_category(name: object) -> bool:
    """True for explicit payroll categories (Paycheck, Payroll, Salary, Direct deposit), excluding generic Income."""
    folded = folded_label(name)
    if folded in ("paycheck", "payroll"):
        return True
    return text_marks_payroll(name)


def category_marks_payroll(name: object) -> bool:
    """Income is an exact category. Other payroll marks use the token contract."""
    if folded_label(name) == "income":
        return True
    if folded_label(name) in _PAYROLL_CATEGORIES:
        return True
    return text_marks_payroll(name)


def is_paycheck_mark(
    category_names: list[str] | None,
    payee: str | None,
    memo: str | None = None,
) -> bool:
    """Category/payee/memo fallback when income_type is NULL.

    Explicit payroll tokens (paycheck, payroll, salary, direct deposit) win.
    Generic Income category marks payroll ONLY when the payee/category/memo
    does not mark a non-payroll inflow (rent split, roommate share,
    reimbursement, utilities, refund, transfer).
    """
    if text_marks_non_payroll(memo) or text_marks_transfer(memo):
        return False
    if text_marks_payroll(payee):
        return True
    for name in category_names or []:
        if specific_payroll_category(name):
            return True
    if text_marks_transfer(payee) or text_marks_non_payroll(payee):
        return False
    for name in category_names or []:
        if (
            folded_label(name) == "transfer"
            or text_marks_transfer(name)
            or text_marks_non_payroll(name)
        ):
            return False
    for name in category_names or []:
        if category_marks_payroll(name):
            return True
    return False


def folded_label_sql(expr: str) -> str:
    return (
        "trim(both from regexp_replace(lower(coalesce("
        + expr
        + ", '')), '[[:space:]]+', ' ', 'g'))"
    )


def normalized_payroll_sql(expr: str) -> str:
    return (
        "trim(both ' ' from regexp_replace(lower(coalesce("
        + expr
        + ", '')), '[^0-9a-z]+', ' ', 'g'))"
    )


def _padded_payroll_sql(expr: str) -> str:
    return f"(' ' || {normalized_payroll_sql(expr)} || ' ')"


def text_marks_payroll_sql(expr: str) -> str:
    padded = _padded_payroll_sql(expr)
    return (
        f"({padded} LIKE '% paycheck %'"
        f" OR {padded} LIKE '% payroll %'"
        f" OR {padded} LIKE '% salary %'"
        f" OR {padded} LIKE '% direct deposit %')"
    )


def text_marks_transfer_sql(expr: str) -> str:
    padded = _padded_payroll_sql(expr)
    clauses = [f"{padded} LIKE '% {token} %'" for token in _TRANSFER_TOKENS]
    return "(" + " OR ".join(clauses) + ")"


def text_marks_non_payroll_sql(expr: str) -> str:
    padded = _padded_payroll_sql(expr)
    clauses = [f"{padded} LIKE '% {token} %'" for token in _NON_PAYROLL_TOKENS]
    clauses.extend(f"{padded} LIKE '% {phrase} %'" for phrase in _NON_PAYROLL_PHRASES)
    return "(" + " OR ".join(clauses) + ")"


def specific_payroll_category_sql(expr: str) -> str:
    folded = folded_label_sql(expr)
    return f"({folded} IN ('paycheck', 'payroll') OR {text_marks_payroll_sql(expr)})"


def category_marks_payroll_sql(expr: str) -> str:
    folded = folded_label_sql(expr)
    return (
        f"({folded} IN ('income', 'paycheck', 'payroll')"
        f" OR {text_marks_payroll_sql(expr)})"
    )


def salary_or_direct_deposit_sql(expr: str) -> str:
    padded = _padded_payroll_sql(expr)
    return f"({padded} LIKE '% salary %' OR {padded} LIKE '% direct deposit %')"
