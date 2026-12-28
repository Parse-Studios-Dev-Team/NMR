"""Map a bank-feed file onto NMR ledger rows.

The file is the one the owner already has. This module does not call a bank.
Plaid's positive amount is an outflow, so those amounts are flipped to NMR's
signed amounts (negative = out, positive = in). Rows are written through
``import_batch`` in chunks of 100.

``find_matched_existing`` uses the ledger duplicate matcher. A row already on
the account with the same posted or occurred date, amount, and normalized
payee is counted in ``matched_existing`` and is not inserted again. Replay of
the same import_key and client_id stays on the batch idempotency path and is
not counted as ``matched_existing``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.engine import Connection

from app.domain.ledger import _duplicate_candidates, import_batch, same_import_duplicate
from app.domain.money import strict_money
from app.models.accounts import MAX_BANK_FEED_CONTENT_CHARS
from app.utils.account_access import require_owned_account

CHUNK_SIZE = 100
FEED_FORMATS = ("csv", "plaid_json")
ZERO_AMOUNT = "amount must be signed (negative = out); zero is rejected"

_HEADER_ALIASES = {
    "occurred_on": "occurred_on",
    "date": "occurred_on",
    "transaction date": "occurred_on",
    "trans date": "occurred_on",
    "posted_on": "posted_on",
    "posted date": "posted_on",
    "post date": "posted_on",
    "posting date": "posted_on",
    "posted": "posted_on",
    "payee": "payee",
    "description": "payee",
    "name": "payee",
    "merchant": "payee",
    "memo": "memo",
    "amount": "amount",
    "amt": "amount",
    "debit": "debit",
    "withdrawal": "debit",
    "credit": "credit",
    "deposit": "credit",
    "client_id": "client_id",
    "transaction_id": "client_id",
    "id": "client_id",
    "fitid": "client_id",
    "direction": "direction",
}


@dataclass
class ParsedBankFeed:
    entries: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    removed_pending_ids: list[str] = field(default_factory=list)


def parse_money(value: object) -> Decimal:
    """Signed cents. A third decimal or an amount past the cap is a row error."""
    if isinstance(value, bool) or value is None:
        raise ValueError("amount is required")
    if isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, float):
        text = format(Decimal(str(value)), "f")
    elif isinstance(value, int):
        text = str(value)
    else:
        text = str(value).strip().replace("$", "").replace(",", "").replace(" ", "")
        if not text:
            raise ValueError("amount is required")
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1].strip()
            if text and not text.startswith("-"):
                text = f"-{text}"
    return strict_money(text)


def parse_feed_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        raise ValueError("date is required")
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognized date {text}")


def parse_bank_feed(fmt: str, content: str) -> ParsedBankFeed:
    kind = (fmt or "").strip().lower()
    if kind not in FEED_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="format must be csv or plaid_json",
        )
    text = content if isinstance(content, str) else ""
    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")
    if len(text) > MAX_BANK_FEED_CONTENT_CHARS:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="content is too large",
        )
    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="content is required",
        )
    if kind == "csv":
        return _parse_csv(text)
    return _parse_plaid(text)


def find_matched_existing(
    db: Connection,
    account_id: int,
    entries: list[dict[str, Any]],
    import_key: str | None = None,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Rows already on the account under a different client id.

    Uses the ledger duplicate matcher (posted or occurred date, amount, and
    normalized payee). Each existing row is matched at most once. A replay of
    this same import_key and client_id is claimed here so a new identical row
    cannot match it, then left for the batch idempotency path. It is not
    counted in the matched list. The second value is the existing row ids claimed.
    """
    if not entries:
        return [], []
    candidates = _duplicate_candidates(db, account_id)
    used: set[int] = set()
    identity_client_ids: set[str] = set()
    if import_key is not None:
        for entry in entries:
            client_id = str(entry.get("client_id") or "")
            if not client_id:
                continue
            for candidate in candidates:
                if (
                    str(candidate.get("import_key") or "") == import_key
                    and str(candidate.get("client_id") or "") == client_id
                ):
                    used.add(int(candidate["id"]))
                    identity_client_ids.add(client_id)
                    break
    matched: list[dict[str, Any]] = []
    for entry in entries:
        client_id = str(entry.get("client_id") or "")
        if client_id in identity_client_ids:
            continue
        for candidate in candidates:
            candidate_id = int(candidate["id"])
            if candidate_id in used:
                continue
            if same_import_duplicate(entry, candidate):
                matched.append(entry)
                used.add(candidate_id)
                break
    return matched, sorted(used)


def import_bank_feed(
    db: Connection,
    user_id: int,
    account_id: int,
    fmt: str,
    content: str,
    import_key: str | None = None,
) -> dict[str, Any]:
    parsed = parse_bank_feed(fmt, content)
    require_owned_account(db, user_id, account_id)
    key = (import_key or "").strip() or "bank-feed"
    if len(key) > 255:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="import_key must be 255 characters or fewer",
        )

    matched, used_ids = find_matched_existing(db, account_id, parsed.entries, import_key=key)
    matched_ids = {str(row.get("client_id")) for row in matched}
    entries = [row for row in parsed.entries if str(row["client_id"]) not in matched_ids]
    if not entries and not parsed.removed_pending_ids and not parsed.errors and not matched:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="no transactions in the bank feed",
        )

    created = 0
    skipped = 0
    chunks = _chunks(entries, CHUNK_SIZE)
    if not chunks and parsed.removed_pending_ids:
        chunks = [[]]
    for index, chunk in enumerate(chunks):
        payload: dict[str, Any] = {
            "account_id": account_id,
            "import_key": key,
            "default_status": "cleared",
            "entries": chunk,
        }
        if index == 0 and parsed.removed_pending_ids:
            payload["removed_pending_ids"] = list(parsed.removed_pending_ids)
        if not chunk and not payload.get("removed_pending_ids"):
            continue
        result = import_batch(db, user_id, payload, consumed_match_ids=set(used_ids))
        created += len(result.get("created") or [])
        skipped += len(result.get("existing") or []) + len(result.get("updated") or [])
    return {
        "created": created,
        "skipped": skipped,
        "errors": len(parsed.errors),
        "matched_existing": len(matched),
        "error_details": parsed.errors,
    }


def _parse_plaid(content: str) -> ParsedBankFeed:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"plaid_json content is not valid JSON: {exc.msg}",
        ) from exc
    parsed = ParsedBankFeed()
    if isinstance(payload, list):
        rows = payload
        removed: list[Any] = []
    elif isinstance(payload, dict):
        rows = []
        for key in ("transactions", "added", "modified"):
            block = payload.get(key) or []
            if not isinstance(block, list):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"plaid_json {key} must be a list",
                )
            rows.extend(block)
        removed = list(payload.get("removed") or [])
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="plaid_json content must be an object or a list",
        )
    for item in removed:
        if isinstance(item, str) and item.strip():
            parsed.removed_pending_ids.append(item.strip())
        elif isinstance(item, dict):
            transaction_id = str(item.get("transaction_id") or "").strip()
            if transaction_id:
                parsed.removed_pending_ids.append(transaction_id)
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            parsed.errors.append({"index": index, "detail": "transaction must be an object"})
            continue
        try:
            parsed.entries.append(_map_plaid_transaction(row))
        except ValueError as exc:
            parsed.errors.append({"index": index, "detail": str(exc)})
    return parsed


def _map_plaid_transaction(row: dict[str, Any]) -> dict[str, Any]:
    client_id = str(row.get("transaction_id") or "").strip()
    if not client_id:
        raise ValueError("transaction_id is required")
    if "amount" not in row or row.get("amount") is None or row.get("amount") == "":
        raise ValueError("amount is required")
    plaid_amount = parse_money(row["amount"])
    amount = -plaid_amount
    if amount == 0:
        raise ValueError(ZERO_AMOUNT)
    pending = bool(row.get("pending"))
    posted_raw = row.get("date")
    occurred_raw = row.get("authorized_date") or posted_raw
    if not occurred_raw:
        raise ValueError("date is required")
    occurred_on = parse_feed_date(occurred_raw)
    posted_on = None if pending or not posted_raw else parse_feed_date(posted_raw)
    pending_id = row.get("pending_transaction_id")
    pending_transaction_id = str(pending_id).strip() if pending_id else None
    return {
        "client_id": client_id[:255],
        "payee": _first_text(row.get("merchant_name"), row.get("name"), row.get("payee")),
        "amount": amount,
        "occurred_on": occurred_on,
        "posted_on": posted_on,
        "status": "planned" if pending else "cleared",
        "pending_transaction_id": pending_transaction_id,
        "memo": _first_text(row.get("memo")),
    }


def _parse_csv(content: str) -> ParsedBankFeed:
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="csv needs a header row",
        )
    columns: dict[str, str] = {}
    for raw in reader.fieldnames:
        if raw is None:
            continue
        canonical = _HEADER_ALIASES.get(raw.strip().lower())
        if canonical and canonical not in columns:
            columns[canonical] = raw
    if "occurred_on" not in columns and "posted_on" not in columns:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="csv needs a date column",
        )
    if "amount" not in columns and "debit" not in columns and "credit" not in columns:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="csv needs an amount column or debit and credit columns",
        )
    parsed = ParsedBankFeed()
    seen: dict[str, int] = {}
    for index, raw_row in enumerate(reader):
        if raw_row is None or not any(str(value or "").strip() for value in raw_row.values()):
            continue
        try:
            parsed.entries.append(_map_csv_row(raw_row, columns, seen))
        except ValueError as exc:
            parsed.errors.append({"index": index, "detail": str(exc)})
    return parsed


def _map_csv_row(
    row: dict[str, Any],
    columns: dict[str, str],
    seen: dict[str, int],
) -> dict[str, Any]:
    occurred_text = _cell(row, columns, "occurred_on") or _cell(row, columns, "posted_on")
    posted_text = _cell(row, columns, "posted_on") or occurred_text
    if not occurred_text:
        raise ValueError("date is required")
    occurred_on = parse_feed_date(occurred_text)
    posted_on = parse_feed_date(posted_text)
    amount = _csv_amount(row, columns)
    if amount == 0:
        raise ValueError(ZERO_AMOUNT)
    payee = _first_text(_cell(row, columns, "payee"))
    client_id = _cell(row, columns, "client_id")
    if not client_id:
        identity = f"{occurred_on.isoformat()}|{posted_on.isoformat()}|{payee}|{amount}"
        seen[identity] = seen.get(identity, 0) + 1
        digest = hashlib.sha256(f"{identity}|{seen[identity]}".encode()).hexdigest()[:16]
        client_id = f"csv-{digest}"
    return {
        "client_id": client_id[:255],
        "payee": payee,
        "amount": amount,
        "occurred_on": occurred_on,
        "posted_on": posted_on,
        "status": "cleared",
        "pending_transaction_id": None,
        "memo": _first_text(_cell(row, columns, "memo")),
    }


def _csv_amount(row: dict[str, Any], columns: dict[str, str]) -> Decimal:
    if "debit" in columns or "credit" in columns:
        debit_text = _cell(row, columns, "debit")
        credit_text = _cell(row, columns, "credit")
        if debit_text and credit_text:
            raise ValueError("a row cannot have both a debit and a credit")
        if debit_text:
            return -abs(parse_money(debit_text))
        if credit_text:
            return abs(parse_money(credit_text))
        raise ValueError("amount is required")
    text = _cell(row, columns, "amount")
    if not text:
        raise ValueError("amount is required")
    amount = parse_money(text)
    direction = _cell(row, columns, "direction").lower()
    if direction in {"debit", "out", "withdrawal"} and amount > 0:
        amount = -amount
    elif direction in {"credit", "in", "deposit"} and amount < 0:
        amount = -amount
    return amount


def _cell(row: dict[str, Any], columns: dict[str, str], name: str) -> str:
    header = columns.get(name)
    if header is None:
        return ""
    value = row.get(header)
    if value is None:
        return ""
    return str(value).strip()


def _first_text(*values: object) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text[:255]
    return None


def _chunks(items: list[Any], size: int) -> list[list[Any]]:
    return [items[start : start + size] for start in range(0, len(items), size)]
