"""POST /api/rag/categorize: batch, read-only, masked neighbors, auth required. DB-free (fakes)."""
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth.deps import get_current_user
from app.database import get_db
from app.main import app
from app.routers import rag as rag_router

EVIDENCE = [
    {"id": 41, "account_id": 1, "payee": "Publix 123456789012", "amount": "-17.48", "category": "Groceries",
     "kind": "neighbor", "score": 0.91},
    {"id": 42, "account_id": 1, "payee": "Publix", "amount": "-52.10", "category": "Groceries",
     "kind": "neighbor", "score": 0.88},
    {"id": 43, "account_id": 1, "payee": "Shell Oil", "amount": "-40.00", "category": "Gas",
     "kind": "neighbor", "score": 0.40},
    {"id": 900, "kind": "remaining", "category": "Groceries", "remaining": "137.88"},
]


class FakeConn:
    def __init__(self) -> None:
        self.executed: list[str] = []
        self.rolled_back = 0
        self.committed = 0

    def execute(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - must never be hit
        self.executed.append(str(args[0]))
        raise AssertionError("categorize must not touch the DB directly in this test")

    def rollback(self) -> None:
        self.rolled_back += 1

    def commit(self) -> None:
        self.committed += 1


@pytest.fixture
def client(monkeypatch):
    conn = FakeConn()
    seen_prompts: list[Any] = []

    def fake_retrieve(db, user_id, payee, amount, limit=5, as_of=None, query_vector=None):
        assert user_id == 77
        return [dict(row) for row in EVIDENCE] if payee.strip().lower().startswith("publix") else []

    def fake_generate(*, evidence, payee, amount, **_):
        from app.domain.generate import build_messages
        seen_prompts.append(build_messages(evidence, payee, amount))
        return {"category": "Groceries", "reason": "Prior Publix rows use Groceries.", "citation_ids": [42]}

    monkeypatch.setattr(rag_router, "retrieve_evidence", fake_retrieve)
    monkeypatch.setattr(rag_router, "default_generate", fake_generate)
    monkeypatch.setattr(rag_router, "config_for_user", lambda db, uid, account_id=None: rag_router.DEFAULT_RULES)
    monkeypatch.setattr(rag_router, "_AI_EST_S", [])
    monkeypatch.setattr(rag_router, "embed_texts", lambda texts: [[0.0] * 4 for _ in texts])
    app.dependency_overrides[get_db] = lambda: conn
    app.dependency_overrides[get_current_user] = lambda: {"id": 77, "username": "louis", "role": "user",
                                                          "is_automation": False}
    yield TestClient(app), conn, seen_prompts
    app.dependency_overrides.clear()


ROWS = [
    {"id": "t1", "date": "2026-10-20", "payee": "Publix", "memo": "acct 123456789012", "amount": "-23.19"},
    {"id": "t2", "date": "2026-10-20", "payee": "Totally New Merchant", "memo": None, "amount": -5},
]


def test_batch_shape_and_read_only(client) -> None:
    tc, conn, _ = client
    res = tc.post("/api/rag/categorize", json=ROWS)
    assert res.status_code == 200
    body = res.json()
    assert body["wrote"] is False
    assert [r["id"] for r in body["results"]] == ["t1", "t2"]
    first, second = body["results"]
    assert first["suggested_category"] == "Groceries"
    # 2 of 3 neighbors agree; the lone Gas outlier is not a split.
    assert 0 < first["confidence"] < 1 and first["needs_review"] is False
    assert set(first) >= {"id", "suggested_category", "confidence", "top_k", "needs_review"}
    assert second["suggested_category"] is None and second["needs_review"] is True and second["top_k"] == []
    assert conn.executed == [] and conn.rolled_back >= 1


def test_neighbors_are_masked(client) -> None:
    tc, _, _ = client
    blob = tc.post("/api/rag/categorize", json=ROWS[:1]).text
    for raw in ("123456789012", "17.48", "52.10", "137.88", "40.00"):
        assert raw not in blob
    top = tc.post("/api/rag/categorize", json=ROWS[:1]).json()["results"][0]["top_k"]
    assert top[0]["amount_band"] == "$10\u201350 out" and "amount" not in top[0]
    assert any(n.get("remaining_band") == "$100\u2013500 in" for n in top)


def test_batch_prompt_to_model_is_masked() -> None:
    from app.domain.generate import build_batch_messages
    msgs = build_batch_messages([{"key": "k0", "payee": "Publix 9876543210123", "amount": "-23.19",
                                  "memo": "acct 123456789012", "candidates": {"Groceries": 0.6, "Dining": 0.4}}])
    text = " ".join(m["content"] for m in msgs)
    assert "9876543210123" not in text and "123456789012" not in text
    assert "23.19" not in text and "amount_band=-10-50" in text and "Groceries 60%" in text


def test_lexical_mode_skips_model(client) -> None:
    tc, _, prompts = client
    res = tc.post("/api/rag/categorize?use_model=false", json=ROWS[:1]).json()["results"][0]
    assert prompts == [] and res["rag_path"].startswith("vote") and res["suggested_category"] == "Groceries"


@pytest.mark.parametrize("bad", [
    [{"id": "x", "payee": "Publix", "amount": "abc"}],
])
def test_bad_amount_is_flagged_not_500(client, bad) -> None:
    tc, _, _ = client
    res = tc.post("/api/rag/categorize", json=bad)
    assert res.status_code == 200 and res.json()["results"][0]["needs_review"] is True


@pytest.mark.parametrize("bad", [
    {"id": "x", "payee": "Publix", "amount": 1},          # not a list
    [{"payee": "Publix", "amount": 1}],                   # missing id
    [{"id": "x", "amount": 1}],                           # missing payee
])
def test_malformed_body_is_422(client, bad) -> None:
    tc, _, _ = client
    assert tc.post("/api/rag/categorize", json=bad).status_code == 422


def test_batch_cap(client) -> None:
    tc, _, _ = client
    rows = [dict(ROWS[1], id=f"r{i}") for i in range(101)]
    assert tc.post("/api/rag/categorize", json=rows).status_code == 413


def test_requires_auth() -> None:
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = lambda: FakeConn()
    try:
        res = TestClient(app).post("/api/rag/categorize", json=ROWS)
        assert res.status_code == 401
    finally:
        app.dependency_overrides.clear()
