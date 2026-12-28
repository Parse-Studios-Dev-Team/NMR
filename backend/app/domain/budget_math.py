"""YNAB-shaped Ready to Assign. The only RTA formula in V2.

RTA income is every ledger row with amount > 0 in the month (`occurred_on`),
planned and cleared, excluding linked transfer inflows (NMR-381). A month
that has not started counts that planned pay as well as cleared income, so
the month can be projected (NMR-488). The open month already counted planned
pay once (NMR-267). Month Flow still shows that planned pay. On-budget
linked transfers are RTA-neutral; they are not new household cash. Month Flow
income is a different number: cash in for the selected account, including
destination inbound transfers (NMR-415). Outbound transfers stay out of that
account's income. Envelope spent is outflow splits only (`amount < 0`). A skipped
occurrence and a bank row absorbed by a match (`status` skipped, or
`superseded_by` set) are not spent, not Ready to assign income, and not
part of the statement adjustment.
Month-summary category totals are a different number: `category_signed_net`
subtracts unlinked inflows that were categorized on that envelope. Those
inflows stay in Ready to assign income. Folding them into envelope spent
would count the refund twice.
Inflow labels such as "Income" do not become envelopes and do not steal from
RTA. Internal transfers (category Transfer, or any row with linked_entry_id)
list on the Transfer envelope and consume that assigned remaining. They do
not count as Where-it-went merchant spend, Tight leftover, or overspend
that steals from RTA.
Overspent envelopes other than Transfer steal from RTA only when cash has
left: cleared spend plus Processing (bank-import planned). Manual planned
reserves the envelope (`spent_planned` / remaining) but does not steal RTA
(NMR-388). Planned rows linked to a debt (`debt_id`) do not count as
envelope spent, overspend, or RTA until they are cleared. Cleared debt-tagged
rows drive both the stored liability and the Debt envelope.

Month lifecycle (NMR-301 / NMR-421):
- Opening a month writes an immutable per-category imprint.
- Mid-month assign changes are adjustments, not imprint edits.
- Closing a live month covers overspend first (Processing counts; manual
  planned does not steal), then releases unused remaining into leftover
  Ready to assign where spent is final — including Housing. Spent is final
  when the envelope has no remaining in-month planned / open obligation.
  Debt planned dues (Acme Auto / Acme Card style) keep that remaining.
- Housing leftover-as-extra (NMR-401) is off for live close and preview.
  Unused Housing does not become next-month `rolled_in`.
- Open-month Ready to assign stays income − assigned − overspend. Close
  still releases unused remaining into that month's leftover Ready to
  assign (NMR-421). Next From last month is prior month-end cash
  (NMR-432 option 2), not leftover RTA.
- From last month is prior month-end cash. Past / live month-ends copy
  `available()`. When that day is still ahead, copy `projected()`
  (NMR-436) so yearbook months walk. That cash includes every unposted
  charge, every processing credit, and every planned row not yet posted
  that is dated after today (manual paychecks included). A past credit
  stays out until it posts only when it is not processing. It is not
  Income. That walk starts
  only after real RTA income or a budget month exists on or before the
  prior month. An opening statement alone is not income, and linked
  transfers are not income (NMR-454). Closed-month leftover unused
  assigned stays that month's leftover Ready to assign and does not walk.
  Housing leftover does not roll as extra. Do not mint a starting-balance
  income row. Close rejects a month after the current business month
  (NMR-420). To next month is this month's ending cash from the same
  helper (NMR-434); next From last month copies it once the walk has
  started.

    leftover = 0 until real income or a budget month exists on or before prior_end
               else available(prior_end) if prior_end <= today else projected(prior_end)
    inflow   = SUM(RTA income in month) + leftover
    outflow  = SUM(envelope assigned this month)
    RTA      = inflow − outflow − SUM(max(0, cash spent − assigned − rolled_in))
"""

from __future__ import annotations

import json
from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import (
    available,
    balance_before,
    business_today,
    forecast_counts,
    processing_sql,
    projected,
)
from app.domain.ledger import CORRECTION_PAYEE, _as_decimal, _get_or_create_category
from app.domain.money import strict_money
from app.utils.account_access import account_labels, require_owned_account

ZERO = Decimal("0.00")


def _budget_visible(alias: str = "") -> str:
    """Rows that still count as money. Skipped and absorbed bank rows do not."""
    prefix = f"{alias}." if alias else ""
    return f"{prefix}status <> 'skipped' AND {prefix}superseded_by IS NULL"


def envelope_visible_predicate(alias: str = "e") -> str:
    """Visible rows envelope math keeps. A planned debt payment is not one of them."""
    prefix = f"{alias}." if alias else ""
    return (
        f"{_budget_visible(alias)}"
        f" AND NOT ({prefix}status = 'planned' AND {prefix}debt_id IS NOT NULL)"
    )


def envelope_spent_predicate(alias: str = "e") -> str:
    """Outflows that envelope spent sums. Planned debt payments are out."""
    prefix = f"{alias}." if alias else ""
    return f"{prefix}amount < 0 AND {envelope_visible_predicate(alias)}"


_CENTS = Decimal("0.01")


def category_signed_net(spent: Decimal, returned: Decimal) -> Decimal:
    """Signed net outflow for one month-summary category.

    Positive means more left the category than came back. A return with no
    outflow is negative. ``spent`` and ``returned`` stay separate at the
    API so neither side of that net is dropped. Envelope spent in
    ``_category_activity`` does not call this.
    """
    return (_as_decimal(spent) - _as_decimal(returned)).quantize(_CENTS)


# Bills already on the cash-flow curve. Leftover remaining here is not discretionary.
BILL_CATEGORY_NAMES = frozenset(
    {
        "housing",
        "rent",
        "utilities",
        "internet",
        "phone",
        "insurance",
        "transfer",
        "debt",
        "subscriptions",
        "taxes",
        "savings",
        "income",
        "cash app payback",
    }
)


def parse_month(value: str) -> date:
    try:
        year_str, month_str = value.split("-")
        month_start = date(int(year_str), int(month_str), 1)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="month must be YYYY-MM") from exc
    return month_start


def _add_months(month_start: date, delta: int) -> date:
    month_index = month_start.year * 12 + (month_start.month - 1) + delta
    year, month = divmod(month_index, 12)
    return date(year, month + 1, 1)


def _month_end(month_start: date) -> date:
    return date(month_start.year, month_start.month, monthrange(month_start.year, month_start.month)[1])


def _month_income(db: Connection, account_id: int, month_start: date) -> Decimal:
    """Ready to assign inflow. Not Month Flow income.

    Cleared and planned pay both count, including a month that has not
    started (NMR-488). The open month already counted that pay once
    (NMR-267); this does not add it again. Month Flow still lists planned
    income on its own row.
    """
    cleared, planned = _positive_ledger_parts(db, account_id, month_start, exclude_linked=True)
    return cleared + planned


def _flow_status(cleared: Decimal, planned: Decimal) -> str:
    has_cleared = cleared > ZERO
    has_planned = planned > ZERO
    if has_cleared and has_planned:
        return "mixed"
    if has_planned:
        return "planned"
    return "cleared"


def _positive_ledger_parts(
    db: Connection,
    account_id: int,
    month_start: date,
    *,
    exclude_linked: bool,
) -> tuple[Decimal, Decimal]:
    rows = db.execute(
        text(
            f"""
            SELECT status, COALESCE(SUM(amount), 0) AS total
            FROM ledger_entries
            WHERE account_id = :account_id
              AND amount > 0
              AND (:exclude_linked = false OR linked_entry_id IS NULL)
              AND occurred_on >= :start
              AND occurred_on <= :end
              AND {_budget_visible()}
            GROUP BY status
            """
        ),
        {
            "account_id": account_id,
            "start": month_start,
            "end": _month_end(month_start),
            "exclude_linked": exclude_linked,
        },
    ).mappings().all()
    cleared = ZERO
    planned = ZERO
    for row in rows:
        amount = _as_decimal(row["total"])
        if row["status"] == "planned":
            planned += amount
        elif row["status"] == "cleared":
            cleared += amount
    return cleared, planned


def _month_income_activity(
    db: Connection, account_id: int, month_start: date
) -> list[dict[str, Any]]:
    """Cash-in rows that compose Month Flow income. Includes inbound transfers."""
    rows = db.execute(
        text(
            f"""
            SELECT payee, occurred_on, posted_on, amount, status,
                   ({processing_sql()}) AS processing
            FROM ledger_entries
            WHERE account_id = :account_id
              AND amount > 0
              AND occurred_on >= :start
              AND occurred_on <= :end
              AND {_budget_visible()}
            ORDER BY occurred_on, id
            """
        ),
        {
            "account_id": account_id,
            "start": month_start,
            "end": _month_end(month_start),
        },
    ).mappings().all()
    activity: list[dict[str, Any]] = []
    for row in rows:
        posted = row["posted_on"]
        activity.append(
            {
                "payee": row["payee"] or "",
                "occurred_on": row["occurred_on"].isoformat(),
                "posted_on": posted.isoformat() if posted else None,
                "amount": str(_as_decimal(row["amount"])),
                "status": row["status"],
                "processing": bool(row["processing"]),
            }
        )
    return activity


def _month_expense_parts(envelopes: list[dict[str, Any]]) -> tuple[Decimal, Decimal]:
    cleared = ZERO
    planned = ZERO
    for envelope in envelopes:
        if envelope["category"].casefold() == "transfer":
            continue
        cleared += _as_decimal(envelope.get("spent_cleared") or ZERO)
        planned += _as_decimal(envelope.get("spent_planned") or ZERO)
    return cleared, planned


class _SignedParts:
    """Cleared and planned portions of one Month Flow adjustment."""

    def __init__(self) -> None:
        self.cleared = ZERO
        self.planned = ZERO

    def add(self, amount: Decimal, *, planned: bool) -> None:
        if planned:
            self.planned += amount
        else:
            self.cleared += amount

    @property
    def total(self) -> Decimal:
        return self.cleared + self.planned


def _money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def _parts_chip(parts: _SignedParts) -> str:
    has_cleared = parts.cleared != ZERO
    has_planned = parts.planned != ZERO
    if has_cleared and has_planned:
        return "Cleared and planned"
    if has_planned:
        return "Planned"
    return "Cleared"


def _adjustment_row(key: str, label: str, signed: Decimal, chip: str) -> dict[str, str] | None:
    signed = signed.quantize(Decimal("0.01"))
    if signed == ZERO:
        return None
    return {
        "key": key,
        "label": label,
        "amount": _money(abs(signed)),
        "direction": "in" if signed > ZERO else "out",
        "chip": chip,
    }


def _counts_toward_ending_cash(status: str, processing: bool, month_uses_projected: bool) -> bool:
    """Outflows that `available` / `projected` include in this month's ending cash.

    Cleared rows and Processing count. Manual planned charges count too,
    in a closed month and in a live one. ``month_uses_projected`` stays in
    the signature so both month kinds share that rule.
    """
    if status == "cleared" or processing or status == "planned":
        return True
    return month_uses_projected


def _month_ledger_rows(db: Connection, account_id: int, month_start: date) -> list[Any]:
    return db.execute(
        text(
            f"""
            SELECT e.amount, e.status, e.payee, e.linked_entry_id, e.debt_id,
                   e.occurred_on, e.posted_on, e.source, e.import_key,
                   ({processing_sql("e")}) AS processing,
                   COALESCE((
                       SELECT SUM(s.amount)
                       FROM ledger_splits s
                       INNER JOIN categories c ON c.id = s.category_id
                       WHERE s.entry_id = e.id
                         AND lower(c.name) = 'transfer'
                   ), 0) AS transfer_splits,
                   EXISTS (
                       SELECT 1 FROM ledger_splits s WHERE s.entry_id = e.id
                   ) AS has_splits
            FROM ledger_entries e
            WHERE e.account_id = :account_id
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              AND {_budget_visible("e")}
            """
        ),
        {
            "account_id": account_id,
            "start": month_start,
            "end": _month_end(month_start),
        },
    ).mappings().all()


def _month_flow_adjustments(
    db: Connection,
    account_id: int,
    month_start: date,
    *,
    income: Decimal,
    expenses: Decimal,
    from_last: Decimal,
    to_next: Decimal,
) -> list[dict[str, str]]:
    """Labeled cash outside Income and Expenses so the walk hits To next month.

    Income stays cash in (including inbound transfers). Expenses stay envelope
    spend excluding Transfer and planned debt. This does not change Ready to
    assign. Signed adjustments are +in / −out:

        from_last + income − expenses + adjustments = to_next
    """
    today = business_today()
    month_uses_projected = _month_end(month_start) > today
    transfers = _SignedParts()
    uncategorized = _SignedParts()
    planned_debt = _SignedParts()
    manual_planned_income = ZERO
    manual_planned_expense = ZERO

    for row in _month_ledger_rows(db, account_id, month_start):
        amount = _as_decimal(row["amount"])
        status = str(row["status"])
        processing = bool(row["processing"])
        planned = status == "planned"
        has_splits = bool(row["has_splits"])
        linked = row["linked_entry_id"] is not None
        debt_id = row["debt_id"]
        transfer_splits = _as_decimal(row["transfer_splits"])

        # Planned income the month-end cash leaves out: all of it in a closed
        # month, and in a future month-end only rows the forecast skips
        # (past-dated or already posted). projected() counts the rest.
        if (
            amount > ZERO
            and planned
            and not processing
            and not (month_uses_projected and forecast_counts(row, today))
        ):
            manual_planned_income += amount
        if amount < ZERO and planned and not processing and debt_id is None and has_splits:
            manual_planned_expense += (-amount) - transfer_splits

        if amount >= ZERO or not _counts_toward_ending_cash(status, processing, month_uses_projected):
            continue
        if planned and debt_id is not None:
            planned_debt.add(amount, planned=True)
            continue

        transfer_abs = (-amount) if linked and not has_splits else transfer_splits
        if transfer_abs != ZERO:
            transfers.add(-transfer_abs, planned=planned)
        if (
            not has_splits
            and not linked
            and str(row["payee"] or "") != CORRECTION_PAYEE
        ):
            uncategorized.add(amount, planned=planned)

    # Planned inflows in Month income that ending cash leaves out (see
    # above) are backed out here. Unposted charges are already in that
    # cash, so they are not added back on top of Expenses.
    planned_offset = -manual_planned_income

    rows: list[dict[str, str]] = []
    for item in (
        _adjustment_row("transfers", "Transfers", transfers.total, _parts_chip(transfers)),
        _adjustment_row("uncategorized", "Uncategorized", uncategorized.total, _parts_chip(uncategorized)),
        _adjustment_row("planned_debt", "Planned debt", planned_debt.total, _parts_chip(planned_debt)),
        _adjustment_row("planned_not_cleared", "Planned, not cleared", planned_offset, "Planned"),
    ):
        if item is not None:
            rows.append(item)

    walk = from_last + income - expenses
    for item in rows:
        signed = _as_decimal(item["amount"])
        walk += signed if item["direction"] == "in" else -signed
    statement = _adjustment_row("statement", "Statement adjustment", to_next - walk, "Cash")
    if statement is not None:
        rows.append(statement)
    return rows


def month_flow(
    db: Connection,
    account_id: int,
    month_start: date,
    envelopes: list[dict[str, Any]],
    *,
    persist: bool = True,
) -> dict[str, Any]:
    """Selected-month cash walk. Not a second balance function.

    Income is cash in for this account (`amount > 0`), including inbound
    linked transfers. That is not `_month_income` / RTA (NMR-381). From last
    month is prior month-end cash (NMR-432 / NMR-436), not dated income and
    not leftover Ready to assign. To next month is this month's ending cash
    from the same helper (NMR-434). Expenses are envelope spent excluding
    Transfer (Where-it-went / leftover non-spend). Net = income − expenses.

    Those rows use different cuts of the ledger, so they do not add to ending
    cash by themselves (NMR-461). `flow_adjustments` names the rest — outbound
    transfers, uncategorized rows, planned debt, planned amounts a closed
    month has not cleared, and the statement plug — so:

        from_last + income − expenses + adjustments = to_next
    """
    income_cleared, income_planned = _positive_ledger_parts(
        db, account_id, month_start, exclude_linked=False
    )
    income = income_cleared + income_planned
    expense_cleared, expense_planned = _month_expense_parts(envelopes)
    expenses = expense_cleared + expense_planned
    from_last = _prior_leftover_rta(db, account_id, month_start, ensure_live=persist)
    to_next = _month_end_cash(db, account_id, month_start)
    return {
        "month_income": str(income),
        "income_cleared": str(income_cleared),
        "income_planned": str(income_planned),
        "from_last_month": str(from_last),
        "month_expenses": str(expenses),
        "expense_cleared": str(expense_cleared),
        "expense_planned": str(expense_planned),
        "month_net": str(income - expenses),
        "to_next_month": str(to_next),
        "income_status": _flow_status(income_cleared, income_planned),
        "expense_status": _flow_status(expense_cleared, expense_planned),
        "flow_adjustments": _month_flow_adjustments(
            db,
            account_id,
            month_start,
            income=income,
            expenses=expenses,
            from_last=from_last,
            to_next=to_next,
        ),
    }


def _category_rolls_over(db: Connection, category_id: int) -> bool:
    flag = db.execute(
        text("SELECT rollover FROM categories WHERE id = :category_id"),
        {"category_id": category_id},
    ).scalar_one_or_none()
    return bool(flag)


def _prior_rolled_in(
    db: Connection,
    account_id: int,
    month_start: date,
    category_id: int,
    category_name: str,
) -> Decimal:
    if not _category_rolls_over(db, category_id):
        return ZERO
    prior_start = _add_months(month_start, -1)
    prior = _get_month_row(db, account_id, prior_start)
    if prior is None:
        return ZERO
    if prior["locked_at"] is not None:
        snapshot = db.execute(
            text(
                """
                SELECT rollover_snapshot
                FROM budget_envelopes
                WHERE budget_month_id = :month_id AND category_id = :category_id
                """
            ),
            {"month_id": prior["id"], "category_id": category_id},
        ).scalar_one_or_none()
        amount = _as_decimal(snapshot) if snapshot is not None else ZERO
        return amount if amount > ZERO else ZERO
    envelopes, _overspend = _category_activity(db, account_id, prior_start, month_row=prior)
    for envelope in envelopes:
        if envelope["category"] == category_name:
            remaining = _as_decimal(envelope["remaining"])
            return remaining if remaining > ZERO else ZERO
    return ZERO


def _would_legacy_backfill(db: Connection, month_row: dict[str, Any] | None) -> bool:
    """True when opening the Budget page would copy envelopes into imprints."""
    if month_row is None or month_row["opened_at"] is not None:
        return False
    found = db.execute(
        text("SELECT 1 FROM budget_envelopes WHERE budget_month_id = :month_id LIMIT 1"),
        {"month_id": month_row["id"]},
    ).scalar_one_or_none()
    return found is not None


def _stored_assigned_total(db: Connection, month_id: int) -> Decimal:
    has_imprint = db.execute(
        text(
            """
            SELECT 1
            FROM budget_envelope_imprints
            WHERE budget_month_id = :month_id
            LIMIT 1
            """
        ),
        {"month_id": month_id},
    ).scalar_one_or_none()
    if has_imprint is not None:
        total = db.execute(
            text(
                """
                SELECT COALESCE((
                    SELECT SUM(imprint)
                    FROM budget_envelope_imprints
                    WHERE budget_month_id = :month_id
                ), 0) + COALESCE((
                    SELECT SUM(delta)
                    FROM budget_envelope_adjustments
                    WHERE budget_month_id = :month_id
                ), 0)
                """
            ),
            {"month_id": month_id},
        ).scalar_one()
        return _as_decimal(total)
    total = db.execute(
        text(
            """
            SELECT COALESCE(SUM(e.assigned), 0) AS total
            FROM budget_envelopes e
            WHERE e.budget_month_id = :month_id
            """
        ),
        {"month_id": month_id},
    ).scalar_one()
    return _as_decimal(total)


def _assigned_total_as_backfilled(db: Connection, month_id: int) -> Decimal:
    """Imprint + adjustment total a legacy backfill would store, without writing."""
    imprints = {
        int(row["category_id"]): _as_decimal(row["imprint"])
        for row in db.execute(
            text(
                """
                SELECT category_id, imprint
                FROM budget_envelope_imprints
                WHERE budget_month_id = :month_id
                """
            ),
            {"month_id": month_id},
        ).mappings().all()
    }
    envelopes = db.execute(
        text(
            """
            SELECT category_id, assigned
            FROM budget_envelopes
            WHERE budget_month_id = :month_id
            """
        ),
        {"month_id": month_id},
    ).mappings().all()
    for row in envelopes:
        imprints.setdefault(int(row["category_id"]), _as_decimal(row["assigned"]))
    adjustments = db.execute(
        text(
            """
            SELECT COALESCE(SUM(delta), 0)
            FROM budget_envelope_adjustments
            WHERE budget_month_id = :month_id
            """
        ),
        {"month_id": month_id},
    ).scalar_one()
    return sum(imprints.values(), ZERO) + _as_decimal(adjustments)


def _month_assigned(
    db: Connection, account_id: int, month_start: date, *, persist: bool = True
) -> Decimal:
    """Assigned for RTA: imprint + adjustments so close does not release leftover.

    Locked months store `assigned = spent`. Leftover Ready to assign must keep
    using the open-month assignment (NMR-416).

    ``persist=False`` uses the same total a legacy imprint backfill would store
    and does not write imprints or lifecycle columns.
    """
    month_row = _get_month_row(db, account_id, month_start)
    if month_row is None:
        return ZERO
    if not persist and _would_legacy_backfill(db, month_row):
        return _assigned_total_as_backfilled(db, month_row["id"])
    if persist:
        _backfill_legacy_month(db, month_row["id"], month_start)
    return _stored_assigned_total(db, month_row["id"])


def _get_month_row(db: Connection, account_id: int, month_start: date) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT id, opened_at, locked_at, history_imported,
                   released_to_leftover, leftover_rta_credit,
                   nmr421_housing_hold_migrated
            FROM budget_months
            WHERE account_id = :account_id AND month = :month
            """
        ),
        {"account_id": account_id, "month": month_start},
    ).mappings().fetchone()
    return dict(row) if row else None


def _get_or_create_month_id(db: Connection, account_id: int, month_start: date) -> int:
    return db.execute(
        text(
            """
            INSERT INTO budget_months (account_id, month)
            VALUES (:account_id, :month)
            ON CONFLICT (account_id, month) DO UPDATE SET month = EXCLUDED.month
            RETURNING id
            """
        ),
        {"account_id": account_id, "month": month_start},
    ).scalar_one()


def _category_imprint_and_adjustments(
    db: Connection, month_id: int, category_id: int
) -> tuple[Decimal, Decimal]:
    imprint = db.execute(
        text(
            """
            SELECT imprint
            FROM budget_envelope_imprints
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        {"month_id": month_id, "category_id": category_id},
    ).scalar_one_or_none()
    adjustments = db.execute(
        text(
            """
            SELECT COALESCE(SUM(delta), 0)
            FROM budget_envelope_adjustments
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        {"month_id": month_id, "category_id": category_id},
    ).scalar_one()
    return _as_decimal(imprint if imprint is not None else ZERO), _as_decimal(adjustments)


def _backfill_legacy_month(db: Connection, month_id: int, month_start: date) -> None:
    """Existing cutover rows without lifecycle metadata become imprint-only months."""
    opened_at = db.execute(
        text("SELECT opened_at FROM budget_months WHERE id = :month_id"),
        {"month_id": month_id},
    ).scalar_one_or_none()
    if opened_at is not None:
        return
    has_envelopes = db.execute(
        text("SELECT 1 FROM budget_envelopes WHERE budget_month_id = :month_id LIMIT 1"),
        {"month_id": month_id},
    ).scalar_one_or_none()
    if has_envelopes is None:
        return
    db.execute(
        text(
            """
            UPDATE budget_months
            SET opened_at = :opened_at, history_imported = true
            WHERE id = :month_id AND opened_at IS NULL
            """
        ),
        {"month_id": month_id, "opened_at": datetime.combine(month_start, datetime.min.time(), tzinfo=timezone.utc)},
    )
    rows = db.execute(
        text(
            """
            SELECT category_id, assigned
            FROM budget_envelopes
            WHERE budget_month_id = :month_id
            """
        ),
        {"month_id": month_id},
    ).mappings().all()
    for row in rows:
        db.execute(
            text(
                """
                INSERT INTO budget_envelope_imprints (budget_month_id, category_id, imprint)
                VALUES (:month_id, :category_id, :imprint)
                ON CONFLICT (budget_month_id, category_id) DO NOTHING
                """
            ),
            {
                "month_id": month_id,
                "category_id": row["category_id"],
                "imprint": row["assigned"],
            },
        )


def _carry_envelope_structure(db: Connection, account_id: int, month_start: date, month_id: int) -> None:
    """Copy prior-month envelope categories at $0. Money does not roll; structure does."""
    prior = _add_months(month_start, -1)
    prior_row = _get_month_row(db, account_id, prior)
    if prior_row is None:
        return
    db.execute(
        text(
            """
            INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
            SELECT :month_id, category_id, 0
            FROM budget_envelopes
            WHERE budget_month_id = :prior_id
            ON CONFLICT (budget_month_id, category_id) DO NOTHING
            """
        ),
        {"month_id": month_id, "prior_id": prior_row["id"]},
    )


def _ensure_month_open(db: Connection, account_id: int, month_start: date) -> dict[str, Any]:
    month_id = _get_or_create_month_id(db, account_id, month_start)
    row = _get_month_row(db, account_id, month_start)
    assert row is not None
    if row["locked_at"] is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="budget month is locked")
    if row["opened_at"] is None:
        db.execute(
            text(
                """
                UPDATE budget_months
                SET opened_at = :opened_at
                WHERE id = :month_id AND opened_at IS NULL
                """
            ),
            {"month_id": month_id, "opened_at": datetime.now(timezone.utc)},
        )
        _carry_envelope_structure(db, account_id, month_start, month_id)
    return row


def _prior_month_is_unlocked(db: Connection, account_id: int, month_start: date) -> bool:
    prior = _add_months(month_start, -1)
    row = _get_month_row(db, account_id, prior)
    if row is None:
        return False
    if row["locked_at"] is not None:
        return False
    has_activity = db.execute(
        text(
            """
            SELECT 1
            FROM budget_envelopes
            WHERE budget_month_id = :month_id
            LIMIT 1
            """
        ),
        {"month_id": row["id"]},
    ).scalar_one_or_none()
    return row["opened_at"] is not None or has_activity is not None


def open_month(db: Connection, user_id: int, account_id: int, month: str) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    month_start = parse_month(month)
    if _prior_month_is_unlocked(db, account_id, month_start):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="prior budget month must be closed before opening this month",
        )
    month_id = _get_or_create_month_id(db, account_id, month_start)
    row = _get_month_row(db, account_id, month_start)
    assert row is not None
    if row["locked_at"] is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="budget month is locked")
    if row["opened_at"] is None:
        db.execute(
            text(
                """
                UPDATE budget_months
                SET opened_at = :opened_at
                WHERE id = :month_id AND opened_at IS NULL
                """
            ),
            {"month_id": month_id, "opened_at": datetime.now(timezone.utc)},
        )
        _carry_envelope_structure(db, account_id, month_start, month_id)
    return month_budget(db, user_id, account_id, month)


def _envelope_has_open_obligation(envelope: dict[str, Any]) -> bool:
    """Manual planned or debt-linked planned still reserved. Processing is spent."""
    spent_planned = _as_decimal(envelope.get("spent_planned") or ZERO)
    spent_processing = _as_decimal(envelope.get("spent_processing") or ZERO)
    if spent_planned - spent_processing > ZERO:
        return True
    for item in envelope.get("activity") or []:
        if item.get("status") == "planned" and not item.get("processing"):
            return True
    return False


def _releasable_unused(
    envelopes: list[dict[str, Any]], *, skip_housing: bool = False
) -> Decimal:
    total = ZERO
    for envelope in envelopes:
        if skip_housing and envelope["category"].casefold() == "housing":
            continue
        remaining = _as_decimal(envelope["remaining"])
        if remaining <= ZERO or _envelope_has_open_obligation(envelope):
            continue
        total += remaining
    return total


def _released_unused_for_month(
    db: Connection,
    account_id: int,
    month_start: date,
    envelopes: list[dict[str, Any]],
    month_row: dict[str, Any] | None,
    *,
    treat_imported_as_live: bool = False,
) -> Decimal:
    imported = month_row is not None and bool(month_row.get("history_imported"))
    if imported and not treat_imported_as_live:
        return ZERO
    if month_row is not None and month_row.get("locked_at") is not None:
        frozen = month_row.get("released_to_leftover")
        if frozen is not None:
            return _as_decimal(frozen)
        return ZERO
    skip_housing = bool(month_row and month_row.get("nmr421_housing_hold_migrated"))
    return _releasable_unused(envelopes, skip_housing=skip_housing)


def _leftover_rta_credit(db: Connection, account_id: int, month_start: date) -> Decimal:
    row = _get_month_row(db, account_id, month_start)
    if row is None:
        return ZERO
    credit = _as_decimal(row.get("leftover_rta_credit") or ZERO)
    return credit if credit > ZERO else ZERO


def _reseat_housing_assigned(
    db: Connection, month_id: int, category_id: int, delta: Decimal
) -> None:
    if delta <= ZERO:
        return
    imprint, added = _category_imprint_and_adjustments(db, month_id, category_id)
    has_imprint = db.execute(
        text(
            """
            SELECT 1
            FROM budget_envelope_imprints
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        {"month_id": month_id, "category_id": category_id},
    ).scalar_one_or_none()
    current = imprint + added
    if has_imprint is None:
        db.execute(
            text(
                """
                INSERT INTO budget_envelope_imprints (budget_month_id, category_id, imprint)
                VALUES (:month_id, :category_id, :imprint)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "imprint": current + delta},
        )
    else:
        db.execute(
            text(
                """
                INSERT INTO budget_envelope_adjustments
                    (budget_month_id, category_id, delta)
                VALUES (:month_id, :category_id, :delta)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "delta": delta},
        )
    db.execute(
        text(
            """
            INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
            VALUES (:month_id, :category_id, :assigned)
            ON CONFLICT (budget_month_id, category_id)
            DO UPDATE SET assigned = budget_envelopes.assigned + EXCLUDED.assigned
            """
        ),
        {"month_id": month_id, "category_id": category_id, "assigned": delta},
    )


def migrate_nmr421_housing_hold(db: Connection) -> dict[str, int]:
    """NMR-421 one-shot: October-style Housing extra hold → leftover RTA.

    Finds Housing remaining on the first history_imported month after the
    current business month (the NMR-401 hold that would have rolled as extra).
    Credits that amount onto the following month's leftover RTA and re-seats
    Housing assigned there when Housing is already assigned, so November is
    not paper-short. Does not close any month. Does not write September
    leftover. Imported leftover walk stays $0 (NMR-418). Idempotent.
    """
    current = _month_start(business_today())
    hold_month = _add_months(current, 1)
    next_month = _add_months(hold_month, 1)
    migrated = 0
    account_ids = [int(row) for row in db.execute(text("SELECT id FROM accounts")).scalars().all()]
    for account_id in account_ids:
        hold_row = _get_month_row(db, account_id, hold_month)
        if hold_row is None or hold_row.get("nmr421_housing_hold_migrated"):
            continue
        if not hold_row.get("history_imported"):
            continue
        _backfill_legacy_month(db, hold_row["id"], hold_month)
        hold_row = _get_month_row(db, account_id, hold_month)
        assert hold_row is not None
        envelopes, _overspend = _category_activity(
            db, account_id, hold_month, month_row=hold_row
        )
        housing = next(
            (row for row in envelopes if row["category"].casefold() == "housing"),
            None,
        )
        if housing is None:
            continue
        remaining = _as_decimal(housing["remaining"])
        if remaining <= ZERO:
            continue
        housing_id = db.execute(
            text("SELECT id FROM categories WHERE lower(name) = 'housing'"),
        ).scalar_one()
        db.execute(
            text(
                """
                UPDATE budget_months
                SET nmr421_housing_hold_migrated = true
                WHERE id = :month_id
                """
            ),
            {"month_id": hold_row["id"]},
        )
        db.execute(
            text(
                """
                UPDATE budget_envelopes
                SET rollover_snapshot = 0
                WHERE budget_month_id = :month_id AND category_id = :category_id
                """
            ),
            {"month_id": hold_row["id"], "category_id": housing_id},
        )
        next_id = _get_or_create_month_id(db, account_id, next_month)
        db.execute(
            text(
                """
                UPDATE budget_months
                SET leftover_rta_credit = leftover_rta_credit + :credit
                WHERE id = :month_id
                """
            ),
            {"month_id": next_id, "credit": remaining},
        )
        next_row = _get_month_row(db, account_id, next_month)
        next_envelopes, _next_over = _category_activity(
            db, account_id, next_month, month_row=next_row
        )
        next_housing = next(
            (row for row in next_envelopes if row["category"].casefold() == "housing"),
            None,
        )
        if next_housing is not None and _as_decimal(next_housing["assigned"]) > ZERO:
            _reseat_housing_assigned(db, next_id, housing_id, remaining)
        migrated += 1
    return {"migrated": migrated}


def close_month(db: Connection, user_id: int, account_id: int, month: str) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    month_start = parse_month(month)
    if month_start > _month_start(business_today()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="cannot close a future budget month",
        )
    row = _get_month_row(db, account_id, month_start)
    if row is None or row["opened_at"] is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="budget month is not open")
    if row["locked_at"] is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="budget month is already locked")
    month_id = row["id"]
    _backfill_legacy_month(db, month_id, month_start)
    envelopes, _overspend = _category_activity(db, account_id, month_start, month_row=row)
    skip_housing = bool(row.get("nmr421_housing_hold_migrated"))
    released = ZERO
    if not row.get("history_imported"):
        released = _releasable_unused(envelopes, skip_housing=skip_housing)
    for envelope in envelopes:
        category_id = db.execute(
            text("SELECT id FROM categories WHERE name = :name"),
            {"name": envelope["category"]},
        ).scalar_one()
        spent = _as_decimal(envelope["spent"])
        remaining = _as_decimal(envelope["remaining"])
        keep_remaining = remaining > ZERO and _envelope_has_open_obligation(envelope)
        if keep_remaining:
            assigned = _as_decimal(envelope["assigned"])
        else:
            assigned = spent
        db.execute(
            text(
                """
                INSERT INTO budget_envelopes
                    (budget_month_id, category_id, assigned, rollover_snapshot)
                VALUES (:month_id, :category_id, :assigned, NULL)
                ON CONFLICT (budget_month_id, category_id)
                DO UPDATE SET
                    assigned = EXCLUDED.assigned,
                    rollover_snapshot = NULL
                """
            ),
            {
                "month_id": month_id,
                "category_id": category_id,
                "assigned": assigned,
            },
        )
    db.execute(
        text(
            """
            UPDATE budget_months
            SET locked_at = :locked_at, released_to_leftover = :released
            WHERE id = :month_id AND locked_at IS NULL
            """
        ),
        {
            "month_id": month_id,
            "locked_at": datetime.now(timezone.utc),
            "released": released,
        },
    )
    return month_budget(db, user_id, account_id, month)


def _category_activity(
    db: Connection,
    account_id: int,
    month_start: date,
    *,
    month_row: dict[str, Any] | None = None,
    synthesize_legacy_imprints: bool = False,
) -> tuple[list[dict[str, Any]], Decimal]:
    if month_row is None:
        month_row = _get_month_row(db, account_id, month_start)
    month_id = month_row["id"] if month_row else None
    locked = month_row is not None and month_row["locked_at"] is not None

    assigned_rows = []
    if month_id is not None:
        assigned_rows = db.execute(
            text(
                """
                SELECT c.id AS category_id, c.name AS category, e.assigned
                FROM budget_envelopes e
                INNER JOIN categories c ON c.id = e.category_id
                WHERE e.budget_month_id = :month_id
                """
            ),
            {"month_id": month_id},
        ).mappings().all()

    month_bounds = {
        "account_id": account_id,
        "start": month_start,
        "end": _month_end(month_start),
    }
    spent_rows = db.execute(
        text(
            f"""
            SELECT c.id AS category_id, c.name AS category, e.status,
                   ({processing_sql("e")}) AS processing,
                   COALESCE(SUM(s.amount), 0) AS spent
            FROM ledger_splits s
            INNER JOIN categories c ON c.id = s.category_id
            INNER JOIN ledger_entries e ON e.id = s.entry_id
            WHERE e.account_id = :account_id
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              AND {envelope_spent_predicate("e")}
            GROUP BY c.id, c.name, e.status, processing
            """
        ),
        month_bounds,
    ).mappings().all()
    activity_rows = db.execute(
        text(
            f"""
            SELECT c.id AS category_id, c.name AS category, e.payee, e.occurred_on,
                   e.posted_on, e.status, s.amount,
                   ({processing_sql("e")}) AS processing
            FROM ledger_splits s
            INNER JOIN categories c ON c.id = s.category_id
            INNER JOIN ledger_entries e ON e.id = s.entry_id
            WHERE e.account_id = :account_id
              AND e.amount < 0
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              AND {_budget_visible("e")}
            ORDER BY e.occurred_on, e.id
            """
        ),
        month_bounds,
    ).mappings().all()
    by_id: dict[int, dict[str, Any]] = {}

    def _empty(category: str, assigned: Decimal = ZERO) -> dict[str, Any]:
        return {
            "category": category,
            "assigned": assigned,
            "originally_budgeted": ZERO,
            "added_mid_month": ZERO,
            "rolled_in": ZERO,
            "rollover": False,
            "spent": ZERO,
            "spent_cleared": ZERO,
            "spent_planned": ZERO,
            "spent_processing": ZERO,
            "activity": [],
        }

    for row in assigned_rows:
        by_id[int(row["category_id"])] = _empty(row["category"], _as_decimal(row["assigned"]))
    for row in spent_rows:
        current = by_id.setdefault(int(row["category_id"]), _empty(row["category"]))
        amount = _as_decimal(row["spent"])
        if row["status"] == "planned":
            current["spent_planned"] += amount
            if row["processing"]:
                current["spent_processing"] += amount
        elif row["status"] == "cleared":
            current["spent_cleared"] += amount
        current["spent"] = current["spent_cleared"] + current["spent_planned"]
    for row in activity_rows:
        current = by_id.setdefault(int(row["category_id"]), _empty(row["category"]))
        posted = row["posted_on"]
        current["activity"].append(
            {
                "payee": row["payee"] or "",
                "occurred_on": row["occurred_on"].isoformat(),
                "posted_on": posted.isoformat() if posted else None,
                "amount": str(-_as_decimal(row["amount"])),
                "status": row["status"],
                "processing": bool(row["processing"]),
            }
        )

    synthetic_imprints: dict[int, Decimal] | None = None
    if (
        synthesize_legacy_imprints
        and month_id is not None
        and _would_legacy_backfill(db, month_row)
    ):
        synthetic_imprints = {
            int(row["category_id"]): _as_decimal(row["imprint"])
            for row in db.execute(
                text(
                    """
                    SELECT category_id, imprint
                    FROM budget_envelope_imprints
                    WHERE budget_month_id = :month_id
                    """
                ),
                {"month_id": month_id},
            ).mappings().all()
        }
        for row in assigned_rows:
            synthetic_imprints.setdefault(int(row["category_id"]), _as_decimal(row["assigned"]))

    if month_id is not None:
        for category_id, item in by_id.items():
            imprint, added = _category_imprint_and_adjustments(db, month_id, category_id)
            if synthetic_imprints is not None:
                imprint = synthetic_imprints.get(category_id, ZERO)
            item["originally_budgeted"] = imprint
            item["added_mid_month"] = added
            if not locked:
                item["assigned"] = imprint + added

    for category_id, item in by_id.items():
        item["rollover"] = _category_rolls_over(db, category_id)
        item["rolled_in"] = _prior_rolled_in(
            db, account_id, month_start, category_id, item["category"]
        )

    envelopes = []
    overspend = ZERO
    future_month = month_start > _month_start(business_today())
    for item in by_id.values():
        rolled_in = item["rolled_in"]
        open_assigned = item["originally_budgeted"] + item["added_mid_month"]
        if open_assigned == ZERO and not locked:
            open_assigned = item["assigned"]
        cash_spent = item["spent_cleared"] + item["spent_processing"]
        cash_over = open_assigned + rolled_in - cash_spent
        if cash_over < ZERO and item["category"].casefold() != "transfer":
            overspend += -cash_over
        if future_month:
            # Scheduled bills reserve assigned dollars, but an unfunded
            # future bill is not overspent yet (NMR-481). Cash that has
            # already left still is.
            manual_planned = item["spent_planned"] - item["spent_processing"]
            if manual_planned < ZERO:
                manual_planned = ZERO
            cash_basis = open_assigned + rolled_in - cash_spent
            leftover = cash_basis - manual_planned
            if leftover < ZERO and cash_basis >= ZERO:
                leftover = ZERO
        else:
            leftover = open_assigned + rolled_in - item["spent"]
        keep_remaining = leftover > ZERO and _envelope_has_open_obligation(item)
        if locked and keep_remaining:
            assigned = open_assigned
            remaining = leftover
            available = leftover
        elif locked and item["rollover"] and leftover > ZERO:
            assigned = open_assigned
            remaining = leftover
            available = leftover
        elif locked:
            assigned = item["spent"]
            remaining = ZERO
            available = ZERO
        else:
            assigned = item["assigned"]
            available = leftover
            remaining = available
        envelopes.append(
            {
                "category": item["category"],
                "originally_budgeted": str(item["originally_budgeted"]),
                "added_mid_month": str(item["added_mid_month"]),
                "assigned": str(assigned),
                "rolled_in": str(rolled_in),
                "available": str(available),
                "rollover": item["rollover"],
                "spent": str(item["spent"]),
                "spent_cleared": str(item["spent_cleared"]),
                "spent_planned": str(item["spent_planned"]),
                "spent_processing": str(item["spent_processing"]),
                "activity": item["activity"],
                "remaining": str(remaining),
            }
        )
    envelopes.sort(key=lambda row: row["category"])
    return envelopes, overspend


def leftover_discretionary(db: Connection, account_id: int, month_start: date) -> Decimal:
    """Open-month discretionary remaining. Not a second balance function."""
    row = _get_month_row(db, account_id, month_start)
    if row is not None and row["locked_at"] is not None:
        return ZERO
    envelopes, _overspend = _category_activity(db, account_id, month_start, month_row=row)
    total = ZERO
    for envelope in envelopes:
        if envelope["category"].casefold() in BILL_CATEGORY_NAMES:
            continue
        remaining = _as_decimal(envelope["remaining"])
        if remaining > ZERO:
            total += remaining
    return total


def envelope_remaining(db: Connection, account_id: int, month_start: date) -> Decimal:
    """Open-month envelope slack across all categories. Not a second balance function."""
    row = _get_month_row(db, account_id, month_start)
    if row is not None and row["locked_at"] is not None:
        return ZERO
    envelopes, _overspend = _category_activity(db, account_id, month_start, month_row=row)
    total = ZERO
    for envelope in envelopes:
        remaining = _as_decimal(envelope["remaining"])
        if remaining > ZERO:
            total += remaining
    return total


def _envelope_has_scheduled_row(envelope: dict[str, Any]) -> bool:
    if _as_decimal(envelope["spent_planned"]) > ZERO:
        return True
    return any(item.get("status") == "planned" for item in envelope.get("activity") or [])


def unscheduled_leftover(
    db: Connection, account_id: int, month_start: date
) -> tuple[Decimal, dict[str, str] | None]:
    """Positive remaining on envelopes with no planned/scheduled row this month."""
    row = _get_month_row(db, account_id, month_start)
    if row is not None and row["locked_at"] is not None:
        return ZERO, None
    envelopes, _overspend = _category_activity(db, account_id, month_start, month_row=row)
    total = ZERO
    highlight: dict[str, str] | None = None
    highlight_amount = ZERO
    for envelope in envelopes:
        remaining = _as_decimal(envelope["remaining"])
        if remaining <= ZERO or _envelope_has_scheduled_row(envelope):
            continue
        total += remaining
        if highlight is None or remaining > highlight_amount or (
            remaining == highlight_amount and envelope["category"] < highlight["category"]
        ):
            highlight_amount = remaining
            highlight = {
                "category": envelope["category"],
                "remaining": envelope["remaining"],
            }
    return total, highlight


def unscheduled_remaining(db: Connection, account_id: int, month_start: date) -> Decimal:
    total, _highlight = unscheduled_leftover(db, account_id, month_start)
    return total


def _month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def _ensure_current_month_live(db: Connection, account_id: int) -> None:
    """Migrate flagged the live month imported. Unflag so leftover can start here."""
    current = _month_start(business_today())
    db.execute(
        text(
            """
            UPDATE budget_months
            SET history_imported = false
            WHERE account_id = :account_id
              AND month = :month
              AND history_imported = true
            """
        ),
        {"account_id": account_id, "month": current},
    )


def _earliest_rta_month(db: Connection, account_id: int) -> date | None:
    income_on = db.execute(
        text(
            f"""
            SELECT MIN(occurred_on)
            FROM ledger_entries
            WHERE account_id = :account_id
              AND amount > 0
              AND linked_entry_id IS NULL
              AND {_budget_visible()}
            """
        ),
        {"account_id": account_id},
    ).scalar_one_or_none()
    budget_on = db.execute(
        text("SELECT MIN(month) FROM budget_months WHERE account_id = :account_id"),
        {"account_id": account_id},
    ).scalar_one_or_none()
    candidates = [value for value in (income_on, budget_on) if value is not None]
    if not candidates:
        return None
    earliest = min(candidates)
    return _month_start(earliest)


def _month_is_imported(db: Connection, account_id: int, month_start: date) -> bool:
    row = _get_month_row(db, account_id, month_start)
    return row is not None and bool(row.get("history_imported"))


def _first_live_rta_month(db: Connection, account_id: int) -> date | None:
    earliest = _earliest_rta_month(db, account_id)
    if earliest is None:
        return None
    cursor = earliest
    last = _month_start(business_today())
    if cursor > last:
        last = cursor
    while cursor <= last:
        if not _month_is_imported(db, account_id, cursor):
            return cursor
        cursor = _add_months(cursor, 1)
    return None


def _cash_over_categories(envelopes: list[dict[str, Any]], *, locked: bool) -> list[str]:
    """Categories whose cleared and processing spend exceeds what was set aside."""
    names: list[str] = []
    for item in envelopes:
        if str(item.get("category") or "").casefold() == "transfer":
            continue
        open_assigned = _as_decimal(item.get("originally_budgeted") or ZERO) + _as_decimal(
            item.get("added_mid_month") or ZERO
        )
        if open_assigned == ZERO and not locked:
            open_assigned = _as_decimal(item.get("assigned") or ZERO)
        cash_spent = _as_decimal(item.get("spent_cleared") or ZERO) + _as_decimal(
            item.get("spent_processing") or ZERO
        )
        if open_assigned + _as_decimal(item.get("rolled_in") or ZERO) - cash_spent < ZERO:
            names.append(str(item["category"]))
    return names


def _rta_terms(
    db: Connection,
    account_id: int,
    month_start: date,
    leftover: Decimal,
    *,
    include_release: bool = False,
    persist: bool = True,
    treat_imported_as_live: bool = False,
) -> dict[str, Any]:
    """Pieces of Ready to assign. The sum is the only RTA figure.

    Income here is Ready to assign income (linked inbound transfers excluded).
    ``over_budget`` is cash that has left an envelope, not manual planned spend.
    """
    cleared, planned = rta_income_parts(db, account_id, month_start)
    assigned = _month_assigned(db, account_id, month_start, persist=persist)
    envelopes, overspend = _category_activity(
        db,
        account_id,
        month_start,
        synthesize_legacy_imprints=not persist,
    )
    row = _get_month_row(db, account_id, month_start)
    released = ZERO
    if include_release:
        released = _released_unused_for_month(
            db,
            account_id,
            month_start,
            envelopes,
            row,
            treat_imported_as_live=treat_imported_as_live,
        )
    return {
        "cash_carried_in": leftover,
        "income_received": cleared,
        "pay_still_expected": planned,
        "set_aside": assigned,
        "over_budget": overspend,
        "released_unused": released,
        "left_to_assign": leftover + cleared + planned - assigned - overspend + released,
        "over_budget_categories": _cash_over_categories(
            envelopes, locked=row is not None and row["locked_at"] is not None
        ),
    }


def _rta_for_month(
    db: Connection,
    account_id: int,
    month_start: date,
    leftover: Decimal,
    *,
    include_release: bool = False,
    persist: bool = True,
    treat_imported_as_live: bool = False,
) -> Decimal:
    return _rta_terms(
        db,
        account_id,
        month_start,
        leftover,
        include_release=include_release,
        persist=persist,
        treat_imported_as_live=treat_imported_as_live,
    )["left_to_assign"]


def _month_end_cash(db: Connection, account_id: int, month_start: date) -> Decimal:
    """This month's ending cash (NMR-432 / NMR-436 / NMR-434).

    To next month always reports this. From last month copies it only after
    the walk has started (NMR-454).
    """
    month_end = _month_end(month_start)
    today = business_today()
    if month_end > today:
        return projected(db, account_id, month_end, today=today)
    return available(db, account_id, month_end, today=today)


def _prior_leftover_rta(
    db: Connection, account_id: int, month_start: date, *, ensure_live: bool = True
) -> Decimal:
    """From last month is the cash on the day before this month.

    That is the same figure Cash flow shows as the month-start balance.
    ``ensure_live`` unflags the current imported month. That write is a Budget
    page side effect; the cash figure does not depend on it.
    """
    if ensure_live:
        _ensure_current_month_live(db, account_id)
    return balance_before(db, account_id, month_start)


def ready_to_assign(
    db: Connection, account_id: int, month_start: date, *, persist: bool = True
) -> Decimal:
    """Budget-page Ready to assign.

    ``persist=False`` skips the legacy imprint backfill and the live-month
    unflag. A locked imported live month still counts its frozen release, which
    is what the Budget page shows after that unflag.
    """
    leftover = _prior_leftover_rta(db, account_id, month_start, ensure_live=persist)
    row = _get_month_row(db, account_id, month_start)
    include_release = row is not None and row["locked_at"] is not None
    treat_imported_as_live = (not persist) and month_start == _month_start(business_today())
    return _rta_for_month(
        db,
        account_id,
        month_start,
        leftover,
        include_release=include_release,
        persist=persist,
        treat_imported_as_live=treat_imported_as_live,
    )


def left_to_assign_breakdown(
    db: Connection, account_id: int, month_start: date, *, persist: bool = True
) -> dict[str, Any]:
    """Visible Left to assign equation. The lines sum exactly.

    Cash carried in is the prior month's ending cash (NMR-432), not that
    month's leftover Ready to assign. Income received and pay still expected
    are Ready to assign income, so linked inbound transfers are omitted
    (NMR-381). Month Flow income is a different cut: it includes those
    transfers. ``linked_transfer_inflow`` names the gap and is not added
    into the equation.

        cash carried in + income received + pay still expected
            − set aside − over budget + released unused
            = left to assign
    """
    leftover = _prior_leftover_rta(db, account_id, month_start, ensure_live=persist)
    row = _get_month_row(db, account_id, month_start)
    include_release = row is not None and row["locked_at"] is not None
    treat_imported_as_live = (not persist) and month_start == _month_start(business_today())
    terms = _rta_terms(
        db,
        account_id,
        month_start,
        leftover,
        include_release=include_release,
        persist=persist,
        treat_imported_as_live=treat_imported_as_live,
    )
    flow_cleared, flow_planned = _positive_ledger_parts(
        db, account_id, month_start, exclude_linked=False
    )
    linked = (flow_cleared + flow_planned) - (
        terms["income_received"] + terms["pay_still_expected"]
    )
    return {
        "cash_carried_in": _money(terms["cash_carried_in"]),
        "income_received": _money(terms["income_received"]),
        "pay_still_expected": _money(terms["pay_still_expected"]),
        "set_aside": _money(terms["set_aside"]),
        "over_budget": _money(terms["over_budget"]),
        "released_unused": _money(terms["released_unused"]),
        "left_to_assign": _money(terms["left_to_assign"]),
        "over_budget_categories": list(terms["over_budget_categories"]),
        "linked_transfer_inflow": _money(linked),
    }


def rta_income_parts(db: Connection, account_id: int, month_start: date) -> tuple[Decimal, Decimal]:
    """(cleared, planned) income that Ready to assign counts for the month.

    NMR definition (2026-10-27): Ready to assign = cash carried in from last
    month + this month's income, cleared AND planned, minus what is assigned
    to envelopes, minus cash overspending, plus released (locked month).
    That is YNAB's carry-in with EveryDollar/Monarch's planned income: a
    forecast figure. ``planned`` is exposed so a reader never takes planned
    pay for cash on hand.
    """
    return _positive_ledger_parts(db, account_id, month_start, exclude_linked=True)


def budget_cash_read(db: Connection, account_id: int, month_start: date) -> dict[str, Any]:
    """Ready to assign, from last month, and to next month. SELECT only.

    Same figures as ``month_budget``. Does not backfill imprints or unflag
    ``history_imported``. ``ready_to_assign_parts`` sums exactly to
    ``ready_to_assign``; ``assigned_and_adjustments`` is the remainder
    (assigned, overspending, release).
    """
    rta = ready_to_assign(db, account_id, month_start, persist=False)
    from_last = _prior_leftover_rta(db, account_id, month_start, ensure_live=False)
    cleared, planned = rta_income_parts(db, account_id, month_start)
    return {
        "ready_to_assign": rta,
        "from_last_month": from_last,
        "to_next_month": _month_end_cash(db, account_id, month_start),
        "ready_to_assign_parts": {
            "from_last_month": from_last,
            "cleared_income": cleared,
            "planned_income": planned,
            "assigned_and_adjustments": rta - from_last - cleared - planned,
        },
        "ready_to_assign_without_planned_income": rta - planned,
    }


def _has_ledger_activity(db: Connection, account_id: int, month_start: date) -> bool:
    found = db.execute(
        text(
            """
            SELECT 1
            FROM ledger_entries
            WHERE account_id = :account_id
              AND occurred_on >= :start
              AND occurred_on <= :end
            LIMIT 1
            """
        ),
        {
            "account_id": account_id,
            "start": month_start,
            "end": _month_end(month_start),
        },
    ).scalar_one_or_none()
    return found is not None


def first_ledger_month(db: Connection, account_id: int) -> str | None:
    """Earliest ledger month as YYYY-MM. Empty account is None."""
    earliest = db.execute(
        text(
            """
            SELECT MIN(occurred_on)
            FROM ledger_entries
            WHERE account_id = :account_id
            """
        ),
        {"account_id": account_id},
    ).scalar_one_or_none()
    if earliest is None:
        return None
    return earliest.strftime("%Y-%m")


def month_budget(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str,
    *,
    persist: bool = True,
    hide_business: bool = False,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id, hide_business=hide_business)
    month_start = parse_month(month)
    row = _get_month_row(db, account_id, month_start)
    if persist and row is not None:
        _backfill_legacy_month(db, row["id"], month_start)
    if persist:
        _ensure_current_month_live(db, account_id)
    row = _get_month_row(db, account_id, month_start)
    envelopes, _overspend = _category_activity(
        db,
        account_id,
        month_start,
        month_row=row,
        synthesize_legacy_imprints=not persist,
    )
    locked = row is not None and row["locked_at"] is not None
    history_imported = row is not None and bool(row.get("history_imported"))
    breakdown = left_to_assign_breakdown(db, account_id, month_start, persist=persist)
    return {
        "account_id": account_id,
        **account_labels(db, account_id),
        "month": month_start.strftime("%Y-%m"),
        "locked": locked,
        "history_imported": history_imported,
        "has_ledger_activity": _has_ledger_activity(db, account_id, month_start),
        "ready_to_assign": breakdown["left_to_assign"],
        "planned_income_in_ready_to_assign": breakdown["pay_still_expected"],
        "left_to_assign_breakdown": breakdown,
        "envelopes": envelopes,
        "income_activity": _month_income_activity(db, account_id, month_start),
        **month_flow(db, account_id, month_start, envelopes, persist=persist),
    }


def _envelope_assigned(db: Connection, month_id: int, category_id: int) -> Decimal:
    current = db.execute(
        text(
            """
            SELECT assigned
            FROM budget_envelopes
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        {"month_id": month_id, "category_id": category_id},
    ).scalar_one_or_none()
    return _as_decimal(current) if current is not None else ZERO


def _append_assignment_history(
    db: Connection,
    *,
    account_id: int,
    month_start: date,
    category_id: int,
    previous_assigned: Decimal,
    new_assigned: Decimal,
    user_id: int,
) -> None:
    if previous_assigned == new_assigned:
        return
    db.execute(
        text(
            """
            INSERT INTO budget_envelope_assignment_history
                (account_id, month, category_id, previous_assigned, new_assigned, changed_by)
            VALUES
                (:account_id, :month, :category_id, :previous_assigned, :new_assigned, :changed_by)
            """
        ),
        {
            "account_id": account_id,
            "month": month_start,
            "category_id": category_id,
            "previous_assigned": previous_assigned,
            "new_assigned": new_assigned,
            "changed_by": user_id,
        },
    )


def list_assignment_history(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str,
    category: str | None = None,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    month_start = parse_month(month)
    params: dict[str, Any] = {"account_id": account_id, "month": month_start}
    statement = """
        SELECT h.id, h.account_id, h.month, c.name AS category,
               h.previous_assigned, h.new_assigned, u.username AS changed_by,
               h.created_at
        FROM budget_envelope_assignment_history h
        INNER JOIN categories c ON c.id = h.category_id
        INNER JOIN users u ON u.id = h.changed_by
        WHERE h.account_id = :account_id AND h.month = :month
        """
    if category is not None and str(category).strip():
        statement += " AND c.name = :category"
        params["category"] = str(category).strip()
    statement += " ORDER BY h.id"
    rows = db.execute(text(statement), params).mappings().all()
    return {
        "account_id": account_id,
        "month": month_start.strftime("%Y-%m"),
        "history": [
            {
                "id": int(row["id"]),
                "account_id": int(row["account_id"]),
                "month": row["month"].strftime("%Y-%m"),
                "category": row["category"],
                "previous_assigned": str(_as_decimal(row["previous_assigned"])),
                "new_assigned": str(_as_decimal(row["new_assigned"])),
                "changed_by": row["changed_by"],
                "changed_at": row["created_at"].isoformat(),
            }
            for row in rows
        ],
    }


def record_budget_audit(
    db: Connection,
    user_id: int,
    action: str,
    entity: str,
    entity_id: int,
    payload: dict[str, Any],
) -> None:
    """Append-only audit for an envelope write. Same table the ledger uses."""
    db.execute(
        text(
            """
            INSERT INTO audit_log (user_id, action, entity, entity_id, payload)
            VALUES (:user_id, :action, :entity, :entity_id, CAST(:payload AS jsonb))
            """
        ),
        {
            "user_id": user_id,
            "action": action,
            "entity": entity,
            "entity_id": entity_id,
            "payload": json.dumps(payload, default=str),
        },
    )


def budget_envelope_id(db: Connection, account_id: int, month: str, category: str) -> int:
    month_start = parse_month(month)
    return int(
        db.execute(
            text(
                """
                SELECT e.id
                FROM budget_envelopes e
                INNER JOIN budget_months m ON m.id = e.budget_month_id
                INNER JOIN categories c ON c.id = e.category_id
                WHERE m.account_id = :account_id
                  AND m.month = :month
                  AND c.name = :category
                """
            ),
            {"account_id": account_id, "month": month_start, "category": category},
        ).scalar_one()
    )


def assign_envelope(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    account_id = payload["account_id"]
    require_owned_account(db, user_id, account_id)
    month_start = parse_month(payload["month"])
    try:
        assigned = strict_money(payload["assigned"])
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if assigned < ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="assigned must be >= 0")
    category_id = _get_or_create_category(db, str(payload["category"]).strip())
    _ensure_month_open(db, account_id, month_start)
    month_id = _get_or_create_month_id(db, account_id, month_start)
    previous_assigned = _envelope_assigned(db, month_id, category_id)
    imprint, added = _category_imprint_and_adjustments(db, month_id, category_id)
    has_imprint = db.execute(
        text(
            """
            SELECT 1
            FROM budget_envelope_imprints
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        {"month_id": month_id, "category_id": category_id},
    ).scalar_one_or_none()
    if has_imprint is None:
        db.execute(
            text(
                """
                INSERT INTO budget_envelope_imprints (budget_month_id, category_id, imprint)
                VALUES (:month_id, :category_id, :imprint)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "imprint": assigned},
        )
    else:
        current = imprint + added
        delta = assigned - current
        if delta != ZERO:
            db.execute(
                text(
                    """
                    INSERT INTO budget_envelope_adjustments
                        (budget_month_id, category_id, delta)
                    VALUES (:month_id, :category_id, :delta)
                    """
                ),
                {"month_id": month_id, "category_id": category_id, "delta": delta},
            )
    db.execute(
        text(
            """
            INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
            VALUES (:budget_month_id, :category_id, :assigned)
            ON CONFLICT (budget_month_id, category_id)
            DO UPDATE SET assigned = EXCLUDED.assigned
            """
        ),
        {"budget_month_id": month_id, "category_id": category_id, "assigned": assigned},
    )
    _append_assignment_history(
        db,
        account_id=account_id,
        month_start=month_start,
        category_id=category_id,
        previous_assigned=previous_assigned,
        new_assigned=assigned,
        user_id=user_id,
    )
    return month_budget(db, user_id, account_id, month_start.strftime("%Y-%m"))


def remove_envelope(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str,
    category: str,
) -> dict[str, Any]:
    """Remove a single envelope lane from one open month without touching ledger rows."""
    require_owned_account(db, user_id, account_id)
    month_start = parse_month(month)
    category_name = str(category or "").strip()
    if not category_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="category is required")

    month_row = _get_month_row(db, account_id, month_start)
    if month_row is not None and month_row["locked_at"] is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="budget month is locked")
    if month_row is not None and month_row.get("history_imported"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="history-imported budget month cannot be modified",
        )

    category_row = db.execute(
        text("SELECT id, name FROM categories WHERE name = :name"),
        {"name": category_name},
    ).mappings().fetchone()
    if category_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="envelope not found for this month")
    category_id = int(category_row["id"])

    activity_count = db.execute(
        text(
            f"""
            SELECT COUNT(*)
            FROM ledger_splits s
            INNER JOIN ledger_entries e ON e.id = s.entry_id
            WHERE e.account_id = :account_id
              AND s.category_id = :category_id
              AND e.amount < 0
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              AND {_budget_visible("e")}
            """
        ),
        {
            "account_id": account_id,
            "category_id": category_id,
            "start": month_start,
            "end": _month_end(month_start),
        },
    ).scalar_one()
    if int(activity_count) > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"{category_row['name']} has activity in {month_start.strftime('%B %Y')}. "
                "Set Assigned to $0 or move those transactions in Register before removing it."
            ),
        )

    if month_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="envelope not found for this month")
    month_id = int(month_row["id"])

    envelope_row = db.execute(
        text(
            """
            SELECT id, assigned
            FROM budget_envelopes
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        {"month_id": month_id, "category_id": category_id},
    ).mappings().fetchone()
    if envelope_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="envelope not found for this month")

    imprint, added = _category_imprint_and_adjustments(db, month_id, category_id)
    has_imprint = db.execute(
        text(
            """
            SELECT 1
            FROM budget_envelope_imprints
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        {"month_id": month_id, "category_id": category_id},
    ).scalar_one_or_none()
    previous_assigned = (
        (imprint + added) if has_imprint is not None else _as_decimal(envelope_row["assigned"])
    )

    params = {"month_id": month_id, "category_id": category_id}
    db.execute(
        text(
            """
            DELETE FROM budget_envelope_adjustments
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        params,
    )
    db.execute(
        text(
            """
            DELETE FROM budget_envelope_imprints
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        params,
    )
    db.execute(
        text(
            """
            DELETE FROM budget_envelopes
            WHERE budget_month_id = :month_id AND category_id = :category_id
            """
        ),
        params,
    )
    _append_assignment_history(
        db,
        account_id=account_id,
        month_start=month_start,
        category_id=category_id,
        previous_assigned=previous_assigned,
        new_assigned=ZERO,
        user_id=user_id,
    )
    return month_budget(db, user_id, account_id, month_start.strftime("%Y-%m"))
