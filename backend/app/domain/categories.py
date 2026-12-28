"""Categories. Merge reassigns splits, envelopes, and scheduled rows.

Deterministic category suggestions (rules, then same-account payee history)
live here so HTTP suggest can answer when the RAG generator is off.
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.category_rules import (
    _load_rules,
    amount_in_window,
    direction_matches,
    text_matches,
)
from app.domain.ledger import _as_decimal, _get_or_create_category
from app.utils.account_access import household_account_predicate, require_owned_account

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_INCOME_TOKENS = frozenset({"sales", "income", "revenue", "paycheck", "payroll"})
_CHARGEBACK = re.compile(r"charge\s*-?\s*backs?\b", re.IGNORECASE)
_NO_MATCH_REASON = "No category rule or same-account payee history applies."
_DIRECTION_REASON = (
    "No direction-safe category applies. An outflow is never an income category "
    "such as Sales, and a chargeback is never Sales."
)


def list_categories(db: Connection, user_id: int) -> list[dict[str, Any]]:
    """Categories the caller may see.

    Unused categories stay in the household picker. A category used only by
    accounts outside the caller's user_accounts grants is omitted. A name that
    also appears on an account the caller owns stays visible; this list does
    not include which hidden account used it.
    """
    rows = db.execute(
        text(
            """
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
            SELECT c.id, c.name
            FROM categories c
            WHERE c.archived = false
              AND (
                NOT EXISTS (SELECT 1 FROM uses u WHERE u.category_id = c.id)
                OR EXISTS (
                    SELECT 1
                    FROM uses u
                    INNER JOIN user_accounts ua
                      ON ua.account_id = u.account_id AND ua.user_id = :user_id
                    WHERE u.category_id = c.id
                )
              )
            ORDER BY c.name
            """
        ),
        {"user_id": user_id},
    ).mappings().all()
    return [{"id": row["id"], "name": row["name"]} for row in rows]


def _category_by_name(db: Connection, name: str) -> Any:
    return db.execute(
        text("SELECT id, name FROM categories WHERE name = :name"),
        {"name": name},
    ).mappings().fetchone()


def merge_categories(db: Connection, source_name: str, target_name: str) -> dict[str, Any]:
    source_name = source_name.strip()
    target_name = target_name.strip()
    if not source_name or not target_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="source and target are required")
    if source_name == target_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="source and target must differ")
    source = _category_by_name(db, source_name)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source category not found")
    target_id = _get_or_create_category(db, target_name)
    if target_id == source["id"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="source and target must differ")

    db.execute(
        text("UPDATE ledger_splits SET category_id = :target WHERE category_id = :source"),
        {"target": target_id, "source": source["id"]},
    )
    db.execute(
        text("UPDATE scheduled SET category_id = :target WHERE category_id = :source"),
        {"target": target_id, "source": source["id"]},
    )
    db.execute(
        text("UPDATE category_rules SET category_id = :target WHERE category_id = :source"),
        {"target": target_id, "source": source["id"]},
    )
    source_envelopes = db.execute(
        text(
            """
            SELECT id, budget_month_id, assigned
            FROM budget_envelopes
            WHERE category_id = :source
            """
        ),
        {"source": source["id"]},
    ).mappings().all()
    for envelope in source_envelopes:
        existing = db.execute(
            text(
                """
                SELECT id, assigned
                FROM budget_envelopes
                WHERE budget_month_id = :month_id AND category_id = :target
                """
            ),
            {"month_id": envelope["budget_month_id"], "target": target_id},
        ).mappings().fetchone()
        if existing:
            db.execute(
                text("UPDATE budget_envelopes SET assigned = :assigned WHERE id = :id"),
                {
                    "assigned": _as_decimal(existing["assigned"]) + _as_decimal(envelope["assigned"]),
                    "id": existing["id"],
                },
            )
            db.execute(
                text("DELETE FROM budget_envelopes WHERE id = :id"),
                {"id": envelope["id"]},
            )
        else:
            db.execute(
                text("UPDATE budget_envelopes SET category_id = :target WHERE id = :id"),
                {"target": target_id, "id": envelope["id"]},
            )
    source_imprints = db.execute(
        text(
            """
            SELECT budget_month_id, imprint
            FROM budget_envelope_imprints
            WHERE category_id = :source
            """
        ),
        {"source": source["id"]},
    ).mappings().all()
    for imprint in source_imprints:
        existing = db.execute(
            text(
                """
                SELECT imprint
                FROM budget_envelope_imprints
                WHERE budget_month_id = :month_id AND category_id = :target
                """
            ),
            {"month_id": imprint["budget_month_id"], "target": target_id},
        ).scalar_one_or_none()
        if existing is not None:
            db.execute(
                text(
                    """
                    UPDATE budget_envelope_imprints
                    SET imprint = :imprint
                    WHERE budget_month_id = :month_id AND category_id = :target
                    """
                ),
                {
                    "imprint": _as_decimal(existing) + _as_decimal(imprint["imprint"]),
                    "month_id": imprint["budget_month_id"],
                    "target": target_id,
                },
            )
            db.execute(
                text(
                    """
                    DELETE FROM budget_envelope_imprints
                    WHERE budget_month_id = :month_id AND category_id = :source
                    """
                ),
                {"month_id": imprint["budget_month_id"], "source": source["id"]},
            )
        else:
            db.execute(
                text(
                    """
                    UPDATE budget_envelope_imprints
                    SET category_id = :target
                    WHERE budget_month_id = :month_id AND category_id = :source
                    """
                ),
                {
                    "target": target_id,
                    "month_id": imprint["budget_month_id"],
                    "source": source["id"],
                },
            )
    db.execute(
        text(
            """
            UPDATE budget_envelope_adjustments
            SET category_id = :target
            WHERE category_id = :source
            """
        ),
        {"target": target_id, "source": source["id"]},
    )
    db.execute(
        text(
            """
            UPDATE budget_envelope_assignment_history
            SET category_id = :target
            WHERE category_id = :source
            """
        ),
        {"target": target_id, "source": source["id"]},
    )
    db.execute(text("DELETE FROM categories WHERE id = :id"), {"id": source["id"]})
    return {"source": source_name, "target": target_name, "merged": True}


def normalize_payee(payee: str | None) -> str:
    """Case and punctuation folded; standalone store numbers dropped."""
    tokens = [
        token
        for token in _NON_ALNUM.sub(" ", (payee or "").casefold()).split()
        if token and not token.isdigit()
    ]
    return " ".join(tokens)


def is_income_category(name: str | None) -> bool:
    tokens = set(re.findall(r"[a-z0-9]+", (name or "").casefold()))
    return bool(tokens & _INCOME_TOKENS)


def payee_is_chargeback(payee: str | None) -> bool:
    return _CHARGEBACK.search(payee or "") is not None


def category_fits_direction(category: str, payee: str, amount: Decimal) -> bool:
    """Outflows are never income (Sales included). A chargeback is never Sales."""
    if payee_is_chargeback(payee) and category.strip().casefold() == "sales":
        return False
    if amount < 0 and is_income_category(category):
        return False
    return True


def _suggestion_payload(
    category: str | None,
    why: str,
    rag_path: str,
    citation_ids: list[int],
) -> dict[str, Any]:
    return {
        "ok": category is not None,
        "suggestion": category,
        "category": category,
        "why": why,
        "reason": why,
        "citation_ids": citation_ids,
        "model_available": False,
        "rag_path": rag_path,
        "evidence": [],
        "wrote": False,
    }


def _decimal_or_none(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    return _as_decimal(value)


def _matching_rules(
    db: Connection,
    user_id: int,
    payee: str,
    amount: Decimal,
    account_id: int | None,
) -> list[dict[str, Any]]:
    rules = _load_rules(
        db,
        user_id,
        enabled_only=True,
        account_id=account_id,
        applicable_only=True,
    )
    ordered = sorted(rules, key=lambda rule: (-int(rule.get("priority") or 0), int(rule["id"])))
    matched: list[dict[str, Any]] = []
    for rule in ordered:
        amount_min = _decimal_or_none(rule.get("amount_min"))
        amount_max = _decimal_or_none(rule.get("amount_max"))
        if (
            text_matches(rule["match_type"], rule["match_text"], payee)
            and amount_in_window(amount, amount_min, amount_max)
            and direction_matches(rule.get("direction"), amount)
        ):
            matched.append(rule)
    return matched


def _history_rows(
    db: Connection,
    user_id: int,
    account_id: int | None,
    amount: Decimal,
) -> list[Any]:
    account_clause = ""
    params: dict[str, Any] = {"user_id": user_id, "amount": amount}
    if account_id is not None:
        account_clause = "AND e.account_id = :account_id"
        params["account_id"] = account_id
    fragment, extra = household_account_predicate("e.account_id")
    household_clause = ""
    if fragment != "true":
        household_clause = f"AND {fragment}"
        params.update(extra)
    return list(
        db.execute(
            text(
                f"""
                SELECT e.id, e.payee, MIN(c.name) AS category
                FROM ledger_entries e
                INNER JOIN user_accounts ua
                    ON ua.account_id = e.account_id AND ua.user_id = :user_id
                INNER JOIN ledger_splits s ON s.entry_id = e.id
                INNER JOIN categories c ON c.id = s.category_id
                WHERE e.amount <> 0
                  AND SIGN(e.amount) = SIGN(CAST(:amount AS numeric))
                  {account_clause}
                  {household_clause}
                GROUP BY e.id, e.payee
                HAVING COUNT(DISTINCT s.category_id) = 1
                """
            ),
            params,
        ).mappings().all()
    )


def _vote_category(rows: list[Any]) -> tuple[str, list[int]]:
    counts: Counter[str] = Counter()
    newest: dict[str, int] = {}
    ids: dict[str, list[int]] = {}
    for row in rows:
        category = str(row["category"])
        entry_id = int(row["id"])
        counts[category] += 1
        newest[category] = max(newest.get(category, 0), entry_id)
        ids.setdefault(category, []).append(entry_id)
    category = max(counts, key=lambda name: (counts[name], newest[name], name))
    return category, ids[category][:3]


def _payee_history(
    rows: list[Any],
    payee: str,
    amount: Decimal,
) -> tuple[str | None, list[int], str, bool]:
    exact_key = (payee or "").strip().casefold()
    norm_key = normalize_payee(payee)
    exact: list[Any] = []
    normalized: list[Any] = []
    rejected = False
    for row in rows:
        row_payee = str(row["payee"] or "")
        is_exact = bool(exact_key) and row_payee.strip().casefold() == exact_key
        is_normalized = bool(norm_key) and normalize_payee(row_payee) == norm_key
        if not is_exact and not is_normalized:
            continue
        category = str(row["category"])
        if not category_fits_direction(category, payee, amount):
            rejected = True
            continue
        if is_exact:
            exact.append(row)
        else:
            normalized.append(row)
    pool = exact or normalized
    if not pool:
        return None, [], "", rejected
    category, citation_ids = _vote_category(pool)
    source = "exact" if exact else "normalized"
    return category, citation_ids, source, rejected


def deterministic_category_suggestion(
    db: Connection,
    user_id: int,
    account_id: int | None,
    payee: str,
    amount: Decimal,
) -> dict[str, Any]:
    """Rules for this user, then exact or normalized payee history on the account.

    Read-only. An outflow is never given an income category, and a chargeback
    is never Sales. When nothing applies the suggestion is null and `why` says so.
    """
    if account_id is not None:
        require_owned_account(db, user_id, int(account_id))
    rejected = False
    for rule in _matching_rules(db, user_id, payee or "", amount, account_id):
        category = str(rule["category"])
        if not category_fits_direction(category, payee or "", amount):
            rejected = True
            continue
        scope = "this account" if account_id is not None else "your accounts"
        why = f"Category rule for '{rule['match_text']}' on {scope} suggests {category}."
        return _suggestion_payload(category, why, "rule", [])

    category, citation_ids, source, history_rejected = _payee_history(
        _history_rows(db, user_id, account_id, amount),
        payee or "",
        amount,
    )
    if category is not None:
        label = "Exact" if source == "exact" else "Normalized"
        scope = "this account" if account_id is not None else "your accounts"
        why = f"{label} payee history on {scope} suggests {category}."
        return _suggestion_payload(category, why, "payee_history", citation_ids)
    reason = _DIRECTION_REASON if rejected or history_rejected else _NO_MATCH_REASON
    return _suggestion_payload(None, reason, "no_evidence", [])
