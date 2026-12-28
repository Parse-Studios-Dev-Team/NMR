"""Suggest a month's envelopes from assignment history or current envelopes.

Read-only. Confirm writes only through assign_envelope / PUT /api/envelopes.
The generator never computes Ready to Assign, available, or projected.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.budget_math import _add_months, parse_month
from app.domain.ledger import _as_decimal
from app.utils.account_access import require_owned_account

GenerateFn = Callable[..., dict[str, Any] | None]
ZERO = Decimal("0.00")
COPY_REASON = "Copied last month's assigned."
FORBIDDEN_REASON = ("available", "projected", "ready to assign", "ready_to_assign")


def _money(value: object) -> str:
    return str(_as_decimal(value).quantize(Decimal("0.01")))


def _flatten_citations(plan: list[dict[str, Any]]) -> list[int]:
    seen: set[int] = set()
    ordered: list[int] = []
    for row in plan:
        for item in row.get("citation_ids") or []:
            citation_id = int(item)
            if citation_id in seen:
                continue
            seen.add(citation_id)
            ordered.append(citation_id)
    return ordered


def _history_evidence(db: Connection, account_id: int, source: date) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT h.id, e.id AS envelope_id, c.name AS category,
                   h.previous_assigned, h.new_assigned, h.month
            FROM budget_envelope_assignment_history h
            INNER JOIN categories c ON c.id = h.category_id
            LEFT JOIN budget_months m
              ON m.account_id = h.account_id AND m.month = h.month
            LEFT JOIN budget_envelopes e
              ON e.budget_month_id = m.id AND e.category_id = h.category_id
            WHERE h.account_id = :account_id AND h.month = :month
            ORDER BY h.id
            """
        ),
        {"account_id": account_id, "month": source},
    ).mappings().all()
    return [
        {
            "id": int(row["id"]),
            "kind": "history",
            "envelope_id": int(row["envelope_id"]) if row["envelope_id"] is not None else None,
            "category": row["category"],
            "previous_assigned": _money(row["previous_assigned"]),
            "new_assigned": _money(row["new_assigned"]),
            "month": row["month"].strftime("%Y-%m"),
        }
        for row in rows
    ]


def _current_envelope_evidence(db: Connection, account_id: int, source: date) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT e.id AS envelope_id, c.name AS category, e.assigned, m.month
            FROM budget_envelopes e
            INNER JOIN budget_months m ON m.id = e.budget_month_id
            INNER JOIN categories c ON c.id = e.category_id
            WHERE m.account_id = :account_id AND m.month = :month
            ORDER BY e.id
            """
        ),
        {"account_id": account_id, "month": source},
    ).mappings().all()
    return [
        {
            "id": int(row["envelope_id"]),
            "kind": "envelope",
            "envelope_id": int(row["envelope_id"]),
            "category": row["category"],
            "previous_assigned": _money(ZERO),
            "new_assigned": _money(row["assigned"]),
            "month": row["month"].strftime("%Y-%m"),
        }
        for row in rows
    ]


def retrieve_month_evidence(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str,
) -> tuple[str, list[dict[str, Any]]]:
    require_owned_account(db, user_id, account_id)
    target = parse_month(month)
    source = _add_months(target, -1)
    evidence = _history_evidence(db, account_id, source)
    if not evidence:
        evidence = _current_envelope_evidence(db, account_id, source)
    return source.strftime("%Y-%m"), evidence


def copy_last_assigned(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in evidence:
        latest[str(row["category"])] = row
    return [
        {
            "category": category,
            "assigned": _money(row["new_assigned"]),
            "citation_ids": [int(row["id"])],
        }
        for category, row in sorted(latest.items())
    ]


def _empty_plan() -> dict[str, Any]:
    return {"ok": False, "reason": "unknown", "plan": [], "citation_ids": []}


def _copy_response(evidence: list[dict[str, Any]]) -> dict[str, Any]:
    plan = copy_last_assigned(evidence)
    if not plan:
        return _empty_plan()
    return {
        "ok": True,
        "reason": COPY_REASON,
        "plan": plan,
        "citation_ids": _flatten_citations(plan),
    }


def _resolve_cited(
    evidence: list[dict[str, Any]],
    citation_ids: list[int],
) -> list[dict[str, Any]] | None:
    by_history = {int(row["id"]): row for row in evidence}
    by_envelope: dict[int, dict[str, Any]] = {}
    for row in evidence:
        envelope_id = row.get("envelope_id")
        if envelope_id is not None:
            by_envelope[int(envelope_id)] = row
    cited: list[dict[str, Any]] = []
    for citation_id in citation_ids:
        if citation_id in by_history:
            cited.append(by_history[citation_id])
        elif citation_id in by_envelope:
            cited.append(by_envelope[citation_id])
        else:
            return None
    return cited


def _reason_is_forbidden(reason: str) -> bool:
    lowered = reason.lower()
    return any(term in lowered for term in FORBIDDEN_REASON)


def _generated_plan_is_grounded(
    evidence: list[dict[str, Any]],
    generated: dict[str, Any],
) -> dict[str, Any] | None:
    reason = str(generated.get("reason") or "").strip()
    raw_plan = generated.get("plan") or []
    if not reason or not raw_plan or _reason_is_forbidden(reason):
        return None
    plan: list[dict[str, Any]] = []
    for item in raw_plan:
        category = str(item.get("category") or "").strip()
        if not category:
            return None
        try:
            assigned = _as_decimal(item.get("assigned"))
            citation_ids = [int(value) for value in (item.get("citation_ids") or [])]
        except (TypeError, ValueError):
            return None
        if assigned < ZERO or not citation_ids:
            return None
        cited = _resolve_cited(evidence, citation_ids)
        if cited is None:
            return None
        amount_ok = any(
            row["category"] == category and _as_decimal(row["new_assigned"]) == assigned
            for row in cited
        )
        if not amount_ok:
            return None
        plan.append(
            {
                "category": category,
                "assigned": _money(assigned),
                "citation_ids": citation_ids,
            }
        )
    if not plan:
        return None
    return {
        "ok": True,
        "reason": reason,
        "plan": plan,
        "citation_ids": _flatten_citations(plan),
    }


def grounded_month_plan(
    evidence: list[dict[str, Any]],
    generated: dict[str, Any] | None,
) -> dict[str, Any]:
    if not evidence:
        return _empty_plan()
    if generated:
        grounded = _generated_plan_is_grounded(evidence, generated)
        if grounded is not None:
            return grounded
    return _copy_response(evidence)


def suggest_month_plan(
    evidence: list[dict[str, Any]],
    generate: GenerateFn | None = None,
    target_month: str = "",
) -> dict[str, Any]:
    generated = None
    model_available = False
    if generate is not None:
        generated = generate(evidence=evidence, target_month=target_month)
        model_available = generated is not None
    grounded = grounded_month_plan(evidence, generated)
    return {
        **grounded,
        "model_available": model_available,
        "evidence": evidence,
        "wrote": False,
    }


def suggest_month_for_account(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str,
    generate: GenerateFn | None = None,
) -> dict[str, Any]:
    source_month, evidence = retrieve_month_evidence(db, user_id, account_id, month)
    suggested = suggest_month_plan(evidence, generate=generate, target_month=month)
    return {
        **suggested,
        "account_id": account_id,
        "source_month": source_month,
        "target_month": parse_month(month).strftime("%Y-%m"),
    }
