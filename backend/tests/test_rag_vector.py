"""Real-vector RAG: provider interface, privacy guard, index, rerank, eval (synthetic only)."""

import json
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain import embeddings as emb
from app.domain import vector_index
from app.domain.rag import rank_candidates, retrieve_evidence, suggest_uncategorized
from tests.test_rag import _seed_owned_account


def _local_model_ready() -> bool:
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        return False
    return emb.model_dir().is_dir()


needs_local_model = pytest.mark.skipif(not _local_model_ready(), reason="local-dev MiniLM not provisioned")


@pytest.mark.parametrize(
    "url",
    [
        "https://inference.do-ai.run/v1",
        "https://api.openai.com/v1",
        "https://api.x.ai",
        "https://router.huggingface.co",
        "ftp://example.internal",
    ],
)
def test_remote_provider_refuses_outside_ai_hosts(monkeypatch, url: str) -> None:
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "remote")
    monkeypatch.setenv("NMR_EMBEDDING_URL", url)
    with pytest.raises(emb.EmbeddingProviderRefused):
        emb.embed_texts(["Publix | 17.48"])


def test_local_dev_provider_is_refused_in_production(monkeypatch) -> None:
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "local-dev")
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(emb.EmbeddingProviderRefused):
        emb.embed_texts(["Publix | 17.48"])


def test_default_provider_is_remote_when_url_set_else_hash(monkeypatch) -> None:
    monkeypatch.delenv("NMR_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("NMR_EMBEDDING_BACKEND", raising=False)
    monkeypatch.delenv("NMR_EMBEDDING_URL", raising=False)
    assert emb.provider_name() == "hash"
    assert emb.is_semantic() is False
    monkeypatch.setenv("NMR_EMBEDDING_URL", "http://10.10.0.5:8080")
    assert emb.provider_name() == "remote"
    assert emb.model_tag() == emb.MINILM_TAG


class _FakeTEI(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/embed"
        vectors = [[3.0, 4.0] + [0.0] * 382 for _ in body["inputs"]]
        data = json.dumps(vectors).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_remote_provider_calls_our_tei_service_and_normalizes(monkeypatch) -> None:
    server = HTTPServer(("127.0.0.1", 0), _FakeTEI)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "remote")
        monkeypatch.setenv("NMR_EMBEDDING_URL", f"http://127.0.0.1:{server.server_port}")
        out = emb.embed_texts(["a", "b"])
    finally:
        server.shutdown()
    assert len(out) == 2
    assert out[0][:2] == pytest.approx([0.6, 0.8])


def test_remote_provider_down_degrades_not_500(monkeypatch) -> None:
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "remote")
    monkeypatch.setenv("NMR_EMBEDDING_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("NMR_EMBEDDING_TIMEOUT_S", "0.5")
    assert emb.embed_available() is False


def test_index_search_returns_top_k_by_cosine() -> None:
    index = vector_index.build_index([1, 2, 3], [[1.0, 0.0], [0.0, 1.0], [0.7071, 0.7071]])
    hits = vector_index.search_index(index, [1.0, 0.0], 2)
    assert [h[0] for h in hits] == [1, 3]


def test_rerank_keeps_exact_payee_first() -> None:
    cands = [
        {"id": 1, "payee": "Starbucks Reserve", "amount": Decimal("-7.00"), "cos": 0.95},
        {"id": 2, "payee": "Starbucks", "amount": Decimal("-40.00"), "cos": 0.10},
    ]
    ranked = rank_candidates(cands, "starbucks", Decimal("-7.00"), 2)
    assert ranked[0]["id"] == 2


def test_vectors_from_another_model_are_not_mixed(db: Engine, monkeypatch) -> None:
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")
    vector_index.clear_cache()
    with db.begin() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        entry = _seed_owned_account(conn, payee="Publix #142", amount="-17.48", category="Groceries")
        emb.upsert_entry_embedding(conn, entry)
        conn.execute(text("UPDATE ledger_embeddings SET model = 'other-model'"))
        assert vector_index.search(conn, admin, emb.HASH_TAG, [0.0] * 384, 5) == []
        assert emb.backfill_user_embeddings(conn, admin) == 1
        model = conn.execute(text("SELECT model FROM ledger_embeddings WHERE entry_id = :e"), {"e": entry}).scalar()
    assert model == emb.HASH_TAG


@needs_local_model
def test_semantic_retrieval_finds_feed_style_variant(db: Engine, monkeypatch) -> None:
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "local-dev")
    vector_index.clear_cache()
    with db.begin() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        ids = [
            _seed_owned_account(conn, payee="SQ *BLUE BOTTLE COFFEE", amount="-6.50", category="Dining"),
            _seed_owned_account(conn, payee="SHELL OIL 57442", amount="-48.00", category="Gas"),
            _seed_owned_account(conn, payee="NETFLIX.COM", amount="-15.49", category="Subscriptions"),
        ]
        for entry in ids:
            emb.upsert_entry_embedding(conn, entry)
        evidence = retrieve_evidence(conn, admin, "Blue Bottle Coffee Atlanta", Decimal("-7.25"))
    assert evidence[0]["category"] == "Dining"
    assert evidence[0]["id"] == ids[0]
    assert evidence[0]["score"] > 0.3


def test_reconciliation_suggestions_cite_real_rows_and_do_not_write(db: Engine, monkeypatch) -> None:
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")
    vector_index.clear_cache()
    with db.begin() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        past = _seed_owned_account(conn, payee="Publix", amount="-17.48", category="Groceries")
        emb.upsert_entry_embedding(conn, past)
        account = conn.execute(text("SELECT account_id FROM ledger_entries WHERE id = :e"), {"e": past}).scalar()
        new_id = conn.execute(
            text(
                "INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source) "
                "VALUES (:a, -21.00, '2026-09-02', 'Publix', 'cleared', 'manual') RETURNING id"
            ),
            {"a": account},
        ).scalar_one()
        rows = conn.execute(text("SELECT id, amount, payee FROM ledger_entries WHERE id IN (:p, :n)"), {"p": past, "n": new_id}).mappings().all()
        splits_before = conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar()
        out = suggest_uncategorized(conn, admin, list(rows))
        splits_after = conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar()
    assert splits_before == splits_after
    assert [item["entry_id"] for item in out] == [new_id]
    assert out[0]["category"] == "Groceries"
    assert out[0]["citation_ids"] == [past]


@needs_local_model
def test_retrieval_eval_minilm_beats_legacy_hash(monkeypatch) -> None:
    from app.eval.retrieval_eval import run

    report = run("local-dev")
    before = report["before_hash_legacy"]
    after = report["after_local-dev_index_rerank"]
    assert after["recall@1"] > before["recall@1"]
    assert after["recall@5"] >= before["recall@5"]
    assert after["mrr@10"] > before["mrr@10"]
