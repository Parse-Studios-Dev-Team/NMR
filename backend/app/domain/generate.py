"""Local instruct generate for category and month RAG.

Ollama stays on this computer: loopback, or Docker's host.docker.internal.
Any other host is refused before a request is sent.

Never computes available/projected/RTA. None means the caller should degrade.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from urllib.parse import urlparse

import httpx

from app.auth.personal_deployment import personal_deployment
from app.domain.egress_mask import ai_amount, count_band, scrub_text
from app.domain.rag_log import append_rag_log, preview_text
from app.domain.tracing import ai_span, reported_model

DEFAULT_MODEL = "qwen3:14b"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
JSON_RE = re.compile(r"\{.*\}", re.DOTALL)

SYSTEM = """You categorize one bank ledger row from cited evidence only.

Return JSON only:
{"category": string, "reason": string, "citation_ids": [int, ...]}

Rules:
- citation_ids must be a subset of the evidence ids.
- category must be a category that appears in the evidence. Never invent a category.
- You may cite envelope remaining evidence (kind=remaining) by id.
- reason is one short sentence about the cited rows.
- Never compute, mention, or answer available, projected, or ready to assign.
- Never invent transactions. If evidence is empty, return {"category":"","reason":"","citation_ids":[]}.
"""

MONTH_SYSTEM = """You suggest next month's envelope assignments from cited evidence only.

Return JSON only:
{"reason": string, "plan": [{"category": string, "assigned": string, "citation_ids": [int, ...]}]}

Rules:
- citation_ids must be a subset of the evidence citation tokens. Never echo a database id.
- assigned must copy a new_assigned_band from the cited evidence. Never invent totals or exact cents.
- Prefer the latest band per category when history shows a mid-month revision (for example Groceries 500-1000 then 1000-5000).
- When evidence is current envelopes (kind=envelope), copy those assigned bands.
- Never compute, mention, or answer available, projected, ready to assign, or any balance.
- If evidence is empty, return {"reason":"","plan":[]}.
"""

MONTH_SYSTEM_PERSONAL = """You suggest next month's envelope assignments from cited evidence only.

Return JSON only:
{"reason": string, "plan": [{"category": string, "assigned": string, "citation_ids": [int, ...]}]}

Rules:
- citation_ids must be a subset of the evidence citation tokens. Never echo a database id.
- assigned must copy a new_assigned_band from the cited evidence, including the cents. Never invent totals.
- Prefer the latest assignment per category when history shows a mid-month revision.
- When evidence is current envelopes (kind=envelope), copy those assigned cents.
- Never compute, mention, or answer available, projected, ready to assign, or any balance.
- If evidence is empty, return {"reason":"","plan":[]}.
"""


def build_messages(evidence: list[dict[str, Any]], payee: str, amount: Decimal) -> list[dict[str, str]]:
    lines = [
        f"New row: payee={scrub_text(payee)!r} amount_band={ai_amount(amount)}.",
        "Evidence (already categorized, user-scoped):",
    ]
    for row in evidence:
        if row.get("kind") == "remaining":
            lines.append(
                f"- id={row['id']} kind=remaining category={row.get('category')} remaining_band={ai_amount(row.get('remaining'))}"
            )
            continue
        lines.append(
            f"- id={row['id']} payee={scrub_text(row.get('payee'))!r} amount_band={ai_amount(row.get('amount'))} category={row.get('category')}"
        )
    lines.append(
        "Suggest a category using only those citation ids. Never invent a category. "
        "Never answer available or projected."
    )
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def _one_decimal(value: object) -> str:
    """Scores leave as one decimal place. Anything that is not a number stays unknown."""
    try:
        number = Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return "unknown"
    return str(number)


def build_month_messages(evidence: list[dict[str, Any]], target_month: str) -> list[dict[str, str]]:
    lines = [
        f"Target month: {scrub_text(target_month)}.",
        f"Evidence rows: row_count={count_band(len(evidence))}.",
        "Evidence (assignment history or current envelopes, user-scoped):",
    ]
    for row in evidence:
        score = row.get("score")
        score_part = "" if score in (None, "") else f" score={_one_decimal(score)}"
        lines.append(
            f"- kind={scrub_text(row.get('kind'))} category={scrub_text(row.get('category'))} "
            f"previous_assigned_band={ai_amount(row.get('previous_assigned'))} "
            f"new_assigned_band={ai_amount(row.get('new_assigned'))} "
            f"month={scrub_text(row.get('month'))}{score_part}"
        )
    lines.append(
        "Suggest a plan using only those citation ids. Never invent totals. "
        "Never answer available, projected, or ready to assign."
    )
    return [
        {"role": "system", "content": MONTH_SYSTEM_PERSONAL if personal_deployment() else MONTH_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def parse_generated(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    cleaned = THINK_RE.sub("", raw).strip()
    match = JSON_RE.search(cleaned)
    if match is None:
        return None
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    category = str(payload.get("category") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    raw_ids = payload.get("citation_ids") or []
    if not category or not reason:
        return None
    try:
        citation_ids = [int(item) for item in raw_ids]
    except (TypeError, ValueError):
        return None
    return {"category": category, "reason": reason, "citation_ids": citation_ids}


def parse_generated_month(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    cleaned = THINK_RE.sub("", raw).strip()
    match = JSON_RE.search(cleaned)
    if match is None:
        return None
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    reason = str(payload.get("reason") or "").strip()
    raw_plan = payload.get("plan")
    if not reason or not isinstance(raw_plan, list) or not raw_plan:
        return None
    plan: list[dict[str, Any]] = []
    for item in raw_plan:
        if not isinstance(item, dict):
            return None
        category = str(item.get("category") or "").strip()
        assigned_raw = str(item.get("assigned") or "").strip()
        raw_ids = item.get("citation_ids") or []
        if not category or not assigned_raw:
            return None
        try:
            assigned = Decimal(assigned_raw).quantize(Decimal("0.01"))
            citation_ids = [int(value) for value in raw_ids]
        except (TypeError, ValueError, InvalidOperation):
            return None
        if not citation_ids:
            return None
        plan.append(
            {
                "category": category,
                "assigned": str(assigned),
                "citation_ids": citation_ids,
            }
        )
    return {"reason": reason, "plan": plan}


class OllamaHostRefused(RuntimeError):
    """NMR_OLLAMA_URL is not this computer. Nothing is sent."""


# Docker Desktop publishes the host under this name and no other.
_DOCKER_HOST_ALIAS = "host.docker.internal"


def _local_ollama_host(host: str) -> bool:
    """Loopback, or the single Docker alias for the machine running the container."""
    value = host.strip().lower().rstrip(".")
    if value in {"localhost", _DOCKER_HOST_ALIAS}:
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def ollama_url() -> str:
    """Configured Ollama base URL. Refuses any host that is not this computer."""
    raw = (os.environ.get("NMR_OLLAMA_URL") or DEFAULT_OLLAMA_URL).strip()
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or not _local_ollama_host(host)
    ):
        raise OllamaHostRefused(
            "NMR_OLLAMA_URL must be loopback or host.docker.internal"
        )
    return raw.rstrip("/")


def ollama_model() -> str:
    return os.environ.get("NMR_RAG_MODEL") or DEFAULT_MODEL


RETRY_DELAYS_S = (5.0, 15.0)  # 3 tries total; with warm calls stays near 60s worst case
WARM_TIMEOUT_S = 20.0
WARM_KEEP_ALIVE = "24h"


def _retry_delays() -> tuple[float, ...]:
    raw = os.environ.get("NMR_RAG_RETRY_DELAYS")
    if raw is None:
        return RETRY_DELAYS_S
    try:
        return tuple(float(x) for x in raw.split(",") if x.strip())
    except ValueError:
        return RETRY_DELAYS_S


def _is_retryable(error: str | None, status: int | None, content: str | None) -> bool:
    """Connection errors, timeouts, 5xx / 404 (model not loaded / not found) are retryable."""
    if error in {"ConnectError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout",
                 "TimeoutException", "RemoteProtocolError", "ReadError", "NetworkError"}:
        return True
    if status is not None and (status >= 500 or status == 404):
        return True
    return False


def _usage_count(body: dict[str, Any], *keys: str) -> int | None:
    """Integer token counts only. Anything else (text, money, ids) is ignored."""
    for key in keys:
        value = body.get(key)
        if type(value) is int and value >= 0:
            return value
    return None


def warm_model() -> bool:
    """Ask Ollama to load the model (1 token) and keep it resident. Best effort."""
    started = time.perf_counter()
    ok = False
    error: str | None = None
    with ai_span("llm.warm", model=ollama_model()) as span:
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        reported: str | None = None
        try:
            response = httpx.post(
                f"{ollama_url()}/api/generate",
                json={"model": ollama_model(), "prompt": "ok", "stream": False,
                      "keep_alive": WARM_KEEP_ALIVE, "options": {"num_predict": 1}},
                timeout=WARM_TIMEOUT_S,
            )
            response.raise_for_status()
            body = response.json()
            if isinstance(body, dict):
                prompt_tokens = _usage_count(body, "prompt_eval_count", "prompt_tokens")
                completion_tokens = _usage_count(body, "eval_count", "completion_tokens")
                reported = _response_model(body)
            ok = True
        except (httpx.HTTPError, ValueError, TypeError, OllamaHostRefused) as exc:
            error = type(exc).__name__
        span.note_model(reported_model(reported, ollama_model(), "ok"))
        span.observe(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            input={"messages": [{"role": "user", "content": "ok"}], "item_count": 1},
            output={"memo": "masked"},
        )
        if error:
            span.finish_error(error)
    append_rag_log({"event": "warm", "model": ollama_model(), "ok": ok, "error": error,
                    "duration_ms": int((time.perf_counter() - started) * 1000)})
    return ok


def _response_model(body: Any) -> str | None:
    if isinstance(body, dict) and isinstance(body.get("model"), str):
        return str(body["model"])
    return None


def _post_ollama_once(
    messages: list[dict[str, str]], num_predict: int
) -> tuple[str | None, str | None, int | None, int | None, int | None, str | None]:
    content: str | None = None
    error: str | None = None
    status: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reported: str | None = None
    try:
        response = httpx.post(
            f"{ollama_url()}/api/chat",
            json={
                "model": ollama_model(),
                "messages": messages,
                "stream": False,
                "format": "json",
                "think": False,
                "keep_alive": WARM_KEEP_ALIVE,
                "options": {"temperature": 0, "num_predict": num_predict},
            },
            timeout=90.0,
        )
        status = response.status_code
        response.raise_for_status()
        body = response.json()
        reply = body.get("message") or {}
        raw = reply.get("content")
        content = str(raw) if raw else None
        if isinstance(body, dict):
            prompt_tokens = _usage_count(body, "prompt_eval_count", "prompt_tokens")
            completion_tokens = _usage_count(body, "eval_count", "completion_tokens")
            reported = _response_model(body)
    except (httpx.HTTPError, ValueError, TypeError, OllamaHostRefused) as exc:
        error = type(exc).__name__
    return content, error, status, prompt_tokens, completion_tokens, reported


def post_ollama(
    messages: list[dict[str, str]],
    num_predict: int = 256,
    *,
    extra: dict[str, Any] | None = None,
) -> str | None:
    """Bounded retry: on a retryable failure, warm the model, back off, retry.
    After the last try returns None so mandatory-RAG callers still raise RagUnavailable."""
    started = time.perf_counter()
    user_preview = ""
    for message in messages:
        if message.get("role") == "user":
            user_preview = preview_text(message.get("content"))
            break
    delays = _retry_delays()
    attempts = 0
    errors: list[str] = []
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reported: str | None = None
    with ai_span("llm.generate", model=ollama_model()) as span:
        while True:
            attempts += 1
            content, error, status, prompt_tokens, completion_tokens, reported = _post_ollama_once(
                messages, num_predict
            )
            if error is None or not _is_retryable(error, status, content) or attempts > len(delays):
                break
            errors.append(error)
            warm_model()
            time.sleep(delays[attempts - 1])
        corpus = "\n".join(str(message.get("content") or "") for message in messages)
        span.note_model(reported_model(reported, ollama_model(), corpus))
        traced_input: dict[str, Any] = {"messages": messages, "item_count": len(messages)}
        amount = (extra or {}).get("amount")
        if amount is not None:
            traced_input["amount"] = amount
        span.observe(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            input=traced_input,
            output={
                "memo": "masked",
                "category": "masked",
                "messages": [{"role": "assistant", "content": content or ""}],
            },
        )
        if error:
            span.finish_error(error)
    context = extra or {}
    append_rag_log(
        {
            "event": "generate",
            "kind": context.get("kind"),
            "model": ollama_model(),
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "ok": error is None and bool(content),
            "error": error,
            "http_status": status,
            "attempts": attempts,
            "retried_errors": errors or None,
            "num_predict": num_predict,
            "payee": context.get("payee"),
            "amount": context.get("amount"),
            "month": context.get("month"),
            "evidence_ids": context.get("evidence_ids"),
            "prompt_preview": user_preview,
            "raw_preview": preview_text(content),
        }
    )
    return content


def default_generate(
    *,
    evidence: list[dict[str, Any]],
    payee: str,
    amount: Decimal,
    **_kwargs: Any,
) -> dict[str, Any] | None:
    if os.environ.get("NMR_RAG_GENERATE") == "off":
        return None
    if not evidence:
        return None
    raw = post_ollama(
        build_messages(evidence, payee, amount),
        extra={
            "kind": "category",
            "payee": payee,
            "amount": str(amount),
            "evidence_ids": [row.get("id") for row in evidence],
        },
    )
    return parse_generated(raw)


def default_generate_month(
    *,
    evidence: list[dict[str, Any]],
    target_month: str = "",
    **_kwargs: Any,
) -> dict[str, Any] | None:
    if os.environ.get("NMR_RAG_GENERATE") == "off":
        return None
    if not evidence:
        return None
    raw = post_ollama(
        build_month_messages(evidence, target_month),
        num_predict=512,
        extra={
            "kind": "month",
            "month": target_month,
            "evidence_ids": [row.get("id") for row in evidence],
        },
    )
    return parse_generated_month(raw)


BATCH_SYSTEM = """You break ties when categorizing bank ledger rows.
Each row lists its payee, amount band and the candidate categories with the share
of similar past rows (same money direction) that used each one.
Pick exactly one candidate per row. Never invent a category. Reply with JSON only:
{"results": [{"key": "<key>", "category": "<one of that row's candidates>"}]}"""

BATCH_SYSTEM_PERSONAL = """You break ties when categorizing bank ledger rows.
Each row lists its payee, exact amount and the candidate categories with the share
of similar past rows (same money direction) that used each one.
Pick exactly one candidate per row. Never invent a category. Reply with JSON only:
{"results": [{"key": "<key>", "category": "<one of that row's candidates>"}]}"""


def build_batch_messages(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    """items: {key, payee, amount, memo, candidates: {category: share}}. No ids.
    Payee and memo are scrubbed. Customer deployments band the amount; personal
    NMR sends exact cents."""
    lines = ["Rows:"]
    for item in items:
        cands = ", ".join(f"{cat} {round(share * 100)}%" for cat, share in
                          sorted(item["candidates"].items(), key=lambda kv: -kv[1]))
        memo = scrub_text(item.get("memo") or "")
        memo_part = f" memo={memo[:80]!r}" if memo else ""
        lines.append(f"- key={item['key']} payee={scrub_text(item['payee'])!r} "
                     f"amount_band={ai_amount(item['amount'])}{memo_part} candidates: {cands}")
    system = BATCH_SYSTEM_PERSONAL if personal_deployment() else BATCH_SYSTEM
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines)}]


def parse_batch(raw: str | None, items: list[dict[str, Any]]) -> dict[str, str] | None:
    """key -> category, only for answers that name one of that row's candidates.
    None when the reply is not usable JSON at all."""
    if not raw:
        return None
    cleaned = THINK_RE.sub("", raw).strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        match = JSON_RE.search(cleaned)
        if match is None:
            return None
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return None
    allowed = {item["key"]: set(item["candidates"]) for item in items}
    out: dict[str, str] = {}
    for entry in results:
        if not isinstance(entry, dict):
            continue
        key, category = str(entry.get("key") or ""), str(entry.get("category") or "").strip()
        if key in allowed and category in allowed[key]:
            out[key] = category
    return out


def default_generate_batch(items: list[dict[str, Any]]) -> dict[str, str] | None:
    """One local-model call for many rows. None when generation is off or the
    reply cannot be parsed."""
    if os.environ.get("NMR_RAG_GENERATE") == "off" or not items:
        return None
    raw = post_ollama(build_batch_messages(items), num_predict=24 * len(items) + 32,
                      extra={"kind": "category_batch", "evidence_ids": None})
    return parse_batch(raw, items)
