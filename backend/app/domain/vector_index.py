"""Per-user vector index for ledger retrieval.

Postgres here is the stock ``postgres:15`` image (no pgvector) and we may not
change containers, so vectors stay in ``ledger_embeddings`` (double precision[])
and are searched with an in-process FAISS inner-product index (vectors are
L2-normalised, so inner product == cosine). The index is built once per
(user, model tag) and rebuilt only when that user's embeddings change
(row count / max(updated_at) fingerprint), so a suggestion is a top-k search,
not a Python scan over every row. numpy is the fallback if faiss is missing.

pgvector upgrade path: ``ALTER TABLE ... embedding vector(384)`` + an HNSW index
and ``ORDER BY embedding <=> :q LIMIT :k`` replaces ``search`` one-for-one.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection

try:  # pragma: no cover - import guard
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]
import os
import sys

faiss = None
_FAISS_TRIED = False


def _faiss():
    """FAISS, unless NMR_VECTOR_INDEX=numpy. On macOS with the in-process
    local-dev torch model, two OpenMP runtimes segfault together, so the Mac
    dev path defaults to the numpy index (same exact results, same API)."""
    global faiss, _FAISS_TRIED
    choice = (os.environ.get("NMR_VECTOR_INDEX") or "").strip().lower()
    if choice == "numpy":
        return None
    if not choice and sys.platform == "darwin" and (os.environ.get("NMR_EMBEDDING_PROVIDER") or "") == "local-dev":
        return None
    if not _FAISS_TRIED:
        _FAISS_TRIED = True
        try:  # pragma: no cover
            import faiss as _f  # type: ignore[import-not-found]

            _f.omp_set_num_threads(1)
            faiss = _f
        except ImportError:  # pragma: no cover
            faiss = None
    return faiss


@dataclass
class _Index:
    fingerprint: tuple[Any, ...]
    ids: list[int]
    matrix: Any
    faiss_index: Any


_CACHE: dict[tuple[int, str], _Index] = {}
_LOCK = threading.Lock()


def backend_name() -> str:
    if _faiss() is not None and np is not None:
        return "faiss-flat-ip"
    if np is not None:
        return "numpy"
    return "python"


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _fingerprint(db: Connection, user_id: int, tag: str) -> tuple[Any, ...]:
    row = db.execute(
        text(
            """
            SELECT COUNT(*) AS n, MAX(emb.updated_at) AS latest, MAX(emb.entry_id) AS top
            FROM ledger_embeddings emb
            INNER JOIN ledger_entries e ON e.id = emb.entry_id
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id AND ua.user_id = :user_id
            WHERE emb.model = :model
            """
        ),
        {"user_id": user_id, "model": tag},
    ).mappings().one()
    return (int(row["n"]), str(row["latest"]), row["top"])


def _build(db: Connection, user_id: int, tag: str, fingerprint: tuple[Any, ...]) -> _Index:
    rows = db.execute(
        text(
            """
            SELECT emb.entry_id, emb.embedding
            FROM ledger_embeddings emb
            INNER JOIN ledger_entries e ON e.id = emb.entry_id
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id AND ua.user_id = :user_id
            WHERE emb.model = :model
            ORDER BY emb.entry_id
            """
        ),
        {"user_id": user_id, "model": tag},
    ).fetchall()
    ids = [int(r[0]) for r in rows]
    vectors = [[float(x) for x in (r[1] or [])] for r in rows]
    return build_index(ids, vectors, fingerprint)


def build_index(ids: Sequence[int], vectors: Sequence[Sequence[float]], fingerprint: tuple[Any, ...] = ()) -> _Index:
    ids = list(ids)
    if np is None:
        return _Index(fingerprint, ids, [list(v) for v in vectors], None)
    dim = len(vectors[0]) if vectors else 0
    matrix = np.asarray(vectors, dtype="float32").reshape(len(ids), dim) if ids else np.zeros((0, 0), "float32")
    index = None
    lib = _faiss()
    if lib is not None and ids:
        index = lib.IndexFlatIP(dim)
        index.add(matrix)
    return _Index(fingerprint, ids, matrix, index)


def search_index(index: _Index, query: Sequence[float], k: int) -> list[tuple[int, float]]:
    if not index.ids or k <= 0:
        return []
    k = min(k, len(index.ids))
    if np is None:
        scored = [(i, float(sum(a * b for a, b in zip(query, v)))) for i, v in zip(index.ids, index.matrix)]
        scored.sort(key=lambda item: -item[1])
        return scored[:k]
    q = np.asarray([query], dtype="float32")
    if q.shape[1] != index.matrix.shape[1]:
        return []
    if index.faiss_index is not None:
        scores, positions = index.faiss_index.search(q, k)
        return [(index.ids[p], float(s)) for p, s in zip(positions[0], scores[0]) if p >= 0]
    scores = index.matrix @ q[0]
    order = np.argsort(-scores)[:k]
    return [(index.ids[p], float(scores[p])) for p in order]


def search(db: Connection, user_id: int, tag: str, query: Sequence[float], k: int) -> list[tuple[int, float]]:
    """Top-k (entry_id, cosine) among this user's rows embedded with ``tag``."""
    fingerprint = _fingerprint(db, user_id, tag)
    key = (user_id, tag)
    with _LOCK:
        cached = _CACHE.get(key)
    if cached is None or cached.fingerprint != fingerprint:
        cached = _build(db, user_id, tag, fingerprint)
        with _LOCK:
            _CACHE[key] = cached
    return search_index(cached, query, k)
