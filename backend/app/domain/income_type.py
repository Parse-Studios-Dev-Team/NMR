"""What kind of money a scheduled inflow is.

Only payroll and bonus start a pay period. A transfer, a shared bill, and
other money in still raise the balance. Outflows have no income type.
"""

from __future__ import annotations

from decimal import Decimal

from app.domain.payroll_marks import (
    category_marks_payroll,
    folded_label,
    is_paycheck_mark,
    specific_payroll_category,
    text_marks_non_payroll,
    text_marks_payroll,
    text_marks_transfer,
)

INCOME_TYPES = frozenset({"payroll", "bonus", "shared_bill", "transfer", "other"})
PAYDAY_TYPES = frozenset({"payroll", "bonus"})


def classify_income_type(
    *,
    amount: object,
    payee: object = None,
    category: object = None,
    transfer_account_id: object = None,
    income_type: object = None,
    memo: object = None,
) -> str | None:
    """Backfill order: outflow, explicit override, transfer, explicit payroll, non-payroll exclusion, Income category, bonus, other.

    Non-payroll inflows (roommate/housemate rent splits, reimbursements, refunds,
    transfers) never classify as payroll even when filed under generic Income.
    """
    if amount is None or Decimal(str(amount)) <= 0:
        return None
    if income_type in INCOME_TYPES:
        return str(income_type)
    folded_payee = folded_label(payee)
    folded_category = folded_label(category)
    if (
        transfer_account_id
        or folded_category == "transfer"
        or text_marks_transfer(payee)
        or text_marks_transfer(category)
    ):
        return "transfer"
    if specific_payroll_category(category) or text_marks_payroll(payee):
        return "payroll"
    if text_marks_non_payroll(payee) or text_marks_non_payroll(category) or text_marks_non_payroll(memo):
        return "other"
    if category_marks_payroll(category):
        return "payroll"
    if "bonus" in folded_payee:
        return "bonus"
    return "other"


def counts_as_payday(
    income_type: object,
    category_names: list[str] | None,
    payee: object,
    memo: object = None,
) -> bool:
    """Read the stored type first. Null falls back to the category, payee, and memo marks."""
    memo_text = None if memo is None else str(memo)
    payee_text = None if payee is None else str(payee)
    if text_marks_non_payroll(memo_text) or text_marks_non_payroll(payee_text):
        return False
    for name in category_names or []:
        if folded_label(name) == "transfer" or text_marks_transfer(name) or text_marks_non_payroll(name):
            return False
    if income_type in PAYDAY_TYPES:
        return True
    if income_type in INCOME_TYPES:
        return False
    if text_marks_transfer(payee_text) or text_marks_transfer(memo_text):
        return False
    return is_paycheck_mark(category_names, payee_text, memo_text)
