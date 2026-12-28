"""Embeddings for category retrieval (NMR-291, real-vector rewrite).

Providers sit behind one interface (``embed_texts``) and are picked with
``NMR_EMBEDDING_PROVIDER``:

* ``remote``    - POST to our own self-hosted embedding service (TEI-compatible
                  ``/embed``) at ``NMR_EMBEDDING_URL``. Target design: the service
                  runs on our own droplet, never an outside AI provider. Hosts of
                  outside AI/inference APIs are refused outright.
* ``local-dev`` - sentence-transformers all-MiniLM-L6-v2 loaded from
                  ``NMR_EMBEDDING_MODEL_DIR`` (local files only). Dev/tests on
                  synthetic data only; refused when ENVIRONMENT=production.
* ``hash``      - legacy SHA-256 bag-of-tokens. NOT semantic; kept as a labelled
                  offline fallback so suggestions degrade instead of 500.
* ``ollama``    - POST to local Ollama ``/api/embed`` (default model
                  ``nomic-embed-text``). No model download. Outside AI hosts
                  are refused.
* ``off``       - no embeddings; retrieval falls back to lexical SQL.

Default (unset): ``remote`` if NMR_EMBEDDING_URL is set, else ``hash``.
Every stored vector carries its provider's ``model_tag`` so vectors from
different models are never compared.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Sequence
from urllib.parse import urlparse

import httpx
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.egress_mask import ai_amount, scrub_text
from app.domain.generate import OllamaHostRefused, ollama_url
from app.domain.ledger import _as_decimal
from app.domain.tracing import ai_span, batch_span, reported_model

EMBEDDING_DIM = 384
MODEL_NAME = "all-MiniLM-L6-v2"
MINILM_TAG = "minilm-l6-v2"
HASH_TAG = "hash-v0"
PROVIDERS = ("remote", "local-dev", "hash", "ollama", "off")
OLLAMA_EMBED_MODEL = "nomic-embed-text"

# Outside AI / inference providers. Client data must never be sent there.
FORBIDDEN_REMOTE_HOSTS = (
    "do-ai.run",
    "digitalocean.com",
    "openai.com",
    "x.ai",
    "anthropic.com",
    "googleapis.com",
    "cohere.ai",
    "cohere.com",
    "voyageai.com",
    "huggingface.co",
    "hf.space",
    "together.xyz",
    "mistral.ai",
)


class EmbeddingModelUnavailable(RuntimeError):
    """The configured provider cannot embed right now. Callers must degrade, not 500."""


class EmbeddingProviderRefused(EmbeddingModelUnavailable):
    """Config would break the privacy rule (outside AI host, local model in prod)."""


def provider_name() -> str:
    raw = (os.environ.get("NMR_EMBEDDING_PROVIDER") or os.environ.get("NMR_EMBEDDING_BACKEND") or "").strip().lower()
    if not raw:
        return "remote" if (os.environ.get("NMR_EMBEDDING_URL") or "").strip() else "hash"
    if raw not in PROVIDERS:
        raise EmbeddingProviderRefused(f"NMR_EMBEDDING_PROVIDER must be one of {PROVIDERS}, not {raw!r}")
    return raw


def model_tag() -> str:
    """Tag stored next to each vector. remote and local-dev serve the same MiniLM."""
    name = provider_name()
    if name == "hash":
        return HASH_TAG
    if name == "ollama":
        return ollama_embed_model()
    if name in ("remote", "local-dev"):
        return (os.environ.get("NMR_EMBEDDING_MODEL_TAG") or MINILM_TAG).strip()
    raise EmbeddingModelUnavailable("embedding backend disabled")


def ollama_embed_model() -> str:
    raw = (os.environ.get("NMR_OLLAMA_EMBED_MODEL") or OLLAMA_EMBED_MODEL).strip()
    return raw or OLLAMA_EMBED_MODEL


def is_semantic() -> bool:
    try:
        return model_tag() != HASH_TAG
    except EmbeddingModelUnavailable:
        return False


def model_dir() -> Path:
    env = os.environ.get("NMR_EMBEDDING_MODEL_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / ".models" / MODEL_NAME


def build_embedding_text(payee: str | None, amount: object, memo: str | None = None) -> str:
    # Embedding text may go to a remote embedder: digit runs scrubbed. Customer
    # deployments band the amount. Personal NMR sends unsigned exact cents.
    parts = [scrub_text((payee or "").strip()), ai_amount(abs(_as_decimal(amount)))]  # unsigned as before
    if memo:
        parts.append(scrub_text(str(memo).strip()))
    return " | ".join(parts)


def _normalize(vec: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(float(item) * float(item) for item in vec)) or 1.0
    return [float(item) / norm for item in vec]


def _hash_embed(text_value: str) -> list[float]:
    vec = [0.0] * EMBEDDING_DIM
    tokens = [token for token in re.split(r"[^a-z0-9]+", text_value.lower()) if token] or ["empty"]
    for token in tokens:
        raw = hashlib.sha256(token.encode()).digest()
        while len(raw) < EMBEDDING_DIM:
            raw += hashlib.sha256(raw).digest()
        for index in range(EMBEDDING_DIM):
            vec[index] += (raw[index] / 127.5) - 1.0
    return _normalize(vec)


@lru_cache(maxsize=2)
def _local_model(path: str):
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:  # pragma: no cover - depends on env
        raise EmbeddingModelUnavailable("sentence-transformers not installed") from exc
    if not Path(path).is_dir():
        raise EmbeddingModelUnavailable(f"model dir missing: {path}")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    return SentenceTransformer(path, device="cpu", local_files_only=True)


def _local_dev_embed(texts: Sequence[str]) -> list[list[float]]:
    if (os.environ.get("ENVIRONMENT") or "").strip().lower() == "production":
        raise EmbeddingProviderRefused("local-dev embeddings are for dev/tests on synthetic data only")
    model = _local_model(str(model_dir()))
    vectors = model.encode(list(texts), normalize_embeddings=True, batch_size=64, show_progress_bar=False)
    return [[float(x) for x in row] for row in vectors]


def check_remote_url(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise EmbeddingProviderRefused("NMR_EMBEDDING_URL must be an http(s) URL to our own embedding service")
    if any(host == bad or host.endswith("." + bad) for bad in FORBIDDEN_REMOTE_HOSTS):
        raise EmbeddingProviderRefused(f"{host} is an outside AI provider; client data may not go there")
    return url.rstrip("/")


def _remote_embed(texts: Sequence[str]) -> list[list[float]]:
    base = check_remote_url((os.environ.get("NMR_EMBEDDING_URL") or "").strip())
    body = json.dumps({"inputs": list(texts), "normalize": True}).encode()
    request = urllib.request.Request(base + "/embed", data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    token = (os.environ.get("NMR_EMBEDDING_TOKEN") or "").strip()
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    timeout = float(os.environ.get("NMR_EMBEDDING_TIMEOUT_S") or 5)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - checked above
            payload = json.loads(response.read())
    except Exception as exc:  # network, HTTP, JSON
        raise EmbeddingModelUnavailable(f"remote embedding service unavailable: {type(exc).__name__}") from exc
    if isinstance(payload, dict):
        payload = payload.get("embeddings") or payload.get("data") or []
    if len(payload) != len(texts):
        raise EmbeddingModelUnavailable("remote embedding service returned wrong count")
    return [_normalize(row) for row in payload]


def embed_available() -> bool:
    try:
        embed_texts(["ok"])
    except EmbeddingModelUnavailable:
        return False
    return True


def _trace_model() -> str | None:
    try:
        return model_tag()
    except EmbeddingModelUnavailable:
        return None


def _ollama_embed(texts: Sequence[str]) -> tuple[list[list[float]], int | None, str | None]:
    """One local Ollama embed call. Does not pull or download a model."""
    try:
        base = check_remote_url(ollama_url())
    except OllamaHostRefused as exc:
        raise EmbeddingModelUnavailable("ollama host is not this computer") from exc
    model = ollama_embed_model()
    timeout = float(os.environ.get("NMR_EMBEDDING_TIMEOUT_S") or 30)
    try:
        response = httpx.post(
            f"{base}/api/embed",
            json={"model": model, "input": list(texts)},
            timeout=timeout,
        )
        response.raise_for_status()
        body = response.json()
    except Exception as exc:
        raise EmbeddingModelUnavailable(f"ollama embedding unavailable: {type(exc).__name__}") from exc
    if not isinstance(body, dict):
        raise EmbeddingModelUnavailable("ollama embedding service returned wrong count")
    vectors = body.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise EmbeddingModelUnavailable("ollama embedding service returned wrong count")
    prompt_tokens = body.get("prompt_eval_count")
    if type(prompt_tokens) is not int or prompt_tokens < 0:
        prompt_tokens = None
    reported = body.get("model") if isinstance(body.get("model"), str) else None
    return [_normalize(row) for row in vectors], prompt_tokens, reported


def embed_texts(texts: Sequence[str]) -> list[list[float]]:
    name = provider_name()
    if name == "off":
        raise EmbeddingModelUnavailable("embedding backend disabled")
    if not texts:
        return []
    with ai_span("embedder.embed", model=_trace_model()) as span:
        span.observe(
            chunk_count=len(texts),
            input={"item_count": len(texts)},
            output={"item_count": len(texts)},
        )
        if name == "hash":
            return [_hash_embed(item) for item in texts]
        if name == "local-dev":
            return _local_dev_embed(texts)
        if name == "ollama":
            vectors, prompt_tokens, reported = _ollama_embed(texts)
            span.note_model(reported_model(reported, ollama_embed_model(), "\n".join(texts)))
            if prompt_tokens is not None:
                span.observe(prompt_tokens=prompt_tokens)
            return vectors
        return _remote_embed(texts)


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    return float(sum(a * b for a, b in zip(left, right, strict=False)))


def _as_vector_literal(values: Sequence[float]) -> str:
    return "{" + ",".join(f"{item:.8f}" for item in values) + "}"


def upsert_entry_embedding(db: Connection, entry_id: int) -> None:
    row = db.execute(
        text(
            """
            SELECT payee, amount, memo
            FROM ledger_entries
            WHERE id = :entry_id
              AND EXISTS (SELECT 1 FROM ledger_splits WHERE entry_id = ledger_entries.id)
            """
        ),
        {"entry_id": entry_id},
    ).mappings().fetchone()
    if row is None:
        db.execute(text("DELETE FROM ledger_embeddings WHERE entry_id = :entry_id"), {"entry_id": entry_id})
        return
    try:
        tag = model_tag()
        vector = embed_texts([build_embedding_text(row["payee"], row["amount"], row["memo"])])[0]
    except EmbeddingModelUnavailable:
        return
    db.execute(
        text(
            """
            INSERT INTO ledger_embeddings (entry_id, embedding, model)
            VALUES (:entry_id, CAST(:embedding AS double precision[]), :model)
            ON CONFLICT (entry_id) DO UPDATE SET
                embedding = EXCLUDED.embedding,
                model = EXCLUDED.model,
                updated_at = now()
            """
        ),
        {"entry_id": entry_id, "embedding": _as_vector_literal(vector), "model": tag},
    )


def backfill_user_embeddings(db: Connection, user_id: int) -> int:
    """Embed rows with no vector, or a vector from a different model (re-index)."""
    try:
        tag = model_tag()
    except EmbeddingModelUnavailable:
        return 0
    rows = db.execute(
        text(
            """
            SELECT DISTINCT e.id
            FROM ledger_entries e
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id AND ua.user_id = :user_id
            INNER JOIN ledger_splits s ON s.entry_id = e.id
            LEFT JOIN ledger_embeddings emb ON emb.entry_id = e.id
            WHERE emb.entry_id IS NULL OR emb.model IS DISTINCT FROM :model
            """
        ),
        {"user_id": user_id, "model": tag},
    ).fetchall()
    if not rows:
        return 0
    with batch_span("embedder.embed", count=len(rows), model=tag):
        for row in rows:
            upsert_entry_embedding(db, int(row[0]))
    return len(rows)
