"""Ledger writes. Balance math stays in domain.balance."""

from __future__ import annotations

import json
import re
from contextlib import nullcontext
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.auth.deps import raise_if_ledger_delete_denied
from app.auth.personal_deployment import personal_deployment
from app.domain.balance import business_today, due_planned_income, is_processing_row, is_stale_processing, snapshot, snapshot_payload
from app.domain.money import strict_money
from app.domain.debts import reconcile_entry_debt, require_owned_debt, reverse_entry_debt
from app.domain.ledger_write_carveout import configured_pairs, pair_allowed
from app.domain.tracing import batch_span
from app.utils.account_access import (
    apply_household_account_limit,
    household_account_visible,
    require_owned_account,
    session_can_see_account,
    user_owns_account,
)

ZERO = Decimal("0.00")
CENTS = Decimal("0.01")
MAX_CATEGORIZE_ROWS = 500


_PAYEE_NOISE = re.compile(r"[^a-z0-9]+")


def normalize_payee(payee: str | None) -> str:
    """Ignore case, punctuation, and extra whitespace."""
    collapsed = _PAYEE_NOISE.sub(" ", (payee or "").lower())
    return " ".join(collapsed.split())


def _scrub_hidden_account_text(value: object, hidden_name: object, *, blank: bool = False) -> object:
    """Drop an out-of-scope account name from payee or memo text."""
    if not isinstance(value, str) or not isinstance(hidden_name, str) or not hidden_name.strip():
        return value
    if hidden_name.casefold() not in value.casefold():
        return value
    return None if blank else "Transfer"


def _as_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _match_dates(posted_on: object, occurred_on: object) -> frozenset[date]:
    found: set[date] = set()
    for value in (posted_on, occurred_on):
        parsed = _as_date(value)
        if parsed is not None:
            found.add(parsed)
    return frozenset(found)


def same_import_duplicate(incoming: dict[str, Any], existing: dict[str, Any]) -> bool:
    """True when posted_on or occurred_on, amount, and normalized payee agree."""
    if _as_decimal(incoming.get("amount")) != _as_decimal(existing.get("amount")):
        return False
    if normalize_payee(incoming.get("payee")) != normalize_payee(existing.get("payee")):
        return False
    incoming_dates = _match_dates(incoming.get("posted_on"), incoming.get("occurred_on"))
    existing_dates = _match_dates(existing.get("posted_on"), existing.get("occurred_on"))
    return bool(incoming_dates & existing_dates)


def is_import_duplicate_candidate(row: dict[str, Any]) -> bool:
    """Imported cleared rows and in-flight bank rows.

    Manual ledger entries are not candidates. A cleared paycheck typed by hand
    must not swallow the bank row that completes a floor transfer. Planned
    estimates stay importable so a cleared bank row can fulfill them.
    """
    if row.get("source") != "import":
        return False
    if row.get("status") == "cleared":
        return True
    return is_processing_row(row)


def _matching_existing_id(
    entry: dict[str, Any],
    candidates: list[dict[str, Any]],
    used: set[int],
) -> int | None:
    """First unused candidate that matches. Each existing row is claimed once."""
    for candidate in candidates:
        candidate_id = int(candidate["id"])
        if candidate_id in used:
            continue
        if same_import_duplicate(entry, candidate):
            used.add(candidate_id)
            return candidate_id
    return None


def _duplicate_candidates(db: Connection, account_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, client_id, amount, occurred_on, posted_on, payee, status, source, import_key
            FROM ledger_entries
            WHERE account_id = :account_id
            ORDER BY id
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    return [dict(row) for row in rows if is_import_duplicate_candidate(row)]


def _as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _iso(value: object) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _validate_splits(amount: Decimal, splits: list[dict[str, Any]]) -> None:
    if not splits:
        return
    total = ZERO
    for split in splits:
        split_amount = _as_decimal(split["amount"])
        if split_amount <= ZERO:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Split amounts must be positive",
            )
        if not str(split["category"]).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Split category is required",
            )
        total += split_amount
    if total != abs(amount):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Splits must sum to abs(parent.amount)",
        )


def _resize_linked_splits_for_amount(
    splits: list[dict[str, Any]], amount: Decimal
) -> list[dict[str, Any]]:
    """Match the NMR-380 UI: a single transfer split follows abs(parent.amount)."""
    if not splits:
        return splits
    if len(splits) == 1:
        return [{"category": splits[0]["category"], "amount": abs(amount)}]
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=(
            "Amount-only PATCH cannot resize a multi-split transfer; "
            "send splits that sum to abs(amount)"
        ),
    )


def _category_default_rollover(name: str) -> bool:
    return False


def _get_or_create_category(db: Connection, name: str) -> int:
    row = db.execute(
        text("SELECT id FROM categories WHERE name = :name"),
        {"name": name},
    ).fetchone()
    if row:
        return int(row[0])
    return int(
        db.execute(
            text(
                """
                INSERT INTO categories (name, archived, rollover)
                VALUES (:name, false, :rollover)
                RETURNING id
                """
            ),
            {"name": name, "rollover": _category_default_rollover(name)},
        ).scalar_one()
    )


def _replace_splits(db: Connection, entry_id: int, splits: list[dict[str, Any]]) -> None:
    db.execute(text("DELETE FROM ledger_splits WHERE entry_id = :entry_id"), {"entry_id": entry_id})
    for split in splits:
        category_id = _get_or_create_category(db, str(split["category"]).strip())
        db.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, :amount)
                """
            ),
            {
                "entry_id": entry_id,
                "category_id": category_id,
                "amount": _as_decimal(split["amount"]),
            },
        )
    from app.domain.embeddings import upsert_entry_embedding

    upsert_entry_embedding(db, entry_id)


def _load_splits(db: Connection, entry_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT c.name AS category, s.amount
            FROM ledger_splits s
            INNER JOIN categories c ON c.id = s.category_id
            WHERE s.entry_id = :entry_id
            ORDER BY s.id
            """
        ),
        {"entry_id": entry_id},
    ).mappings().all()
    return [{"category": row["category"], "amount": str(_as_decimal(row["amount"]))} for row in rows]


def serialize_entry(db: Connection, row: Any, user_id: int | None = None) -> dict[str, Any]:
    splits = _load_splits(db, row["id"])
    payload = {
        "id": row["id"],
        "account_id": row["account_id"],
        "amount": str(_as_decimal(row["amount"])),
        "occurred_on": _iso(row["occurred_on"]),
        "posted_on": _iso(row["posted_on"]),
        "payee": row["payee"],
        "memo": row["memo"],
        "status": row["status"],
        "source": row["source"],
        "import_key": row["import_key"] if "import_key" in row.keys() else None,
        "processing": (
            (bool(row["processing_flag"]) if "processing_flag" in row.keys() else bool(row.get("processing")))
            or due_planned_income(row, business_today())
        ),
        "splits": splits,
        "suggestion": None,
        "linked_entry_id": row["linked_entry_id"] if "linked_entry_id" in row.keys() else None,
        "scheduled_id": row["scheduled_id"] if "scheduled_id" in row.keys() else None,
        "debt_id": row["debt_id"] if "debt_id" in row.keys() else None,
        "debt_name": None,
        "debt_applied_amount": None,
        "linked": None,
        "stale": is_stale_processing(row, business_today()),
    }
    if "account_name" in row.keys():
        payload["account_name"] = row["account_name"]
        payload["account_type"] = row["account_type"]
    applied = row["debt_applied_amount"] if "debt_applied_amount" in row.keys() else None
    if applied is not None:
        payload["debt_applied_amount"] = str(_as_decimal(applied).quantize(CENTS))
    payload["debt_name"] = _debt_name(db, payload["debt_id"])
    linked = _load_linked(db, payload["linked_entry_id"])
    if (
        user_id is not None
        and linked is not None
        and not session_can_see_account(db, user_id, int(linked["account_id"]))
    ):
        hidden_name = linked.get("account_name")
        payload["linked_entry_id"] = None
        payload["linked"] = {"redacted": True}
        payload["payee"] = _scrub_hidden_account_text(payload.get("payee"), hidden_name)
        payload["memo"] = _scrub_hidden_account_text(payload.get("memo"), hidden_name, blank=True)
    else:
        payload["linked"] = linked
    if user_id is not None and not splits:
        from app.domain.rag import suggest_for_entry

        payload["suggestion"] = suggest_for_entry(
            db,
            user_id,
            row["payee"] or "",
            _as_decimal(row["amount"]),
            debt_id=payload["debt_id"],
        )
    return payload


FORBIDDEN_AUDIT_ACTIONS = frozenset({"recategorize"})
SERVER_ONLY_PAYLOAD_KEYS = frozenset({"approved_by", "approved_by_user_id"})


class AuditRejected(ValueError):
    """Raised when an audit write tries to carry a forged approval or banned action."""


def _write_audit(
    db: Connection,
    user_id: int | None,
    action: str,
    entity_id: int,
    payload: dict[str, Any],
    *,
    approval_id: int | None = None,
) -> None:
    if action in FORBIDDEN_AUDIT_ACTIONS:
        raise AuditRejected(f"audit action {action!r} is not allowed")
    if SERVER_ONLY_PAYLOAD_KEYS & set(payload):
        raise AuditRejected("approved_by is set by the server from an approval record only")
    payload = dict(payload)
    if approval_id is not None:
        appr = db.execute(
            text(
                """
                SELECT a.id, a.approver_user_id, u.username
                FROM approvals a JOIN users u ON u.id = a.approver_user_id
                WHERE a.id = :id AND a.consumed_at IS NULL
                """
            ),
            {"id": approval_id},
        ).mappings().fetchone()
        if appr is None:
            raise AuditRejected("approval record not found or already used")
        payload["approved_by"] = appr["username"]
        payload["approved_by_user_id"] = str(appr["approver_user_id"])
        db.execute(text("SELECT set_config('nmr.approval_id', :v, true)"), {"v": str(approval_id)})
        db.execute(text("UPDATE approvals SET consumed_at = now() WHERE id = :id"), {"id": approval_id})
    db.execute(
        text(
            """
            INSERT INTO audit_log (user_id, action, entity, entity_id, payload, approval_id)
            VALUES (:user_id, :action, 'ledger_entry', :entity_id, CAST(:payload AS jsonb), :approval_id)
            """
        ),
        {
            "user_id": user_id,
            "action": action,
            "entity_id": entity_id,
            "payload": json.dumps(payload),
            "approval_id": approval_id,
        },
    )
    if approval_id is not None:
        db.execute(text("SELECT set_config('nmr.approval_id', '', true)"))


def get_entry(db: Connection, user_id: int, entry_id: int) -> dict[str, Any]:
    row = _owned_entry(db, user_id, entry_id)
    return serialize_entry(db, row, user_id=user_id)


def _owned_entry(db: Connection, user_id: int, entry_id: int) -> Any:
    row = db.execute(
        text(
            """
            SELECT e.id, e.account_id, e.amount, e.occurred_on, e.posted_on,
                   e.payee, e.memo, e.status, e.source, e.import_key, e.processing_flag,
                   e.linked_entry_id, e.scheduled_id, e.debt_id, e.debt_applied_amount
            FROM ledger_entries e
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id
            WHERE e.id = :entry_id AND ua.user_id = :user_id
            """
        ),
        {"entry_id": entry_id, "user_id": user_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ledger entry not found")
    if not household_account_visible(int(row["account_id"])):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return row


def _debt_name(db: Connection, debt_id: int | None) -> str | None:
    if debt_id is None:
        return None
    name = db.execute(text("SELECT name FROM debts WHERE id = :debt_id"), {"debt_id": debt_id}).scalar()
    return str(name) if name is not None else None


def _account_name(db: Connection, account_id: int) -> str:
    return str(
        db.execute(text("SELECT name FROM accounts WHERE id = :account_id"), {"account_id": account_id}).scalar_one()
    )


def _load_entry(db: Connection, entry_id: int) -> Any:
    row = db.execute(
        text(
            """
            SELECT id, account_id, amount, occurred_on, posted_on,
                   payee, memo, status, source, import_key, processing_flag, linked_entry_id,
                   debt_id, debt_applied_amount
            FROM ledger_entries
            WHERE id = :entry_id
            """
        ),
        {"entry_id": entry_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ledger entry not found")
    return row


def _load_linked(db: Connection, linked_entry_id: int | None) -> dict[str, Any] | None:
    if linked_entry_id is None:
        return None
    row = db.execute(
        text(
            """
            SELECT e.id, e.account_id, e.amount, e.payee, a.name AS account_name
            FROM ledger_entries e
            INNER JOIN accounts a ON a.id = e.account_id
            WHERE e.id = :entry_id
            """
        ),
        {"entry_id": linked_entry_id},
    ).mappings().fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "account_name": row["account_name"],
        "payee": row["payee"],
        "amount": str(_as_decimal(row["amount"])),
    }


def _link_entries(db: Connection, left_id: int, right_id: int) -> None:
    db.execute(
        text("UPDATE ledger_entries SET linked_entry_id = :right_id WHERE id = :left_id"),
        {"left_id": left_id, "right_id": right_id},
    )
    db.execute(
        text("UPDATE ledger_entries SET linked_entry_id = :left_id WHERE id = :right_id"),
        {"left_id": left_id, "right_id": right_id},
    )


def create_linked_counterpart(
    db: Connection,
    source_id: int,
    transfer_account_id: int,
    splits: list[dict[str, Any]] | None = None,
    user_id: int | None = None,
) -> Any:
    source = _load_entry(db, source_id)
    _guard_editor_accounts(db, user_id, int(source["account_id"]), int(transfer_account_id))
    source_amount = _as_decimal(source["amount"])
    dest_amount = -source_amount
    source_name = _account_name(db, source["account_id"])
    dest_payee = (
        f"Transfer from {source_name}" if source_amount < ZERO else f"Transfer to {source_name}"
    )
    dest = db.execute(
        text(
            """
            INSERT INTO ledger_entries (
                account_id, amount, occurred_on, posted_on, payee, memo, status, source,
                processing_flag
            )
            VALUES (
                :account_id, :amount, :occurred_on, :posted_on, :payee, :memo, :status, :source,
                :processing_flag
            )
            RETURNING id, account_id, amount, occurred_on, posted_on, payee, memo, status, source,
                      processing_flag,
                      linked_entry_id, debt_id, debt_applied_amount
            """
        ),
        {
            "account_id": transfer_account_id,
            "amount": dest_amount,
            "occurred_on": source["occurred_on"],
            "posted_on": source["posted_on"],
            "payee": dest_payee,
            "memo": source["memo"],
            "status": source["status"],
            "source": source["source"],
            "processing_flag": _resolve_processing(
                status_value=source["status"],
                posted_on=source["posted_on"],
                current=bool(source["processing_flag"]) if "processing_flag" in source.keys() else False,
            ),
        },
    ).mappings().one()
    if splits:
        _replace_splits(db, dest["id"], splits)
    _link_entries(db, source_id, dest["id"])
    return dest


def _mutation_response(db: Connection, row: Any, user_id: int | None = None) -> dict[str, Any]:
    return {
        "entry": serialize_entry(db, row, user_id=user_id),
        "snapshot": snapshot_payload(snapshot(db, row["account_id"], business_today())),
    }


SIGNED_AMOUNT_ERROR = "amount must be signed (negative = out)"

_IMPORT_MATCH_COLUMNS = """
    id, client_id, amount, status, source, import_key, posted_on, occurred_on,
    pending_transaction_id
"""


def _resolve_processing(
    *,
    status_value: str,
    posted_on: object,
    requested: object = None,
    current: bool = False,
) -> bool:
    """Store the flag only while the row is still planned and unposted.

    A cleared status or a posting date wins over an explicit true. Omitting
    the request keeps the current value.
    """
    if status_value == "cleared" or posted_on is not None:
        return False
    if requested is None:
        return bool(current)
    return bool(requested)


def _pending_id(value: object) -> str | None:
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


def _incoming_settles(entry: dict[str, Any], default_status: str) -> bool:
    """A posted date or a cleared status means the bank is done with this row."""
    if entry.get("posted_on") is not None:
        return True
    return (entry.get("status") or default_status) == "cleared"


def _import_row_by_client(
    db: Connection, account_id: int, import_key: str, client_id: str
) -> Any:
    return db.execute(
        text(
            f"""
            SELECT {_IMPORT_MATCH_COLUMNS}
            FROM ledger_entries
            WHERE account_id = :account_id
              AND import_key = :import_key
              AND client_id = :client_id
            """
        ),
        {"account_id": account_id, "import_key": import_key, "client_id": client_id},
    ).mappings().fetchone()


def _import_rows_for_pending(db: Connection, account_id: int, pending_id: str) -> list[Any]:
    return list(
        db.execute(
            text(
                f"""
                SELECT {_IMPORT_MATCH_COLUMNS}
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND source = 'import'
                  AND import_key IS NOT NULL
                  AND import_key NOT LIKE 'v1-%'
                  AND (
                    client_id = :pending_id
                    OR pending_transaction_id = :pending_id
                  )
                ORDER BY id
                """
            ),
            {"account_id": account_id, "pending_id": pending_id},
        ).mappings().all()
    )


def _prefer_pending_row(rows: list[Any]) -> Any:
    for row in rows:
        if is_processing_row(row):
            return row
    for row in rows:
        if row["status"] == "cleared":
            return row
    return None


def _editor_subject(db: Connection, user_id: int) -> tuple[str, int] | None:
    """Username and users.id when this caller is an editor. Owners are not limited here."""
    found = db.execute(
        text("SELECT id, username, role FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).mappings().fetchone()
    if found is None or found["role"] != "editor" or not isinstance(found["username"], str):
        return None
    return found["username"], int(found["id"])


def _guard_editor_accounts(db: Connection, user_id: int | None, *account_ids: int) -> None:
    """Carved editors may write only the accounts named for their user row.

    Owners, and editors with no carve-out configured, are unchanged. One
    account outside the list refuses before the caller writes.
    """
    if user_id is None:
        return
    subject = _editor_subject(db, user_id)
    if subject is None:
        return
    pairs = configured_pairs()
    if not pairs:
        return
    username, carved_user_id = subject
    for account_id in account_ids:
        if not pair_allowed(username, carved_user_id, int(account_id), pairs):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def _guard_editor_leg(
    db: Connection,
    user_id: int,
    entry_id: int,
    *,
    new_amount: Decimal | None = None,
) -> None:
    """Before a delete or promote. No ledger row is changed here.

    An editor may touch a transfer only when both legs are in the carve-out.
    A one-sided amount change would leave the pair unbalanced, so it is refused
    even when both accounts are listed. Owners are unchanged.
    """
    subject = _editor_subject(db, user_id)
    if subject is None:
        return
    pairs = configured_pairs()
    if not pairs:
        return
    username, carved_user_id = subject
    legs = db.execute(
        text(
            """
            SELECT e.account_id, e.amount, e.linked_entry_id, c.account_id, c.amount
            FROM ledger_entries e
            LEFT JOIN ledger_entries c ON c.id = e.linked_entry_id
            WHERE e.id = :entry_id
            """
        ),
        {"entry_id": entry_id},
    ).fetchone()
    if legs is None or legs[0] is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    accounts = {int(legs[0])}
    linked = legs[2] is not None
    if linked:
        if legs[3] is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
        accounts.add(int(legs[3]))
    for account_id in accounts:
        if not pair_allowed(username, carved_user_id, account_id, pairs):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    if not linked or new_amount is None:
        return
    current_amount = _as_decimal(legs[1])
    counterpart_amount = _as_decimal(legs[4])
    if current_amount != new_amount or counterpart_amount != -new_amount:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def _guard_editor_import(
    db: Connection,
    user_id: int,
    account_id: int,
    remove_ids: list[str],
    prepared: list[dict[str, Any]],
    import_key: str,
    default_status: str,
) -> None:
    """Every removed or matched row, including its transfer counterpart, before a write."""
    if _editor_subject(db, user_id) is None:
        return
    for pending_id in remove_ids:
        for row in _import_rows_for_pending(db, account_id, pending_id):
            if is_processing_row(row):
                _guard_editor_leg(db, user_id, int(row["id"]))
    for entry in prepared:
        if not _incoming_settles(entry, default_status):
            continue
        amount = _as_decimal(entry["amount"])
        found = _import_row_by_client(db, account_id, import_key, str(entry["client_id"]))
        if found is not None and is_processing_row(found):
            _guard_editor_leg(db, user_id, int(found["id"]), new_amount=amount)
        pending_id = entry.get("pending_transaction_id")
        if not pending_id:
            continue
        matched = _prefer_pending_row(_import_rows_for_pending(db, account_id, str(pending_id)))
        if matched is not None and is_processing_row(matched):
            _guard_editor_leg(db, user_id, int(matched["id"]), new_amount=amount)


def _user_is_automation(db: Connection, user_id: int) -> bool:
    return bool(
        db.execute(
            text("SELECT is_automation FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar()
    )


def _refuse_personal_automation_mutation(db: Connection, user_id: int) -> None:
    """Personal mode does not let the automation user delete or rewrite a ledger row."""
    if personal_deployment() and _user_is_automation(db, user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def _promote_processing_row(
    db: Connection,
    user_id: int,
    row: Any,
    entry: dict[str, Any],
    import_key: str,
    *,
    adopt_identity: bool,
) -> None:
    new_amount = _as_decimal(entry["amount"])
    if new_amount != _as_decimal(row["amount"]):
        _refuse_personal_automation_mutation(db, user_id)
    _guard_editor_leg(db, user_id, int(row["id"]), new_amount=new_amount)
    posted_on = entry.get("posted_on") or entry.get("occurred_on")
    pending_id = entry.get("pending_transaction_id")
    identity_sql = ""
    if adopt_identity:
        identity_sql = ", client_id = :client_id, import_key = :import_key"
    db.execute(
        text(
            f"""
            UPDATE ledger_entries
            SET status = 'cleared',
                posted_on = :posted_on,
                processing_flag = false,
                amount = :amount,
                pending_transaction_id = COALESCE(:pending_transaction_id, pending_transaction_id)
                {identity_sql}
            WHERE id = :id
            """
        ),
        {
            "id": row["id"],
            "amount": entry["amount"],
            "posted_on": posted_on,
            "pending_transaction_id": pending_id,
            "client_id": entry["client_id"],
            "import_key": import_key,
        },
    )
    _write_audit(
        db,
        user_id,
        "promote_processing",
        int(row["id"]),
        {
            "import_key": import_key,
            "client_id": entry["client_id"],
            "pending_transaction_id": pending_id,
            "previous_amount": str(_as_decimal(row["amount"])),
            "amount": str(_as_decimal(entry["amount"])),
            "previous_status": row["status"],
            "status": "cleared",
            "posted_on": _iso(posted_on),
        },
    )


def _remove_dropped_pendings(
    db: Connection,
    user_id: int,
    account_id: int,
    pending_ids: list[str],
    import_key: str,
) -> list[dict[str, Any]]:
    if pending_ids:
        _refuse_personal_automation_mutation(db, user_id)
    removed: list[dict[str, Any]] = []
    seen: set[int] = set()
    for pending_id in pending_ids:
        for row in _import_rows_for_pending(db, account_id, pending_id):
            row_id = int(row["id"])
            if row_id in seen or not is_processing_row(row):
                continue
            seen.add(row_id)
            delete_entry_and_linked(
                db,
                row_id,
                user_id=user_id,
                reason="pending_removed",
                batch_id=import_key,
            )
            removed.append({"id": row_id, "client_id": row["client_id"]})
    return removed


def import_batch(
    db: Connection,
    user_id: int,
    payload: dict[str, Any],
    consumed_match_ids: set[int] | None = None,
) -> dict[str, Any]:
    """All-or-nothing import.

    A repeat of the same account, import_key, and client_id is a no-op, except
    when that row is still Processing and this copy is posted or cleared: then
    the row is promoted in place. A posted row's pending_transaction_id clears
    the matching Processing row instead of inserting a second one.
    removed_pending_ids drops Processing rows the bank removed.

    A row that matches an existing cleared or in-flight bank row on posted_on or
    occurred_on, amount, and normalized payee is skipped. Each existing row is
    matched at most once in the batch, so a second identical incoming row is
    inserted. matched_existing is that count and matched_existing_ids are the
    existing row ids. allow_duplicates inserts those repeats. Rows created
    earlier in this same batch are not matches.

    occurred_on is required per row unless the batch has exactly one entry, in which
    case it defaults to today (the "I just spent" path).
    """
    account_id = payload["account_id"]
    require_owned_account(db, user_id, account_id)
    entries = list(payload.get("entries") or [])
    removed_pending_ids: list[str] = []
    for item in payload.get("removed_pending_ids") or []:
        pending_id = _pending_id(item)
        if pending_id:
            removed_pending_ids.append(pending_id)
    if not entries and not removed_pending_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="entries is required")
    if len(entries) > 100:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Max 100 entries per call")
    import_key = payload["import_key"]
    default_status = payload.get("default_status") or "cleared"
    if default_status not in {"planned", "cleared"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status")

    prepared: list[dict[str, Any]] = []
    for entry in entries:
        amount = _as_decimal(entry["amount"])
        if amount == ZERO or (entry.get("expense") is True and amount > ZERO):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=SIGNED_AMOUNT_ERROR)
        occurred_on = entry.get("occurred_on")
        if occurred_on is None:
            if len(entries) != 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="occurred_on is required unless the batch has exactly one entry",
                )
            occurred_on = business_today()
        splits = entry.get("splits") or []
        _validate_splits(amount, splits)
        client_id = str(entry.get("client_id") or "").strip()
        if not client_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="client_id is required")
        row_status = entry.get("status")
        if row_status is not None and row_status not in {"planned", "cleared"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status")
        pending_transaction_id = _pending_id(entry.get("pending_transaction_id"))
        if entry.get("removed"):
            removed_pending_ids.append(client_id)
            if pending_transaction_id:
                removed_pending_ids.append(pending_transaction_id)
            continue
        prepared.append(
            {
                "client_id": client_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "posted_on": entry.get("posted_on"),
                "payee": entry.get("payee"),
                "memo": entry.get("memo"),
                "splits": splits,
                "status": row_status,
                "processing": _resolve_processing(
                    status_value=row_status or default_status,
                    posted_on=entry.get("posted_on"),
                    requested=bool(entry.get("processing")),
                ),
                "pending_transaction_id": pending_transaction_id,
            }
        )

    settled_ids: set[str] = set()
    for entry in prepared:
        if not _incoming_settles(entry, default_status):
            continue
        settled_ids.add(entry["client_id"])
        if entry.get("pending_transaction_id"):
            settled_ids.add(entry["pending_transaction_id"])
    remove_ids: list[str] = []
    for pending_id in removed_pending_ids:
        if pending_id in settled_ids or pending_id in remove_ids:
            continue
        remove_ids.append(pending_id)
    _guard_editor_import(
        db,
        user_id,
        account_id,
        remove_ids,
        prepared,
        import_key,
        default_status,
    )
    removed = _remove_dropped_pendings(db, user_id, account_id, remove_ids, import_key)

    allow_duplicates = bool(payload.get("allow_duplicates"))
    candidates = [] if allow_duplicates else _duplicate_candidates(db, account_id)
    created: list[dict[str, Any]] = []
    existing: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    matched_existing_ids: list[int] = []
    used_matches = set(consumed_match_ids or ())
    # Claim rows found by their own id before any content match. A later
    # identical row in this batch must not consume the replayed row.
    identity_hits: list[tuple[dict[str, Any], dict[str, Any], bool]] = []
    fresh: list[dict[str, Any]] = []
    for entry in prepared:
        found = _import_row_by_client(db, account_id, import_key, entry["client_id"])
        if found:
            used_matches.add(int(found["id"]))
            identity_hits.append((found, entry, False))
            continue
        pending_transaction_id = entry.get("pending_transaction_id")
        linked = None
        if pending_transaction_id:
            linked = _prefer_pending_row(
                _import_rows_for_pending(db, account_id, pending_transaction_id)
            )
        if linked is not None:
            used_matches.add(int(linked["id"]))
            identity_hits.append((linked, entry, True))
            continue
        fresh.append(entry)
    for found, entry, adopt_identity in identity_hits:
        if is_processing_row(found) and _incoming_settles(entry, default_status):
            _promote_processing_row(
                db, user_id, found, entry, import_key, adopt_identity=adopt_identity
            )
            updated.append({"id": found["id"], "client_id": entry["client_id"]})
        else:
            existing.append({"id": found["id"], "client_id": found["client_id"]})
    embed_batch = batch_span("embedder.embed", count=len(fresh)) if fresh else nullcontext()
    with embed_batch:
        for entry in fresh:
            if not allow_duplicates:
                match_id = _matching_existing_id(entry, candidates, used_matches)
                if match_id is not None:
                    matched_existing_ids.append(match_id)
                    continue
            v1_twin = db.execute(
                text(
                    """
                    SELECT id
                    FROM ledger_entries
                    WHERE account_id = :account_id
                      AND amount = :amount
                      AND occurred_on = :occurred_on
                      AND status = 'cleared'
                      AND import_key IS NOT NULL
                      AND import_key LIKE 'v1-%'
                    LIMIT 1
                    """
                ),
                {
                    "account_id": account_id,
                    "amount": entry["amount"],
                    "occurred_on": entry["occurred_on"],
                },
            ).fetchone()
            if v1_twin:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Refusing import: row matches cleared v1 history on this account. "
                        "Remove the overlapping import_key first or import a non-overlapping range."
                    ),
                )
            row = db.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, memo,
                        status, source, import_key, client_id, pending_transaction_id, processing_flag
                    )
                    VALUES (
                        :account_id, :amount, :occurred_on, :posted_on, :payee, :memo,
                        :status, 'import', :import_key, :client_id, :pending_transaction_id,
                        :processing_flag
                    )
                    RETURNING id
                    """
                ),
                {
                    "account_id": account_id,
                    "amount": entry["amount"],
                    "occurred_on": entry["occurred_on"],
                    "posted_on": entry["posted_on"],
                    "payee": entry["payee"],
                    "memo": entry["memo"],
                    "status": entry.get("status") or default_status,
                    "import_key": import_key,
                    "client_id": entry["client_id"],
                    "pending_transaction_id": entry.get("pending_transaction_id"),
                    "processing_flag": entry.get("processing") is True,
                },
            ).mappings().one()
            if entry["splits"]:
                _replace_splits(db, row["id"], entry["splits"])
            else:
                from app.domain.category_rules import apply_category_rules

                apply_category_rules(
                    db,
                    user_id,
                    row["id"],
                    entry.get("payee") or "",
                    _as_decimal(entry["amount"]),
                    account_id,
                )
            _write_audit(
                db,
                user_id,
                "create",
                row["id"],
                {"import_key": import_key, "client_id": entry["client_id"]},
            )
            created.append({"id": row["id"], "client_id": entry["client_id"]})

    # Imported here: scheduled imports ledger, and ledger calls back to fulfill.
    from app.domain.scheduled import fulfill_planned_against_cleared

    fulfill_planned_against_cleared(
        db,
        account_id,
        user_id,
        bank_entry_ids=[row["id"] for row in created] + [row["id"] for row in updated],
        batch_id=import_key,
    )
    # Local import: floor reads ledger rows, and this writer calls back into floor.
    from app.domain.floor import match_open_floor_transfers

    match_open_floor_transfers(db, account_id)
    snap = snapshot_payload(snapshot(db, account_id, business_today()))
    focus_ids = (
        [row["id"] for row in created]
        + [row["id"] for row in existing]
        + [row["id"] for row in updated]
    )
    return {
        "created": created,
        "existing": existing,
        "updated": updated,
        "removed": removed,
        "skipped": existing,
        "matched_existing": len(matched_existing_ids),
        "matched_existing_ids": matched_existing_ids,
        "errors": [],
        "possible_duplicates": possible_duplicates(db, account_id, focus_ids),
        "snapshot": {"available": snap["available"], "projected": snap["projected"]},
    }


def create_entry(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    require_owned_account(db, user_id, payload["account_id"])
    try:
        amount = strict_money(payload["amount"])
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    splits = payload.get("splits") or []
    _validate_splits(amount, splits)
    if amount == ZERO:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Amount must not be zero",
        )
    status_value = payload.get("status") or "planned"
    source_value = payload.get("source") or "manual"
    if status_value not in {"planned", "cleared"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status")
    if source_value not in {"manual", "import"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid source")

    transfer_account_id = payload.get("transfer_account_id")
    if transfer_account_id == payload["account_id"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="transfer_account_id must be a different account")
    if transfer_account_id is not None:
        require_owned_account(db, user_id, transfer_account_id)

    debt_id = payload.get("debt_id")
    if debt_id is not None:
        require_owned_debt(db, user_id, int(debt_id))

    row = db.execute(
        text(
            """
            INSERT INTO ledger_entries (
                account_id, amount, occurred_on, posted_on, payee, memo, status, source, debt_id,
                payment_idempotency_key, processing_flag
            )
            VALUES (
                :account_id, :amount, :occurred_on, :posted_on, :payee, :memo, :status, :source, :debt_id,
                :payment_idempotency_key, :processing_flag
            )
            RETURNING id, account_id, amount, occurred_on, posted_on, payee, memo, status, source,
                      processing_flag, linked_entry_id, debt_id, debt_applied_amount
            """
        ),
        {
            "account_id": payload["account_id"],
            "amount": amount,
            "occurred_on": payload["occurred_on"],
            "posted_on": payload.get("posted_on"),
            "payee": payload.get("payee"),
            "memo": payload.get("memo"),
            "status": status_value,
            "source": source_value,
            "debt_id": debt_id,
            "payment_idempotency_key": payload.get("payment_idempotency_key"),
            "processing_flag": _resolve_processing(
                status_value=status_value,
                posted_on=payload.get("posted_on"),
                requested=bool(payload.get("processing")),
            ),
        },
    ).mappings().one()
    transfer_splits = splits or (
        [{"category": "Transfer", "amount": abs(amount)}] if transfer_account_id is not None else []
    )
    if transfer_splits:
        _replace_splits(db, row["id"], transfer_splits)
    elif not splits:
        from app.domain.category_rules import apply_category_rules

        apply_category_rules(
            db,
            user_id,
            row["id"],
            payload.get("payee") or "",
            amount,
            int(payload["account_id"]),
        )
    if transfer_account_id is not None:
        dest = create_linked_counterpart(
            db, row["id"], transfer_account_id, splits=transfer_splits, user_id=user_id
        )
        _write_audit(
            db,
            user_id,
            "create",
            dest["id"],
            {"amount": str(-amount), "status": status_value, "linked_entry_id": row["id"]},
        )
        row = _load_entry(db, row["id"])
    if debt_id is not None:
        before = {
            "id": row["id"],
            "debt_id": None,
            "debt_applied_amount": None,
            "status": row["status"],
            "amount": row["amount"],
        }
        reconcile_entry_debt(db, user_id, before, row)
        row = _load_entry(db, row["id"])
    _write_audit(db, user_id, "create", row["id"], {"amount": str(amount), "status": status_value})
    return _mutation_response(db, row, user_id)


def possible_duplicates(
    db: Connection,
    account_id: int,
    focus_ids: list[int],
) -> list[dict[str, Any]]:
    """Same-amount, same-day pairs. Dismissed pairs are omitted forever."""
    if not focus_ids:
        return []
    warnings: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    for entry_id in focus_ids:
        row = db.execute(
            text(
                """
                SELECT id, amount, occurred_on
                FROM ledger_entries
                WHERE id = :entry_id AND account_id = :account_id
                """
            ),
            {"entry_id": entry_id, "account_id": account_id},
        ).mappings().fetchone()
        if row is None:
            continue
        matches = db.execute(
            text(
                """
                SELECT id
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND amount = :amount
                  AND occurred_on = :occurred_on
                  AND id <> :entry_id
                """
            ),
            {
                "account_id": account_id,
                "amount": row["amount"],
                "occurred_on": row["occurred_on"],
                "entry_id": entry_id,
            },
        ).mappings().all()
        for match in matches:
            pair = (min(int(row["id"]), int(match["id"])), max(int(row["id"]), int(match["id"])))
            if pair in seen:
                continue
            seen.add(pair)
            dismissed = db.execute(
                text(
                    """
                    SELECT 1 FROM dismissed_pairs
                    WHERE entry_id_a = :id_a AND entry_id_b = :id_b
                    """
                ),
                {"id_a": pair[0], "id_b": pair[1]},
            ).fetchone()
            if dismissed:
                continue
            warnings.append(
                {
                    "id_a": pair[0],
                    "id_b": pair[1],
                    "amount": str(_as_decimal(row["amount"])),
                    "occurred_on": _iso(row["occurred_on"]),
                }
            )
    return warnings


def dismiss_pair(db: Connection, user_id: int, id_a: int, id_b: int) -> dict[str, Any]:
    if id_a == id_b:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ids must be distinct")
    _owned_entry(db, user_id, id_a)
    _owned_entry(db, user_id, id_b)
    lo, hi = (id_a, id_b) if id_a < id_b else (id_b, id_a)
    db.execute(
        text(
            """
            INSERT INTO dismissed_pairs (entry_id_a, entry_id_b)
            VALUES (:id_a, :id_b)
            ON CONFLICT (entry_id_a, entry_id_b) DO NOTHING
            """
        ),
        {"id_a": lo, "id_b": hi},
    )
    return {"id_a": lo, "id_b": hi, "dismissed": True}


_LEDGER_DATE_ON = {
    "occurred": "e.occurred_on",
    "effective": "COALESCE(e.posted_on, e.occurred_on)",
}


def list_entries(
    db: Connection,
    user_id: int,
    account_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    date_on: str = "occurred",
    status_value: str | None = None,
    payee: str | None = None,
    category: str | None = None,
    limit: int = 50,
    *,
    hide_business: bool = False,
) -> dict[str, Any]:
    if limit < 1:
        limit = 50
    if limit > 100:
        limit = 100
    date_expr = _LEDGER_DATE_ON.get(date_on)
    if date_expr is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="date_on must be occurred or effective",
        )
    clauses = ["ua.user_id = :user_id", "e.superseded_by IS NULL"]
    params: dict[str, Any] = {"user_id": user_id, "fetch_limit": limit + 1}
    if account_id is not None:
        require_owned_account(db, user_id, account_id, hide_business=hide_business)
        clauses.append("e.account_id = :account_id")
        params["account_id"] = account_id
    apply_household_account_limit(clauses, params, "a.id")
    if date_from is not None:
        clauses.append(f"{date_expr} >= :date_from")
        params["date_from"] = date_from
    if date_to is not None:
        clauses.append(f"{date_expr} <= :date_to")
        params["date_to"] = date_to
    if status_value is not None:
        clauses.append("e.status = :status")
        params["status"] = status_value
    if payee is not None:
        clauses.append("e.payee ILIKE :payee")
        params["payee"] = f"%{payee}%"
    if category is not None:
        clauses.append(
            """
            EXISTS (
                SELECT 1
                FROM ledger_splits s
                INNER JOIN categories c ON c.id = s.category_id
                WHERE s.entry_id = e.id AND c.name = :category
            )
            """
        )
        params["category"] = category

    rows = db.execute(
        text(
            f"""
            SELECT DISTINCT e.id, e.account_id, a.name AS account_name, a.type AS account_type,
                   e.amount, e.occurred_on, e.posted_on,
                   e.payee, e.memo, e.status, e.source, e.import_key, e.processing_flag,
                   e.linked_entry_id, e.scheduled_id, e.debt_id, e.debt_applied_amount
            FROM ledger_entries e
            INNER JOIN accounts a ON a.id = e.account_id
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id
            WHERE {' AND '.join(clauses)}
            ORDER BY e.occurred_on DESC, e.id DESC
            LIMIT :fetch_limit
            """
        ),
        params,
    ).mappings().all()
    capped = len(rows) > limit
    shown = rows[:limit]
    with (
        batch_span("rag.retrieve") as retrieve_span,
        batch_span("embedder.embed") as embed_span,
        batch_span("rag.suggest") as suggest_span,
    ):
        entries = [serialize_entry(db, row, user_id=user_id) for row in shown]
        retrieve_span.observe(chunk_count=len(shown))
        embed_span.observe(chunk_count=len(shown))
        suggest_span.observe(chunk_count=len(shown))
    return {
        "entries": entries,
        "limit": limit,
        "capped": capped,
        "note": f"Results capped at {limit}",
    }


def _delete_counterpart_only(
    db: Connection,
    user_id: int,
    source_id: int,
    linked: dict[str, Any],
) -> None:
    raise_if_ledger_delete_denied(db, user_id)
    _guard_editor_leg(db, user_id, source_id)
    require_owned_account(db, user_id, linked["account_id"])
    reverse_entry_debt(db, user_id, _load_entry(db, linked["id"]))
    db.execute(
        text("UPDATE ledger_entries SET linked_entry_id = NULL WHERE id = :entry_id"),
        {"entry_id": source_id},
    )
    db.execute(
        text("UPDATE ledger_entries SET linked_entry_id = NULL WHERE id = :entry_id"),
        {"entry_id": linked["id"]},
    )
    db.execute(text("DELETE FROM ledger_entries WHERE id = :entry_id"), {"entry_id": linked["id"]})
    _write_audit(
        db,
        user_id,
        "delete",
        int(linked["id"]),
        {"account_id": linked["account_id"], "linked_entry_id": source_id},
    )


def _sync_linked_counterpart(
    db: Connection,
    user_id: int,
    source_id: int,
    amount: Decimal,
    status_value: str,
    splits: list[dict[str, Any]] | None,
) -> None:
    current = _owned_entry(db, user_id, source_id)
    linked_id = current["linked_entry_id"]
    if linked_id is None:
        return
    _guard_editor_leg(db, user_id, source_id)
    linked = _load_entry(db, linked_id)
    require_owned_account(db, user_id, linked["account_id"])
    dest_amount = -amount
    dest_splits = splits if splits is not None else _load_splits(db, source_id)
    updated = db.execute(
        text(
            """
            UPDATE ledger_entries
            SET amount = :amount, status = :status, processing_flag = :processing_flag
            WHERE id = :entry_id
            RETURNING id, account_id, amount, occurred_on, posted_on, payee, memo, status, source,
                      processing_flag, linked_entry_id, debt_id, debt_applied_amount
            """
        ),
        {
            "entry_id": linked_id,
            "amount": dest_amount,
            "status": status_value,
            "processing_flag": _resolve_processing(
                status_value=status_value,
                posted_on=current["posted_on"],
                current=bool(current["processing_flag"]) if "processing_flag" in current.keys() else False,
            ),
        },
    ).mappings().one()
    _replace_splits(db, linked_id, dest_splits)
    reconcile_entry_debt(db, user_id, linked, updated)
    _write_audit(
        db,
        user_id,
        "update",
        int(linked_id),
        {"amount": str(dest_amount), "status": status_value, "linked_entry_id": source_id},
    )


def _apply_transfer_link(
    db: Connection,
    user_id: int,
    entry_id: int,
    transfer_account_id: int | None,
    amount: Decimal,
    splits: list[dict[str, Any]] | None,
) -> None:
    current = _owned_entry(db, user_id, entry_id)
    if transfer_account_id == current["account_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="transfer_account_id must be a different account",
        )
    if transfer_account_id is not None:
        require_owned_account(db, user_id, transfer_account_id)

    db.execute(
        text("UPDATE ledger_entries SET transfer_leg_withheld = false WHERE id = :entry_id"),
        {"entry_id": entry_id},
    )
    linked = _load_linked(db, current["linked_entry_id"])
    current_dest = linked["account_id"] if linked is not None else None
    if transfer_account_id == current_dest:
        _sync_linked_counterpart(db, user_id, entry_id, amount, current["status"], splits)
        return
    if linked is not None:
        _delete_counterpart_only(db, user_id, entry_id, linked)
    if transfer_account_id is None:
        return

    transfer_splits = splits if splits is not None else _load_splits(db, entry_id)
    if not transfer_splits:
        transfer_splits = [{"category": "Transfer", "amount": abs(amount)}]
        _replace_splits(db, entry_id, transfer_splits)
    dest = create_linked_counterpart(
        db, entry_id, transfer_account_id, splits=transfer_splits, user_id=user_id
    )
    _write_audit(
        db,
        user_id,
        "create",
        dest["id"],
        {"amount": str(-amount), "status": current["status"], "linked_entry_id": entry_id},
    )


def _user_denies_ledger_delete(db: Connection, user_id: int) -> bool:
    denied = db.execute(
        text("SELECT deny_ledger_delete FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).scalar()
    return bool(denied)


def _guard_no_delete_amount_or_dates(
    db: Connection,
    user_id: int,
    current: Any,
    payload: dict[str, Any],
    *,
    posting: bool,
) -> None:
    """A no-delete caller cannot retouch amount or dates and then match the row away.

    Clearing a posted line may set posted_on. It may not change the amount or
    the day the charge happened.
    """
    if not _user_denies_ledger_delete(db, user_id):
        return
    if "amount" in payload and _as_decimal(payload["amount"]) != _as_decimal(current["amount"]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    if "occurred_on" in payload and _as_date(payload.get("occurred_on")) != _as_date(current["occurred_on"]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    if posting:
        return
    if "posted_on" in payload and _as_date(payload.get("posted_on")) != _as_date(current["posted_on"]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


CORRECTION_PAYEE = "Bank balance correction"


def undo_correction(db: Connection, user_id: int, entry_id: int) -> dict[str, Any]:
    """Drop a bank balance correction out of the register. The row stays as skipped."""
    current = _owned_entry(db, user_id, entry_id)
    if str(current["payee"] or "") != CORRECTION_PAYEE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only a bank balance correction can be undone",
        )
    db.execute(
        text("UPDATE ledger_entries SET status = 'skipped' WHERE id = :entry_id"),
        {"entry_id": entry_id},
    )
    _write_audit(
        db,
        user_id,
        "undo_correction",
        entry_id,
        {"payee": CORRECTION_PAYEE, "status": "skipped"},
    )
    return _mutation_response(db, _owned_entry(db, user_id, entry_id), user_id)


def update_entry(
    db: Connection,
    user_id: int,
    entry_id: int,
    payload: dict[str, Any],
    *,
    posting: bool = False,
) -> dict[str, Any]:
    current = _owned_entry(db, user_id, entry_id)
    _guard_no_delete_amount_or_dates(db, user_id, current, payload, posting=posting)
    amount = _as_decimal(payload["amount"]) if payload.get("amount") is not None else _as_decimal(current["amount"])
    splits = payload.get("splits")
    if splits is None:
        existing = _load_splits(db, entry_id)
        amount_changed = "amount" in payload and amount != _as_decimal(current["amount"])
        if amount_changed and current["linked_entry_id"] is not None:
            splits = _resize_linked_splits_for_amount(existing, amount)
            _validate_splits(amount, splits)
        else:
            _validate_splits(amount, existing)
    else:
        _validate_splits(amount, splits)

    if payload.get("status") is not None and payload["status"] not in {"planned", "cleared"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status")

    status_value = payload.get("status") or current["status"]
    posted_on = current["posted_on"] if "posted_on" not in payload else payload["posted_on"]
    requested_processing = payload["processing"] if "processing" in payload else None
    processing = _resolve_processing(
        status_value=status_value,
        posted_on=posted_on,
        requested=requested_processing,
        current=bool(current["processing_flag"]) if "processing_flag" in current.keys() else False,
    )

    debt_id = current["debt_id"] if "debt_id" not in payload else payload["debt_id"]
    if debt_id is not None:
        require_owned_debt(db, user_id, int(debt_id))

    if "transfer_account_id" in payload:
        transfer_account_id = payload["transfer_account_id"]
        if transfer_account_id == current["account_id"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="transfer_account_id must be a different account",
            )
        if transfer_account_id is not None:
            require_owned_account(db, user_id, transfer_account_id)

    row = db.execute(
        text(
            """
            UPDATE ledger_entries
            SET amount = :amount,
                occurred_on = :occurred_on,
                posted_on = :posted_on,
                payee = :payee,
                memo = :memo,
                status = :status,
                debt_id = :debt_id,
                processing_flag = :processing_flag
            WHERE id = :entry_id
            RETURNING id, account_id, amount, occurred_on, posted_on, payee, memo, status, source,
                      processing_flag, linked_entry_id, debt_id, debt_applied_amount
            """
        ),
        {
            "entry_id": entry_id,
            "amount": amount,
            "occurred_on": payload.get("occurred_on") or current["occurred_on"],
            "posted_on": current["posted_on"] if "posted_on" not in payload else payload["posted_on"],
            "payee": current["payee"] if "payee" not in payload else payload["payee"],
            "memo": current["memo"] if "memo" not in payload else payload["memo"],
            "status": status_value,
            "debt_id": debt_id,
            "processing_flag": processing,
        },
    ).mappings().one()
    if splits is not None:
        _replace_splits(db, entry_id, splits)
        if "splits" in payload and payload.get("splits") is not None:
            _write_audit(db, user_id, "categorize_manual", entry_id, {"source": "update"})
    elif _category_requested(payload):
        _apply_patch_category(db, user_id, entry_id, payload, amount)
    reconcile_entry_debt(db, user_id, current, row)
    if "transfer_account_id" in payload:
        _apply_transfer_link(db, user_id, entry_id, payload["transfer_account_id"], amount, splits)
    elif any(key in payload for key in ("amount", "status", "processing", "posted_on")):
        _sync_linked_counterpart(db, user_id, entry_id, amount, row["status"], splits)
    row = _owned_entry(db, user_id, entry_id)
    _write_audit(db, user_id, "update", entry_id, {"amount": str(amount)})
    return _mutation_response(db, row, user_id)


LINKED_DELETE_DENIED = (
    "This transfer is linked to an account you cannot change. Nothing was deleted."
)


def _category_requested(payload: dict[str, Any]) -> bool:
    if payload.get("splits") is not None:
        return False
    raw_name = payload.get("category")
    if isinstance(raw_name, str) and raw_name.strip():
        return True
    raw_id = payload.get("category_id")
    return type(raw_id) is int and raw_id > 0


def _apply_patch_category(
    db: Connection,
    user_id: int,
    entry_id: int,
    payload: dict[str, Any],
    amount: Decimal,
) -> None:
    raw_id = payload.get("category_id")
    raw_name = payload.get("category")
    if type(raw_id) is int and raw_id > 0:
        category_id = raw_id
        found = db.execute(
            text("SELECT name FROM categories WHERE id = :id"),
            {"id": category_id},
        ).scalar()
        if found is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Category {category_id} not found",
            )
        category_name = str(found)
    else:
        category_name = str(raw_name).strip()
        category_id = _get_or_create_category(db, category_name)
    _assign_category(db, entry_id, category_id, abs(amount))
    _write_audit(
        db,
        user_id,
        "categorize_manual",
        entry_id,
        {"source": "update", "category_id": category_id, "category": category_name},
    )


def _assign_category(db: Connection, entry_id: int, category_id: int, amount: Decimal) -> None:
    db.execute(text("DELETE FROM ledger_splits WHERE entry_id = :entry_id"), {"entry_id": entry_id})
    db.execute(
        text(
            """
            INSERT INTO ledger_splits (entry_id, category_id, amount)
            VALUES (:entry_id, :category_id, :amount)
            """
        ),
        {"entry_id": entry_id, "category_id": category_id, "amount": amount},
    )
    # embeddings imports ledger; keep this import local to avoid a cycle.
    from app.domain.embeddings import upsert_entry_embedding

    upsert_entry_embedding(db, entry_id)


def categorize_rows(db: Connection, user_id: int, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Assign one category to each row in a single transaction.

    Every row must sit on an account the caller can write. One failure rejects
    the whole call, so a 403 or a bad category leaves every row unchanged.
    """
    if not rows:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="rows is required")
    if len(rows) > MAX_CATEGORIZE_ROWS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Max 500 rows per call",
        )
    parsed: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in rows:
        entry_id = int(item["id"])
        if entry_id in seen:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ids must be distinct")
        seen.add(entry_id)
        category_name = str(item.get("category") or "").strip()
        raw_category_id = item.get("category_id")
        if raw_category_id is None and not category_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="category_id or category is required",
            )
        parsed.append(
            {
                "id": entry_id,
                "category_id": None if raw_category_id is None else int(raw_category_id),
                "category": category_name or None,
            }
        )

    found = db.execute(
        text(
            """
            SELECT id, account_id, amount
            FROM ledger_entries
            WHERE id IN :ids
            """
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": [item["id"] for item in parsed]},
    ).mappings().all()
    by_id = {int(row["id"]): row for row in found}
    for item in parsed:
        if item["id"] not in by_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Ledger entry {item['id']} not found",
            )
    for item in parsed:
        account_id = int(by_id[item["id"]]["account_id"])
        if not user_owns_account(db, user_id, account_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    for item in parsed:
        if item["category_id"] is None:
            item["category_id"] = _get_or_create_category(db, str(item["category"]))
    category_ids = list({int(item["category_id"]) for item in parsed})
    names = db.execute(
        text("SELECT id, name FROM categories WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
        {"ids": category_ids},
    ).mappings().all()
    name_by_id = {int(row["id"]): str(row["name"]) for row in names}
    for item in parsed:
        if item["category_id"] not in name_by_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Category {item['category_id']} not found for row {item['id']}",
            )

    _lock_ledger_rows(db, [item["id"] for item in parsed])
    results: list[dict[str, Any]] = []
    with batch_span("embedder.embed", count=len(parsed)):
        for item in parsed:
            amount = abs(_as_decimal(by_id[item["id"]]["amount"]))
            _assign_category(db, item["id"], item["category_id"], amount)
            category_name = name_by_id[item["category_id"]]
            _write_audit(
                db,
                user_id,
                "categorize_manual",
                item["id"],
                {"category_id": item["category_id"], "category": category_name},
            )
            results.append(
                {
                    "id": item["id"],
                    "category_id": item["category_id"],
                    "category": category_name,
                    "ok": True,
                }
            )
    return {"changed": len(results), "results": results}


def _lock_ledger_rows(db: Connection, entry_ids: list[int]) -> None:
    ids = sorted({int(entry_id) for entry_id in entry_ids})
    if not ids:
        return
    db.execute(
        text("SELECT id FROM ledger_entries WHERE id IN :ids ORDER BY id FOR UPDATE").bindparams(
            bindparam("ids", expanding=True)
        ),
        {"ids": ids},
    )


def _audit_deleted_entry(
    db: Connection,
    row: Any,
    *,
    user_id: int | None,
    reason: str,
    matched_entry_id: int | None,
    batch_id: str | None,
) -> None:
    _write_audit(
        db,
        user_id,
        "delete",
        int(row["id"]),
        {
            "payee": row["payee"],
            "amount": str(_as_decimal(row["amount"]).quantize(CENTS)),
            "account_id": int(row["account_id"]),
            "reason": reason,
            "matched_entry_id": matched_entry_id,
            "batch_id": batch_id,
            "actor": user_id,
        },
    )


def _require_linked_delete_grants(
    db: Connection,
    user_id: int,
    row: Any,
    linked: dict[str, Any] | None,
) -> None:
    """Both accounts, before any unlink, match clear, debt reversal, or delete."""
    require_owned_account(db, user_id, int(row["account_id"]))
    if linked is not None and not user_owns_account(db, user_id, int(linked["account_id"])):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=LINKED_DELETE_DENIED)


def delete_entry_and_linked(
    db: Connection,
    entry_id: int,
    *,
    user_id: int | None = None,
    reason: str = "delete",
    matched_entry_id: int | None = None,
    batch_id: str | None = None,
) -> dict[str, Any] | None:
    """Remove one row and its transfer leg.

    A user flagged deny_ledger_delete is refused before this changes a row.
    Fulfillment, import removal, and projection retire all come through here.
    """
    raise_if_ledger_delete_denied(db, user_id)
    # Local import: floor reads ledger rows, and deleting a matched row releases it.
    from app.domain.floor import release_floor_match

    row = _load_entry(db, entry_id)
    linked = _load_linked(db, row["linked_entry_id"])
    if user_id is not None:
        _require_linked_delete_grants(db, user_id, row, linked)
    lock_ids = [int(row["id"])]
    if linked is not None:
        lock_ids.append(int(linked["id"]))
    _lock_ledger_rows(db, lock_ids)
    row = _load_entry(db, entry_id)
    linked = _load_linked(db, row["linked_entry_id"])
    if user_id is not None:
        _require_linked_delete_grants(db, user_id, row, linked)
        _guard_editor_leg(db, user_id, int(row["id"]))

    release_floor_match(db, entry_id)
    if user_id is not None:
        reverse_entry_debt(db, user_id, row)
    db.execute(
        text("UPDATE statement_lines SET matched_entry_id = NULL WHERE matched_entry_id = :entry_id"),
        {"entry_id": entry_id},
    )
    db.execute(
        text("UPDATE ledger_entries SET linked_entry_id = NULL WHERE id = :entry_id"),
        {"entry_id": entry_id},
    )
    if linked is not None:
        release_floor_match(db, int(linked["id"]))
        if user_id is not None:
            reverse_entry_debt(db, user_id, _load_entry(db, linked["id"]))
        db.execute(
            text("UPDATE statement_lines SET matched_entry_id = NULL WHERE matched_entry_id = :entry_id"),
            {"entry_id": linked["id"]},
        )
        db.execute(
            text("UPDATE ledger_entries SET linked_entry_id = NULL WHERE id = :entry_id"),
            {"entry_id": linked["id"]},
        )
        db.execute(text("DELETE FROM ledger_entries WHERE id = :entry_id"), {"entry_id": linked["id"]})
        _audit_deleted_entry(
            db,
            linked,
            user_id=user_id,
            reason=reason,
            matched_entry_id=matched_entry_id if matched_entry_id is not None else entry_id,
            batch_id=batch_id,
        )
    db.execute(text("DELETE FROM ledger_entries WHERE id = :entry_id"), {"entry_id": entry_id})
    _audit_deleted_entry(
        db,
        row,
        user_id=user_id,
        reason=reason,
        matched_entry_id=matched_entry_id,
        batch_id=batch_id,
    )
    return linked


DELETE_CONFIRM_NOTE = "Dry-run only. Nothing was deleted. Retry with confirm=true to delete."

SCHEDULED_ROW_DELETE_MESSAGE = (
    "This is a scheduled transaction — you can't delete it directly. Delete the schedule first."
)


def _live_schedule(db: Connection, entry_id: int) -> dict[str, int] | None:
    """Schedule that still owns this row. Archived schedules keep history and no longer block."""
    row = db.execute(
        text(
            """
            SELECT s.id AS scheduled_id, s.account_id
            FROM ledger_entries e
            INNER JOIN scheduled s ON s.id = e.scheduled_id
            WHERE e.id = :entry_id
              AND s.archived_at IS NULL
            """
        ),
        {"entry_id": entry_id},
    ).mappings().fetchone()
    if row is None:
        return None
    return {"scheduled_id": int(row["scheduled_id"]), "account_id": int(row["account_id"])}


def _refuse_scheduled_row_delete(
    db: Connection,
    entry_id: int,
    linked_entry_id: int | None,
) -> None:
    """Block a direct delete of a row a live schedule generated, including its transfer half."""
    schedule = _live_schedule(db, entry_id)
    if schedule is None and linked_entry_id is not None:
        schedule = _live_schedule(db, int(linked_entry_id))
    if schedule is None:
        return
    scheduled_id = schedule["scheduled_id"]
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "message": SCHEDULED_ROW_DELETE_MESSAGE,
            "scheduled_id": scheduled_id,
            "account_id": schedule["account_id"],
            "endpoint": f"DELETE /api/scheduled/{scheduled_id}?confirm=true",
        },
    )


def _guard_editor_delete_scope(db: Connection, user_id: int, current: Any, linked: dict[str, Any] | None) -> None:
    """Carved editors may delete only when every touched account is carved.

    That is the row, its transfer counterpart, and a live schedule's account
    and transfer account. Owners, and editors with no carve-out set, are unchanged.
    The statement document and reconcile run are not part of this delete.
    """
    accounts = [int(current["account_id"])]
    if linked is not None:
        accounts.append(int(linked["account_id"]))
    scheduled_ids = [current["scheduled_id"]] if current["scheduled_id"] is not None else []
    if linked is not None:
        linked_schedule = db.execute(
            text("SELECT scheduled_id FROM ledger_entries WHERE id = :entry_id"),
            {"entry_id": int(linked["id"])},
        ).scalar()
        if linked_schedule is not None:
            scheduled_ids.append(linked_schedule)
    for scheduled_id in scheduled_ids:
        schedule = db.execute(
            text(
                """
                SELECT account_id, transfer_account_id
                FROM scheduled
                WHERE id = :scheduled_id AND archived_at IS NULL
                """
            ),
            {"scheduled_id": int(scheduled_id)},
        ).fetchone()
        if schedule is None:
            continue
        accounts.append(int(schedule[0]))
        if schedule[1] is not None:
            accounts.append(int(schedule[1]))
    _guard_editor_accounts(db, user_id, *accounts)


UNRECONCILE_FIRST = "Unreconcile this statement before deleting the row."


def _refuse_carved_reconciled_delete(
    db: Connection,
    user_id: int,
    entry_id: int,
    linked_entry_id: int | None,
) -> None:
    """Carved editors cannot delete a row a statement still matches.

    Owners keep the existing delete. The check is read-only.
    """
    if _editor_subject(db, user_id) is None or not configured_pairs():
        return
    ids = [int(entry_id)]
    if linked_entry_id is not None:
        ids.append(int(linked_entry_id))
    for candidate in ids:
        matched = db.execute(
            text(
                """
                SELECT 1
                FROM ledger_entries
                WHERE id = :id AND statement_id IS NOT NULL
                UNION ALL
                SELECT 1
                FROM statement_lines
                WHERE matched_entry_id = :id
                LIMIT 1
                """
            ),
            {"id": candidate},
        ).first()
        if matched is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=UNRECONCILE_FIRST)


def preview_delete_entry(db: Connection, user_id: int, entry_id: int) -> dict[str, Any]:
    """Read-only preview for DELETE /api/ledger/{id} without confirm=true.

    Runs the same grant checks as the real delete (404 for a row you can't see,
    403 when the linked transfer half sits on an account you don't have), so a
    caller learns about a refusal before asking the user to confirm."""
    current = _owned_entry(db, user_id, entry_id)
    linked = _load_linked(db, current["linked_entry_id"])
    _require_linked_delete_grants(db, user_id, current, linked)
    _guard_editor_delete_scope(db, user_id, current, linked)
    _refuse_carved_reconciled_delete(db, user_id, int(current["id"]), current["linked_entry_id"])
    _refuse_scheduled_row_delete(db, int(current["id"]), current["linked_entry_id"])
    return {
        "dry_run": True,
        "confirm_required": True,
        "entry_id": int(current["id"]),
        "account_id": int(current["account_id"]),
        "would_delete": 2 if linked is not None else 1,
        "linked": linked,
        "note": DELETE_CONFIRM_NOTE,
    }


def delete_entry(db: Connection, user_id: int, entry_id: int) -> dict[str, Any]:
    current = _owned_entry(db, user_id, entry_id)
    linked_row = _load_linked(db, current["linked_entry_id"])
    _require_linked_delete_grants(db, user_id, current, linked_row)
    _guard_editor_delete_scope(db, user_id, current, linked_row)
    _refuse_carved_reconciled_delete(db, user_id, int(current["id"]), current["linked_entry_id"])
    _refuse_scheduled_row_delete(db, int(current["id"]), current["linked_entry_id"])
    account_id = current["account_id"]
    linked = delete_entry_and_linked(db, entry_id, user_id=user_id, reason="delete")
    return {
        "entry": None,
        "deleted_linked": linked,
        "snapshot": snapshot_payload(snapshot(db, account_id, business_today())),
    }


BACKUP_DOCS = "docs/ops/database-and-backups.md"


def _import_batch_match_rows(
    db: Connection,
    account_id: int,
    import_key: str,
    occurred_on_to: date | None,
) -> list[Any]:
    sql = """
        SELECT e.id, e.occurred_on, e.linked_entry_id
        FROM ledger_entries e
        WHERE e.account_id = :account_id
          AND e.import_key = :import_key
    """
    params: dict[str, Any] = {"account_id": account_id, "import_key": import_key}
    if occurred_on_to is not None:
        sql += " AND e.occurred_on <= :occurred_on_to"
        params["occurred_on_to"] = occurred_on_to
    sql += " ORDER BY e.occurred_on, e.id"
    return list(db.execute(text(sql), params).mappings().all())


def preview_import_batch_removal(
    db: Connection,
    user_id: int,
    account_id: int,
    import_key: str,
    occurred_on_to: date | None,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    key = import_key.strip()
    if not key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="import_key is required")
    rows = _import_batch_match_rows(db, account_id, key, occurred_on_to)
    entry_ids = [int(row["id"]) for row in rows]
    id_set = set(entry_ids)
    split_count = 0
    linked: list[dict[str, Any]] = []
    linked_account_ids: list[int] = []
    if entry_ids:
        split_count = int(
            db.execute(
                text("SELECT COUNT(*) FROM ledger_splits WHERE entry_id IN :entry_ids").bindparams(
                    bindparam("entry_ids", expanding=True)
                ),
                {"entry_ids": entry_ids},
            ).scalar_one()
        )
        seen_linked: set[int] = set()
        for row in rows:
            linked_id = row["linked_entry_id"]
            if linked_id is None:
                continue
            linked_id = int(linked_id)
            if linked_id in id_set or linked_id in seen_linked:
                continue
            counterpart = _load_linked(db, linked_id)
            if counterpart is None:
                continue
            seen_linked.add(linked_id)
            linked.append(counterpart)
            linked_account_ids.append(int(counterpart["account_id"]))
    occurred_dates = [row["occurred_on"] for row in rows]
    return {
        "account_id": account_id,
        "import_key": key,
        "occurred_on_to": _iso(occurred_on_to),
        "entries": len(entry_ids),
        "entry_ids": entry_ids,
        "splits": split_count,
        "linked_counterparts": len(linked),
        "linked_counterpart_account_ids": linked_account_ids,
        "occurred_on_min": _iso(min(occurred_dates)) if occurred_dates else None,
        "occurred_on_max": _iso(max(occurred_dates)) if occurred_dates else None,
        "statements_untouched": True,
        "backup_docs": BACKUP_DOCS,
    }


def remove_import_batch(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    account_id = int(payload["account_id"])
    import_key = str(payload["import_key"])
    occurred_on_to = payload.get("occurred_on_to")
    preview = preview_import_batch_removal(db, user_id, account_id, import_key, occurred_on_to)
    if payload.get("confirm") is not True:
        return {
            **{key: value for key, value in preview.items() if key != "entry_ids"},
            "dry_run": True,
            "confirm_required": True,
            "note": "Dry-run only. Backup first (docs/ops/database-and-backups.md), then retry with confirm: true.",
        }

    removed: set[int] = set()
    for entry_id in preview["entry_ids"]:
        if entry_id in removed:
            continue
        try:
            result = delete_entry(db, user_id, entry_id)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                continue
            raise
        removed.add(entry_id)
        linked = result.get("deleted_linked")
        if linked is not None:
            removed.add(int(linked["id"]))
    target_ids = set(preview["entry_ids"])
    deleted_entries = len(removed & target_ids)
    deleted_linked = len(removed - target_ids)

    _write_audit(
        db,
        user_id,
        "delete_import_batch",
        account_id,
        {
            "import_key": preview["import_key"],
            "occurred_on_to": preview["occurred_on_to"],
            "deleted_entries": deleted_entries,
            "deleted_linked": deleted_linked,
        },
    )
    return {
        "dry_run": False,
        "account_id": account_id,
        "import_key": preview["import_key"],
        "occurred_on_to": preview["occurred_on_to"],
        "deleted_entries": deleted_entries,
        "deleted_linked": deleted_linked,
        "statements_untouched": True,
        "backup_docs": BACKUP_DOCS,
        "snapshot": snapshot_payload(snapshot(db, account_id, business_today())),
    }
