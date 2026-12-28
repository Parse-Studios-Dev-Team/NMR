"""Category rules: pure resolver plus user-scoped CRUD. Apply only when a row has no splits."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.domain.ledger import _as_decimal, _get_or_create_category, _replace_splits, _write_audit
from app.domain.tracing import batch_span
from app.utils.account_access import household_account_predicate, require_owned_account

APPLY_SCOPES = frozenset({"uncategorized", "all"})


def text_matches(match_type: str, match_text: str, description: str) -> bool:
    if not description:
        return False
    haystack = description.lower()
    needle = (match_text or "").lower()
    if not needle:
        return False
    if match_type == "equals":
        return haystack == needle
    if match_type == "starts_with":
        return haystack.startswith(needle)
    return needle in haystack


def amount_in_window(amount: Decimal | None, amount_min: Decimal | None, amount_max: Decimal | None) -> bool:
    if amount_min is None and amount_max is None:
        return True
    if amount is None:
        return False
    magnitude = abs(amount)
    if amount_min is not None and magnitude < amount_min:
        return False
    if amount_max is not None and magnitude >= amount_max:
        return False
    return True


def direction_matches(direction: str | None, amount: Decimal | None) -> bool:
    if not direction or direction == "any":
        return True
    if amount is None or amount == 0:
        return False
    if direction == "credit":
        return amount > 0
    if direction == "debit":
        return amount < 0
    return True


def _explanation(rule: dict[str, Any]) -> str:
    match_text = rule["match_text"]
    category = rule["category"]
    lo, hi = rule["amount_min"], rule["amount_max"]
    if lo is not None and hi is not None:
        phrase = f" between ${float(lo):g} and ${float(hi):g}"
    elif lo is not None:
        phrase = f" over ${float(lo):g}"
    elif hi is not None:
        phrase = f" under ${float(hi):g}"
    else:
        phrase = ""
    direction = rule["direction"]
    direction_phrase = ""
    if direction == "credit":
        direction_phrase = " (money in)"
    elif direction == "debit":
        direction_phrase = " (money out)"
    return f"Categorized as '{category}' based on your rule for '{match_text}'{phrase}{direction_phrase}"


def _sort_key(rule: dict[str, Any]) -> tuple[int, int, int]:
    # Higher priority first. At the same priority, an account rule beats a global one.
    account_specific = 0 if rule.get("account_id") is not None else 1
    return (-int(rule.get("priority") or 0), account_specific, int(rule["id"]))


def resolve_category(
    rules: list[dict[str, Any]],
    description: str,
    amount: Decimal | None = None,
) -> dict[str, Any] | None:
    ordered = sorted(rules, key=_sort_key)
    for rule in ordered:
        if rule.get("enabled") is False:
            continue
        if (
            text_matches(rule["match_type"], rule["match_text"], description)
            and amount_in_window(amount, rule.get("amount_min"), rule.get("amount_max"))
            and direction_matches(rule.get("direction"), amount)
        ):
            return {
                "rule_id": rule["id"],
                "category": rule["category"],
                "category_id": rule.get("category_id"),
                "explanation": _explanation(rule),
            }
    return None


def _serialize_rule(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "match_text": row["match_text"],
        "match_type": row["match_type"],
        "category_id": row["category_id"],
        "category": row["category"],
        "amount_min": None if row["amount_min"] is None else str(_as_decimal(row["amount_min"])),
        "amount_max": None if row["amount_max"] is None else str(_as_decimal(row["amount_max"])),
        "direction": row["direction"],
        "priority": row["priority"],
        "enabled": row["enabled"],
        "account_id": row["account_id"],
        "is_global": bool(row["is_global"]),
    }


def _load_rules(
    db: Connection,
    user_id: int,
    enabled_only: bool = False,
    account_id: int | None = None,
    *,
    applicable_only: bool = False,
) -> list[dict[str, Any]]:
    filters = ["r.user_id = :user_id"]
    params: dict[str, Any] = {"user_id": user_id}
    if enabled_only:
        filters.append("r.enabled = true")
    if applicable_only and account_id is None:
        filters.append("r.is_global = true")
    elif account_id is not None:
        filters.append("(r.account_id = :account_id OR r.is_global = true)")
        params["account_id"] = account_id
    fragment, extra = household_account_predicate("r.account_id")
    if fragment == "false":
        filters.append("r.is_global = true")
    elif fragment != "true":
        filters.append(f"(r.is_global = true OR {fragment})")
        params.update(extra)
    rows = db.execute(
        text(
            f"""
            SELECT r.id, r.match_text, r.match_type, r.category_id, c.name AS category,
                   r.amount_min, r.amount_max, r.direction, r.priority, r.enabled,
                   r.account_id, r.is_global
            FROM category_rules r
            INNER JOIN categories c ON c.id = r.category_id
            WHERE {" AND ".join(filters)}
            ORDER BY r.priority DESC, r.id ASC
            """
        ),
        params,
    ).mappings().all()
    return [
        {
            **dict(row),
            "amount_min": None if row["amount_min"] is None else _as_decimal(row["amount_min"]),
            "amount_max": None if row["amount_max"] is None else _as_decimal(row["amount_max"]),
        }
        for row in rows
    ]


def list_rules(db: Connection, user_id: int, account_id: int | None = None) -> list[dict[str, Any]]:
    if account_id is not None:
        require_owned_account(db, user_id, int(account_id))
    return [
        _serialize_rule(row)
        for row in _load_rules(
            db,
            user_id,
            account_id=account_id,
            applicable_only=account_id is not None,
        )
    ]


def _match_category(
    db: Connection,
    user_id: int,
    payee: str,
    amount: Decimal | None,
    account_id: int | None,
) -> dict[str, Any]:
    hit = resolve_category(
        _load_rules(
            db,
            user_id,
            enabled_only=True,
            account_id=account_id,
            applicable_only=True,
        ),
        payee or "",
        amount,
    )
    if hit is None:
        return {"category": None, "explanation": None, "rule_id": None}
    return hit


def explain_category(
    db: Connection,
    user_id: int,
    payee: str,
    amount: Decimal | None,
    account_id: int | None = None,
) -> dict[str, Any]:
    if account_id is not None:
        require_owned_account(db, user_id, int(account_id))
    return _match_category(db, user_id, payee, amount, account_id)


def apply_category_rules(
    db: Connection,
    user_id: int,
    entry_id: int,
    payee: str,
    amount: Decimal,
    account_id: int,
) -> None:
    hit = _match_category(db, user_id, payee, amount, account_id)
    if not hit.get("category"):
        return
    _replace_splits(
        db,
        entry_id,
        [{"category": hit["category"], "amount": abs(amount)}],
    )
    _write_audit(
        db,
        user_id,
        "categorize_rule",
        entry_id,
        {"rule_id": hit.get("rule_id"), "category_id": hit.get("category_id"), "category": hit["category"]},
    )


def _validate_match(match_type: str, direction: str) -> None:
    if match_type not in {"contains", "equals", "starts_with"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid match_type")
    if direction not in {"any", "credit", "debit"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid direction")


def _rule_scope(db: Connection, user_id: int, payload: dict[str, Any]) -> tuple[int | None, bool]:
    raw_account = payload.get("account_id")
    is_global = bool(payload.get("is_global"))
    if is_global and raw_account is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A global rule cannot set account_id",
        )
    if not is_global and raw_account is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="account_id is required unless is_global is true",
        )
    if is_global:
        return None, True
    account_id = int(raw_account)
    require_owned_account(db, user_id, account_id)
    return account_id, False


def create_rule(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    match_text = (payload.get("match_text") or "").strip()
    if not match_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="match_text is required")
    match_type = payload.get("match_type") or "contains"
    direction = payload.get("direction") or "any"
    _validate_match(match_type, direction)
    category = (payload.get("category") or "").strip()
    if not category:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="category is required")
    account_id, is_global = _rule_scope(db, user_id, payload)
    category_id = _get_or_create_category(db, category)
    row = db.execute(
        text(
            """
            INSERT INTO category_rules (
                user_id, match_text, match_type, category_id,
                amount_min, amount_max, direction, priority, enabled,
                account_id, is_global
            )
            VALUES (
                :user_id, :match_text, :match_type, :category_id,
                :amount_min, :amount_max, :direction, :priority, :enabled,
                :account_id, :is_global
            )
            RETURNING id
            """
        ),
        {
            "user_id": user_id,
            "match_text": match_text,
            "match_type": match_type,
            "category_id": category_id,
            "amount_min": payload.get("amount_min"),
            "amount_max": payload.get("amount_max"),
            "direction": direction,
            "priority": int(payload.get("priority") or 0),
            "enabled": True if payload.get("enabled") is None else bool(payload.get("enabled")),
            "account_id": account_id,
            "is_global": is_global,
        },
    ).mappings().one()
    return next(rule for rule in list_rules(db, user_id) if rule["id"] == row["id"])


def _owned_rule(db: Connection, user_id: int, rule_id: int) -> Any:
    row = db.execute(
        text("SELECT id FROM category_rules WHERE id = :id AND user_id = :user_id"),
        {"id": rule_id, "user_id": user_id},
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")
    return row


def update_rule(db: Connection, user_id: int, rule_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    _owned_rule(db, user_id, rule_id)
    fields: dict[str, Any] = {}
    if "match_text" in payload and payload["match_text"] is not None:
        fields["match_text"] = str(payload["match_text"]).strip()
    if "match_type" in payload and payload["match_type"] is not None:
        _validate_match(payload["match_type"], payload.get("direction") or "any")
        fields["match_type"] = payload["match_type"]
    if "direction" in payload and payload["direction"] is not None:
        _validate_match(payload.get("match_type") or "contains", payload["direction"])
        fields["direction"] = payload["direction"]
    if "category" in payload and payload["category"]:
        fields["category_id"] = _get_or_create_category(db, str(payload["category"]).strip())
    for key in ("amount_min", "amount_max", "priority", "enabled"):
        if key in payload:
            fields[key] = payload[key]
    if fields:
        assignments = ", ".join(f"{key} = :{key}" for key in fields)
        db.execute(
            text(f"UPDATE category_rules SET {assignments} WHERE id = :id AND user_id = :user_id"),
            {**fields, "id": rule_id, "user_id": user_id},
        )
    return next(rule for rule in list_rules(db, user_id) if rule["id"] == rule_id)


def _load_account_entries(db: Connection, account_id: int, *, lock: bool) -> list[dict[str, Any]]:
    lock_sql = " FOR UPDATE" if lock else ""
    rows = db.execute(
        text(
            f"""
            SELECT id, payee, amount
            FROM ledger_entries
            WHERE account_id = :account_id
            ORDER BY id
            {lock_sql}
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    return [dict(row) for row in rows]


def _split_info(db: Connection, entry_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not entry_ids:
        return {}
    rows = db.execute(
        text(
            """
            SELECT s.entry_id,
                   COUNT(*) AS split_count,
                   (ARRAY_AGG(s.category_id ORDER BY s.id))[1] AS category_id
            FROM ledger_splits s
            WHERE s.entry_id IN :ids
            GROUP BY s.entry_id
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": entry_ids},
    ).mappings().all()
    return {
        int(row["entry_id"]): {
            "split_count": int(row["split_count"]),
            "category_id": None if row["category_id"] is None else int(row["category_id"]),
        }
        for row in rows
    }


def _rule_sourced_ids(db: Connection, entry_ids: list[int]) -> set[int]:
    """Rows whose latest categorization was a rule, not an owner assignment."""
    if not entry_ids:
        return set()
    rows = db.execute(
        text(
            """
            SELECT DISTINCT ON (entity_id) entity_id, action
            FROM audit_log
            WHERE entity = 'ledger_entry'
              AND action IN ('categorize_rule', 'categorize_manual')
              AND entity_id IN :ids
            ORDER BY entity_id, id DESC
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": entry_ids},
    ).mappings().all()
    return {int(row["entity_id"]) for row in rows if row["action"] == "categorize_rule"}


def _is_manual_category(entry_id: int, split_count: int, rule_sourced: set[int]) -> bool:
    if split_count <= 0:
        return False
    if split_count != 1:
        return True
    return entry_id not in rule_sourced


def apply_rules(
    db: Connection,
    user_id: int,
    account_id: int,
    scope: str = "uncategorized",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Back-fill this account's rules plus explicit globals onto existing rows.

    scope 'uncategorized' (the default) only fills rows with no category.
    scope 'all' may replace a category that a rule wrote earlier. A category
    the owner set is left alone in both scopes. dry_run reports the same
    counts and ids without writing.
    """
    if scope not in APPLY_SCOPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="scope must be uncategorized or all",
        )
    require_owned_account(db, user_id, int(account_id))
    account_id = int(account_id)
    rules = _load_rules(
        db,
        user_id,
        enabled_only=True,
        account_id=account_id,
        applicable_only=True,
    )
    entries = _load_account_entries(db, account_id, lock=not dry_run)
    entry_ids = [int(row["id"]) for row in entries]
    splits = _split_info(db, entry_ids)
    categorized_ids = [entry_id for entry_id in entry_ids if splits.get(entry_id, {}).get("split_count", 0)]
    rule_sourced = _rule_sourced_ids(db, categorized_ids)

    uncategorized_before = 0
    skipped_manual = 0
    changes: list[dict[str, Any]] = []
    for entry in entries:
        entry_id = int(entry["id"])
        info = splits.get(entry_id, {"split_count": 0, "category_id": None})
        split_count = int(info["split_count"])
        uncategorized = split_count == 0
        if uncategorized:
            uncategorized_before += 1
        manual = _is_manual_category(entry_id, split_count, rule_sourced)
        if scope == "uncategorized":
            if not uncategorized:
                if manual:
                    skipped_manual += 1
                continue
        elif manual:
            skipped_manual += 1
            continue
        hit = resolve_category(rules, entry["payee"] or "", _as_decimal(entry["amount"]))
        if not hit or not hit.get("category"):
            continue
        current_category_id = info.get("category_id")
        if (
            not uncategorized
            and current_category_id is not None
            and int(current_category_id) == int(hit["category_id"])
        ):
            continue
        changes.append(
            {
                "id": entry_id,
                "category_id": int(hit["category_id"]),
                "category": hit["category"],
                "rule_id": int(hit["rule_id"]),
                "amount": abs(_as_decimal(entry["amount"])),
                "was_uncategorized": uncategorized,
            }
        )

    if not dry_run and changes:
        with batch_span("embedder.embed", count=len(changes)):
            for change in changes:
                _replace_splits(
                    db,
                    change["id"],
                    [{"category": change["category"], "amount": change["amount"]}],
                )
                _write_audit(
                    db,
                    user_id,
                    "categorize_rule",
                    change["id"],
                    {
                        "rule_id": change["rule_id"],
                        "category_id": change["category_id"],
                        "category": change["category"],
                    },
                )

    rule_hits = sum(1 for change in changes if change["was_uncategorized"])
    public_changes = [
        {
            "id": change["id"],
            "category_id": change["category_id"],
            "category": change["category"],
            "rule_id": change["rule_id"],
        }
        for change in changes
    ]
    return {
        "account_id": account_id,
        "scope": scope,
        "dry_run": bool(dry_run),
        "uncategorized_before": uncategorized_before,
        "uncategorized_after": uncategorized_before - rule_hits,
        "rule_hits": rule_hits,
        "changed": len(public_changes),
        "skipped_manual": skipped_manual,
        "changed_ids": [change["id"] for change in public_changes],
        "changes": public_changes,
    }


def delete_rule(db: Connection, user_id: int, rule_id: int) -> dict[str, Any]:
    _owned_rule(db, user_id, rule_id)
    db.execute(
        text("DELETE FROM category_rules WHERE id = :id AND user_id = :user_id"),
        {"id": rule_id, "user_id": user_id},
    )
    return {"deleted": True, "id": rule_id}
