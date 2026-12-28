"""Month package for the outside accountant.

Wraps the signed export (`build_signed_export`) and adds the blocks a CPA
asks for. Category totals come from `read_month_summary` (signed net).
1099 candidates are summed from ledger rows for the year to date. They are
not read out of the export.

NMR does not email this package. `queue_month_package` inserts one outbox
row with status `queued`. A human or ops step delivers it.
"""

from __future__ import annotations

import json
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.activity_read import read_month_summary
from app.domain.balance import snapshot
from app.domain.budget_math import category_signed_net
from app.domain.export import build_signed_export
from app.domain.statements import get_reconciliation
from app.utils.account_access import require_owned_account

_CENTS = Decimal("0.01")
_ZERO = Decimal("0.00")
THRESHOLD_1099 = Decimal("600.00")
REFUND_CATEGORY = "refunds & chargebacks"
OWNER_DRAW_CATEGORIES = frozenset(
    {
        "owner draw",
        "owner draws",
        "owners draw",
        "owner's draw",
        "owner draw / personal",
    }
)
EXCLUDED_1099_CATEGORIES = frozenset(
    {
        "payroll",
        "sales tax",
        "rent",
        "transfer",
        "merchant fees",
        "refunds & chargebacks",
        "sales",
        "cost of goods sold",
        "utilities",
    }
)
CONTRACT_LABOR_CATEGORY = "contract labor (1099)"
CARD_PROCESSORS = frozenset(
    {"stripe", "square", "paypal", "clover", "shopify", "toast", "braintree", "adyen"}
)
QUESTION_TYPES = ("1099_vendors", "refunds_net", "owner_draws")
QUEUED_NOTE = (
    "NMR does not email anyone. This delivery is queued for a human or ops step."
)


def _money(value: object) -> Decimal:
    return Decimal(str(value)).quantize(_CENTS)


def _money_str(value: object) -> str:
    return str(_money(value))


def month_bounds(month: str) -> tuple[date, date]:
    if len(month) != 7 or month[4] != "-":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="month must be YYYY-MM")
    try:
        start = date.fromisoformat(f"{month}-01")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="month must be YYYY-MM"
        ) from exc
    last = monthrange(start.year, start.month)[1]
    return start, date(start.year, start.month, last)


def _normalize_payee(payee: str) -> str:
    return " ".join(payee.upper().split())


def _payee_tokens(payee: str) -> set[str]:
    cleaned = payee.lower().replace("*", " ").replace("-", " ")
    return set(cleaned.split())


def _is_card_processor(payee: str) -> bool:
    return bool(_payee_tokens(payee) & CARD_PROCESSORS)


def _is_transfer(payee: str, categories: list[str], linked: bool) -> bool:
    if linked:
        return True
    if any(name.strip().lower() == "transfer" for name in categories):
        return True
    return "transfer" in _payee_tokens(payee)


def _is_owner_draw_category(name: str) -> bool:
    lowered = name.strip().lower()
    if lowered in OWNER_DRAW_CATEGORIES:
        return True
    return lowered.startswith("owner draw") or lowered.startswith("owners draw") or lowered.startswith("owner's draw")


def _is_owner_draw(categories: list[str]) -> bool:
    return any(_is_owner_draw_category(name) for name in categories)


def _category_selected(lowered: str, names: frozenset[str]) -> bool:
    if lowered in names:
        return True
    if any(_is_owner_draw_category(name) for name in names):
        return _is_owner_draw_category(lowered)
    return False


def _qualifies_1099(row: dict[str, Any]) -> bool:
    """Contract labor, or a Zelle/check payment that is not payroll, rent, or tax."""
    if _is_card_processor(row["payee"]) or _is_transfer(row["payee"], row["categories"], row["linked"]):
        return False
    categories = [name.strip().lower() for name in row["categories"]]
    if _is_owner_draw(row["categories"]):
        return False
    if any(name in EXCLUDED_1099_CATEGORIES for name in categories):
        return False
    payee = (row["payee"] or "").upper()
    if "PAYROLL" in payee or "SALES TAX" in payee:
        return False
    if CONTRACT_LABOR_CATEGORY in categories:
        return True
    return "ZELLE TO" in payee or payee.startswith("CHECK")


def _validate_contact(name: str, email: str) -> tuple[str, str]:
    cleaned_name = name.strip()
    cleaned_email = email.strip()
    if not cleaned_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="name is required")
    if " " in cleaned_email or cleaned_email.count("@") != 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="email is not valid")
    local, domain = cleaned_email.split("@", 1)
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="email is not valid")
    return cleaned_name, cleaned_email


def _row(
    entry_id: int,
    amount: object,
    occurred_on: date,
    posted_on: date | None,
    payee: str | None,
    category: str | None,
) -> dict[str, Any]:
    return {
        "id": entry_id,
        "occurred_on": occurred_on.isoformat(),
        "posted_on": posted_on.isoformat() if posted_on else None,
        "payee": payee or "",
        "amount": _money_str(amount),
        "category": category,
    }


def upsert_accountant_contact(
    db: Connection, user_id: int, account_id: int, name: str, email: str
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    cleaned_name, cleaned_email = _validate_contact(name, email)
    row = db.execute(
        text(
            """
            INSERT INTO accountant_contacts (account_id, name, email)
            VALUES (:account_id, :name, :email)
            ON CONFLICT (account_id) DO UPDATE
            SET name = EXCLUDED.name,
                email = EXCLUDED.email,
                updated_at = now()
            RETURNING account_id, name, email
            """
        ),
        {"account_id": account_id, "name": cleaned_name, "email": cleaned_email},
    ).mappings().one()
    return {
        "account_id": int(row["account_id"]),
        "name": row["name"],
        "email": row["email"],
    }


def get_accountant_contact(db: Connection, user_id: int, account_id: int) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    row = db.execute(
        text(
            """
            SELECT account_id, name, email
            FROM accountant_contacts
            WHERE account_id = :account_id
            """
        ),
        {"account_id": account_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accountant contact not found")
    return {
        "account_id": int(row["account_id"]),
        "name": row["name"],
        "email": row["email"],
    }


def _require_contact(db: Connection, user_id: int, account_id: int) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    row = db.execute(
        text(
            """
            SELECT account_id, name, email
            FROM accountant_contacts
            WHERE account_id = :account_id
            """
        ),
        {"account_id": account_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No accountant contact is on file for this account. NMR does not email anyone.",
        )
    return {
        "account_id": int(row["account_id"]),
        "name": row["name"],
        "email": row["email"],
    }


def _income_by_category(
    db: Connection, account_id: int, start: date, end: date
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT category, SUM(amount) AS amount
            FROM (
                SELECT e.amount,
                       (
                           SELECT c.name
                           FROM ledger_splits s
                           INNER JOIN categories c ON c.id = s.category_id
                           WHERE s.entry_id = e.id
                           ORDER BY s.id
                           LIMIT 1
                       ) AS category
                FROM ledger_entries e
                WHERE e.account_id = :account_id
                  AND e.status = 'cleared'
                  AND e.amount > 0
                  AND e.linked_entry_id IS NULL
                  AND e.occurred_on >= :start
                  AND e.occurred_on <= :end
            ) lines
            GROUP BY category
            ORDER BY category NULLS LAST
            """
        ),
        {"account_id": account_id, "start": start, "end": end},
    ).mappings().all()
    return [
        {"category": row["category"], "amount": _money_str(row["amount"])}
        for row in rows
        if _money(row["amount"]) != _ZERO
    ]


def _expense_by_category(summary: dict[str, Any]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for row in summary["spend_by_category"]:
        spent = _money(row["spent"] or 0)
        returned = _money(row["returned"] or 0)
        planned = _money(row["planned"] or 0)
        if spent == _ZERO and returned > _ZERO and planned == _ZERO:
            continue
        lines.append(
            {
                "category": row["category"],
                "amount": _money_str(category_signed_net(spent, returned)),
                "spent": _money_str(spent),
                "returned": _money_str(returned),
            }
        )
    return lines


def _bank_tie_out(
    db: Connection, user_id: int, account_id: int, month_end: date
) -> dict[str, Any]:
    snap = snapshot(db, account_id, month_end)
    books = _money(snap.available)
    statement = db.execute(
        text(
            """
            SELECT period_end, ending_balance
            FROM statements
            WHERE account_id = :account_id AND period_end = :period_end
            """
        ),
        {"account_id": account_id, "period_end": month_end},
    ).mappings().fetchone()
    if statement is None:
        return {
            "books": _money_str(books),
            "statement_period_end": snap.period_end.isoformat() if snap.period_end else None,
            "statement_ending_balance": None if snap.period_end is None else _money_str(snap.ending_balance),
            "period_end": month_end.isoformat(),
            "gap": None,
            "ties": False,
        }
    ending = _money(statement["ending_balance"])
    reconciliation = get_reconciliation(db, user_id, account_id, month_end)
    gap = _money(reconciliation["gap"])
    return {
        "books": _money_str(books),
        "statement_period_end": statement["period_end"].isoformat(),
        "statement_ending_balance": _money_str(ending),
        "period_end": month_end.isoformat(),
        "gap": _money_str(gap),
        "ties": gap == _ZERO and books == ending,
    }


def _category_rows(
    db: Connection,
    account_id: int,
    start: date,
    end: date,
    names: frozenset[str] | None,
    exact: str | None,
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT e.id, e.amount, e.occurred_on, e.posted_on, e.payee, e.linked_entry_id,
                   c.name AS category
            FROM ledger_entries e
            INNER JOIN ledger_splits s ON s.entry_id = e.id
            INNER JOIN categories c ON c.id = s.category_id
            WHERE e.account_id = :account_id
              AND e.status = 'cleared'
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
            ORDER BY e.occurred_on, e.id, s.id
            """
        ),
        {"account_id": account_id, "start": start, "end": end},
    ).mappings().all()
    seen: set[int] = set()
    matched: list[dict[str, Any]] = []
    for row in rows:
        category_name = str(row["category"])
        lowered = category_name.strip().lower()
        if exact is not None and lowered != exact:
            continue
        if names is not None and not _category_selected(lowered, names):
            continue
        entry_id = int(row["id"])
        if entry_id in seen:
            continue
        seen.add(entry_id)
        matched.append(
            _row(
                entry_id,
                row["amount"],
                row["occurred_on"],
                row["posted_on"],
                row["payee"],
                category_name,
            )
        )
    return matched


def _net_block(rows: list[dict[str, Any]]) -> dict[str, Any]:
    spent = _ZERO
    returned = _ZERO
    for row in rows:
        amount = _money(row["amount"])
        if amount < _ZERO:
            spent += -amount
        elif amount > _ZERO:
            returned += amount
    net = category_signed_net(spent, returned)
    return {
        "spent": _money_str(spent),
        "returned": _money_str(returned),
        "net": _money_str(net),
        "total": _money_str(net),
        "rows": rows,
    }


def _refunds(db: Connection, account_id: int, start: date, end: date) -> dict[str, Any]:
    return _net_block(_category_rows(db, account_id, start, end, None, REFUND_CATEGORY))


def _owner_draws(db: Connection, account_id: int, start: date, end: date) -> dict[str, Any]:
    block = _net_block(_category_rows(db, account_id, start, end, OWNER_DRAW_CATEGORIES, None))
    return {"total": block["total"], "rows": block["rows"]}


def _uncategorized(
    db: Connection, account_id: int, start: date, end: date
) -> dict[str, Any]:
    rows = db.execute(
        text(
            """
            SELECT e.id, e.amount, e.occurred_on, e.posted_on, e.payee
            FROM ledger_entries e
            WHERE e.account_id = :account_id
              AND e.status IN ('cleared', 'planned')
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              AND NOT EXISTS (
                  SELECT 1 FROM ledger_splits s WHERE s.entry_id = e.id
              )
            ORDER BY e.occurred_on, e.id
            """
        ),
        {"account_id": account_id, "start": start, "end": end},
    ).mappings().all()
    serialized = [
        _row(int(row["id"]), row["amount"], row["occurred_on"], row["posted_on"], row["payee"], None)
        for row in rows
    ]
    return {"count": len(serialized), "rows": serialized}


def _ledger_rows_through(
    db: Connection, account_id: int, start: date, end: date
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT e.id, e.amount, e.occurred_on, e.posted_on, e.payee, e.linked_entry_id,
                   COALESCE(
                       ARRAY(
                           SELECT c.name
                           FROM ledger_splits s
                           INNER JOIN categories c ON c.id = s.category_id
                           WHERE s.entry_id = e.id
                           ORDER BY s.id
                       ),
                       ARRAY[]::varchar[]
                   ) AS categories
            FROM ledger_entries e
            WHERE e.account_id = :account_id
              AND e.status = 'cleared'
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
            ORDER BY e.occurred_on, e.id
            """
        ),
        {"account_id": account_id, "start": start, "end": end},
    ).mappings().all()
    loaded: list[dict[str, Any]] = []
    for row in rows:
        categories = [str(name) for name in (row["categories"] or [])]
        loaded.append(
            {
                "id": int(row["id"]),
                "amount": _money(row["amount"]),
                "occurred_on": row["occurred_on"],
                "posted_on": row["posted_on"],
                "payee": row["payee"] or "",
                "linked": row["linked_entry_id"] is not None,
                "categories": categories,
            }
        )
    return loaded


def candidates_1099(
    db: Connection, account_id: int, period_end: date
) -> dict[str, Any]:
    """Payees paid at least $600 year to date, from ledger rows.

    Excludes card processors, transfers, and owner draws. This does not read
    the signed export.
    """
    year_start = date(period_end.year, 1, 1)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in _ledger_rows_through(db, account_id, year_start, period_end):
        if not row["payee"] or not _qualifies_1099(row):
            continue
        key = _normalize_payee(row["payee"])
        grouped.setdefault(key, []).append(row)
    vendors: list[dict[str, Any]] = []
    for payee, entries in grouped.items():
        paid = sum((-entry["amount"] for entry in entries), _ZERO)
        if paid < THRESHOLD_1099:
            continue
        category = next((name for entry in entries for name in entry["categories"]), None)
        vendors.append(
            {
                "payee": payee,
                "paid": _money_str(paid),
                "rows": [
                    _row(
                        entry["id"],
                        entry["amount"],
                        entry["occurred_on"],
                        entry["posted_on"],
                        payee,
                        entry["categories"][0] if entry["categories"] else category,
                    )
                    for entry in entries
                ],
            }
        )
    vendors.sort(key=lambda vendor: (-_money(vendor["paid"]), vendor["payee"]))
    return {
        "year": period_end.year,
        "through": period_end.isoformat(),
        "threshold": _money_str(THRESHOLD_1099),
        "vendors": vendors,
    }


def build_month_package(
    db: Connection, current_user: dict[str, Any], account_id: int, month: str
) -> dict[str, Any]:
    start, end = month_bounds(month)
    require_owned_account(db, current_user["id"], account_id)
    signed = build_signed_export(
        db,
        current_user,
        [account_id],
        end,
        date_from=start,
        date_to=end,
    )
    summary = read_month_summary(db, current_user["id"], account_id, month)
    refunds = _refunds(db, account_id, start, end)
    draws = _owner_draws(db, account_id, start, end)
    return {
        "schema": "nmr.month_package.v1",
        "account_id": account_id,
        "month": start.strftime("%Y-%m"),
        "signed_export": signed,
        "income_by_category": _income_by_category(db, account_id, start, end),
        "expense_by_category": _expense_by_category(summary),
        "bank_tie_out": _bank_tie_out(db, current_user["id"], account_id, end),
        "refunds_and_chargebacks": {
            "spent": refunds["spent"],
            "returned": refunds["returned"],
            "net": refunds["net"],
            "rows": refunds["rows"],
        },
        "owner_draws": draws,
        "uncategorized": _uncategorized(db, account_id, start, end),
        "candidates_1099": candidates_1099(db, account_id, end),
    }


def answer_cpa_followup(
    db: Connection,
    user_id: int,
    account_id: int,
    question_type: str,
    period: str,
) -> dict[str, Any]:
    start, end = month_bounds(period)
    require_owned_account(db, user_id, account_id)
    base = {
        "account_id": account_id,
        "question_type": question_type,
        "period": start.strftime("%Y-%m"),
    }
    if question_type == "1099_vendors":
        report = candidates_1099(db, account_id, end)
        rows: list[dict[str, Any]] = []
        for vendor in report["vendors"]:
            rows.extend(vendor["rows"])
        total = sum((_money(vendor["paid"]) for vendor in report["vendors"]), _ZERO)
        return {**base, "total": _money_str(total), "vendors": report["vendors"], "rows": rows}
    if question_type == "refunds_net":
        refunds = _refunds(db, account_id, start, end)
        return {
            **base,
            "total": refunds["total"],
            "spent": refunds["spent"],
            "returned": refunds["returned"],
            "net": refunds["net"],
            "rows": refunds["rows"],
        }
    if question_type == "owner_draws":
        draws = _owner_draws(db, account_id, start, end)
        return {**base, "total": draws["total"], "rows": draws["rows"]}
    allowed = ", ".join(QUESTION_TYPES)
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"question_type must be one of: {allowed}",
    )


def queue_month_package(
    db: Connection, current_user: dict[str, Any], account_id: int, month: str
) -> dict[str, Any]:
    """Record one queued delivery. Does not email and does not open a network send."""
    contact = _require_contact(db, current_user["id"], account_id)
    package = build_month_package(db, current_user, account_id, month)
    row = db.execute(
        text(
            """
            INSERT INTO accountant_outbox (
                account_id, month, recipient_name, recipient_email, status, package, created_by
            )
            VALUES (
                :account_id, :month, :recipient_name, :recipient_email, 'queued',
                CAST(:package AS jsonb), :created_by
            )
            RETURNING id, status
            """
        ),
        {
            "account_id": account_id,
            "month": package["month"],
            "recipient_name": contact["name"],
            "recipient_email": contact["email"],
            "package": json.dumps(package),
            "created_by": int(current_user["id"]),
        },
    ).mappings().one()
    return {
        "id": int(row["id"]),
        "account_id": account_id,
        "month": package["month"],
        "recipient_name": contact["name"],
        "recipient_email": contact["email"],
        "status": row["status"],
        "emailed": False,
        "note": QUEUED_NOTE,
    }
