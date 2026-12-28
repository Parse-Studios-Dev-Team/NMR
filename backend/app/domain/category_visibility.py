"""Whether one account may be tagged with a category.

This lives apart from categories.py so the louis grant can call it without
importing the ledger stack.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection

_CATEGORY_USES = """
    WITH uses AS (
        SELECT s.category_id, e.account_id
        FROM ledger_splits s
        INNER JOIN ledger_entries e ON e.id = s.entry_id
        UNION
        SELECT be.category_id, m.account_id
        FROM budget_envelopes be
        INNER JOIN budget_months m ON m.id = be.budget_month_id
        UNION
        SELECT bi.category_id, m.account_id
        FROM budget_envelope_imprints bi
        INNER JOIN budget_months m ON m.id = bi.budget_month_id
        UNION
        SELECT ba.category_id, m.account_id
        FROM budget_envelope_adjustments ba
        INNER JOIN budget_months m ON m.id = ba.budget_month_id
        UNION
        SELECT bh.category_id, bh.account_id
        FROM budget_envelope_assignment_history bh
        UNION
        SELECT s.category_id, s.account_id
        FROM scheduled s
        WHERE s.category_id IS NOT NULL AND s.account_id IS NOT NULL
    )
"""


def category_assignable(
    db: Connection,
    account_id: int,
    *,
    category_id: int | None = None,
    name: str | None = None,
) -> bool:
    """True when this account may be tagged with the category.

    Unused, non-archived categories stay in the picker. A category used only
    on another account, a missing id, and an archived category are the same
    refusal. A name that does not exist yet may be created. This does not
    return the category name.
    """
    if category_id is not None:
        if type(category_id) is not int or category_id <= 0:
            return False
        row = db.execute(
            text(
                _CATEGORY_USES
                + """
                SELECT c.id
                FROM categories c
                WHERE c.id = :category_id
                  AND c.archived = false
                  AND (
                    NOT EXISTS (SELECT 1 FROM uses u WHERE u.category_id = c.id)
                    OR EXISTS (
                        SELECT 1 FROM uses u
                        WHERE u.category_id = c.id AND u.account_id = :account_id
                    )
                  )
                """
            ),
            {"category_id": category_id, "account_id": account_id},
        ).fetchone()
        return row is not None
    cleaned = str(name or "").strip()
    if not cleaned:
        return False
    existing = db.execute(
        text("SELECT id, archived FROM categories WHERE name = :name"),
        {"name": cleaned},
    ).fetchone()
    if existing is None:
        return True
    if bool(existing[1]):
        return False
    return category_assignable(db, account_id, category_id=int(existing[0]))
