"""RAG HTTP. Suggest and categorize are read-only. Confirm is the only write."""

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, require_ledger_write
from app.database import get_db
from app.domain.budget_plan import suggest_month_for_account
from app.domain.categories import deterministic_category_suggestion
from app.domain.generate import default_generate_month
from app.domain.ledger import _as_decimal
from app.domain.rag import (
    RagUnavailable,
    confirm_suggestion,
    default_generate,
    retrieval_info,
    retrieve_evidence,
    suggest_category,
)
from app.domain.embeddings import (
    EmbeddingModelUnavailable,
    backfill_user_embeddings,
    build_embedding_text,
    embed_texts,
    model_tag,
)
from app.domain.tracing import batch_span
from app.domain.merchant_rules import match_merchant
from app.domain.ledger_config import DEFAULT as DEFAULT_RULES, RuleConfig, config_for_user
from app.domain.generate import default_generate_batch
from app.auth.personal_deployment import personal_deployment
from app.domain.egress_mask import amount_band, exact_cents, scrub_text
from app.domain.rag_log import append_rag_log

router = APIRouter(prefix="/api/rag")


class SuggestIn(BaseModel):
    payee: str
    amount: str
    account_id: int | None = None


class SuggestMonthIn(BaseModel):
    account_id: int
    month: str


CATEGORIZE_MAX_BATCH = 100
NEEDS_REVIEW_BELOW = 0.6
# Neighbor agreement: below this share for the top category, or two or more
# categories each at or above SPLIT_SHARE, the row is flagged for review.
TOP_SHARE_MIN = 0.70
SPLIT_SHARE = 0.20
# Confidence never reads as certainty on its own.
CONFIDENCE_CAP = 0.95
RULE_AGREE_CAP = 0.97
# A row skips the model when this many exact-payee neighbors agree this much.
DECISIVE_EXACT_MIN = 2
DECISIVE_SHARE = 0.90
# Model time budget per batch (seconds).
# Interactive AI limit: the AI is skipped entirely when its expected time does
# not fit in what is left of this limit (rows then keep the neighbor vote, flagged).
LLM_BUDGET_S = float(os.environ.get("NMR_CATEGORIZE_AI_LIMIT_S", os.environ.get("NMR_CATEGORIZE_LLM_BUDGET_S", "3")))
# Consistent history: same-payee, same-direction rows at >= this weight in one
# category (and at least HISTORY_MIN_ROWS rows) win over default rules.
HISTORY_SHARE = 0.80
HISTORY_MIN_ROWS = 2
_AI_EST_S: list[float] = []  # recent model call durations (seconds)

_REF_SALT = secrets.token_bytes(16)


class CategorizeTxn(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    date: str | None = None
    payee: str = Field(max_length=512)
    memo: str | None = Field(default=None, max_length=2000)
    amount: str | float | int


def citation_ref(user_id: int, entry_id: object) -> str:
    """Opaque, per-process token for an internal row id. Stable inside one
    response (and process) so neighbors and citations line up; never the id."""
    digest = hmac.new(_REF_SALT, f"{user_id}:{entry_id}".encode(), hashlib.sha256).hexdigest()
    return f"ref_{digest[:10]}"


def band_label(value: object) -> str:
    """Customer: '$0–10 out'. Personal NMR: '-17.48 out'. Never a raw identifier."""
    if personal_deployment():
        raw = exact_cents(value)
        if raw == "unknown":
            return raw
        direction = "out" if raw.startswith("-") else "in"
        return f"{raw} {direction}"
    raw = amount_band(value)
    if raw == "unknown":
        return raw
    direction = "out" if raw.startswith("-") else "in"
    body = raw.lstrip("-")
    if body.endswith("+"):
        return f"${body} {direction}"
    lo, hi = body.split("-", 1)
    return f"${lo}\u2013{hi} {direction}"


_ID_WORDS = re.compile(r"\b(?:rows?|ids?|entry|entries|ref|citations?)\s*[:#]?\s*\d+(?:\s*(?:,|and)\s*\d+)*", re.I)
_HASH_NUM = re.compile(r"#\s*\d+")
_BARE_NUM = re.compile(r"(?<![\w$.])\d{3,}(?![\w.%])")
_RAW_BAND = re.compile(r"(?<![\w$.\u2013-])(-?)(\d+)-(\d+)(?!\w|\.\d)")


def _band_text(match: re.Match[str]) -> str:
    sign, lo, hi = match.groups()
    return f"${lo}\u2013{hi} {'out' if sign else 'in'}"


def clean_reason(reason: object, ids: list[object]) -> str:
    """Reason text leaves without internal row ids or long numbers."""
    bands: list[str] = []

    def stash(match: re.Match[str]) -> str:
        bands.append(_band_text(match))
        return f"\x00{len(bands) - 1}\x00"

    text_value = _RAW_BAND.sub(stash, str(reason or ""))
    text_value = _ID_WORDS.sub("", text_value)
    text_value = _HASH_NUM.sub("", text_value)
    for item in ids:
        if item is None:
            continue
        text_value = re.sub(rf"(?<!\d){re.escape(str(item))}(?!\d)", "", text_value)
    text_value = _BARE_NUM.sub("", text_value)
    text_value = scrub_text(text_value)
    text_value = re.sub(r"\x00(\d+)\x00", lambda m: bands[int(m.group(1))], text_value)
    text_value = re.sub(r"\(\s*[,;]*\s*\)", "", text_value)
    text_value = re.sub(r"\s+([,.;:])", r"\1", text_value)
    return re.sub(r"\s{2,}", " ", text_value).strip()


def _sign(value: object) -> int:
    try:
        d = _as_decimal(str(value))
    except Exception:
        return 0
    return 1 if d > 0 else (-1 if d < 0 else 0)


def _categorized(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in evidence if row.get("kind") != "remaining" and row.get("category")]


def split_direction(evidence: list[dict[str, Any]], amount: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(same-direction neighbors, opposite-direction neighbors). Only the first
    feeds the vote: an outflow is never categorized from inflows."""
    want = _sign(amount)
    same, opposite = [], []
    for row in _categorized(evidence):
        sign = _sign(row.get("amount"))
        (opposite if want and sign and sign != want else same).append(row)
    return same, opposite


def _weight(row: dict[str, Any]) -> float:
    score = row.get("score")
    sim = min(1.0, max(0.0, float(score))) if isinstance(score, (int, float)) else 1.0
    return 0.5 + 0.5 * sim  # every neighbor counts; closer ones count more


def neighbor_shares(neighbors: list[dict[str, Any]]) -> dict[str, float]:
    """Weighted share per category over categorized neighbors (each entry once)."""
    weights: dict[str, float] = {}
    seen: set[object] = set()
    for row in _categorized(neighbors):
        key = row.get("id")
        if key is not None and key in seen:
            continue
        seen.add(key)
        weights[str(row["category"])] = weights.get(str(row["category"]), 0.0) + _weight(row)
    total = sum(weights.values())
    return {k: v / total for k, v in weights.items()} if total else {}


def _counts(neighbors: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    seen: set[object] = set()
    for row in _categorized(neighbors):
        if row.get("id") in seen:
            continue
        seen.add(row.get("id"))
        out[str(row["category"])] = out.get(str(row["category"]), 0) + 1
    return out


def neighbors_split(shares: dict[str, float], counts: dict[str, int] | None = None) -> bool:
    """Split when the top category holds < 70% of the weight, or a second
    category holds more than 20% and is backed by at least two rows. (A lone
    outlier at exactly 1 of 5 = 20% is not a split: that was the Walgreens bug.)"""
    if not shares:
        return False
    if max(shares.values()) < TOP_SHARE_MIN:
        return True
    rivals = [c for c, v in shares.items() if v > SPLIT_SHARE and (counts is None or counts.get(c, 0) >= 2)]
    return len(rivals) >= 2


def evidence_text(shares: dict[str, float], limit: int = 3) -> str:
    top = sorted(shares.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return ", ".join(f"{cat} {round(share * 100)}%" for cat, share in top)


def _top(shares: dict[str, float]) -> str | None:
    return min(shares, key=lambda c: (-shares[c], c)) if shares else None


def _exact_count(neighbors: list[dict[str, Any]], payee: str) -> int:
    key = payee.strip().casefold()
    return sum(1 for row in _categorized(neighbors) if str(row.get("payee") or "").strip().casefold() == key)


def _confidence(category: str | None, shares: dict[str, float], exact: bool) -> float:
    if not category or not shares:
        return 0.0
    agree = shares.get(str(category), 0.0)
    base = 0.5 + 0.45 * agree if exact else 0.25 + 0.55 * agree
    return round(min(CONFIDENCE_CAP, base), 3)


def _masked_neighbor(row: dict[str, Any], user_id: int) -> dict[str, Any]:
    """Neighbors leave without ids, exact amounts or raw digit runs."""
    out: dict[str, Any] = {"ref": citation_ref(user_id, row.get("id")), "kind": row.get("kind"),
                           "category": row.get("category")}
    if row.get("kind") == "remaining":
        out["remaining_band"] = band_label(row.get("remaining"))
    else:
        out["payee"] = scrub_text(row.get("payee"))
        out["amount_band"] = band_label(row.get("amount"))
    if row.get("score") is not None:
        out["score"] = row["score"]
    return out


def _rejected(txn: CategorizeTxn, reason: str, path: str, top_k: list | None = None) -> dict[str, Any]:
    return {"id": txn.id, "suggested_category": None, "confidence": 0.0, "top_k": top_k or [],
            "needs_review": True, "review_flags": [reason], "reason": reason, "rag_path": path,
            "citation_ids": []}


def _query_vectors(rows: list[tuple[CategorizeTxn, Any]]) -> list[list[float] | None]:
    """One embedding call for the whole batch (was one call per row)."""
    texts = [build_embedding_text(txn.payee.strip(), amount) for txn, amount in rows]
    if not texts:
        return []
    try:
        vectors = embed_texts(texts)
    except EmbeddingModelUnavailable:
        return [None] * len(texts)
    return list(vectors) if len(vectors) == len(texts) else [None] * len(texts)


# Tie-break: the model may only move the pick to a candidate within this many
# share points of the top one, so the suggestion always agrees with the evidence.
def consistent_history(same: list[dict[str, Any]], payee: str) -> str | None:
    """Category held by >= 80% of the weight of same-payee, same-direction past
    rows (at least two rows), else None."""
    key = payee.strip().casefold()
    exact = [row for row in same if str(row.get("payee") or "").strip().casefold() == key]
    counts = _counts(exact)
    if sum(counts.values()) < HISTORY_MIN_ROWS:
        return None
    shares = neighbor_shares(exact)
    top = _top(shares)
    return top if top is not None and shares[top] >= HISTORY_SHARE and counts.get(top, 0) >= HISTORY_MIN_ROWS else None


MODEL_TIE_WINDOW = 0.15
MODEL_CHUNK = 12


def _ai_estimate() -> float:
    return sum(_AI_EST_S[-5:]) / len(_AI_EST_S[-5:]) if _AI_EST_S else 0.0


def _run_model(rows: list[dict[str, Any]], deadline: float | None = None) -> None:
    """Batched tie-break: one prompt per chunk of rows, retried once; rows the
    model does not answer keep the neighbor vote and get flagged. A call is not
    started when the recent average call time would overrun the deadline."""
    deadline = deadline if deadline is not None else time.perf_counter() + LLM_BUDGET_S
    for start in range(0, len(rows), MODEL_CHUNK):
        chunk = rows[start:start + MODEL_CHUNK]
        items = [{"key": f"k{n}", "payee": w["txn"].payee, "amount": w["amount"], "memo": w["txn"].memo,
                  "candidates": {c: s for c, s in w["shares"].items() if s > 0}} for n, w in enumerate(chunk)]
        answer = None
        for _attempt in range(2):
            if time.perf_counter() + _ai_estimate() > deadline:
                break
            t0 = time.perf_counter()
            try:
                answer = default_generate_batch(items)
            except Exception:
                answer = None
            _AI_EST_S.append(time.perf_counter() - t0)
            del _AI_EST_S[:-10]
            if answer:
                break
        for item, w in zip(items, chunk):
            if answer is None and time.perf_counter() + _ai_estimate() > deadline:
                w["model_status"] = "budget"
            elif answer and item["key"] in answer:
                w["model_status"], w["model_pick"] = "ok", answer[item["key"]]
            else:
                w["model_status"] = "failed"


def categorize_batch(db: Connection, user_id: int, txns: list[CategorizeTxn], use_model: bool,
                     *, config: RuleConfig = DEFAULT_RULES, ai_limit_s: float | None = None) -> list[dict[str, Any]]:
    started = time.perf_counter()
    out: list[dict[str, Any] | None] = [None] * len(txns)
    parsed: list[tuple[int, CategorizeTxn, Any]] = []
    for i, txn in enumerate(txns):
        try:
            parsed.append((i, txn, _as_decimal(str(txn.amount))))
        except Exception:
            out[i] = _rejected(txn, "invalid_amount", "rejected")
    try:
        trace_model = model_tag()
    except EmbeddingModelUnavailable:
        trace_model = None
    with batch_span("rag.retrieve", count=len(txns), model=trace_model):
        with batch_span("embedder.embed", count=len(txns), model=trace_model):
            vectors = _query_vectors([(txn, amount) for _, txn, amount in parsed])

            work = []
            for (i, txn, amount), vec in zip(parsed, vectors):
                evidence = retrieve_evidence(db, user_id, txn.payee, amount, query_vector=vec) if vec is not None \
                    else retrieve_evidence(db, user_id, txn.payee, amount)
                same, opposite = split_direction(evidence, amount)
                shares, counts = neighbor_shares(same), _counts(same)
                rule = match_merchant(txn.payee, txn.memo, amount, cstore_default=config.cstore_default,
                                      fuel_threshold=config.fuel_threshold, cstore_force=config.cstore_force)
                exact_n = _exact_count(same, txn.payee)
                history = consistent_history(same, txn.payee) if config.history_first else None
                decisive = exact_n >= DECISIVE_EXACT_MIN and bool(shares) and max(shares.values()) >= DECISIVE_SHARE
                split = neighbors_split(shares, counts)
                work.append({"i": i, "txn": txn, "amount": amount, "evidence": evidence, "same": same,
                             "opposite": opposite, "shares": shares, "counts": counts, "rule": rule,
                             "exact": exact_n > 0, "decisive": decisive, "split": split, "history": history,
                             "wants_model": use_model and rule is None and split and len(shares) >= 2})
            model_rows = [w for w in work if w["wants_model"]]
            if model_rows:
                _run_model(model_rows, started + (LLM_BUDGET_S if ai_limit_s is None else ai_limit_s))
            for w in work:
                out[w["i"]] = _compose(user_id, w)
            return [row for row in out if row is not None]


def _compose(user_id: int, w: dict[str, Any]) -> dict[str, Any]:
    txn, shares, rule = w["txn"], w["shares"], w["rule"]
    top_k = [_masked_neighbor(row, user_id) for row in w["evidence"]]
    flags: list[str] = []
    category = _top(shares)
    confidence = _confidence(category, shares, w["exact"])
    past = evidence_text(shares)
    reason = f"Past rows, same direction: {past}." if past else ""
    rag_path = "vote_decisive" if w["decisive"] else "vote"

    if w["opposite"] and not w["same"]:
        flags.append("only_opposite_direction")
        reason = (f"Only past rows in the opposite direction ({evidence_text(neighbor_shares(w['opposite']))}); "
                  "not used.")
        category, confidence = None, 0.0
    elif w["opposite"]:
        flags.append("opposite_direction_ignored")
    if w["split"]:
        flags.append("neighbors_split")

    status_ = w.get("model_status")
    if status_ == "ok" and category is not None:
        pick = w["model_pick"]
        if pick != category and shares.get(pick, 0.0) >= shares[category] - MODEL_TIE_WINDOW:
            category = pick
            confidence = _confidence(category, shares, w["exact"])
        rag_path = "vote_model_tiebreak"
        reason += f" AI tie-break among close candidates: {category}."
    elif status_ in ("failed", "budget"):
        flags.append("model_unavailable" if status_ == "failed" else "model_time_budget")
        rag_path = "vote_model_fallback"

    history = w.get("history")
    if rule is not None and rule.kind == "hint" and history and not rule.fuel_memo and not rule.forced:
        # Consistent history beats the convenience-store / fuel-threshold defaults.
        category = history
        confidence = _confidence(category, shares, True)
        reason = f"Consistent past rows for this payee: {past}."
        if rule.category and rule.category != history:
            flags.append("rule_disagrees_with_history")
            reason += f" Default rule would say {rule.category}."
        flags = [f for f in flags if f != "neighbors_split"]
        rag_path = "history_first"
    elif rule is not None and rule.kind == "fixed":
        category = rule.category
        top_hist = _top(shares)
        disagree = bool(shares) and (top_hist != rule.category or shares.get(rule.category, 0.0) < TOP_SHARE_MIN)
        if disagree:
            flags.append("rule_disagrees_with_history")
            if top_hist != rule.category:
                reason = f"Fuel merchant rule: {rule.category}. Past rows: {past}; the {top_hist} rows may be mis-filed."
            else:
                reason = f"Fuel merchant rule: {rule.category}. Past rows mostly agree: {past}."
            confidence = 0.6
        elif shares:
            reason = f"Fuel merchant rule: {rule.category}. Past rows agree: {past}."
            confidence = round(min(RULE_AGREE_CAP, 0.8 + 0.17 * shares.get(rule.category, 0.0)), 3)
        else:
            reason = f"Fuel merchant rule: {rule.category}. No similar past rows."
            confidence = 0.8
        rag_path = "rule"
    elif rule is not None:
        flags.append("convenience_store_fuel_seller")
        label = f"{rule.label[0].upper()}{rule.label[1:]}"
        if rule.category is not None:
            category = rule.category
            confidence = 0.5 if rule.fuel_memo else 0.45
            reason = f"{label}: {rule.category}." + (f" Past rows: {past}." if past else "")
        else:  # this ledger does not default c-stores; keep the neighbor vote, flagged
            confidence = min(confidence, NEEDS_REVIEW_BELOW - 0.01)
            reason = f"{label}; no default on this ledger." + (f" Past rows: {past}." if past else "")
        rag_path = "vote_rule_hint"

    if not reason:
        reason = "No similar past rows."
        flags.append("no_evidence")
    citations = [row.get("id") for row in w["same"] if category and row.get("category") == category][:3]
    needs_review = category is None or confidence < NEEDS_REVIEW_BELOW or bool(
        [f for f in flags if f != "opposite_direction_ignored"])
    return {
        "id": txn.id,
        "suggested_category": category,
        "confidence": confidence,
        "top_k": top_k,
        "needs_review": needs_review,
        "review_flags": flags,
        "reason": clean_reason(reason, [row.get("id") for row in w["evidence"]]),
        "rag_path": rag_path,
        "rule": None if rule is None else {"kind": rule.kind, "category": rule.category},
        "citation_ids": [citation_ref(user_id, c) for c in citations],
    }


@router.post("/categorize")
def post_categorize(
    payload: list[CategorizeTxn],
    use_model: bool = True,
    fast: bool = False,
    ai_limit_s: float | None = None,
    account_id: int | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """fast=true: neighbors + rules only (no AI). ai_limit_s: interactive AI limit
    (default 3 s); account_id picks that ledger's rule settings.

    Batch category suggestions for incoming transactions. Read-only: never writes
    ledger rows, splits or rules (use /confirm for that). Model prompts and the
    returned neighbors go through egress_mask (digit runs scrubbed, amounts banded)."""
    if len(payload) > CATEGORIZE_MAX_BATCH:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"at most {CATEGORIZE_MAX_BATCH} transactions per call")
    started = time.perf_counter()
    config = config_for_user(db, current_user["id"], account_id)
    results = categorize_batch(db, current_user["id"], payload, use_model and not fast, config=config,
                               ai_limit_s=ai_limit_s)
    db.rollback()  # belt and braces: nothing from this request is ever committed
    append_rag_log(
        {
            "event": "http",
            "path": "/api/rag/categorize",
            "count": len(payload),
            "needs_review": sum(1 for row in results if row["needs_review"]),
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "ok": True,
        }
    )
    return {"results": results, "wrote": False, "retrieval": retrieval_info()}


class ConfirmIn(BaseModel):
    entry_id: int
    category: str
    mint_rule: bool = True


@router.post("/suggest")
def post_suggest(
    payload: SuggestIn,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    started = time.perf_counter()
    result: dict[str, Any] | None = None
    error: str | None = None
    try:
        amount = _as_decimal(payload.amount)
        rag_result: dict[str, Any] | None = None
        try:
            evidence = retrieve_evidence(db, current_user["id"], payload.payee, amount)
            rag_result = suggest_category(
                evidence, payload.payee, amount, generate=default_generate
            )
        except RagUnavailable:
            rag_result = None
        if rag_result is not None and rag_result.get("category"):
            rag_result["suggestion"] = rag_result["category"]
            rag_result["why"] = f"RAG {rag_result.get('rag_path')}: {rag_result.get('reason')}"
            rag_result["retrieval"] = retrieval_info()
            result = rag_result
            return result
        result = deterministic_category_suggestion(
            db,
            current_user["id"],
            payload.account_id,
            payload.payee,
            amount,
        )
        result["retrieval"] = retrieval_info()
        return result
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        append_rag_log(
            {
                "event": "http",
                "path": "/api/rag/suggest",
                "payee": payload.payee,
                "amount": payload.amount,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "ok": bool(result and result.get("ok")),
                "category": (result or {}).get("category"),
                "model_available": (result or {}).get("model_available"),
                "rag_path": (result or {}).get("rag_path"),
                "error": error,
            }
        )


@router.post("/suggest-month")
def post_suggest_month(
    payload: SuggestMonthIn,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    started = time.perf_counter()
    result: dict[str, Any] | None = None
    error: str | None = None
    try:
        result = suggest_month_for_account(
            db,
            current_user["id"],
            payload.account_id,
            payload.month,
            generate=default_generate_month,
        )
        return result
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        plan = (result or {}).get("plan") or []
        append_rag_log(
            {
                "event": "http",
                "path": "/api/rag/suggest-month",
                "account_id": payload.account_id,
                "month": payload.month,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "ok": bool(result and result.get("ok")),
                "model_available": (result or {}).get("model_available"),
                "plan_categories": [row.get("category") for row in plan],
                "error": error,
            }
        )


@router.post("/confirm")
def post_confirm(
    payload: ConfirmIn,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return confirm_suggestion(
        db,
        current_user["id"],
        payload.entry_id,
        payload.category,
        mint_rule=payload.mint_rule,
    )


@router.get("/status")
def get_rag_status(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Which embedding provider/model/index retrieval is really using."""
    return retrieval_info()


@router.post("/reindex")
def post_reindex(
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """(Re)embed this user's categorized rows with the active model. Rows embedded
    by another model (e.g. legacy hash-v0) are replaced so they are never mixed."""
    count = backfill_user_embeddings(db, current_user["id"])
    return {"reindexed": count, **retrieval_info()}
