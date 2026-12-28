"""Scheduled templates. Materialize planned ledger rows on occurred_on."""

from __future__ import annotations

import re
from calendar import monthrange
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.auth.deps import raise_if_ledger_delete_denied
from app.auth.personal_deployment import personal_deployment
from app.config import get_settings
from app.domain.balance import business_today, is_processing_row, processing_sql
from app.domain.debts import require_owned_debt
from app.domain.ledger import (
    LINKED_DELETE_DENIED,
    _as_decimal,
    _editor_subject,
    _get_or_create_category,
    _owned_entry,
    _replace_splits,
    create_linked_counterpart,
    delete_entry_and_linked,
)
from app.domain.income_type import classify_income_type
from app.domain.ledger_write_carveout import configured_pairs, pair_allowed
from app.domain.occurrence_reconcile import occurrence_resolved, sets_schedule_anchor
from app.domain.tracing import batch_span
from app.utils.account_access import (
    apply_household_account_limit,
    require_owned_account,
    session_can_see_account,
    user_owns_account,
)

ZERO = Decimal("0.00")
FULFILL_WINDOW_DAYS = 3
# Payees disagree: keep a ~1.9% leftover and reject a ~4.6% payroll mismatch.
# Payees or import_key agree: original 5% band.
FULFILL_AMOUNT_RATIO = Decimal("0.03")
FULFILL_AGREED_AMOUNT_RATIO = Decimal("0.05")
SUPPORTED_CADENCES = ("monthly", "weekly", "every_2_weeks")
DEBT_PAYMENT_CATEGORY = "Debt"
# Live personal-to-business templates. Serial ids are not reused, so a new
# rent template does not land on these numbers. 90 was already deleted.
BLOCKED_PERSONAL_TO_BUSINESS_IDS = frozenset({88, 89, 90, 92})
BUSINESS_ACCOUNT_NAME = "business checking"
_PAYEE_STOP = frozenset(
    "ach credit debit pmt pmnt rcvd received purchase mobile on the and from to for a of at in".split()
)
# Shared by every BoA ATM; city / store / ATM id must still overlap for Processing.
_INSTANCE_STOP = frozenset(
    "bank america boa atm withdrawal withdrwl withdraw checkcard".split()
)
_PAYEE_SPLIT = re.compile(r"[^a-z0-9]+")


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _payee_tokens(payee: str | None) -> set[str]:
    tokens: set[str] = set()
    for part in _PAYEE_SPLIT.split((payee or "").lower()):
        if len(part) < 2 or part.isdigit() or part in _PAYEE_STOP:
            continue
        tokens.add(part)
    return tokens


def payees_agree(left: str | None, right: str | None) -> bool:
    """True when normalized payees are the same merchant, not one shared word.

    Equal token sets agree, and so does a shorter name fully contained in the
    bank string (Spotify inside SPOTIFY USA). More than one shared token still
    agrees. One shared word does not: Device Plan North is not Warranty Plan South.
    """
    planned_tokens = _payee_tokens(left)
    cleared_tokens = _payee_tokens(right)
    if not planned_tokens or not cleared_tokens:
        return False
    if planned_tokens <= cleared_tokens or cleared_tokens <= planned_tokens:
        return True
    return len(planned_tokens & cleared_tokens) > 1


def instance_payees_agree(left: str | None, right: str | None) -> bool:
    """True when payees share a city, store, or ATM id — not just the network name."""
    planned_tokens = {
        token for token in _payee_tokens(left) if token not in _INSTANCE_STOP and len(token) >= 4
    }
    cleared_tokens = {
        token for token in _payee_tokens(right) if token not in _INSTANCE_STOP and len(token) >= 4
    }
    return bool(planned_tokens and cleared_tokens and planned_tokens & cleared_tokens)


def scheduled_payee_covered(template_payee: str | None, row_payee: str | None) -> bool:
    """True when a planned row covers the scheduled template payee (exact or embedded name)."""
    if not template_payee or not row_payee:
        return False
    if template_payee == row_payee:
        return True
    left = template_payee.lower()
    right = row_payee.lower()
    if left not in right and right not in left:
        return False
    return payees_agree(template_payee, row_payee)


def personal_to_business_template(
    db: Connection,
    *,
    scheduled_id: int | None,
    payee: str | None,
    transfer_account_id: int | None,
) -> bool:
    """True for live templates 88/89/90/92 and any personal-to-business transfer.

    Generation and new templates use this. An update of a template that is
    already blocked is still allowed; materialize skips it either way.
    """
    if scheduled_id is not None and int(scheduled_id) in BLOCKED_PERSONAL_TO_BUSINESS_IDS:
        return True
    folded = str(payee or "").casefold()
    if "transfer to business checking" in folded:
        return True
    if transfer_account_id is None:
        return False
    name = db.execute(
        text("SELECT name FROM accounts WHERE id = :id"),
        {"id": int(transfer_account_id)},
    ).scalar()
    return bool(name) and str(name).casefold() == BUSINESS_ACCOUNT_NAME


def bank_payee_matches(
    template_payee: str | None,
    row_payee: str | None,
    alias: str | None = None,
) -> bool:
    """Friendly template payee or a stored bank alias agrees with the bank string."""
    if payees_agree(template_payee, row_payee) or scheduled_payee_covered(template_payee, row_payee):
        return True
    if alias and (payees_agree(alias, row_payee) or scheduled_payee_covered(alias, row_payee)):
        return True
    return False


def _same_month(left: date, right: date) -> bool:
    return left.year == right.year and left.month == right.month


def _remember_bank_alias(
    db: Connection,
    scheduled_id: int | None,
    bank_payee: str | None,
    template_payee: str | None = None,
) -> None:
    if scheduled_id is None or not bank_payee:
        return
    # Only learn a bank string the friendly name already agrees with.
    # Exact-amount fulfills must not stamp a different merchant (NMR-403).
    if not bank_payee_matches(template_payee, bank_payee):
        return
    db.execute(
        text(
            """
            UPDATE scheduled
            SET bank_payee_alias = :alias
            WHERE id = :scheduled_id
              AND (bank_payee_alias IS NULL OR bank_payee_alias = '')
            """
        ),
        {"scheduled_id": scheduled_id, "alias": bank_payee},
    )


def amounts_close(left: Decimal, right: Decimal, *, agreed: bool = False) -> bool:
    if left == ZERO or right == ZERO:
        return left == right
    if (left > ZERO) != (right > ZERO):
        return False
    if left == right:
        return True
    if min(abs(left), abs(right)) < Decimal("100.00"):
        return False
    bigger = max(abs(left), abs(right))
    ratio = FULFILL_AGREED_AMOUNT_RATIO if agreed else FULFILL_AMOUNT_RATIO
    return abs(left - right) / bigger <= ratio


def planned_matches_cleared(
    planned_amount: Decimal,
    planned_occurred: date,
    planned_payee: str | None,
    cleared_amount: Decimal,
    cleared_occurred: date,
    cleared_payee: str | None,
    planned_import_key: str | None = None,
    cleared_import_key: str | None = None,
    planned_is_processing: bool = False,
    is_estimate: bool = False,
    bank_payee_alias: str | None = None,
    planned_scheduled_id: int | None = None,
    cleared_scheduled_id: int | None = None,
    alias_shared: bool = False,
) -> bool:
    planned_on = _as_date(planned_occurred)
    cleared_on = _as_date(cleared_occurred)
    if planned_on is None or cleared_on is None:
        return False
    same_schedule = (
        planned_scheduled_id is not None
        and cleared_scheduled_id is not None
        and int(planned_scheduled_id) == int(cleared_scheduled_id)
    )
    different_schedule = (
        planned_scheduled_id is not None
        and cleared_scheduled_id is not None
        and not same_schedule
    )
    # A shared alias, or two different templates, must not collapse payees.
    if alias_shared or different_schedule:
        bank_payee_alias = None
    if planned_is_processing:
        # Pending bank row: only the same posting, never an earlier cleared ATM.
        if abs((planned_on - cleared_on).days) > FULFILL_WINDOW_DAYS:
            return False
        if cleared_on < planned_on:
            return False
        if not instance_payees_agree(planned_payee, cleared_payee):
            return False
        keys_agree = bool(
            planned_import_key and cleared_import_key and planned_import_key == cleared_import_key
        )
        agreed = keys_agree or payees_agree(planned_payee, cleared_payee)
        return amounts_close(planned_amount, cleared_amount, agreed=agreed)
    if is_estimate:
        if not _same_month(planned_on, cleared_on):
            return False
        if (planned_amount > ZERO) != (cleared_amount > ZERO):
            return False
        if same_schedule:
            return True
        return bank_payee_matches(planned_payee, cleared_payee, bank_payee_alias)
    if abs((planned_on - cleared_on).days) > FULFILL_WINDOW_DAYS:
        return False
    keys_agree = bool(
        planned_import_key and cleared_import_key and planned_import_key == cleared_import_key
    )
    if same_schedule:
        agreed = True
    else:
        agreed = keys_agree or bank_payee_matches(planned_payee, cleared_payee, bank_payee_alias)
    # Exact cents are not identity for household leftovers (NMR-403 Apple vs Paramount+).
    if planned_amount == cleared_amount:
        return agreed
    return amounts_close(planned_amount, cleared_amount, agreed=agreed)


def _alias_shared_by_other_schedule(
    db: Connection, scheduled_id: int | None, alias: str | None
) -> bool:
    """True when another template stores the same bank alias."""
    if scheduled_id is None or alias is None or not str(alias).strip():
        return False
    count = db.execute(
        text(
            """
            SELECT COUNT(*)
            FROM scheduled
            WHERE id <> :scheduled_id
              AND bank_payee_alias IS NOT NULL
              AND lower(btrim(bank_payee_alias)) = lower(btrim(:alias))
            """
        ),
        {"scheduled_id": scheduled_id, "alias": alias},
    ).scalar_one()
    return int(count) > 0


def _effective_alias(
    db: Connection, scheduled_id: int | None, alias: str | None
) -> tuple[str | None, bool]:
    """Drop an alias that another schedule also uses so it cannot identify a payee."""
    if scheduled_id is None or alias is None or not str(alias).strip():
        return None, False
    if _alias_shared_by_other_schedule(db, scheduled_id, alias):
        return None, True
    return str(alias), False


def _cleared_fulfills(
    db: Connection,
    account_id: int,
    amount: Decimal,
    occurred_on: date,
    payee: str | None = None,
    import_key: str | None = None,
    planned_is_processing: bool = False,
    is_estimate: bool = False,
    bank_payee_alias: str | None = None,
    exclude_id: int | None = None,
    planned_scheduled_id: int | None = None,
    alias_shared: bool = False,
    bank_entry_ids: list[int] | None = None,
) -> dict[str, Any] | None:
    """Return the matching bank row id and payee, or None.

    Household leftovers (scheduled / manual planned) can be fulfilled by a
    cleared row or a Processing import. Processing rows themselves still only
    match a later same-instance cleared posting (NMR-400).

    ``bank_entry_ids`` limits the search to rows a batch just created. An empty
    list matches nothing, so an unrelated import cannot sweep older cleared rows.
    """
    if bank_entry_ids is not None and not bank_entry_ids:
        return None
    if planned_is_processing:
        bank_filter = "status = 'cleared'"
        window_start = occurred_on - timedelta(days=FULFILL_WINDOW_DAYS)
        window_end = occurred_on + timedelta(days=FULFILL_WINDOW_DAYS)
    else:
        bank_filter = f"status = 'cleared' OR ({processing_sql()})"
        if is_estimate:
            window_start, window_end = _month_bounds(occurred_on)
        else:
            window_start = occurred_on - timedelta(days=FULFILL_WINDOW_DAYS)
            window_end = occurred_on + timedelta(days=FULFILL_WINDOW_DAYS)
    exclude = "AND id <> :exclude_id" if exclude_id is not None else ""
    id_sql = "AND id IN :bank_entry_ids" if bank_entry_ids is not None else ""
    params: dict[str, Any] = {
        "account_id": account_id,
        "window_start": window_start,
        "window_end": window_end,
        "exclude_id": exclude_id,
    }
    stmt = text(
        f"""
        SELECT id, amount, occurred_on, payee, import_key, scheduled_id
        FROM ledger_entries
        WHERE account_id = :account_id
          AND ({bank_filter})
          AND occurred_on BETWEEN :window_start AND :window_end
          {exclude}
          {id_sql}
        """
    )
    if bank_entry_ids is not None:
        params["bank_entry_ids"] = [int(entry_id) for entry_id in bank_entry_ids]
        stmt = stmt.bindparams(bindparam("bank_entry_ids", expanding=True))
    rows = db.execute(stmt, params).mappings().all()
    for row in rows:
        if planned_matches_cleared(
            amount,
            occurred_on,
            payee,
            _as_decimal(row["amount"]),
            row["occurred_on"],
            row["payee"],
            import_key,
            row["import_key"],
            planned_is_processing=planned_is_processing,
            is_estimate=is_estimate,
            bank_payee_alias=bank_payee_alias,
            planned_scheduled_id=planned_scheduled_id,
            cleared_scheduled_id=row["scheduled_id"],
            alias_shared=alias_shared,
        ):
            return {"id": int(row["id"]), "payee": row["payee"]}
    return None


def _counterpart_account_id(db: Connection, entry_id: int) -> int | None:
    account_id = db.execute(
        text(
            """
            SELECT dest.account_id
            FROM ledger_entries src
            INNER JOIN ledger_entries dest ON dest.id = src.linked_entry_id
            WHERE src.id = :entry_id
            """
        ),
        {"entry_id": entry_id},
    ).scalar()
    if account_id is None:
        return None
    return int(account_id)


def _counterpart_is_off_limits(db: Connection, user_id: int | None, entry_id: int) -> bool:
    """True when retiring this row would write a ledger row the user does not own."""
    if user_id is None:
        return False
    account_id = _counterpart_account_id(db, entry_id)
    if account_id is None:
        return False
    return not user_owns_account(db, user_id, account_id)


def fulfill_planned_against_cleared(
    db: Connection,
    account_id: int,
    user_id: int | None = None,
    *,
    bank_entry_ids: list[int] | None = None,
    batch_id: str | None = None,
) -> None:
    """Drop planned leftovers once a same-sign bank row exists.

    Bank Processing imports are not estimates. They stay unless a same-day or
    later cleared row looks like that same posting (distinctive payee token).
    Household scheduled leftovers may retire against Processing.

    ``bank_entry_ids`` is the rows this batch created. Fulfill then only pairs
    planned rows on this account with those rows, and does not sweep older
    cleared history. Ledger status is only planned or cleared, so a fulfilled
    planned row is deleted and audited.
    """
    # The automation user's deny_ledger_delete defaults false. Personal mode
    # still must not retire a planned or pending row when the cleared copy lands.
    preserve_existing = False
    if user_id is not None and personal_deployment():
        preserve_existing = bool(
            db.execute(
                text("SELECT is_automation FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            ).scalar()
        )
    planned = db.execute(
        text(
            """
            SELECT e.id, e.amount, e.occurred_on, e.posted_on, e.payee, e.status,
                   e.source, e.import_key, e.processing_flag, e.scheduled_id,
                   s.is_estimate, s.bank_payee_alias
            FROM ledger_entries e
            LEFT JOIN scheduled s ON s.id = e.scheduled_id
            WHERE e.account_id = :account_id AND e.status = 'planned'
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    for row in planned:
        processing = is_processing_row(row)
        amount = _as_decimal(row["amount"])
        is_estimate = bool(row["is_estimate"]) and not processing
        if processing:
            alias, alias_shared = None, False
        else:
            alias, alias_shared = _effective_alias(db, row["scheduled_id"], row["bank_payee_alias"])
        match = _cleared_fulfills(
            db,
            account_id,
            amount,
            row["occurred_on"],
            row["payee"],
            row["import_key"],
            planned_is_processing=processing,
            is_estimate=is_estimate,
            bank_payee_alias=alias,
            exclude_id=row["id"],
            planned_scheduled_id=row["scheduled_id"],
            alias_shared=alias_shared,
            bank_entry_ids=bank_entry_ids,
        )
        if match:
            if preserve_existing or _counterpart_is_off_limits(db, user_id, int(row["id"])):
                continue
            _remember_bank_alias(db, row["scheduled_id"], match["payee"], row["payee"])
            delete_entry_and_linked(
                db,
                int(row["id"]),
                user_id=user_id,
                reason="fulfilled",
                matched_entry_id=int(match["id"]),
                batch_id=batch_id,
            )


def monthly_occurrences(day_of_month: int, after: date, through: date) -> list[date]:
    """Occurrences in (after, through]. Day is clamped to the month's last day."""
    if day_of_month < 1 or day_of_month > 31:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="day_of_month must be 1-31")
    year, month = after.year, after.month
    last = monthrange(year, month)[1]
    candidate = date(year, month, min(day_of_month, last))
    if candidate <= after:
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        last = monthrange(year, month)[1]
        candidate = date(year, month, min(day_of_month, last))
    found: list[date] = []
    while candidate <= through:
        found.append(candidate)
        year, month = (candidate.year + 1, 1) if candidate.month == 12 else (candidate.year, candidate.month + 1)
        last = monthrange(year, month)[1]
        candidate = date(year, month, min(day_of_month, last))
    return found


def interval_occurrences(start: date, step_days: int, today: date, through: date) -> list[date]:
    """Occurrences in [today, through] walking from start by step_days."""
    if step_days < 1:
        return []
    candidate = start
    while candidate < today:
        candidate += timedelta(days=step_days)
    found: list[date] = []
    while candidate <= through:
        found.append(candidate)
        candidate += timedelta(days=step_days)
    return found


def monthly_from_next(start: date, today: date, through: date) -> list[date]:
    """Monthly occurrences from an inclusive next_date, skipping dates before today."""
    after = start - timedelta(days=1)
    return [occurred_on for occurred_on in monthly_occurrences(start.day, after, through) if occurred_on >= today]


def _month_bounds(occurred_on: date) -> tuple[date, date]:
    month_start = occurred_on.replace(day=1)
    last_day = monthrange(occurred_on.year, occurred_on.month)[1]
    return month_start, date(occurred_on.year, occurred_on.month, last_day)


def _planned_rows_in_month(
    db: Connection, account_id: int, occurred_on: date
) -> list[Any]:
    month_start, month_end = _month_bounds(occurred_on)
    return db.execute(
        text(
            """
            SELECT id, amount, payee, scheduled_id, occurred_on
            FROM ledger_entries
            WHERE account_id = :account_id
              AND status = 'planned'
              AND occurred_on >= :month_start
              AND occurred_on <= :month_end
            """
        ),
        {"account_id": account_id, "month_start": month_start, "month_end": month_end},
    ).mappings().all()


def _planned_covers_template(
    payee: str | None,
    amount: Decimal,
    row: Any,
    *,
    is_estimate: bool = False,
    bank_payee_alias: str | None = None,
) -> bool:
    row_payee = row["payee"]
    if is_estimate:
        return bank_payee_matches(payee, row_payee, bank_payee_alias)
    if row_payee == payee:
        return True
    if scheduled_payee_covered(payee, row_payee) and amounts_close(
        amount, _as_decimal(row["amount"]), agreed=True
    ):
        return True
    return False


def _planned_rows_from_month(
    db: Connection, account_id: int, occurred_on: date
) -> list[Any]:
    """Planned rows from this month onward, including a later booked date.

    NMR-276 skipped a month when any matching planned row had occurred_on on
    or after that month's start. A booked Acme Loan in the next month covers the
    earlier month (NMR-454). Same-month helpers stay on `_planned_rows_in_month`.
    """
    month_start, _month_end = _month_bounds(occurred_on)
    return db.execute(
        text(
            """
            SELECT id, amount, payee, scheduled_id, occurred_on
            FROM ledger_entries
            WHERE account_id = :account_id
              AND status = 'planned'
              AND occurred_on >= :month_start
            """
        ),
        {"account_id": account_id, "month_start": month_start},
    ).mappings().all()


def _planned_month_fulfills(
    db: Connection,
    account_id: int,
    amount: Decimal,
    occurred_on: date,
    payee: str | None,
    is_estimate: bool = False,
    bank_payee_alias: str | None = None,
    scheduled_id: int | None = None,
) -> bool:
    """This template already has a leftover this month, or a booked planned covers it.

    A matching planned row in a later month covers this month too, so months
    before the next booked planned date are not materialized.
    """
    for row in _planned_rows_from_month(db, account_id, occurred_on):
        row_scheduled = row["scheduled_id"]
        if scheduled_id is not None and row_scheduled not in (None, scheduled_id):
            continue
        if _planned_covers_template(
            payee, amount, row, is_estimate=is_estimate, bank_payee_alias=bank_payee_alias
        ):
            return True
    return False


def _one_planned_inflow_per_month(_amount: Decimal, cadence: str) -> bool:
    """Monthly templates mint one leftover per template per month.

    Biweekly paychecks keep every Friday (NMR-435). Two monthly income
    templates with the same payee (15th + last day) both stay. Outflows
    on weekly / every-2-weeks keep their steps.
    """
    return cadence == "monthly"


def _covering_planned_on_date(
    db: Connection,
    account_id: int,
    amount: Decimal,
    occurred_on: date,
    payee: str | None,
    is_estimate: bool = False,
    bank_payee_alias: str | None = None,
) -> bool:
    for row in _planned_rows_in_month(db, account_id, occurred_on):
        if _as_date(row["occurred_on"]) != occurred_on:
            continue
        if _planned_covers_template(
            payee, amount, row, is_estimate=is_estimate, bank_payee_alias=bank_payee_alias
        ):
            return True
    return False


def _later_same_month_planned(
    db: Connection,
    account_id: int,
    amount: Decimal,
    occurred_on: date,
    payee: str | None,
    row_id: int,
    is_estimate: bool = False,
    bank_payee_alias: str | None = None,
    scheduled_id: int | None = None,
) -> bool:
    for row in _planned_rows_in_month(db, account_id, occurred_on):
        if int(row["id"]) == row_id:
            continue
        if scheduled_id is not None and row["scheduled_id"] != scheduled_id:
            continue
        if not _planned_covers_template(
            payee, amount, row, is_estimate=is_estimate, bank_payee_alias=bank_payee_alias
        ):
            continue
        other_on = _as_date(row["occurred_on"])
        if other_on is None:
            continue
        if other_on < occurred_on or (other_on == occurred_on and int(row["id"]) < row_id):
            return True
    return False


def _month_fulfilled_by_other(
    db: Connection,
    account_id: int,
    _scheduled_id: int,
    amount: Decimal,
    occurred_on: date,
    payee: str | None,
    is_estimate: bool = False,
    bank_payee_alias: str | None = None,
) -> bool:
    """An unscheduled leftover already covers this payday. Another template does not."""
    for row in _planned_rows_in_month(db, account_id, occurred_on):
        if row["scheduled_id"] is not None:
            continue
        if _planned_covers_template(
            payee, amount, row, is_estimate=is_estimate, bank_payee_alias=bank_payee_alias
        ):
            return True
    return False


def _prune_fulfilled_scheduled_planned(
    db: Connection,
    account_id: int,
    user_id: int | None = None,
) -> None:
    templates = db.execute(
        text(
            """
            SELECT id, payee, amount, cadence, is_estimate, bank_payee_alias
            FROM scheduled
            WHERE account_id = :account_id AND active = true AND archived_at IS NULL
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    for template in templates:
        amount = _as_decimal(template["amount"])
        if not _one_planned_inflow_per_month(amount, template["cadence"]):
            continue
        payee = template["payee"]
        scheduled_id = template["id"]
        is_estimate = bool(template["is_estimate"])
        alias, _ = _effective_alias(db, template["id"], template["bank_payee_alias"])
        rows = db.execute(
            text(
                """
                SELECT id, occurred_on
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                """
            ),
            {"scheduled_id": scheduled_id},
        ).mappings().all()
        for row in rows:
            occurred_on = row["occurred_on"]
            if _month_fulfilled_by_other(
                db,
                account_id,
                scheduled_id,
                amount,
                occurred_on,
                payee,
                is_estimate=is_estimate,
                bank_payee_alias=alias,
            ) or (
                amount > ZERO
                and _later_same_month_planned(
                    db,
                    account_id,
                    amount,
                    occurred_on,
                    payee,
                    int(row["id"]),
                    is_estimate=is_estimate,
                    bank_payee_alias=alias,
                    scheduled_id=scheduled_id,
                )
            ):
                if _counterpart_is_off_limits(db, user_id, int(row["id"])):
                    continue
                delete_entry_and_linked(db, int(row["id"]), user_id=user_id)


def _occurrence_dates(template: Any, today: date, horizon: date) -> list[date]:
    cadence = template["cadence"]
    stored = _as_date(template["next_date"]) if "next_date" in template.keys() else None
    if cadence == "weekly":
        return interval_occurrences(stored, 7, today, horizon) if stored else []
    if cadence == "every_2_weeks":
        return interval_occurrences(stored, 14, today, horizon) if stored else []
    if cadence != "monthly":
        return []
    if stored is not None:
        return monthly_from_next(stored, today, horizon)
    if template["day_of_month"] is None:
        return []
    return monthly_occurrences(int(template["day_of_month"]), today, horizon)


def _upcoming_next_date(
    db: Connection,
    row: Any,
    today: date | None = None,
) -> date | None:
    today = today or business_today()
    horizon = today + timedelta(days=366)
    amount = _as_decimal(row["amount"])
    payee = row["payee"]
    account_id = row["account_id"]
    is_estimate = bool(row["is_estimate"]) if "is_estimate" in row.keys() else False
    raw_alias = row["bank_payee_alias"] if "bank_payee_alias" in row.keys() else None
    alias, alias_shared = _effective_alias(db, row["id"], raw_alias)
    for occurred_on in _occurrence_dates(row, today, horizon):
        if _month_fulfilled_by_other(
            db,
            account_id,
            row["id"],
            amount,
            occurred_on,
            payee,
            is_estimate=is_estimate,
            bank_payee_alias=alias,
        ):
            continue
        if (
            _one_planned_inflow_per_month(amount, row["cadence"])
            and _planned_month_fulfills(
                db,
                account_id,
                amount,
                occurred_on,
                payee,
                is_estimate=is_estimate,
                bank_payee_alias=alias,
                scheduled_id=row["id"],
            )
            and not _covering_planned_on_date(
                db,
                account_id,
                amount,
                occurred_on,
                payee,
                is_estimate=is_estimate,
                bank_payee_alias=alias,
            )
        ):
            continue
        if _cleared_fulfills(
            db,
            account_id,
            amount,
            occurred_on,
            payee,
            is_estimate=is_estimate,
            bank_payee_alias=alias,
            planned_scheduled_id=row["id"],
            alias_shared=alias_shared,
        ):
            continue
        return occurred_on
    return None


def _archived_at(row: Any) -> datetime | None:
    if "archived_at" not in row.keys() or row["archived_at"] is None:
        return None
    value = row["archived_at"]
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _is_archived(row: Any) -> bool:
    return _archived_at(row) is not None


def _visible_transfer_account_id(db: Connection, row: Any, user_id: int | None) -> int | None:
    if "transfer_account_id" not in row.keys() or row["transfer_account_id"] is None:
        return None
    transfer_account_id = int(row["transfer_account_id"])
    if user_id is not None and not session_can_see_account(db, user_id, transfer_account_id):
        return None
    return transfer_account_id


def _serialize(
    db: Connection,
    row: Any,
    occurrences: list[dict[str, Any]] | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    archived = _archived_at(row)
    upcoming = None if archived else _upcoming_next_date(db, row)
    category = row["category"] if "category" in row.keys() else None
    visible_transfer = _visible_transfer_account_id(db, row, user_id)
    payee = row["payee"]
    hidden_transfer = (
        "transfer_account_id" in row.keys()
        and row["transfer_account_id"] is not None
        and visible_transfer is None
    )
    if hidden_transfer:
        hidden_name = db.execute(
            text("SELECT name FROM accounts WHERE id = :account_id"),
            {"account_id": int(row["transfer_account_id"])},
        ).scalar()
        if isinstance(payee, str) and isinstance(hidden_name, str) and hidden_name.casefold() in payee.casefold():
            payee = "Transfer"
        elif isinstance(payee, str) and "transfer" in payee.casefold():
            payee = "Transfer"
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "payee": payee,
        "amount": str(_as_decimal(row["amount"])),
        "cadence": row["cadence"],
        "day_of_month": row["day_of_month"],
        "next_date": upcoming.isoformat() if upcoming else None,
        "active": False if archived else row["active"],
        "archived_at": archived.isoformat() if archived else None,
        "category_id": row["category_id"],
        "category": category,
        "transfer_account_id": visible_transfer,
        "debt_id": row["debt_id"] if "debt_id" in row.keys() else None,
        "is_estimate": bool(row["is_estimate"]) if "is_estimate" in row.keys() else False,
        "bank_payee_alias": row["bank_payee_alias"] if "bank_payee_alias" in row.keys() else None,
        "income_type": row["income_type"] if "income_type" in row.keys() else None,
        "occurrences": [] if archived or not row["active"] else (occurrences or []),
    }


def _iso_date(value: Any) -> str:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _planned_occurrences(db: Connection, scheduled_id: int) -> list[dict[str, Any]]:
    today = business_today()
    # Match materialize: the next 1st can sit 31 days out, past a 30-day horizon.
    horizon_days = max(get_settings().projection_horizon_days, 31)
    horizon = today + timedelta(days=horizon_days)
    rows = db.execute(
        text(
            """
            SELECT id, occurred_on, amount, status
            FROM ledger_entries
            WHERE scheduled_id = :scheduled_id
              AND status = 'planned'
              AND occurred_on <= :horizon
            ORDER BY occurred_on, id
            """
        ),
        {"scheduled_id": scheduled_id, "horizon": horizon},
    ).mappings().all()
    return [
        {
            "id": row["id"],
            "occurred_on": _iso_date(row["occurred_on"]),
            "amount": str(_as_decimal(row["amount"])),
            "status": row["status"],
        }
        for row in rows
    ]


def _serialize_template(db: Connection, user_id: int, scheduled_id: int) -> dict[str, Any]:
    row = _owned_template(db, user_id, scheduled_id)
    return _serialize(db, row, _planned_occurrences(db, scheduled_id), user_id=user_id)


def _owned_template(db: Connection, user_id: int, scheduled_id: int) -> Any:
    row = db.execute(
        text(
            """
            SELECT s.id, s.account_id, s.payee, s.amount, s.cadence, s.day_of_month,
                   s.next_date, s.active, s.archived_at, s.category_id, s.transfer_account_id,
                   s.debt_id, s.is_estimate, s.bank_payee_alias, s.income_type,
                   c.name AS category
            FROM scheduled s
            INNER JOIN user_accounts ua ON ua.account_id = s.account_id
            LEFT JOIN categories c ON c.id = s.category_id
            WHERE s.id = :scheduled_id AND ua.user_id = :user_id
            """
        ),
        {"scheduled_id": scheduled_id, "user_id": user_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scheduled template not found")
    return row


def preview_projection_retirements(db: Connection, account_id: int) -> list[dict[str, Any]]:
    """Planned rows a projection apply would delete. Does not write."""
    found: dict[int, dict[str, Any]] = {}
    inactive = db.execute(
        text(
            """
            SELECT e.id, e.payee, e.amount, e.occurred_on
            FROM ledger_entries e
            INNER JOIN scheduled s ON s.id = e.scheduled_id
            WHERE e.account_id = :account_id
              AND e.status = 'planned'
              AND (s.active = false OR s.archived_at IS NOT NULL)
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    for row in inactive:
        found[int(row["id"])] = _retirement_row(row, "inactive_schedule")
    planned = db.execute(
        text(
            """
            SELECT e.id, e.amount, e.occurred_on, e.posted_on, e.payee, e.status,
                   e.source, e.import_key, e.processing_flag, e.scheduled_id,
                   s.is_estimate, s.bank_payee_alias
            FROM ledger_entries e
            LEFT JOIN scheduled s ON s.id = e.scheduled_id
            WHERE e.account_id = :account_id AND e.status = 'planned'
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    for row in planned:
        if int(row["id"]) in found:
            continue
        processing = is_processing_row(row)
        amount = _as_decimal(row["amount"])
        is_estimate = bool(row["is_estimate"]) and not processing
        if processing:
            alias, alias_shared = None, False
        else:
            alias, alias_shared = _effective_alias(db, row["scheduled_id"], row["bank_payee_alias"])
        match = _cleared_fulfills(
            db,
            account_id,
            amount,
            row["occurred_on"],
            row["payee"],
            row["import_key"],
            planned_is_processing=processing,
            is_estimate=is_estimate,
            bank_payee_alias=alias,
            exclude_id=row["id"],
            planned_scheduled_id=row["scheduled_id"],
            alias_shared=alias_shared,
        )
        if match:
            found[int(row["id"])] = _retirement_row(row, "fulfilled")
    return list(found.values())


def _retirement_row(row: Any, reason: str) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "payee": row["payee"],
        "amount": str(_as_decimal(row["amount"])),
        "occurred_on": _iso_date(row["occurred_on"]),
        "reason": reason,
    }


def prune_inactive_planned(
    db: Connection,
    account_id: int,
    user_id: int | None = None,
) -> None:
    """Drop upcoming planned rows for paused or archived templates. Cleared history stays."""
    ids = db.execute(
        text(
            """
            SELECT id
            FROM scheduled
            WHERE account_id = :account_id
              AND (active = false OR archived_at IS NOT NULL)
            """
        ),
        {"account_id": account_id},
    ).scalars().all()
    for scheduled_id in ids:
        _guard_editor_planned_cleanup(db, user_id, int(scheduled_id))
    for scheduled_id in ids:
        _delete_planned_and_linked(db, scheduled_id, user_id=user_id)


def _preview_reads(
    db: Connection,
    account_id: int,
    today: date,
    horizon: date,
    template_ids: list[int],
) -> tuple[list[Any], list[Any], set[tuple[int, date]]]:
    """One bank read, one planned read, and one resolution read for the horizon.

    The year view used to run those three lookups once per occurrence.
    """
    month_start, _month_end = _month_bounds(today)
    _horizon_start, horizon_end = _month_bounds(horizon)
    span_start = min(month_start, today - timedelta(days=FULFILL_WINDOW_DAYS))
    span_end = max(horizon_end, horizon + timedelta(days=FULFILL_WINDOW_DAYS))
    bank_rows = list(
        db.execute(
            text(
                f"""
                SELECT id, amount, occurred_on, payee, import_key, scheduled_id
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND (status = 'cleared' OR ({processing_sql()}))
                  AND occurred_on BETWEEN :span_start AND :span_end
                """
            ),
            {
                "account_id": account_id,
                "span_start": span_start,
                "span_end": span_end,
            },
        ).mappings().all()
    )
    planned_rows = list(
        db.execute(
            text(
                """
                SELECT id, amount, payee, scheduled_id, occurred_on
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND status = 'planned'
                  AND occurred_on >= :month_start
                """
            ),
            {"account_id": account_id, "month_start": month_start},
        ).mappings().all()
    )
    resolved: set[tuple[int, date]] = set()
    if template_ids:
        stmt = text(
            """
            SELECT scheduled_id, occurred_on
            FROM scheduled_occurrence_resolutions
            WHERE scheduled_id IN :ids
            """
        ).bindparams(bindparam("ids", expanding=True))
        for row in db.execute(stmt, {"ids": template_ids}).mappings():
            occurred = _as_date(row["occurred_on"])
            if occurred is not None:
                resolved.add((int(row["scheduled_id"]), occurred))
    return bank_rows, planned_rows, resolved


def _preloaded_month_covers(
    planned_rows: list[Any],
    amount: Decimal,
    occurred_on: date,
    payee: str | None,
    *,
    is_estimate: bool,
    bank_payee_alias: str | None,
    scheduled_id: int | None,
) -> bool:
    month_start, _month_end = _month_bounds(occurred_on)
    for row in planned_rows:
        occurred = _as_date(row["occurred_on"])
        if occurred is None or occurred < month_start:
            continue
        row_scheduled = row["scheduled_id"]
        if scheduled_id is not None and row_scheduled not in (None, scheduled_id):
            continue
        if _planned_covers_template(
            payee,
            amount,
            row,
            is_estimate=is_estimate,
            bank_payee_alias=bank_payee_alias,
        ):
            return True
    return False


def _preloaded_cleared_covers(
    bank_rows: list[Any],
    amount: Decimal,
    occurred_on: date,
    payee: str | None,
    *,
    is_estimate: bool,
    bank_payee_alias: str | None,
    planned_scheduled_id: int | None,
    alias_shared: bool,
) -> bool:
    if is_estimate:
        window_start, window_end = _month_bounds(occurred_on)
    else:
        window_start = occurred_on - timedelta(days=FULFILL_WINDOW_DAYS)
        window_end = occurred_on + timedelta(days=FULFILL_WINDOW_DAYS)
    for row in bank_rows:
        cleared_on = _as_date(row["occurred_on"])
        if cleared_on is None or cleared_on < window_start or cleared_on > window_end:
            continue
        if planned_matches_cleared(
            amount,
            occurred_on,
            payee,
            _as_decimal(row["amount"]),
            row["occurred_on"],
            row["payee"],
            None,
            row["import_key"],
            planned_is_processing=False,
            is_estimate=is_estimate,
            bank_payee_alias=bank_payee_alias,
            planned_scheduled_id=planned_scheduled_id,
            cleared_scheduled_id=row["scheduled_id"],
            alias_shared=alias_shared,
        ):
            return True
    return False


def preview_unmaterialized_occurrences(
    db: Connection,
    account_id: int,
    today: date,
    horizon: date,
) -> list[dict[str, Any]]:
    """Occurrences materialize would insert through horizon. Reads only.

    Dates already stored as planned rows are omitted so projected() is not
    counted twice. The horizon is the caller's date, not the 31-day cap.
    """
    existing = {
        (int(row["scheduled_id"]), _as_date(row["occurred_on"]))
        for row in db.execute(
            text(
                """
                SELECT scheduled_id, occurred_on
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND status = 'planned'
                  AND scheduled_id IS NOT NULL
                """
            ),
            {"account_id": account_id},
        ).mappings()
    }
    templates = db.execute(
        text(
            """
            SELECT s.id, s.account_id, s.payee, s.amount, s.cadence, s.day_of_month, s.next_date,
                   s.category_id, s.transfer_account_id, s.debt_id, s.is_estimate,
                   s.bank_payee_alias, s.income_type, c.name AS category
            FROM scheduled s
            LEFT JOIN categories c ON c.id = s.category_id
            WHERE s.account_id = :account_id AND s.active = true AND s.archived_at IS NULL
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    template_rows = list(templates)
    bank_rows, planned_rows, resolved = _preview_reads(
        db,
        account_id,
        today,
        horizon,
        [int(row["id"]) for row in template_rows],
    )
    found: list[dict[str, Any]] = []
    for template in template_rows:
        if personal_to_business_template(
            db,
            scheduled_id=int(template["id"]),
            payee=template["payee"],
            transfer_account_id=template["transfer_account_id"],
        ):
            continue
        amount = _as_decimal(template["amount"])
        is_estimate = bool(template["is_estimate"])
        alias, alias_shared = _effective_alias(db, template["id"], template["bank_payee_alias"])
        for occurred_on in _occurrence_dates(template, today, horizon):
            if (int(template["id"]), occurred_on) in existing:
                continue
            if (int(template["id"]), occurred_on) in resolved:
                continue
            month_covered = _one_planned_inflow_per_month(amount, template["cadence"]) and _preloaded_month_covers(
                planned_rows,
                amount,
                occurred_on,
                template["payee"],
                is_estimate=is_estimate,
                bank_payee_alias=alias,
                scheduled_id=int(template["id"]),
            )
            matched = _preloaded_cleared_covers(
                bank_rows,
                amount,
                occurred_on,
                template["payee"],
                is_estimate=is_estimate,
                bank_payee_alias=alias,
                planned_scheduled_id=int(template["id"]),
                alias_shared=alias_shared,
            )
            if month_covered or matched:
                continue
            found.append(
                {
                    "date": occurred_on.isoformat(),
                    "amount": amount,
                    "payee": template["payee"],
                    "scheduled_id": int(template["id"]),
                    "category": template["category"],
                    "income_type": template["income_type"],
                }
            )
    return found


def what_if_item_occurrences(
    items: list[dict[str, Any]],
    today: date,
    horizon: date,
) -> list[dict[str, Any]]:
    """Expand one-off and recurring what-if items through horizon. No database."""
    if not items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="items is required")
    found: list[dict[str, Any]] = []
    allowed = ("once",) + SUPPORTED_CADENCES
    for item in items:
        amount = _as_decimal(item["amount"])
        if amount == ZERO:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="amount must be signed (negative = out)",
            )
        cadence = item.get("cadence") or "once"
        if cadence not in allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cadence must be once, weekly, every_2_weeks, or monthly",
            )
        start = _as_date(item.get("start"))
        if start is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="start is required")
        payee = str(item.get("payee") or "").strip() or "a change"
        if cadence == "once":
            dates = [start] if today <= start <= horizon else []
        else:
            dates = _occurrence_dates(
                {"cadence": cadence, "next_date": start, "day_of_month": start.day},
                today,
                horizon,
            )
        for occurred_on in dates:
            found.append(
                {
                    "date": occurred_on.isoformat(),
                    "amount": amount,
                    "payee": payee,
                }
            )
    return found


def _carved_editor_builds_template(
    db: Connection,
    user_id: int | None,
    account_id: int,
    transfer_account_id: int | None,
) -> bool:
    """Owners build every template. A carved editor builds one only when every account it would write is inside the carve-out.

    Skipping leaves the template's planned rows and next_date untouched, so a
    later owner materialize still inserts those occurrences.
    """
    if user_id is None:
        return True
    subject = _editor_subject(db, user_id)
    if subject is None:
        return True
    pairs = configured_pairs()
    if not pairs:
        return True
    username, carved_user_id = subject
    accounts = [int(account_id)]
    if transfer_account_id is not None:
        accounts.append(int(transfer_account_id))
    return all(pair_allowed(username, carved_user_id, account, pairs) for account in accounts)


def _mark_transfer_leg_withheld(db: Connection, entry_id: int) -> None:
    db.execute(
        text("UPDATE ledger_entries SET transfer_leg_withheld = true WHERE id = :entry_id"),
        {"entry_id": entry_id},
    )


def _clear_transfer_leg_withheld(db: Connection, entry_id: int) -> None:
    db.execute(
        text("UPDATE ledger_entries SET transfer_leg_withheld = false WHERE id = :entry_id"),
        {"entry_id": entry_id},
    )


def _attach_missing_transfer_leg(
    db: Connection,
    *,
    entry_id: int | None,
    account_id: int,
    scheduled_id: int,
    occurred_on: date,
    transfer_account_id: int | None,
    category_id: int | None,
    amount: Decimal,
    user_id: int | None,
) -> None:
    """Write the other leg only when this pass can see it and it was withheld.

    A fresh planned row whose user cannot see the destination is marked
    ``transfer_leg_withheld``. A later pass repairs that mark. A missing link
    with no mark was the owner's choice and stays unlinked. A caller who
    cannot see the destination does not read or write that account.
    """
    if transfer_account_id is None:
        return
    can_see = user_id is None or user_owns_account(db, user_id, int(transfer_account_id))
    if not can_see:
        if entry_id is not None:
            _mark_transfer_leg_withheld(db, entry_id)
        return
    if entry_id is None:
        found = db.execute(
            text(
                """
                SELECT id
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND scheduled_id = :scheduled_id
                  AND occurred_on = :occurred_on
                  AND status = 'planned'
                  AND linked_entry_id IS NULL
                  AND transfer_leg_withheld = true
                """
            ),
            {
                "account_id": account_id,
                "scheduled_id": scheduled_id,
                "occurred_on": occurred_on,
            },
        ).scalar()
        if found is None:
            return
        entry_id = int(found)
    dest_splits = None
    if category_id is not None:
        category = db.execute(
            text("SELECT name FROM categories WHERE id = :id"),
            {"id": category_id},
        ).scalar()
        if category:
            dest_splits = [{"category": category, "amount": abs(amount)}]
    create_linked_counterpart(
        db,
        entry_id,
        int(transfer_account_id),
        splits=dest_splits,
        user_id=user_id,
    )
    _clear_transfer_leg_withheld(db, entry_id)


def materialize_account(
    db: Connection,
    account_id: int,
    today: date | None = None,
    through: date | None = None,
    user_id: int | None = None,
) -> None:
    today = today or business_today()
    if through is None:
        # The 1st of next month can be 31 days out. A 30-day horizon drops it.
        horizon_days = max(get_settings().projection_horizon_days, 31)
        horizon = today + timedelta(days=horizon_days)
    else:
        horizon = through
    prune_inactive_planned(db, account_id, user_id=user_id)
    mark_due_planned_income(db, account_id, today)
    templates = db.execute(
        text(
            """
            SELECT id, account_id, payee, amount, cadence, day_of_month, next_date,
                   category_id, transfer_account_id, debt_id, is_estimate, bank_payee_alias
            FROM scheduled
            WHERE account_id = :account_id AND active = true AND archived_at IS NULL
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    embed_batch = batch_span("embedder.embed") if templates else nullcontext()
    with embed_batch:
        for template in templates:
            transfer_account_id = (
                int(template["transfer_account_id"])
                if template["transfer_account_id"] is not None
                else None
            )
            if not _carved_editor_builds_template(
                db, user_id, int(template["account_id"]), transfer_account_id
            ):
                continue
            if personal_to_business_template(
                db,
                scheduled_id=int(template["id"]),
                payee=template["payee"],
                transfer_account_id=template["transfer_account_id"],
            ):
                continue
            amount = _as_decimal(template["amount"])
            is_estimate = bool(template["is_estimate"])
            alias, alias_shared = _effective_alias(db, template["id"], template["bank_payee_alias"])
            for occurred_on in _occurrence_dates(template, today, horizon):
                if occurrence_resolved(db, int(template["id"]), occurred_on):
                    continue
                month_covered = _one_planned_inflow_per_month(amount, template["cadence"]) and _planned_month_fulfills(
                    db,
                    account_id,
                    amount,
                    occurred_on,
                    template["payee"],
                    is_estimate=is_estimate,
                    bank_payee_alias=alias,
                    scheduled_id=template["id"],
                )
                matched = _cleared_fulfills(
                    db,
                    account_id,
                    amount,
                    occurred_on,
                    template["payee"],
                    is_estimate=is_estimate,
                    bank_payee_alias=alias,
                    planned_scheduled_id=template["id"],
                    alias_shared=alias_shared,
                )
                if month_covered or matched:
                    if matched:
                        _remember_bank_alias(db, template["id"], matched["payee"], template["payee"])
                    else:
                        _attach_missing_transfer_leg(
                            db,
                            entry_id=None,
                            account_id=account_id,
                            scheduled_id=int(template["id"]),
                            occurred_on=occurred_on,
                            transfer_account_id=transfer_account_id,
                            category_id=template["category_id"],
                            amount=amount,
                            user_id=user_id,
                        )
                    continue
                inserted = db.execute(
                    text(
                        """
                        INSERT INTO ledger_entries (
                            account_id, amount, occurred_on, payee, status, source, scheduled_id, debt_id
                        )
                        VALUES (
                            :account_id, :amount, :occurred_on, :payee, 'planned', 'manual',
                            :scheduled_id, :debt_id
                        )
                        ON CONFLICT (scheduled_id, occurred_on) WHERE scheduled_id IS NOT NULL
                        DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "account_id": account_id,
                        "amount": amount,
                        "occurred_on": occurred_on,
                        "payee": template["payee"],
                        "scheduled_id": template["id"],
                        "debt_id": template["debt_id"] if "debt_id" in template.keys() else None,
                    },
                ).mappings().fetchone()
                category_id = template["category_id"]
                if category_id is None and template["debt_id"] is not None:
                    category_id = _get_or_create_category(db, DEBT_PAYMENT_CATEGORY)
                if inserted and category_id is not None:
                    category = db.execute(
                        text("SELECT name FROM categories WHERE id = :id"),
                        {"id": category_id},
                    ).scalar()
                    if category:
                        _replace_splits(
                            db,
                            inserted["id"],
                            [{"category": category, "amount": abs(amount)}],
                        )
                _attach_missing_transfer_leg(
                    db,
                    entry_id=int(inserted["id"]) if inserted else None,
                    account_id=account_id,
                    scheduled_id=int(template["id"]),
                    occurred_on=occurred_on,
                    transfer_account_id=transfer_account_id,
                    category_id=template["category_id"],
                    amount=amount,
                    user_id=user_id,
                )
    _prune_fulfilled_scheduled_planned(db, account_id, user_id=user_id)
    fulfill_planned_against_cleared(db, account_id, user_id=user_id)
    mark_due_planned_income(db, account_id, today)


def mark_due_planned_income(db: Connection, account_id: int, today: date) -> None:
    """Flag planned income due today or earlier so Processing and available agree."""
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET processing_flag = true
            WHERE account_id = :account_id
              AND status = 'planned'
              AND posted_on IS NULL
              AND amount > 0
              AND occurred_on <= :today
              AND COALESCE(source, 'manual') <> 'import'
              AND processing_flag IS NOT TRUE
            """
        ),
        {"account_id": account_id, "today": today},
    )


def create_scheduled(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    require_owned_account(db, user_id, payload["account_id"])
    amount = _as_decimal(payload["amount"])
    if amount == ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="amount must be signed (negative = out)")
    cadence = payload.get("cadence") or "monthly"
    if cadence not in SUPPORTED_CADENCES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cadence must be monthly, weekly, or every_2_weeks",
        )
    next_date = _as_date(payload.get("next_date"))
    day_of_month = payload.get("day_of_month")
    if cadence == "monthly":
        if next_date is not None:
            day_of_month = next_date.day
        elif day_of_month is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="day_of_month is required")
    elif next_date is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="next_date is required")
    category_id = None
    if payload.get("category"):
        category_id = _get_or_create_category(db, str(payload["category"]).strip())
    transfer_account_id = payload.get("transfer_account_id")
    if transfer_account_id == payload["account_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="transfer_account_id must be a different account",
        )
    if transfer_account_id is not None:
        require_owned_account(db, user_id, transfer_account_id)
    if personal_to_business_template(
        db,
        scheduled_id=None,
        payee=payload.get("payee"),
        transfer_account_id=transfer_account_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="personal-to-business transfers are not scheduled",
        )
    debt_id = payload.get("debt_id")
    if debt_id is not None:
        require_owned_debt(db, user_id, int(debt_id))
    alias = (payload.get("bank_payee_alias") or "").strip() or None
    source_entry_id = payload.get("source_entry_id")
    if source_entry_id is not None:
        source = _owned_entry(db, user_id, int(source_entry_id))
        if int(source["account_id"]) != int(payload["account_id"]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="source_entry_id must belong to the same account",
            )
        if alias is None:
            alias = source["payee"]
    anchor_amount = amount if sets_schedule_anchor(db, user_id) else None
    income_type = classify_income_type(
        amount=amount,
        payee=payload.get("payee"),
        category=payload.get("category"),
        transfer_account_id=transfer_account_id,
        income_type=payload.get("income_type"),
    )
    row = db.execute(
        text(
            """
            INSERT INTO scheduled (
                account_id, payee, amount, cadence, day_of_month, next_date, active,
                category_id, transfer_account_id, debt_id, is_estimate, bank_payee_alias,
                anchor_amount, income_type
            )
            VALUES (
                :account_id, :payee, :amount, :cadence, :day_of_month, :next_date, :active,
                :category_id, :transfer_account_id, :debt_id, :is_estimate, :bank_payee_alias,
                :anchor_amount, :income_type
            )
            RETURNING id, account_id, payee, amount, cadence, day_of_month, next_date, active,
                      category_id, transfer_account_id, debt_id, is_estimate, bank_payee_alias
            """
        ),
        {
            "account_id": payload["account_id"],
            "payee": payload["payee"],
            "amount": amount,
            "cadence": cadence,
            "day_of_month": day_of_month,
            "next_date": next_date,
            "active": payload.get("active", True),
            "category_id": category_id,
            "transfer_account_id": transfer_account_id,
            "debt_id": debt_id,
            "is_estimate": bool(payload.get("is_estimate", False)),
            "bank_payee_alias": alias,
            "anchor_amount": anchor_amount,
            "income_type": income_type,
        },
    ).mappings().one()
    if row["active"]:
        materialize_account(db, row["account_id"], user_id=user_id)
    return _serialize_template(db, user_id, row["id"])


def list_scheduled(
    db: Connection,
    user_id: int,
    account_id: int | None = None,
    *,
    hide_business: bool = False,
) -> list[dict[str, Any]]:
    clauses = ["ua.user_id = :user_id"]
    params: dict[str, Any] = {"user_id": user_id}
    if account_id is not None:
        require_owned_account(db, user_id, account_id, hide_business=hide_business)
        clauses.append("s.account_id = :account_id")
        params["account_id"] = account_id
    apply_household_account_limit(clauses, params, "a.id")
    rows = db.execute(
        text(
            f"""
            SELECT s.id, s.account_id, s.payee, s.amount, s.cadence, s.day_of_month,
                   s.next_date, s.active, s.archived_at, s.category_id, s.transfer_account_id,
                   s.debt_id, s.is_estimate, s.bank_payee_alias, s.income_type, c.name AS category
            FROM scheduled s
            INNER JOIN accounts a ON a.id = s.account_id
            INNER JOIN user_accounts ua ON ua.account_id = s.account_id
            LEFT JOIN categories c ON c.id = s.category_id
            WHERE {' AND '.join(clauses)}
            ORDER BY s.archived_at NULLS FIRST, s.id DESC
            """
        ),
        params,
    ).mappings().all()
    return [_serialize(db, row, _planned_occurrences(db, row["id"]), user_id=user_id) for row in rows]


def update_scheduled(
    db: Connection,
    user_id: int,
    scheduled_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    current = _owned_template(db, user_id, scheduled_id)
    if _is_archived(current):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Archived schedules are read-only",
        )
    amount = _as_decimal(payload["amount"]) if payload.get("amount") is not None else _as_decimal(current["amount"])
    if amount == ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="amount must be signed (negative = out)")
    cadence = payload.get("cadence") or current["cadence"]
    if cadence not in SUPPORTED_CADENCES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cadence must be monthly, weekly, or every_2_weeks",
        )
    category_id = current["category_id"]
    if payload.get("category"):
        category_id = _get_or_create_category(db, str(payload["category"]).strip())
    active = current["active"] if payload.get("active") is None else payload["active"]
    next_date = current["next_date"] if payload.get("next_date") is None else _as_date(payload["next_date"])
    day_of_month = current["day_of_month"] if payload.get("day_of_month") is None else payload["day_of_month"]
    if cadence == "monthly" and payload.get("next_date") is not None and next_date is not None:
        day_of_month = next_date.day
    transfer_account_id = (
        current["transfer_account_id"]
        if payload.get("transfer_account_id") is None
        else payload["transfer_account_id"]
    )
    if transfer_account_id == current["account_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="transfer_account_id must be a different account",
        )
    if transfer_account_id is not None:
        require_owned_account(db, user_id, transfer_account_id)
    payee = payload.get("payee") if payload.get("payee") is not None else current["payee"]
    already_blocked = personal_to_business_template(
        db,
        scheduled_id=int(current["id"]),
        payee=current["payee"],
        transfer_account_id=current["transfer_account_id"],
    )
    if not already_blocked and personal_to_business_template(
        db,
        scheduled_id=None,
        payee=payee,
        transfer_account_id=transfer_account_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="personal-to-business transfers are not scheduled",
        )
    debt_id = current["debt_id"] if "debt_id" not in payload else payload.get("debt_id")
    if debt_id is not None:
        require_owned_debt(db, user_id, int(debt_id))
    is_estimate = current["is_estimate"] if payload.get("is_estimate") is None else payload["is_estimate"]
    if "bank_payee_alias" not in payload:
        alias = current["bank_payee_alias"]
    else:
        alias = (payload.get("bank_payee_alias") or "").strip() or None
    set_anchor = sets_schedule_anchor(db, user_id) and amount != _as_decimal(current["amount"])
    stored_type = current["income_type"] if "income_type" in current.keys() else None
    if "income_type" not in payload:
        # An older row with no type stays unset. Saving the form must not stamp Other.
        income_type = stored_type
    else:
        chosen = payload.get("income_type")
        if chosen not in {"payroll", "bonus", "shared_bill", "transfer", "other"}:
            chosen = None
        category_name = payload.get("category") if payload.get("category") else current["category"]
        income_type = classify_income_type(
            amount=amount,
            payee=payee,
            category=category_name,
            transfer_account_id=transfer_account_id,
            income_type=chosen,
        )
    row = db.execute(
        text(
            """
            UPDATE scheduled
            SET payee = :payee,
                amount = :amount,
                cadence = :cadence,
                day_of_month = :day_of_month,
                next_date = :next_date,
                active = :active,
                category_id = :category_id,
                transfer_account_id = :transfer_account_id,
                debt_id = :debt_id,
                is_estimate = :is_estimate,
                bank_payee_alias = :bank_payee_alias,
                income_type = :income_type,
                anchor_amount = CASE
                    WHEN :set_anchor THEN :anchor_amount
                    ELSE anchor_amount
                END
            WHERE id = :scheduled_id
            RETURNING id, account_id, payee, amount, cadence, day_of_month, next_date, active,
                      category_id, transfer_account_id, debt_id, is_estimate, bank_payee_alias
            """
        ),
        {
            "scheduled_id": scheduled_id,
            "payee": current["payee"] if payload.get("payee") is None else payload["payee"],
            "amount": amount,
            "cadence": cadence,
            "day_of_month": day_of_month,
            "next_date": next_date,
            "active": active,
            "category_id": category_id,
            "transfer_account_id": transfer_account_id,
            "debt_id": debt_id,
            "is_estimate": bool(is_estimate),
            "bank_payee_alias": alias,
            "income_type": income_type,
            "set_anchor": set_anchor,
            "anchor_amount": amount,
        },
    ).mappings().one()
    if row["active"] and not payload.get("keep_planned"):
        materialize_account(db, row["account_id"], user_id=user_id)
    elif not row["active"]:
        _delete_planned_and_linked(db, scheduled_id, user_id, refuse_off_limits=True)
        prune_inactive_planned(db, row["account_id"], user_id=user_id)
    return _serialize_template(db, user_id, row["id"])


def _refuse_ungranted_pairs(db: Connection, user_id: int, linked_rows: list[Any]) -> None:
    """Read both sides of every planned pair. Raise before any delete."""
    for row in linked_rows:
        source_id = int(row["id"])
        source_account = db.execute(
            text("SELECT account_id FROM ledger_entries WHERE id = :entry_id"),
            {"entry_id": source_id},
        ).scalar()
        if source_account is not None:
            require_owned_account(db, user_id, int(source_account))
        other = _counterpart_account_id(db, source_id)
        if other is not None and not user_owns_account(db, user_id, other):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=LINKED_DELETE_DENIED)


def _guard_editor_planned_cleanup(
    db: Connection,
    user_id: int | None,
    scheduled_id: int,
) -> None:
    """Before a planned-row prune. A carved editor must be allowed on every touched account.

    That includes the linked leg on the other account. One account outside the
    carve-out refuses the cleanup, and the caller writes nothing. Owners, and
    editors with no carve-out configured, keep the existing delete.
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
    rows = db.execute(
        text(
            """
            SELECT e.account_id, e.linked_entry_id, c.account_id AS counterpart_account_id
            FROM ledger_entries e
            LEFT JOIN ledger_entries c ON c.id = e.linked_entry_id
            WHERE e.scheduled_id = :scheduled_id
              AND e.status = 'planned'
            """
        ),
        {"scheduled_id": scheduled_id},
    ).mappings().all()
    accounts: set[int] = set()
    for row in rows:
        if row["account_id"] is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
        accounts.add(int(row["account_id"]))
        if row["linked_entry_id"] is None:
            continue
        if row["counterpart_account_id"] is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
        accounts.add(int(row["counterpart_account_id"]))
    for account_id in accounts:
        if not pair_allowed(username, carved_user_id, account_id, pairs):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def _delete_planned_and_linked(
    db: Connection,
    scheduled_id: int,
    user_id: int | None = None,
    *,
    refuse_off_limits: bool = False,
) -> list[Any]:
    pending = db.execute(
        text(
            """
            SELECT COUNT(*)
            FROM ledger_entries
            WHERE scheduled_id = :scheduled_id AND status = 'planned'
            """
        ),
        {"scheduled_id": scheduled_id},
    ).scalar_one()
    if int(pending) > 0:
        raise_if_ledger_delete_denied(db, user_id)
    _guard_editor_planned_cleanup(db, user_id, scheduled_id)
    linked_rows = db.execute(
        text(
            """
            SELECT id, linked_entry_id
            FROM ledger_entries
            WHERE scheduled_id = :scheduled_id
              AND status = 'planned'
              AND linked_entry_id IS NOT NULL
            """
        ),
        {"scheduled_id": scheduled_id},
    ).mappings().all()
    if refuse_off_limits and user_id is not None:
        _refuse_ungranted_pairs(db, user_id, list(linked_rows))
    protected: set[int] = set()
    for row in linked_rows:
        source_id = int(row["id"])
        linked_id = int(row["linked_entry_id"])
        if _counterpart_is_off_limits(db, user_id, source_id):
            protected.add(source_id)
            continue
        db.execute(
            text("UPDATE ledger_entries SET linked_entry_id = NULL WHERE id = :entry_id"),
            {"entry_id": linked_id},
        )
        db.execute(text("DELETE FROM ledger_entries WHERE id = :entry_id"), {"entry_id": linked_id})
    source_ids = db.execute(
        text(
            """
            SELECT id
            FROM ledger_entries
            WHERE scheduled_id = :scheduled_id AND status = 'planned'
            """
        ),
        {"scheduled_id": scheduled_id},
    ).scalars().all()
    deleted: list[Any] = []
    for source_id in source_ids:
        entry_id = int(source_id)
        if entry_id in protected:
            continue
        db.execute(
            text("UPDATE ledger_entries SET linked_entry_id = NULL WHERE id = :entry_id"),
            {"entry_id": entry_id},
        )
        removed = db.execute(
            text("DELETE FROM ledger_entries WHERE id = :entry_id RETURNING id"),
            {"entry_id": entry_id},
        ).mappings().all()
        deleted.extend(removed)
    return deleted


SCHEDULED_CONFIRM_NOTE = (
    "Dry-run only. Nothing was deleted. Pass confirm=true to execute this change."
)


def preview_scheduled_delete(
    db: Connection,
    user_id: int,
    scheduled_id: int,
    *,
    archive: bool,
) -> dict[str, Any]:
    """Read-only preview for DELETE /api/scheduled/{id}[/future] without confirm=true.

    Same ownership, archived and linked-pair checks as the real call, so a
    refusal (404 / 400 / 403) shows up before the user is asked to confirm."""
    current = _owned_template(db, user_id, scheduled_id)
    archived = _is_archived(current)
    if archived and not archive:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Archived schedules are read-only",
        )
    would_delete = 0
    if not archived:
        linked_rows = db.execute(
            text(
                """
                SELECT id, linked_entry_id
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id
                  AND status = 'planned'
                  AND linked_entry_id IS NOT NULL
                """
            ),
            {"scheduled_id": scheduled_id},
        ).mappings().all()
        _refuse_ungranted_pairs(db, user_id, list(linked_rows))
        would_delete = int(
            db.execute(
                text(
                    "SELECT count(*) FROM ledger_entries "
                    "WHERE scheduled_id = :scheduled_id AND status = 'planned'"
                ),
                {"scheduled_id": scheduled_id},
            ).scalar_one()
        )
    return {
        "dry_run": True,
        "confirm_required": True,
        "id": scheduled_id,
        "action": "archive" if archive else "stop_future",
        "would_delete_planned": would_delete,
        "note": SCHEDULED_CONFIRM_NOTE,
    }


def stop_future_scheduled(db: Connection, user_id: int, scheduled_id: int) -> dict[str, Any]:
    current = _owned_template(db, user_id, scheduled_id)
    if _is_archived(current):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Archived schedules are read-only",
        )
    deleted = _delete_planned_and_linked(db, scheduled_id, user_id, refuse_off_limits=True)
    db.execute(
        text("UPDATE scheduled SET active = false WHERE id = :scheduled_id"),
        {"scheduled_id": scheduled_id},
    )
    payload = _serialize_template(db, user_id, scheduled_id)
    payload["deleted"] = len(deleted)
    return payload


def delete_scheduled(db: Connection, user_id: int, scheduled_id: int) -> dict[str, Any]:
    current = _owned_template(db, user_id, scheduled_id)
    if _is_archived(current):
        payload = _serialize_template(db, user_id, scheduled_id)
        payload["deleted_planned"] = 0
        return payload
    deleted = _delete_planned_and_linked(db, scheduled_id, user_id, refuse_off_limits=True)
    db.execute(
        text(
            """
            UPDATE scheduled
            SET active = false, archived_at = COALESCE(archived_at, now())
            WHERE id = :scheduled_id
            """
        ),
        {"scheduled_id": scheduled_id},
    )
    payload = _serialize_template(db, user_id, scheduled_id)
    payload["deleted_planned"] = len(deleted)
    return payload
