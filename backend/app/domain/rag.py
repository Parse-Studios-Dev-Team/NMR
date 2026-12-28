"""Offline full RAG: retrieve cited ledger rows, then generate from those citations.

Retrieve may also cite this month's envelope remaining alongside payee neighbors.
The generator never writes the ledger, never changes assigned, and never computes
available/projected. Empty evidence → unknown. Citations must be a subset of
retrieved ids. Category must appear in the evidence. An exact payee match
(case-insensitive) is chosen over amount-similar neighbors.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.domain.balance import business_today
from app.domain import vector_index
from app.domain.embeddings import (
    EmbeddingModelUnavailable,
    build_embedding_text,
    embed_texts,
    is_semantic,
    model_tag,
    provider_name,
)
from app.domain.generate import default_generate
from app.domain.tracing import ai_span, batch_span
from app.domain.category_rules import create_rule
from app.domain.ledger import _as_decimal, _owned_entry, _replace_splits, serialize_entry
from app.utils.account_access import household_account_predicate, household_account_visible

GenerateFn = Callable[..., dict[str, Any] | None]
ZERO = Decimal("0.00")
NEIGHBOR_KIND = "neighbor"
REMAINING_KIND = "remaining"
DEBT_PAYMENT_CATEGORY = "Debt"


class RagUnavailable(RuntimeError):
    """RAG is mandatory: raised when the model cannot generate (no silent vote fallback)."""


def _payee_key(value: object) -> str:
    return str(value or "").strip().casefold()


def _categorized_neighbors(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in evidence
        if row.get("kind") != REMAINING_KIND and row.get("category")
    ]


def _exact_neighbors(evidence: list[dict[str, Any]], payee: str) -> list[dict[str, Any]]:
    query = _payee_key(payee)
    if not query:
        return []
    return [row for row in _categorized_neighbors(evidence) if _payee_key(row.get("payee")) == query]


def grounded_response(
    evidence: list[dict[str, Any]],
    generated: dict[str, Any] | None,
    payee: str = "",
) -> dict[str, Any]:
    exact = _exact_neighbors(evidence, payee)
    if exact and generated:
        allowed_exact = {str(row["category"]) for row in exact}
        if str(generated.get("category") or "").strip() not in allowed_exact:
            generated = None
    if not evidence:
        return {
            "ok": False,
            "category": None,
            "reason": "unknown",
            "citation_ids": [],
        }
    if not generated:
        return _vote(evidence, payee)
    raw_ids = generated.get("citation_ids") or []
    citation_ids = [int(item) for item in raw_ids]
    allowed = {int(row["id"]) for row in evidence}
    if not citation_ids or any(item not in allowed for item in citation_ids):
        return {
            "ok": False,
            "category": None,
            "reason": "unknown",
            "citation_ids": [],
        }
    category = generated.get("category")
    reason = str(generated.get("reason") or "").strip()
    if exact:
        allowed_categories = {str(row["category"]) for row in exact}
    else:
        allowed_categories = {str(row["category"]) for row in evidence if row.get("category")}
    if not category or not reason or str(category) not in allowed_categories:
        return {
            "ok": False,
            "category": None,
            "reason": "unknown",
            "citation_ids": [],
        }
    return {
        "ok": True,
        "category": str(category),
        "reason": reason,
        "citation_ids": citation_ids,
    }


def _vote(evidence: list[dict[str, Any]], payee: str = "") -> dict[str, Any]:
    exact = _exact_neighbors(evidence, payee)
    pool = exact or _categorized_neighbors(evidence)
    weights: dict[str, int] = {}
    first_id: dict[str, int] = {}
    for row in pool:
        category = str(row["category"])
        weights[category] = weights.get(category, 0) + 1
        first_id.setdefault(category, int(row["id"]))
    if not weights:
        return {
            "ok": False,
            "category": None,
            "reason": "unknown",
            "citation_ids": [],
        }
    category = max(weights, key=weights.get)
    if exact:
        label = str(exact[0].get("payee") or payee).strip()
        reason = f"Prior {label} rows use {category}."
    else:
        reason = f"Most similar categorized rows use {category}."
    return {
        "ok": True,
        "category": category,
        "reason": reason,
        "citation_ids": [first_id[category]],
    }


def _household_and(column: str, params: dict[str, Any]) -> str:
    """AND-clause for the household allow list. Empty when this session is not limited."""
    fragment, extra = household_account_predicate(column)
    if fragment == "true":
        return ""
    params.update(extra)
    return f" AND {fragment}"


def _on_household_allowlist(account_id: object) -> bool:
    """Password sessions keep every row. An agent session drops anything it cannot tie to the list."""
    fragment, _extra = household_account_predicate("account_id")
    if fragment == "true":
        return True
    if type(account_id) is not int or account_id <= 0:
        return False
    return household_account_visible(account_id)


def _lexical_evidence(
    db: Connection,
    user_id: int,
    payee: str,
    amount: Decimal,
    limit: int,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "user_id": user_id,
        "payee": f"%{payee}%",
        "payee_exact": payee,
        "amount": amount,
        "limit": limit,
    }
    household = _household_and("e.account_id", params)
    rows = db.execute(
        text(
            f"""
            SELECT e.id, e.account_id, e.payee, e.amount, c.name AS category
            FROM ledger_entries e
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id AND ua.user_id = :user_id
            INNER JOIN ledger_splits s ON s.entry_id = e.id
            INNER JOIN categories c ON c.id = s.category_id
            WHERE e.payee ILIKE :payee
            {household}
            ORDER BY
                CASE
                    WHEN lower(btrim(e.payee)) = lower(btrim(CAST(:payee_exact AS text))) THEN 0
                    ELSE 1
                END,
                CASE WHEN SIGN(e.amount) = SIGN(CAST(:amount AS numeric)) THEN 0 ELSE 1 END,
                ABS(ABS(e.amount) - ABS(CAST(:amount AS numeric))),
                e.id DESC
            LIMIT :limit
            """
        ),
        params,
    ).mappings().all()
    return [_evidence_row(row) for row in rows if _on_household_allowlist(row["account_id"])]


def _evidence_row(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "account_id": int(row["account_id"]),
        "payee": row["payee"],
        "amount": str(_as_decimal(row["amount"])),
        "category": row["category"],
        "kind": NEIGHBOR_KIND,
    }


def _money(value: object) -> str:
    return str(_as_decimal(value).quantize(Decimal("0.01")))


def _remaining_evidence(
    db: Connection,
    user_id: int,
    categories: set[str],
    account_ids: set[int],
    as_of: date,
) -> list[dict[str, Any]]:
    """This month's envelope remaining for the neighbour categories.

    Envelope ids and ledger entry ids are separate sequences. A shared number
    is still this envelope, so it is not dropped.
    """
    account_ids = {account_id for account_id in account_ids if _on_household_allowlist(account_id)}
    if not categories or not account_ids:
        return []
    month_start = date(as_of.year, as_of.month, 1)
    month_end = date(as_of.year, as_of.month, monthrange(as_of.year, as_of.month)[1])
    envelope_params: dict[str, Any] = {
        "user_id": user_id,
        "month": month_start,
        "categories": tuple(sorted(categories)),
        "account_ids": tuple(sorted(account_ids)),
    }
    envelope_household = _household_and("m.account_id", envelope_params)
    envelope_rows = db.execute(
        text(
            f"""
            SELECT e.id, c.name AS category, e.assigned, m.account_id,
                   m.locked_at IS NOT NULL AS locked
            FROM budget_envelopes e
            INNER JOIN budget_months m ON m.id = e.budget_month_id
            INNER JOIN categories c ON c.id = e.category_id
            INNER JOIN user_accounts ua
              ON ua.account_id = m.account_id AND ua.user_id = :user_id
            WHERE m.month = :month
              AND c.name IN :categories
              AND m.account_id IN :account_ids
              {envelope_household}
            ORDER BY e.id
            """
        ).bindparams(
            bindparam("categories", expanding=True),
            bindparam("account_ids", expanding=True),
        ),
        envelope_params,
    ).mappings().all()
    spent_params: dict[str, Any] = {
        "account_ids": tuple(sorted(account_ids)),
        "categories": tuple(sorted(categories)),
        "start": month_start,
        "end": month_end,
    }
    spent_household = _household_and("e.account_id", spent_params)
    spent_rows = db.execute(
        text(
            f"""
            SELECT e.account_id, c.name AS category, COALESCE(SUM(s.amount), 0) AS spent
            FROM ledger_splits s
            INNER JOIN categories c ON c.id = s.category_id
            INNER JOIN ledger_entries e ON e.id = s.entry_id
            WHERE e.account_id IN :account_ids
              AND c.name IN :categories
              AND e.amount < 0
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              {spent_household}
            GROUP BY e.account_id, c.name
            """
        ).bindparams(
            bindparam("account_ids", expanding=True),
            bindparam("categories", expanding=True),
        ),
        spent_params,
    ).mappings().all()
    spent_by = {
        (int(row["account_id"]), row["category"]): _as_decimal(row["spent"])
        for row in spent_rows
    }
    evidence: list[dict[str, Any]] = []
    seen: set[int] = set()
    for row in envelope_rows:
        if not _on_household_allowlist(row["account_id"]):
            continue
        envelope_id = int(row["id"])
        if envelope_id in seen:
            continue
        if row["locked"]:
            remaining = ZERO
        else:
            spent = spent_by.get((int(row["account_id"]), row["category"]), ZERO)
            remaining = _as_decimal(row["assigned"]) - spent
        evidence.append(
            {
                "id": envelope_id,
                "kind": REMAINING_KIND,
                "category": row["category"],
                "remaining": _money(remaining),
            }
        )
        seen.add(envelope_id)
    return evidence


_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")
CANDIDATE_MULTIPLIER = 4
MIN_CANDIDATES = 20


def _tokens(value: object) -> set[str]:
    return {t for t in _TOKEN_SPLIT.split(str(value or "").lower()) if len(t) > 1 and not t.isdigit()}


def rerank_score(cos: float, row_payee: object, row_amount: object, payee: str, amount: Decimal) -> tuple[int, float]:
    """(exact_rank, score). Exact payee match always wins; then a blend of vector
    similarity, payee token overlap, same direction and amount closeness."""
    exact_rank = 0 if _payee_key(row_payee) == _payee_key(payee) else 1
    row_amt = _as_decimal(row_amount)
    same_sign = 1.0 if (row_amt > 0) == (amount > 0) else 0.0
    left, right = _tokens(row_payee), _tokens(payee)
    overlap = len(left & right) / len(left | right) if (left and right) else 0.0
    big = max(abs(row_amt), abs(amount), Decimal("1"))
    closeness = 1.0 - min(1.0, float(abs(abs(row_amt) - abs(amount)) / big))
    score = 1.0 * cos + 0.35 * overlap + 0.15 * same_sign + 0.10 * closeness
    return exact_rank, score


def rank_candidates(
    candidates: list[dict[str, Any]],
    payee: str,
    amount: Decimal,
    limit: int,
) -> list[dict[str, Any]]:
    """candidates carry id/payee/amount/cos; return the top ``limit`` after rerank."""
    scored = []
    for row in candidates:
        exact_rank, score = rerank_score(float(row.get("cos") or 0.0), row["payee"], row["amount"], payee, amount)
        scored.append((exact_rank, -score, -int(row["id"]), row))
    scored.sort(key=lambda item: item[:3])
    return [row for *_k, row in scored[:limit]]


def _embedded_evidence(
    db: Connection,
    user_id: int,
    payee: str,
    amount: Decimal,
    limit: int,
    query_vector: list[float] | None = None,
) -> list[dict[str, Any]]:
    """Top-k vector search (FAISS over this user's rows for the active model),
    unioned with exact-payee rows from SQL, then reranked. ``query_vector`` lets a
    batch caller embed every row in one call instead of one call per row."""
    tag = model_tag()
    query = query_vector if query_vector is not None else embed_texts([build_embedding_text(payee, amount)])[0]
    k = max(MIN_CANDIDATES, limit * CANDIDATE_MULTIPLIER)
    hits = dict(vector_index.search(db, user_id, tag, query, k))
    exact_params: dict[str, Any] = {"user_id": user_id, "payee": payee, "limit": k}
    exact_household = _household_and("e.account_id", exact_params)
    exact_ids = db.execute(
        text(
            f"""
            SELECT e.id
            FROM ledger_entries e
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id AND ua.user_id = :user_id
            WHERE lower(btrim(e.payee)) = lower(btrim(CAST(:payee AS text)))
              AND EXISTS (SELECT 1 FROM ledger_splits s WHERE s.entry_id = e.id)
              {exact_household}
            ORDER BY e.id DESC
            LIMIT :limit
            """
        ),
        exact_params,
    ).scalars().all()
    for entry_id in exact_ids:
        hits.setdefault(int(entry_id), 0.0)
    if not hits:
        return []
    row_params: dict[str, Any] = {"user_id": user_id, "ids": tuple(sorted(hits))}
    row_household = _household_and("e.account_id", row_params)
    rows = db.execute(
        text(
            f"""
            SELECT DISTINCT ON (e.id) e.id, e.account_id, e.payee, e.amount, c.name AS category
            FROM ledger_entries e
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id AND ua.user_id = :user_id
            INNER JOIN ledger_splits s ON s.entry_id = e.id
            INNER JOIN categories c ON c.id = s.category_id
            WHERE e.id IN :ids
            {row_household}
            ORDER BY e.id, s.id
            """
        ).bindparams(bindparam("ids", expanding=True)),
        row_params,
    ).mappings().all()
    candidates = [{**dict(row), "cos": hits.get(int(row["id"]), 0.0)} for row in rows]
    ranked = rank_candidates(candidates, payee, amount, limit)
    out = []
    for row in ranked:
        item = _evidence_row(row)
        item["score"] = round(float(row["cos"]), 4)
        out.append(item)
    return out


def retrieval_info() -> dict[str, Any]:
    """What retrieval is actually running, for the dashboard and logs."""
    try:
        provider = provider_name()
        tag = model_tag()
    except EmbeddingModelUnavailable:
        provider, tag = "off", None
    return {
        "provider": provider,
        "model": tag,
        "semantic": is_semantic(),
        "index": vector_index.backend_name(),
    }


def retrieve_evidence(
    db: Connection,
    user_id: int,
    payee: str,
    amount: Decimal,
    limit: int = 5,
    as_of: date | None = None,
    query_vector: list[float] | None = None,
) -> list[dict[str, Any]]:
    token = (payee or "").strip()
    if not token:
        return []
    trace_model: str | None = None
    try:
        trace_model = model_tag()
    except EmbeddingModelUnavailable:
        trace_model = None
    with ai_span("rag.retrieve", model=trace_model) as span:
        neighbors: list[dict[str, Any]] = []
        try:
            neighbors = _embedded_evidence(db, user_id, token, amount, limit, query_vector=query_vector)
        except EmbeddingModelUnavailable:
            neighbors = []
        if not neighbors:
            neighbors = _lexical_evidence(db, user_id, token, amount, limit)
        neighbors = [row for row in neighbors if _on_household_allowlist(row.get("account_id"))]
        exact = _exact_neighbors(neighbors, token)
        if exact:
            neighbors = exact
        if not neighbors:
            span.observe(chunk_count=0)
            return []
        categories = {str(row["category"]) for row in neighbors if row.get("category")}
        account_ids = {
            int(row["account_id"]) for row in neighbors if row.get("account_id") is not None
        }
        remaining = _remaining_evidence(
            db,
            user_id,
            categories,
            account_ids,
            as_of or business_today(),
        )
        result = neighbors + remaining
        span.observe(chunk_count=len(result))
        return result


def suggest_category(
    evidence: list[dict[str, Any]],
    payee: str,
    amount: Decimal,
    generate: GenerateFn | None = None,
) -> dict[str, Any]:
    """RAG path. When a generator is supplied it is mandatory: if it returns
    nothing (Ollama down, generation disabled, unparseable) we raise
    RagUnavailable instead of silently voting from neighbors.
    generate=None is the explicit, labelled lexical hint (rag_path="lexical")."""
    with ai_span("rag.suggest") as span:
        span.observe(chunk_count=len(evidence))
        generated = None
        model_available = False
        if generate is not None and evidence:
            generated = generate(evidence=evidence, payee=payee, amount=amount)
            if generated is None:
                raise RagUnavailable("RAG generation unavailable; refusing non-RAG fallback")
            model_available = True
        grounded = grounded_response(evidence, generated, payee=payee)
        rag_path = "lexical" if generate is None else ("model" if generated else "no_evidence")
        if generated and grounded.get("category") != str(generated.get("category") or "").strip():
            model_available = False
            rag_path = "model_rejected_by_grounding"
        return {
            **grounded,
            "model_available": model_available,
            "rag_path": rag_path,
            "evidence": evidence,
            "wrote": False,
        }


def _owned_debt_names(db: Connection, user_id: int) -> set[str]:
    rows = db.execute(
        text(
            """
            SELECT d.name
            FROM debts d
            INNER JOIN user_debts ud ON ud.debt_id = d.id
            WHERE ud.user_id = :user_id
            """
        ),
        {"user_id": user_id},
    ).scalars().all()
    return {str(name).strip().lower() for name in rows if name}


def _is_debt_payee(db: Connection, user_id: int, payee: str, debt_id: int | None) -> bool:
    if debt_id is not None:
        return True
    token = (payee or "").strip().lower()
    return bool(token) and token in _owned_debt_names(db, user_id)


def suggest_for_entry(
    db: Connection,
    user_id: int,
    payee: str,
    amount: Decimal,
    use_model: bool = False,
    debt_id: int | None = None,
) -> dict[str, Any]:
    if _is_debt_payee(db, user_id, payee, debt_id):
        return {
            "ok": True,
            "category": DEBT_PAYMENT_CATEGORY,
            "reason": "Debt minimums use the Debt envelope.",
            "citation_ids": [],
            "model_available": False,
            "rag_path": "debt_rule",
            "evidence": [],
            "wrote": False,
        }
    evidence = retrieve_evidence(db, user_id, payee, amount)
    generate = default_generate if use_model else None
    result = suggest_category(evidence, payee, amount, generate=generate)
    result["retrieval"] = retrieval_info()
    return result


RECON_SUGGEST_LIMIT = 50


def suggest_uncategorized(db: Connection, user_id: int, rows: list[Any]) -> list[dict[str, Any]]:
    """Read-only category suggestions for reconciliation rows that have no split.
    Same grounded retrieval as the ledger (vector top-k + exact payee + rerank);
    each suggestion cites real past row ids. Never writes."""
    ids = [int(row["id"]) for row in rows]
    if not ids:
        return []
    split_ids = set(
        db.execute(
            text("SELECT DISTINCT entry_id FROM ledger_splits WHERE entry_id IN :ids").bindparams(
                bindparam("ids", expanding=True)
            ),
            {"ids": tuple(ids)},
        ).scalars().all()
    )
    out: list[dict[str, Any]] = []
    with (
        batch_span("rag.retrieve") as retrieve_span,
        batch_span("embedder.embed") as embed_span,
        batch_span("rag.suggest") as suggest_span,
    ):
        for row in rows:
            if int(row["id"]) in split_ids or not (row["payee"] or "").strip():
                continue
            if len(out) >= RECON_SUGGEST_LIMIT:
                break
            result = suggest_for_entry(db, user_id, row["payee"] or "", _as_decimal(row["amount"]))
            out.append(
                {
                    "entry_id": int(row["id"]),
                    "ok": result.get("ok"),
                    "category": result.get("category"),
                    "reason": result.get("reason"),
                    "citation_ids": result.get("citation_ids") or [],
                    "rag_path": result.get("rag_path"),
                    "retrieval": result.get("retrieval"),
                }
            )
        suggested = len(out)
        retrieve_span.observe(chunk_count=suggested)
        embed_span.observe(chunk_count=suggested)
        suggest_span.observe(chunk_count=suggested)
        return out


def confirm_suggestion(
    db: Connection,
    user_id: int,
    entry_id: int,
    category: str,
    mint_rule: bool = True,
) -> dict[str, Any]:
    current = _owned_entry(db, user_id, entry_id)
    amount = _as_decimal(current["amount"])
    label = (category or "").strip()
    if not label:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="category is required")
    _replace_splits(db, entry_id, [{"category": label, "amount": abs(amount)}])
    rule = None
    if mint_rule and (current["payee"] or "").strip():
        if amount > 0:
            direction = "credit"
        elif amount < 0:
            direction = "debit"
        else:
            direction = "any"
        rule = create_rule(
            db,
            user_id,
            {
                "match_text": current["payee"],
                "match_type": "equals",
                "category": label,
                "direction": direction,
                "account_id": int(current["account_id"]),
            },
        )
    return {
        "wrote": True,
        "entry": serialize_entry(db, current, user_id=user_id),
        "rule": rule,
    }
