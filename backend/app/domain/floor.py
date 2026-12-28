"""Cash safety floor reserved inside Personal Checking. NMR-493.

Floor transfers are not ledger rows. They never change available(), projected(),
envelope assigned/spent/remaining, or month flow. Scheduled floor transfers are
transfers out of checking, not raises of the Home chart floor. The chart line
and Safe to Spend use resolve_cash_floor, the higher of the opening and the
emergency floor.
That read does not write. A checking sweep is a ledger outflow and is not one
of these transfers.

Matching rule: a scheduled transfer becomes Done only when a cleared imported
inflow on the same account covers it.

- source is import and status is cleared (a manual row or a Processing row does not)
- the row is not a linked transfer (linked inflows are not new checking cash)
- payee agrees with the transfer payee or its bank alias, via bank_payee_matches
- the imported amount is positive and at least the floor slice (a paycheck can
  fund a smaller reservation; exact cents are not required)
- occurred_on is in the same calendar month and within FULFILL_WINDOW_DAYS
- one imported row completes at most one transfer (closest date, then lowest id)

A transfer never completes just because its date arrived. Past the date with no
match, it stays scheduled and reads as late.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import available, business_today
from app.domain.budget_math import parse_month
from app.domain.scheduled import FULFILL_WINDOW_DAYS, bank_payee_matches
from app.domain.transfers import PERSONAL_NAME
from app.utils.account_access import require_owned_account

ZERO = Decimal("0.00")
CENTS = Decimal("0.01")
DEFAULT_EMERGENCY_FLOOR = Decimal("1000.00")
DEFAULT_CHECKING_THRESHOLD = Decimal("1500.00")
DEFAULT_SWEEP_STEP = Decimal("500.00")
# October 2026 starts at $50. The Home chart line and Safe to Spend stay at this
# opening. Scheduled floor transfers are transfers out, not floor raises (see
# floor_line). Editing it does not change available(), projected(), or envelope
# spending.
DEFAULT_OPENING = Decimal("50.00")
DEFAULT_OPENING_ON = date(2026, 10, 1)


def resolve_cash_floor(opening: Decimal | None, emergency: Decimal | None) -> Decimal:
    """Cash Floor is the higher of the opening and emergency floors.

    A missing side leaves the other. Both missing is the default opening.
    The lower of the two is never the Cash Floor, so a higher emergency
    floor cannot silently drop to a smaller opening.
    """
    present = [amount for amount in (opening, emergency) if amount is not None]
    if not present:
        return DEFAULT_OPENING
    return max(present)


def _cents(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENTS)


def _text_money(value: object) -> str:
    return f"{_cents(value):.2f}"


def _reminder_dollars(amount: Decimal) -> str:
    whole = amount.quantize(Decimal("1"))
    if amount == whole:
        return f"${int(whole):,}"
    return f"${_cents(amount):,.2f}"


def floor_balance(opening: Decimal, done_transfers: Decimal) -> Decimal:
    """Reserved floor is the carried-in opening plus Done transfers. Never a withdrawal."""
    return _cents(opening) + _cents(done_transfers)


def sweep_reminder(
    checking_available: Decimal,
    *,
    threshold: Decimal,
    step: Decimal,
) -> str | None:
    """One sweep step, once checking sits at least a full step above the threshold.

    The reminder names the step, not the whole excess. It is text only.
    """
    available_amount = _cents(checking_available)
    threshold_amount = _cents(threshold)
    step_amount = _cents(step)
    if step_amount <= ZERO:
        return None
    if available_amount < threshold_amount + step_amount:
        return None
    return f"{_reminder_dollars(step_amount)} could go to X Money"


def floor_row_matches(
    *,
    transfer_amount: Decimal,
    transfer_on: date,
    transfer_payee: str,
    transfer_alias: str | None,
    entry_amount: Decimal,
    entry_on: date,
    entry_payee: str | None,
    entry_source: str | None,
    entry_status: str | None,
    entry_linked: bool,
) -> bool:
    if entry_linked or entry_source != "import" or entry_status != "cleared":
        return False
    amount = _cents(entry_amount)
    needed = _cents(transfer_amount)
    if needed <= ZERO or amount <= ZERO or amount < needed:
        return False
    if transfer_on.year != entry_on.year or transfer_on.month != entry_on.month:
        return False
    if abs((entry_on - transfer_on).days) > FULFILL_WINDOW_DAYS:
        return False
    return bank_payee_matches(transfer_payee, entry_payee, transfer_alias)


def projected_floor_points(
    month_start: date,
    balance: Decimal,
    scheduled: list[tuple[date, Decimal]],
) -> list[dict[str, str]]:
    """Flat at the done balance, stepping up on each still-scheduled date in the month."""
    last = monthrange(month_start.year, month_start.month)[1]
    steps = sorted(
        (day, _cents(amount))
        for day, amount in scheduled
        if day.year == month_start.year and day.month == month_start.month
    )
    points: list[dict[str, str]] = []
    extra = ZERO
    index = 0
    base = _cents(balance)
    for day_number in range(1, last + 1):
        current = date(month_start.year, month_start.month, day_number)
        while index < len(steps) and steps[index][0] <= current:
            extra += steps[index][1]
            index += 1
        points.append({"date": current.isoformat(), "floor": _text_money(base + extra)})
    return points


def transfer_timing(status: str, scheduled_on: date, today: date) -> str:
    if status == "done":
        return "done"
    if scheduled_on < today:
        return "late"
    return "scheduled"


def _month_end(month_start: date) -> date:
    return date(month_start.year, month_start.month, monthrange(month_start.year, month_start.month)[1])


def _require_personal_checking(db: Connection, user_id: int, account_id: int) -> None:
    require_owned_account(db, user_id, account_id)
    name = db.execute(
        text("SELECT name FROM accounts WHERE id = :account_id"),
        {"account_id": account_id},
    ).scalar_one_or_none()
    if name != PERSONAL_NAME:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Floor is reserved inside Personal Checking",
        )


def _policy_amounts(db: Connection) -> dict[str, Decimal]:
    row = db.execute(
        text(
            """
            SELECT emergency_floor, checking_threshold, sweep_step
            FROM floor_policy
            WHERE id = 1
            """
        )
    ).mappings().one_or_none()
    if row is None:
        db.execute(
            text(
                """
                INSERT INTO floor_policy (id, emergency_floor, checking_threshold, sweep_step)
                VALUES (1, :emergency_floor, :checking_threshold, :sweep_step)
                """
            ),
            {
                "emergency_floor": DEFAULT_EMERGENCY_FLOOR,
                "checking_threshold": DEFAULT_CHECKING_THRESHOLD,
                "sweep_step": DEFAULT_SWEEP_STEP,
            },
        )
        return {
            "emergency_floor": DEFAULT_EMERGENCY_FLOOR,
            "checking_threshold": DEFAULT_CHECKING_THRESHOLD,
            "sweep_step": DEFAULT_SWEEP_STEP,
        }
    return {
        "emergency_floor": _cents(row["emergency_floor"]),
        "checking_threshold": _cents(row["checking_threshold"]),
        "sweep_step": _cents(row["sweep_step"]),
    }


def _opening(db: Connection) -> tuple[Decimal, date]:
    """Household opening. Inserts the October 2026 $50 seed only when the row is missing."""
    row = db.execute(
        text("SELECT amount, effective_on FROM floor_opening WHERE id = 1")
    ).mappings().one_or_none()
    inserted = row is None
    if row is None:
        db.execute(
            text(
                """
                INSERT INTO floor_opening (id, effective_on, amount)
                VALUES (1, :effective_on, :amount)
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {"effective_on": DEFAULT_OPENING_ON, "amount": DEFAULT_OPENING},
        )
        row = db.execute(
            text("SELECT amount, effective_on FROM floor_opening WHERE id = 1")
        ).mappings().one()
    amount = _cents(row["amount"])
    if inserted:
        emergency = db.execute(
            text("SELECT emergency_floor FROM floor_policy WHERE id = 1")
        ).scalar()
        db.execute(
            text("UPDATE floor_policy SET cash_floor = :amount WHERE id = 1"),
            {
                "amount": resolve_cash_floor(
                    amount, None if emergency is None else _cents(emergency)
                )
            },
        )
    return amount, _as_date(row["effective_on"])


def cash_floor_amount(db: Connection) -> Decimal:
    """The one Cash Floor. An explicit save wins, including zero.

    Until someone saves a number, it is the higher of the opening and the
    emergency floor. A saved number is not raised back up to that emergency.
    """
    row = db.execute(
        text("SELECT cash_floor, cash_floor_custom FROM floor_policy WHERE id = 1")
    ).mappings().one_or_none()
    if row is not None and row["cash_floor_custom"]:
        return _cents(row["cash_floor"])
    opening_row = db.execute(text("SELECT amount FROM floor_opening WHERE id = 1")).scalar()
    emergency_row = None if row is None else db.execute(
        text("SELECT emergency_floor FROM floor_policy WHERE id = 1")
    ).scalar()
    opening = None if opening_row is None else _cents(opening_row)
    emergency = None if emergency_row is None else _cents(emergency_row)
    return resolve_cash_floor(opening, emergency)


def policy_payload(db: Connection) -> dict[str, str]:
    amounts = _policy_amounts(db)
    opening_amount, opening_on = _opening(db)
    payload = {key: _text_money(value) for key, value in amounts.items()}
    payload["opening_amount"] = _text_money(opening_amount)
    payload["opening_on"] = opening_on.isoformat()
    payload["cash_floor"] = _text_money(cash_floor_amount(db))
    return payload


def save_policy(db: Connection, payload: dict[str, Any]) -> dict[str, str]:
    emergency = _cents(payload["emergency_floor"])
    threshold = _cents(payload["checking_threshold"])
    step = _cents(payload["sweep_step"])
    if emergency < ZERO or threshold <= ZERO or step <= ZERO:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Emergency floor must be zero or more. Checking threshold and sweep step must be above zero.",
        )
    _policy_amounts(db)
    db.execute(
        text(
            """
            UPDATE floor_policy
            SET emergency_floor = :emergency_floor,
                checking_threshold = :checking_threshold,
                sweep_step = :sweep_step
            WHERE id = 1
            """
        ),
        {
            "emergency_floor": emergency,
            "checking_threshold": threshold,
            "sweep_step": step,
        },
    )
    opening_amount = payload.get("opening_amount")
    opening_on = payload.get("opening_on")
    if opening_amount is not None:
        if opening_on is None:
            _current, opening_on = _opening(db)
        amount = _cents(opening_amount)
        if amount < ZERO:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Opening balance cannot be negative. Floor never withdraws.",
            )
        _opening(db)
        db.execute(
            text(
                """
                UPDATE floor_opening
                SET amount = :amount, effective_on = :effective_on
                WHERE id = 1
                """
            ),
            {"amount": amount, "effective_on": _as_date(opening_on)},
        )
    if "cash_floor" in payload and payload.get("cash_floor") is not None:
        amount = _cents(payload["cash_floor"])
        if amount < ZERO:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cash floor must be zero or more.",
            )
        db.execute(
            text(
                """
                UPDATE floor_policy
                SET cash_floor = :amount, cash_floor_custom = true
                WHERE id = 1
                """
            ),
            {"amount": amount},
        )
    return policy_payload(db)


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _moves(db: Connection, transfer_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, old_date, new_date, note, moved_at
            FROM floor_transfer_moves
            WHERE floor_transfer_id = :transfer_id
            ORDER BY id DESC
            """
        ),
        {"transfer_id": transfer_id},
    ).mappings().all()
    moves: list[dict[str, Any]] = []
    for row in rows:
        moved_at = row["moved_at"]
        moves.append(
            {
                "id": int(row["id"]),
                "old_date": _as_date(row["old_date"]).isoformat(),
                "new_date": _as_date(row["new_date"]).isoformat(),
                "note": row["note"],
                "moved_at": moved_at.isoformat() if hasattr(moved_at, "isoformat") else str(moved_at),
            }
        )
    return moves


def read_floor(db: Connection, user_id: int, account_id: int, month: str, today: date | None = None) -> dict[str, Any]:
    _require_personal_checking(db, user_id, account_id)
    month_start = parse_month(month)
    today = today or business_today()
    policy = _policy_amounts(db)
    opening_amount, opening_on = _opening(db)
    policy["cash_floor"] = resolve_cash_floor(opening_amount, policy["emergency_floor"])
    month_end = _month_end(month_start)
    applies = opening_on <= month_end
    done = _cents(
        db.execute(
            text(
                """
                SELECT COALESCE(SUM(amount), 0)
                FROM floor_transfers
                WHERE account_id = :account_id AND status = 'done'
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    )
    balance = floor_balance(opening_amount if applies else ZERO, done)
    checking = available(db, account_id, today, today=today)
    rows = db.execute(
        text(
            """
            SELECT id, amount, scheduled_on, label, payee, bank_payee_alias, status, matched_entry_id
            FROM floor_transfers
            WHERE account_id = :account_id
              AND scheduled_on >= :start
              AND scheduled_on <= :end
            ORDER BY scheduled_on, id
            """
        ),
        {"account_id": account_id, "start": month_start, "end": _month_end(month_start)},
    ).mappings().all()
    transfers: list[dict[str, Any]] = []
    scheduled_steps: list[tuple[date, Decimal]] = []
    for row in rows:
        scheduled_on = _as_date(row["scheduled_on"])
        state = str(row["status"])
        if state == "scheduled":
            scheduled_steps.append((scheduled_on, _cents(row["amount"])))
        transfers.append(
            {
                "id": int(row["id"]),
                "amount": _text_money(row["amount"]),
                "scheduled_on": scheduled_on.isoformat(),
                "label": row["label"],
                "payee": row["payee"],
                "bank_payee_alias": row["bank_payee_alias"],
                "status": state,
                "timing": transfer_timing(state, scheduled_on, today),
                "matched_entry_id": int(row["matched_entry_id"]) if row["matched_entry_id"] is not None else None,
                "moves": _moves(db, int(row["id"])),
            }
        )
    projection = projected_floor_points(month_start, balance, scheduled_steps)
    return {
        "account_id": account_id,
        "account_name": PERSONAL_NAME,
        "month": month_start.strftime("%Y-%m"),
        "policy": {key: _text_money(value) for key, value in policy.items()},
        "balance": _text_money(balance),
        "opening": {
            "amount": _text_money(opening_amount),
            "effective_on": opening_on.isoformat(),
            "applies": applies,
            "month_amount": projection[0]["floor"] if projection else _text_money(balance),
        },
        "checking_available": _text_money(checking),
        "sweep_reminder": sweep_reminder(
            checking,
            threshold=policy["checking_threshold"],
            step=policy["sweep_step"],
        ),
        "transfers": transfers,
        "month_ending": projection[-1]["floor"] if projection else _text_money(balance),
        "projection": projection,
    }


def _clean_text(value: object, field: str, limit: int) -> str:
    text_value = str(value or "").strip()
    if not text_value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{field} is required")
    if len(text_value) > limit:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{field} is too long")
    return text_value


def create_transfer(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    account_id = int(payload["account_id"])
    _require_personal_checking(db, user_id, account_id)
    amount = _cents(payload["amount"])
    if amount <= ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Floor transfers must be money in")
    label = _clean_text(payload.get("label"), "Reason", 120)
    payee = _clean_text(payload.get("payee"), "Bank payee", 255)
    alias_raw = str(payload.get("bank_payee_alias") or "").strip()
    alias = alias_raw or None
    scheduled_on = _as_date(payload["scheduled_on"])
    db.execute(
        text(
            """
            INSERT INTO floor_transfers (
                account_id, amount, scheduled_on, label, payee, bank_payee_alias, status
            )
            VALUES (
                :account_id, :amount, :scheduled_on, :label, :payee, :bank_payee_alias, 'scheduled'
            )
            """
        ),
        {
            "account_id": account_id,
            "amount": amount,
            "scheduled_on": scheduled_on,
            "label": label,
            "payee": payee,
            "bank_payee_alias": alias,
        },
    )
    match_open_floor_transfers(db, account_id)
    return read_floor(db, user_id, account_id, scheduled_on.strftime("%Y-%m"))


def _load_transfer(db: Connection, transfer_id: int) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, account_id, amount, scheduled_on, label, payee, bank_payee_alias, status
            FROM floor_transfers
            WHERE id = :transfer_id
            """
        ),
        {"transfer_id": transfer_id},
    ).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Floor transfer not found")
    return dict(row)


def move_transfer(
    db: Connection,
    user_id: int,
    transfer_id: int,
    payload: dict[str, Any],
    month: str | None = None,
) -> dict[str, Any]:
    row = _load_transfer(db, transfer_id)
    account_id = int(row["account_id"])
    _require_personal_checking(db, user_id, account_id)
    if row["status"] != "scheduled":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A done floor transfer cannot be moved",
        )
    old_date = _as_date(row["scheduled_on"])
    new_date = _as_date(payload["scheduled_on"])
    note_raw = str(payload.get("note") or "").strip()
    if len(note_raw) > 280:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Note is too long")
    note = note_raw or None
    recorded: dict[str, Any] | None = None
    if new_date != old_date or note is not None:
        move_id = db.execute(
            text(
                """
                INSERT INTO floor_transfer_moves (
                    floor_transfer_id, old_date, new_date, note, moved_by
                )
                VALUES (:transfer_id, :old_date, :new_date, :note, :moved_by)
                RETURNING id, moved_at
                """
            ),
            {
                "transfer_id": transfer_id,
                "old_date": old_date,
                "new_date": new_date,
                "note": note,
                "moved_by": user_id,
            },
        ).mappings().one()
        recorded = {
            "id": int(move_id["id"]),
            "floor_transfer_id": transfer_id,
            "old_date": old_date.isoformat(),
            "new_date": new_date.isoformat(),
            "note": note,
            "moved_at": move_id["moved_at"].isoformat(),
        }
    if new_date != old_date:
        db.execute(
            text("UPDATE floor_transfers SET scheduled_on = :scheduled_on WHERE id = :transfer_id"),
            {"scheduled_on": new_date, "transfer_id": transfer_id},
        )
    match_open_floor_transfers(db, account_id)
    view_month = month or new_date.strftime("%Y-%m")
    body = read_floor(db, user_id, account_id, view_month)
    body["move"] = recorded
    return body


def match_open_floor_transfers(db: Connection, account_id: int) -> list[int]:
    """Complete scheduled floor transfers from cleared imported inflows. Returns matched transfer ids."""
    name = db.execute(
        text("SELECT name FROM accounts WHERE id = :account_id"),
        {"account_id": account_id},
    ).scalar_one_or_none()
    if name != PERSONAL_NAME:
        return []
    transfers = db.execute(
        text(
            """
            SELECT id, amount, scheduled_on, payee, bank_payee_alias
            FROM floor_transfers
            WHERE account_id = :account_id AND status = 'scheduled'
            ORDER BY scheduled_on, id
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    if not transfers:
        return []
    entries = db.execute(
        text(
            """
            SELECT id, amount, occurred_on, payee, source, status, linked_entry_id
            FROM ledger_entries
            WHERE account_id = :account_id
              AND status = 'cleared'
              AND source = 'import'
              AND amount > 0
              AND linked_entry_id IS NULL
              AND NOT EXISTS (
                SELECT 1 FROM floor_transfers taken
                WHERE taken.matched_entry_id = ledger_entries.id
              )
            ORDER BY occurred_on, id
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    used: set[int] = set()
    matched: list[int] = []
    for transfer in transfers:
        best: dict[str, Any] | None = None
        best_key: tuple[int, int] | None = None
        transfer_on = _as_date(transfer["scheduled_on"])
        for entry in entries:
            entry_id = int(entry["id"])
            if entry_id in used:
                continue
            entry_on = _as_date(entry["occurred_on"])
            if not floor_row_matches(
                transfer_amount=_cents(transfer["amount"]),
                transfer_on=transfer_on,
                transfer_payee=str(transfer["payee"]),
                transfer_alias=transfer["bank_payee_alias"],
                entry_amount=_cents(entry["amount"]),
                entry_on=entry_on,
                entry_payee=entry["payee"],
                entry_source=entry["source"],
                entry_status=entry["status"],
                entry_linked=entry["linked_entry_id"] is not None,
            ):
                continue
            key = (abs((entry_on - transfer_on).days), entry_id)
            if best_key is None or key < best_key:
                best = dict(entry)
                best_key = key
        if best is None:
            continue
        entry_id = int(best["id"])
        db.execute(
            text(
                """
                UPDATE floor_transfers
                SET status = 'done', matched_entry_id = :entry_id
                WHERE id = :transfer_id AND status = 'scheduled'
                """
            ),
            {"entry_id": entry_id, "transfer_id": int(transfer["id"])},
        )
        used.add(entry_id)
        matched.append(int(transfer["id"]))
    return matched


def release_floor_match(db: Connection, entry_id: int) -> None:
    """Deleting the imported bank row puts the floor transfer back to Scheduled."""
    db.execute(
        text(
            """
            UPDATE floor_transfers
            SET status = 'scheduled', matched_entry_id = NULL
            WHERE matched_entry_id = :entry_id
            """
        ),
        {"entry_id": entry_id},
    )
