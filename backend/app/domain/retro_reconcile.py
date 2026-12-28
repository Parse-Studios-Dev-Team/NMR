"""Retro reconciliation: move already-categorized rows to another category.

Generic, no client-specific code:

* ``build_plan`` (read-only): selector -> the split moves, the rows skipped and
  why, and per (account, month) before/after budget actuals and variance.
* ``mask_plan``: the same plan without raw payees, ids or amounts (staff view).
* ``apply_plan``: re-plans, checks the plan hash, requires an unconsumed server
  approval record bound to that exact hash, moves the splits in the caller's
  transaction and writes an append-only audit entry that stores the inverse.
* ``undo_apply``: replays the stored inverse (also approval-gated, audited).

Budgets: monthly ``budget_envelopes.assigned`` are stored targets (and closing a
month rewrites them from that month's actuals). Actuals are always computed from
ledger splits, so recategorizing adjusts actuals only; stored targets are never
touched here. The plan reports variance before/after so a person can decide
whether targets should move.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.auth.personal_deployment import personal_deployment
from app.domain.egress_mask import amount_band, exact_cents, scrub_text
from app.domain.ledger import _as_decimal, _get_or_create_category, _write_audit
from app.domain.ledger_config import configs_for

APPROVAL_ACTION = "retro_reconcile"
APPLY_ACTION = "retro_reconcile_apply"
UNDO_ACTION = "retro_reconcile_undo"
DEFAULT_PROTECTED_ENTRY_IDS = "15751,4711,4712,4629,15837,15838"
DEFAULT_PROTECTED_ACCOUNT_IDS = "13"  # Business Checking (...0628)
ZERO = Decimal("0.00")
_MASK_SALT = secrets.token_bytes(16)


class RetroError(ValueError):
    pass


def _ids_from_env(name: str, default: str) -> frozenset[int]:
    raw = os.environ.get(name, default)
    return frozenset(int(x) for x in raw.split(",") if x.strip())


def protected_entry_ids() -> frozenset[int]:
    return _ids_from_env("NMR_RETRO_PROTECTED_ENTRY_IDS", DEFAULT_PROTECTED_ENTRY_IDS)


def protected_account_ids() -> frozenset[int]:
    return _ids_from_env("NMR_RETRO_PROTECTED_ACCOUNT_IDS", DEFAULT_PROTECTED_ACCOUNT_IDS)


@dataclass
class Selector:
    target_category: str
    payee_pattern: str | None = None  # case-insensitive POSIX regex
    categories: list[str] = field(default_factory=list)  # source categories; empty = any
    date_from: date | None = None
    date_to: date | None = None
    direction: str | None = None  # "out" | "in"
    amount_min: Decimal | None = None  # absolute amount band, inclusive
    amount_max: Decimal | None = None  # exclusive
    entry_ids: list[int] = field(default_factory=list)
    account_ids: list[int] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Selector":
        def d(v: Any) -> date | None:
            return date.fromisoformat(v) if isinstance(v, str) and v else v

        def m(v: Any) -> Decimal | None:
            return None if v is None or v == "" else _as_decimal(str(v))

        direction = raw.get("direction")
        if direction not in (None, "out", "in"):
            raise RetroError("direction must be 'out' or 'in'")
        target = str(raw.get("target_category") or "").strip()
        if not target:
            raise RetroError("target_category is required")
        sel = cls(target_category=target, payee_pattern=raw.get("payee_pattern") or None,
                  categories=[str(c) for c in raw.get("categories") or []],
                  date_from=d(raw.get("date_from")), date_to=d(raw.get("date_to")), direction=direction,
                  amount_min=m(raw.get("amount_min")), amount_max=m(raw.get("amount_max")),
                  entry_ids=[int(i) for i in raw.get("entry_ids") or []],
                  account_ids=[int(i) for i in raw.get("account_ids") or []])
        if not any([sel.payee_pattern, sel.categories, sel.entry_ids, sel.date_from, sel.date_to]):
            raise RetroError("selector too broad: give a payee pattern, category, date range or row ids")
        return sel

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        for k, v in list(out.items()):
            if isinstance(v, (date, Decimal)):
                out[k] = str(v)
        return out


def _select_rows(db: Connection, user_id: int, sel: Selector) -> list[dict[str, Any]]:
    where = ["ua.user_id = :user_id"]
    params: dict[str, Any] = {"user_id": user_id}
    binds = []
    if sel.payee_pattern:
        where.append("e.payee ~* :payee_pattern")
        params["payee_pattern"] = sel.payee_pattern
    if sel.categories:
        where.append("c.name IN :categories")
        params["categories"] = tuple(sel.categories)
        binds.append(bindparam("categories", expanding=True))
    if sel.date_from:
        where.append("e.occurred_on >= :date_from")
        params["date_from"] = sel.date_from
    if sel.date_to:
        where.append("e.occurred_on <= :date_to")
        params["date_to"] = sel.date_to
    if sel.direction == "out":
        where.append("e.amount < 0")
    elif sel.direction == "in":
        where.append("e.amount > 0")
    if sel.amount_min is not None:
        where.append("ABS(e.amount) >= :amount_min")
        params["amount_min"] = sel.amount_min
    if sel.amount_max is not None:
        where.append("ABS(e.amount) < :amount_max")
        params["amount_max"] = sel.amount_max
    if sel.entry_ids:
        where.append("e.id IN :entry_ids")
        params["entry_ids"] = tuple(sel.entry_ids)
        binds.append(bindparam("entry_ids", expanding=True))
    if sel.account_ids:
        where.append("e.account_id IN :account_ids")
        params["account_ids"] = tuple(sel.account_ids)
        binds.append(bindparam("account_ids", expanding=True))
    stmt = text(
        f"""
        SELECT s.id AS split_id, s.amount AS split_amount, s.category_id, c.name AS category,
               e.id AS entry_id, e.account_id, e.occurred_on, e.payee, e.amount AS entry_amount,
               e.status, e.linked_entry_id, e.debt_id
        FROM ledger_splits s
        INNER JOIN ledger_entries e ON e.id = s.entry_id
        INNER JOIN categories c ON c.id = s.category_id
        INNER JOIN user_accounts ua ON ua.account_id = e.account_id
        WHERE {' AND '.join(where)}
        ORDER BY e.occurred_on, e.id, s.id
        """
    )
    if binds:
        stmt = stmt.bindparams(*binds)
    return [dict(r) for r in db.execute(stmt, params).mappings().all()]


def classify_rows(rows: list[dict[str, Any]], target: str,
                  protected_entries: frozenset[int], protected_accounts: frozenset[int]
                  ) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Pure: which selected splits move, and counts of skips by reason."""
    moves, skipped = [], defaultdict(int)
    for r in rows:
        if int(r["entry_id"]) in protected_entries:
            skipped["protected_row"] += 1
        elif int(r["account_id"]) in protected_accounts:
            skipped["protected_account"] += 1
        elif r.get("linked_entry_id") is not None:
            skipped["transfer"] += 1
        elif r.get("debt_id") is not None:
            skipped["debt_payment"] += 1
        elif r["category"] == target:
            skipped["already_target"] += 1
        else:
            moves.append(r)
    return moves, dict(skipped)


def _counts_in_actuals(r: dict[str, Any]) -> bool:
    """Mirrors budget_math spent: outflows, excluding planned debt rows."""
    return _as_decimal(r["entry_amount"]) < 0 and not (r.get("status") == "planned" and r.get("debt_id") is not None)


def plan_hash(target: str, moves: list[dict[str, Any]]) -> str:
    canon = json.dumps({"target": target, "moves": sorted(
        [int(m["split_id"]), int(m["category_id"]), str(_as_decimal(m["split_amount"]))] for m in moves)},
        separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def _month(d: Any) -> date:
    return date(d.year, d.month, 1)


def _month_figures(db: Connection, account_id: int, month: date, categories: set[str]) -> dict[str, Any]:
    end = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    row = db.execute(text("SELECT id, locked_at IS NOT NULL AS locked FROM budget_months "
                          "WHERE account_id = :a AND month = :m"), {"a": account_id, "m": month}).mappings().fetchone()
    assigned: dict[str, Decimal] = {}
    if row is not None:
        for r in db.execute(text("""
                SELECT c.name, e.assigned FROM budget_envelopes e JOIN categories c ON c.id = e.category_id
                WHERE e.budget_month_id = :id"""), {"id": row["id"]}).mappings():
            assigned[r["name"]] = _as_decimal(r["assigned"])
    spent: dict[str, Decimal] = {}
    for r in db.execute(text("""
            SELECT c.name, COALESCE(SUM(s.amount), 0) AS spent
            FROM ledger_splits s JOIN categories c ON c.id = s.category_id
            JOIN ledger_entries e ON e.id = s.entry_id
            WHERE e.account_id = :a AND e.amount < 0 AND e.occurred_on >= :s AND e.occurred_on < :e
              AND NOT (e.status = 'planned' AND e.debt_id IS NOT NULL)
            GROUP BY c.name"""), {"a": account_id, "s": month, "e": end}).mappings():
        spent[r["name"]] = _as_decimal(r["spent"])
    return {"locked": bool(row and row["locked"]), "has_budget": row is not None,
            "assigned": {c: assigned.get(c) for c in categories}, "spent": {c: spent.get(c, ZERO) for c in categories}}


def month_deltas(moves: list[dict[str, Any]], target: str) -> dict[tuple[int, date], dict[str, Decimal]]:
    """Pure: per (account, month) the change in actual spend per category."""
    out: dict[tuple[int, date], dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for m in moves:
        if not _counts_in_actuals(m):
            continue
        amt = abs(_as_decimal(m["split_amount"]))
        key = (int(m["account_id"]), _month(m["occurred_on"]))
        out[key][m["category"]] -= amt
        out[key][target] += amt
    return out


def build_plan(db: Connection, user_id: int, sel: Selector) -> dict[str, Any]:
    rows = _select_rows(db, user_id, sel)
    moves, skipped = classify_rows(rows, sel.target_category, protected_entry_ids(), protected_account_ids())
    deltas = month_deltas(moves, sel.target_category)
    months = []
    for (account_id, month), delta in sorted(deltas.items()):
        figs = _month_figures(db, account_id, month, set(delta))
        cats = []
        for cat, d in sorted(delta.items()):
            before = figs["spent"][cat]
            after = before + d
            target_amt = figs["assigned"][cat]
            cats.append({"category": cat, "assigned": None if target_amt is None else str(target_amt),
                         "actual_before": str(before), "actual_after": str(after), "delta": str(d),
                         "variance_before": None if target_amt is None else str(target_amt - before),
                         "variance_after": None if target_amt is None else str(target_amt - after)})
        months.append({"account_id": account_id, "month": month.isoformat(), "locked": figs["locked"],
                       "has_budget": figs["has_budget"], "categories": cats})
    target_exists = db.execute(text("SELECT 1 FROM categories WHERE name = :n"),
                               {"n": sel.target_category}).fetchone() is not None
    return {
        "selector": sel.to_dict(),
        "target_category": sel.target_category,
        "target_category_exists": target_exists,
        "moves": [{"split_id": int(m["split_id"]), "entry_id": int(m["entry_id"]), "account_id": int(m["account_id"]),
                   "date": m["occurred_on"].isoformat(), "payee": m["payee"], "amount": str(_as_decimal(m["split_amount"])),
                   "entry_amount": str(_as_decimal(m["entry_amount"])), "from_category": m["category"],
                   "from_category_id": int(m["category_id"]), "to_category": sel.target_category} for m in moves],
        "move_count": len(moves),
        "skipped": skipped,
        "months": months,
        "plan_hash": plan_hash(sel.target_category, moves),
        "targets_changed": False,
        "row_approval_ledgers": row_approval_ledgers(db, moves),
        "bulk_apply_allowed": len(moves) <= 1 or not row_approval_ledgers(db, moves),
        "wrote": False,
    }


def row_approval_ledgers(db: Connection, moves: list[dict[str, Any]]) -> list[int]:
    """Ledgers in this plan that only accept row-by-row approved changes."""
    cfgs = configs_for(db, {int(m["account_id"]) for m in moves})
    return sorted(a for a, c in cfgs.items() if c.require_row_approval)


def _token(prefix: str, value: object) -> str:
    return f"{prefix}_{hmac.new(_MASK_SALT, str(value).encode(), hashlib.sha256).hexdigest()[:8]}"


def _band(value: object, signed: bool = False) -> str | None:
    """Customer: '$10–50'. Personal NMR: exact cents. Never an identifier."""
    if value is None:
        return None
    if personal_deployment():
        return exact_cents(value)
    raw = amount_band(value)
    if raw == "unknown":
        return raw
    neg = raw.startswith("-")
    body = raw.lstrip("-")
    text_value = f"${body}" if body.endswith("+") else "${}\u2013{}".format(*body.split("-", 1))
    if signed:
        return ("\u2212" if neg else "+") + text_value
    return text_value


def mask_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Staff-safe copy. Payees and ids stay masked. Customer deployments band
    amounts; personal NMR keeps exact cents on the amount fields. Merchants
    become stable per-process tokens so staff can still see 'same merchant'
    groupings."""
    masked_moves = [{"ref": _token("row", m["split_id"]), "merchant": _token("merchant", (m["payee"] or "").strip().casefold()),
                     "month": m["date"][:7], "amount_band": _band(m["amount"]), "from_category": m["from_category"],
                     "to_category": m["to_category"]} for m in plan["moves"]]
    masked_months = [{"account": _token("acct", mo["account_id"]), "month": mo["month"][:7], "locked": mo["locked"],
                      "categories": [{"category": c["category"], "delta_band": _band(c["delta"], signed=True),
                                      "actual_after_band": _band(c["actual_after"])} for c in mo["categories"]]}
                     for mo in plan["months"]]
    selector = dict(plan["selector"])
    selector.pop("entry_ids", None)
    selector.pop("account_ids", None)
    if selector.get("payee_pattern"):
        selector["payee_pattern"] = "[masked]"
    return {"selector": selector, "target_category": plan["target_category"], "moves": masked_moves,
            "move_count": plan["move_count"], "skipped": plan["skipped"], "months": masked_months,
            "plan_hash": plan["plan_hash"], "masked": True, "wrote": False}


def inverse_of(plan: dict[str, Any], target_id: int) -> list[list[int]]:
    """[[split_id, current_category_id_after_apply, restore_category_id], ...]"""
    return [[m["split_id"], target_id, m["from_category_id"]] for m in plan["moves"]]


def _require_approval(db: Connection, approval_id: int, bound_to: str) -> None:
    row = db.execute(text("SELECT action, entity, consumed_at FROM approvals WHERE id = :id"),
                     {"id": approval_id}).mappings().fetchone()
    if row is None or row["consumed_at"] is not None:
        raise RetroError("approval not found or already used")
    if row["action"] != APPROVAL_ACTION or row["entity"] != bound_to:
        raise RetroError("approval is not for this plan")


def approval_entity(plan_hash_value: str) -> str:
    return f"plan:{plan_hash_value}"


def create_approval(db: Connection, approver_user_id: int, bound_to: str) -> int:
    """Server-side only (CLI run by an admin). Never reachable over HTTP."""
    role = db.execute(text("SELECT role FROM users WHERE id = :id"), {"id": approver_user_id}).scalar()
    if role not in ("super_admin", "admin", "owner"):
        raise RetroError("approver must be an owner or admin")
    return int(db.execute(text("""
        INSERT INTO approvals (approver_user_id, action, entity) VALUES (:u, :a, :e) RETURNING id"""),
        {"u": approver_user_id, "a": APPROVAL_ACTION, "e": bound_to}).scalar_one())


def _move(db: Connection, split_id: int, from_id: int, to_id: int) -> None:
    res = db.execute(text("UPDATE ledger_splits SET category_id = :to WHERE id = :id AND category_id = :frm"),
                     {"to": to_id, "id": split_id, "frm": from_id})
    if res.rowcount != 1:
        raise RetroError("row changed since the plan was made; nothing applied")


def apply_plan(db: Connection, user_id: int, sel: Selector, expected_hash: str, approval_id: int, why: str) -> dict[str, Any]:
    """Caller owns the transaction (all-or-nothing). Re-plans and refuses on any drift."""
    if not why.strip():
        raise RetroError("why is required")
    plan = build_plan(db, user_id, sel)
    if plan["plan_hash"] != expected_hash:
        raise RetroError("plan changed since it was approved; re-run the dry run")
    if not plan["moves"]:
        raise RetroError("plan has no rows to move")
    if plan["move_count"] > 1 and plan["row_approval_ledgers"]:
        raise RetroError("this ledger requires row-by-row approval: apply one row per plan (entry_ids=[id]), "
                         "each with its own approval; bulk apply is refused")
    _require_approval(db, approval_id, approval_entity(expected_hash))
    target_id = _get_or_create_category(db, sel.target_category)
    for m in plan["moves"]:
        _move(db, m["split_id"], m["from_category_id"], target_id)
    inverse = inverse_of(plan, target_id)
    run_id = int(db.execute(text("""
        INSERT INTO retro_reconcile_runs (user_id, plan_hash, why, selector, inverse, move_count)
        VALUES (:u, :h, :w, CAST(:sel AS jsonb), CAST(:inv AS jsonb), :n) RETURNING id"""),
        {"u": user_id, "h": expected_hash, "w": why, "sel": json.dumps(plan["selector"]),
         "inv": json.dumps(inverse), "n": plan["move_count"]}).scalar_one())
    _write_audit(db, user_id, APPLY_ACTION, plan["moves"][0]["entry_id"], {
        "why": why, "plan_hash": expected_hash, "run_id": run_id, "selector": plan["selector"],
        "move_count": plan["move_count"], "skipped": plan["skipped"],
        "months": [{"account_id": mo["account_id"], "month": mo["month"]} for mo in plan["months"]],
    }, approval_id=approval_id)
    return {"applied": plan["move_count"], "plan_hash": expected_hash, "run_id": run_id,
            "months": plan["months"], "targets_changed": False}


def undo_apply(db: Connection, user_id: int, run_id: int, approval_id: int, why: str) -> dict[str, Any]:
    """Replay the stored inverse of one apply, all-or-nothing, approval-gated."""
    if not why.strip():
        raise RetroError("why is required")
    run = db.execute(text("SELECT plan_hash, inverse, undone_at FROM retro_reconcile_runs WHERE id = :id FOR UPDATE"),
                     {"id": run_id}).mappings().fetchone()
    if run is None:
        raise RetroError("no such retro run")
    if run["undone_at"] is not None:
        raise RetroError("already undone")
    _require_approval(db, approval_id, undo_entity(run_id))
    inverse = run["inverse"] if isinstance(run["inverse"], list) else json.loads(run["inverse"])
    for split_id, now_id, restore_id in inverse:
        _move(db, split_id, now_id, restore_id)
    db.execute(text("UPDATE retro_reconcile_runs SET undone_at = now(), undone_by = :u WHERE id = :id"),
               {"u": user_id, "id": run_id})
    first_entry = db.execute(text("SELECT entry_id FROM ledger_splits WHERE id = :id"), {"id": inverse[0][0]}).scalar()
    _write_audit(db, user_id, UNDO_ACTION, int(first_entry or 0), {
        "why": why, "undoes_run_id": run_id, "plan_hash": run["plan_hash"], "restored": len(inverse)},
        approval_id=approval_id)
    return {"restored": len(inverse), "undoes_run_id": run_id}


def undo_entity(run_id: int) -> str:
    return f"undo:{run_id}"
