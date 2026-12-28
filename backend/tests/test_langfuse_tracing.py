"""NMR-560: backend AI traces are metadata-only and fail open.

A fake Langfuse client captures every payload. Canaries planted in mock
transaction data must not appear in any of them.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest

PAYEE = "CanaryPayeeZX91"
MEMO = "CanaryMemoZX91 birthday cake"
CATEGORY = "CanaryCategoryZX91"
AMOUNT = "-18473.41"
COUNT = 18473
CANARIES = (PAYEE, MEMO, CATEGORY, AMOUNT, str(COUNT), "18473.41")


class _Obs:
    def __init__(self, client: "_FakeLangfuse") -> None:
        self._client = client

    def update(self, **kwargs: Any) -> None:
        self._client.events.append(("update", kwargs))

    def __getattr__(self, name: str):
        def _capture(*args: Any, **kwargs: Any) -> None:
            self._client.events.append((name, {"args": args, "kwargs": kwargs}))

        return _capture


class _CM:
    def __init__(self, client: "_FakeLangfuse", kwargs: dict[str, Any]) -> None:
        self._client = client
        self._obs = _Obs(client)
        self._kwargs = kwargs

    def __enter__(self) -> _Obs:
        return self._obs

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._client.events.append(("exit", {"exc_type": None if exc_type is None else exc_type.__name__}))
        return False


class _FakeLangfuse:
    """Stands in for the SDK. Records every argument the tracer hands it."""

    def __init__(self, **kwargs: Any) -> None:
        self.init_kwargs = kwargs
        self.events: list[tuple[str, Any]] = []
        self.events.append(("init", kwargs))

    def start_as_current_observation(self, **kwargs: Any) -> _CM:
        self.events.append(("start_as_current_observation", kwargs))
        return _CM(self, kwargs)

    def flush(self) -> None:
        self.events.append(("flush", {}))

    def __getattr__(self, name: str):
        def _capture(*args: Any, **kwargs: Any) -> None:
            self.events.append((name, {"args": args, "kwargs": kwargs}))

        return _capture


@pytest.fixture(autouse=True)
def _isolate_langfuse(monkeypatch):
    monkeypatch.delenv("NMRV2_LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("NMRV2_LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("NMRV2_LANGFUSE_HOST", raising=False)
    monkeypatch.delenv("NMR_RAG_LOG_PATH", raising=False)
    monkeypatch.delenv("LANGFUSE_PROJECTS_ENV", raising=False)
    from app.domain import tracing

    tracing.reset_for_tests()
    yield
    tracing.reset_for_tests()


def _enable(monkeypatch) -> _FakeLangfuse:
    from app.domain import tracing

    holder: dict[str, _FakeLangfuse] = {}

    def factory(**kwargs: Any) -> _FakeLangfuse:
        client = _FakeLangfuse(**kwargs)
        holder["client"] = client
        return client

    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")
    monkeypatch.setattr(tracing, "_Langfuse", factory)
    tracing.reset_for_tests()
    tracing.get_client()
    return holder["client"]


def _scrub_usage_ints(value: Any) -> Any:
    """Exact token ints are allowed only inside usage_details. Everything else is scanned."""
    if isinstance(value, dict):
        scrubbed: dict[str, Any] = {}
        for key, item in value.items():
            if key == "usage_details" and isinstance(item, dict):
                scrubbed[key] = {name: count for name, count in item.items() if type(count) is not int}
            else:
                scrubbed[key] = _scrub_usage_ints(item)
        return scrubbed
    if isinstance(value, list):
        return [_scrub_usage_ints(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub_usage_ints(item) for item in value)
    return value


def _payload_blob(client: _FakeLangfuse) -> str:
    return json.dumps(_scrub_usage_ints(client.events), default=str)


def _walk(value: Any):
    yield value
    if isinstance(value, dict):
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item)


def _assert_no_canaries(client: _FakeLangfuse) -> None:
    blob = _payload_blob(client)
    for canary in CANARIES:
        assert canary not in blob
    for event in client.events:
        for node in _walk(event):
            if (
                isinstance(node, list)
                and len(node) > 8
                and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in node)
            ):
                raise AssertionError("embedding vector attached to a Langfuse payload")


def _ollama_ok(url: str, **kwargs: Any) -> httpx.Response:
    del url, kwargs
    body = {
        "model": PAYEE,
        "message": {
            "role": "assistant",
            "content": (
                '{"category":"%s","reason":"%s","citation_ids":[10]}' % (CATEGORY, MEMO)
            ),
        },
        "prompt_eval_count": COUNT,
        "eval_count": COUNT,
    }
    return httpx.Response(200, json=body, request=httpx.Request("POST", "http://ollama.test/api/chat"))


def test_compose_passes_langfuse_names_without_secrets() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text()
    for name in ("NMRV2_LANGFUSE_PUBLIC_KEY", "NMRV2_LANGFUSE_SECRET_KEY", "NMRV2_LANGFUSE_HOST"):
        assert f"{name}: ${{{name}:-}}" in text
    assert "pk-lf-" not in text
    assert "sk-lf-" not in text


def test_only_tracing_module_imports_langfuse() -> None:
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    violations: list[str] = []
    for path in root.rglob("*.py"):
        if path.name == "tracing.py":
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                if name == "langfuse" or name.startswith("langfuse."):
                    violations.append(f"{path}:{getattr(node, 'lineno', 0)}")
    assert violations == []


def test_default_host_is_loopback_3300() -> None:
    from app.domain import tracing

    assert tracing.default_host() == "http://127.0.0.1:3300"
    assert tracing.PROJECT_NAME == "NMR-V2"


def test_missing_keys_are_a_silent_noop(monkeypatch) -> None:
    from app.domain import tracing
    from app.domain.generate import default_generate

    monkeypatch.delenv("NMR_RAG_GENERATE", raising=False)
    monkeypatch.setattr(httpx, "post", _ollama_ok)
    constructed: list[Any] = []
    monkeypatch.setattr(tracing, "_Langfuse", lambda **kwargs: constructed.append(kwargs))
    tracing.reset_for_tests()

    generated = default_generate(
        evidence=[{"id": 10, "payee": PAYEE, "amount": AMOUNT, "category": CATEGORY, "memo": MEMO, "count": COUNT}],
        payee=PAYEE,
        amount=Decimal(AMOUNT),
    )

    assert generated is not None
    assert generated["category"] == CATEGORY
    assert constructed == []
    assert tracing.get_client() is None


def test_unreachable_host_does_not_change_the_llm_result(monkeypatch) -> None:
    from app.domain import tracing
    from app.domain.generate import default_generate

    class _Down:
        def __init__(self, **kwargs: Any) -> None:
            del kwargs

        def start_as_current_observation(self, **kwargs: Any) -> _CM:
            raise OSError("langfuse unreachable")

        def flush(self) -> None:
            raise OSError("langfuse unreachable")

    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")
    monkeypatch.setattr(tracing, "_Langfuse", _Down)
    monkeypatch.delenv("NMR_RAG_GENERATE", raising=False)
    monkeypatch.setattr(httpx, "post", _ollama_ok)
    tracing.reset_for_tests()

    generated = default_generate(
        evidence=[{"id": 10, "payee": PAYEE, "amount": AMOUNT, "category": CATEGORY, "memo": MEMO}],
        payee=PAYEE,
        amount=Decimal(AMOUNT),
    )

    assert generated is not None
    assert generated["category"] == CATEGORY
    assert generated["reason"] == MEMO


def test_health_and_auth_status_create_no_trace(client, monkeypatch) -> None:
    from app.domain import tracing

    fake = _enable(monkeypatch)
    before = len(fake.events)

    assert client.get("/health").status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    agent = client.post("/api/agent/auth", json={"agent_secret": "not-a-real-secret"})
    assert agent.status_code in {401, 503}

    for name in ("/health", "get_auth_status", "auth_status", "auth-status"):
        with tracing.ai_span(name):
            pass

    assert fake.events[before:] == []


def test_rag_and_llm_payloads_omit_canaries(db, monkeypatch) -> None:
    from app.domain.embeddings import embed_texts
    from app.domain.generate import default_generate
    from app.domain.rag import retrieve_evidence, suggest_category

    fake = _enable(monkeypatch)
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")
    monkeypatch.delenv("NMR_RAG_GENERATE", raising=False)
    monkeypatch.setattr(httpx, "post", _ollama_ok)

    vectors = embed_texts([f"{PAYEE} | {AMOUNT} | {MEMO}"])
    assert len(vectors) == 1
    assert len(vectors[0]) > 8

    evidence = [
        {
            "id": 10,
            "payee": PAYEE,
            "amount": AMOUNT,
            "memo": MEMO,
            "category": CATEGORY,
            "count": COUNT,
            "score": 0.91,
        }
    ]
    with db.begin() as conn:
        retrieved = retrieve_evidence(conn, user_id=1, payee=PAYEE, amount=Decimal(AMOUNT))
    assert isinstance(retrieved, list)

    generated = default_generate(
        evidence=evidence,
        payee=PAYEE,
        amount=Decimal(AMOUNT),
    )
    assert generated is not None
    assert generated["category"] == CATEGORY

    suggestion = suggest_category(
        evidence,
        payee=PAYEE,
        amount=Decimal(AMOUNT),
        generate=default_generate,
    )
    assert suggestion["category"] == CATEGORY
    assert suggestion["wrote"] is False

    _assert_no_canaries(fake)
    blob = _payload_blob(fake)
    assert "rag.retrieve" in blob
    assert "rag.suggest" in blob
    assert "llm.generate" in blob
    assert "embedder.embed" in blob
    assert "0.91" not in blob
    # Metadata counts stay ranges. Exact Ollama token counts may appear only in usage_details.
    assert "500+" in blob
    saw_exact_usage = False
    for event_name, payload in fake.events:
        if event_name != "update":
            continue
        metadata = payload.get("metadata") or {}
        for key in ("prompt_tokens", "completion_tokens", "chunk_count"):
            if key in metadata:
                assert isinstance(metadata[key], str)
                assert metadata[key] != str(COUNT)
        assert isinstance(payload.get("input"), dict) and payload.get("input")
        assert isinstance(payload.get("output"), dict) and payload.get("output")
        usage = payload.get("usage_details")
        if isinstance(usage, dict) and usage.get("input") == COUNT and usage.get("output") == COUNT:
            saw_exact_usage = True
            assert usage.get("prompt_tokens") == COUNT
            assert usage.get("completion_tokens") == COUNT
    assert saw_exact_usage


def test_exception_text_is_class_only(monkeypatch) -> None:
    from app.domain.embeddings import embed_texts

    fake = _enable(monkeypatch)
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")

    def explode(_text: str) -> list[float]:
        raise RuntimeError(f"{PAYEE} {AMOUNT} {MEMO} {CATEGORY} {COUNT}")

    monkeypatch.setattr("app.domain.embeddings._hash_embed", explode)
    with pytest.raises(RuntimeError):
        embed_texts([f"{PAYEE} | {MEMO}"])
    _assert_no_canaries(fake)
    assert "RuntimeError" in _payload_blob(fake)


def test_mask_buckets_counts_and_scores_and_drops_client_fields() -> None:
    from app.domain import tracing

    masked = tracing.mask(
        data={
            "operation": "llm.generate",
            "status": "ok",
            "prompt_tokens": COUNT,
            "chunk_count": 7,
            "score": 0.91,
            "amount": AMOUNT,
            "payee": PAYEE,
            "memo": MEMO,
            "category": CATEGORY,
            "envelope": "CanaryEnvelopeZX91",
            "model": "qwen3:14b",
            "prompt": f"payee {PAYEE}",
        }
    )
    assert masked["operation"] == "llm.generate"
    assert masked["prompt_tokens"] == "500+"
    assert masked["chunk_count"] == "6-10"
    assert masked["score"] == "high"
    assert masked["model"] == "qwen3:14b"
    blob = json.dumps(masked)
    for canary in CANARIES:
        assert canary not in blob
    assert "CanaryEnvelopeZX91" not in blob
    assert "amount" not in masked
    assert "payee" not in masked
    assert "prompt" not in masked


def _operation_updates(events: list[tuple[str, Any]], operation: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for name, payload in events:
        if name != "update":
            continue
        metadata = (payload or {}).get("metadata") or {}
        if metadata.get("operation") == operation:
            found.append(metadata)
    return found


def test_chunk_count_bands_fold_zero_and_one_and_token_bands_stay() -> None:
    from app.domain import tracing

    assert tracing.mask(data={"chunk_count": 0}) == {"chunk_count": "0-5"}
    assert tracing.mask(data={"chunk_count": 1}) == {"chunk_count": "0-5"}
    assert tracing.mask(data={"chunk_count": 5}) == {"chunk_count": "0-5"}
    assert tracing.mask(data={"chunk_count": 6}) == {"chunk_count": "6-10"}
    assert tracing.mask(data={"chunk_count": "1"}) == {"chunk_count": "0-5"}
    assert tracing.mask(data={"prompt_tokens": 0}) == {"prompt_tokens": "0"}
    assert tracing.mask(data={"prompt_tokens": 1}) == {"prompt_tokens": "1"}
    assert tracing.mask(data={"completion_tokens": 5}) == {"completion_tokens": "2-5"}
    assert tracing.mask(data={"completion_tokens": 6}) == {"completion_tokens": "6-10"}


def test_batch_of_seven_emits_one_span_per_batch(db, monkeypatch) -> None:
    """A burst of spans must not equal the number of transactions or entries."""
    from sqlalchemy import text

    from app.domain.embeddings import backfill_user_embeddings
    from app.routers.rag import CategorizeTxn, categorize_batch

    fake = _enable(monkeypatch)
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")
    batch_size = 7
    txns = [
        CategorizeTxn(id=f"t{i}", payee=f"BatchPayee{i}", amount="-4.00", memo=f"BatchMemo{i}")
        for i in range(batch_size)
    ]
    with db.begin() as conn:
        user_id = int(conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one())
        categorize_batch(conn, user_id, txns, use_model=False)
    events = list(fake.events)
    retrieves = _operation_updates(events, "rag.retrieve")
    embeds = _operation_updates(events, "embedder.embed")
    assert len(retrieves) == 1
    assert len(embeds) == 1
    assert retrieves[0]["chunk_count"] == "6-10"
    assert embeds[0]["chunk_count"] == "6-10"
    assert retrieves[0]["chunk_count"] != str(batch_size)
    assert embeds[0]["chunk_count"] != str(batch_size)

    cursor = len(fake.events)
    with db.begin() as conn:
        user_id = int(conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one())
        account_id = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('batch', 'checking', true) RETURNING id")
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
            {"u": user_id, "a": account_id},
        )
        category_id = conn.execute(
            text("INSERT INTO categories (name, archived) VALUES ('BatchCat', false) RETURNING id")
        ).scalar_one()
        for i in range(batch_size):
            entry_id = conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, memo, status, source)
                    VALUES (:a, :amt, '2026-08-30', :payee, :memo, 'cleared', 'manual')
                    RETURNING id
                    """
                ),
                {"a": account_id, "amt": f"-{i + 2}.00", "payee": f"BatchPayee{i}", "memo": f"BatchMemo{i}"},
            ).scalar_one()
            conn.execute(
                text("INSERT INTO ledger_splits (entry_id, category_id, amount) VALUES (:e, :c, :amt)"),
                {"e": entry_id, "c": category_id, "amt": float(i + 2)},
            )
        assert backfill_user_embeddings(conn, user_id) == batch_size
    ledger_embeds = _operation_updates(list(fake.events)[cursor:], "embedder.embed")
    assert len(ledger_embeds) == 1
    assert ledger_embeds[0]["chunk_count"] == "6-10"
    assert ledger_embeds[0]["chunk_count"] != str(batch_size)


class _StubRows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def mappings(self) -> _StubRows:
        return self

    def scalars(self) -> _StubRows:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def one(self) -> Any:
        if len(self._rows) != 1:
            raise AssertionError(f"expected one row, got {len(self._rows)}")
        return self._rows[0]

    def scalar(self) -> Any:
        if not self._rows:
            return None
        row = self._rows[0]
        if isinstance(row, dict):
            return next(iter(row.values()))
        if isinstance(row, (tuple, list)):
            return row[0]
        return row

    def scalar_one(self) -> Any:
        value = self.scalar()
        return 0 if value is None else value


class _StubDB:
    """In-memory connection. List and clear queries see the planted rows; everything else is empty."""

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self.entries = {int(row["id"]): dict(row) for row in entries}

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _StubRows:
        sql = " ".join(str(statement).lower().split())
        params = params or {}
        if "from accounts a" in sql and "user_accounts" in sql:
            return _StubRows([(1,)])
        if "processing_flag is true" in sql:
            return _StubRows(list(self.entries.values()))
        if "select distinct e.id" in sql:
            return _StubRows(list(self.entries.values()))
        if "where e.id = :entry_id and ua.user_id" in sql:
            row = self.entries.get(int(params["entry_id"]))
            return _StubRows([row] if row else [])
        if sql.startswith("update ledger_entries") and "returning" in sql:
            row = dict(self.entries[int(params["entry_id"])])
            for key in ("amount", "occurred_on", "posted_on", "payee", "memo", "status", "debt_id", "processing_flag"):
                if key in params:
                    row[key] = params[key]
            self.entries[int(params["entry_id"])] = row
            return _StubRows([row])
        if "count(*)" in sql and "ledger_embeddings" in sql:
            return _StubRows([{"n": 0, "latest": None, "top": None}])
        if "coalesce(sum" in sql:
            return _StubRows([0])
        return _StubRows([])


def _uncategorized_rows(n: int) -> list[dict[str, Any]]:
    from datetime import date

    return [
        {
            "id": i + 1,
            "account_id": 1,
            "amount": Decimal("-4.00"),
            "occurred_on": date(2026, 8, 1),
            "posted_on": None,
            "payee": f"ListPayee{i}",
            "memo": f"ListMemo{i}",
            "status": "planned",
            "source": "manual",
            "import_key": None,
            "processing_flag": True,
            "linked_entry_id": None,
            "scheduled_id": None,
            "debt_id": None,
            "debt_applied_amount": None,
        }
        for i in range(n)
    ]


def _span_starts(events: list[tuple[str, Any]]) -> int:
    return sum(1 for name, _payload in events if name == "start_as_current_observation")


def test_list_and_clear_span_counts_do_not_grow_with_rows(monkeypatch) -> None:
    """No database. One list or clear of n uncategorized rows keeps a constant trace count."""
    from app.domain.clear_posted import clear_posted
    from app.domain.ledger import list_entries

    fake = _enable(monkeypatch)
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://stub:stub@127.0.0.1:9/nmr_v2_test")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-testing-only-minimum-32-chars")
    sizes = (1, 3, 7, 20)
    list_counts: dict[int, int] = {}
    clear_counts: dict[int, int] = {}
    for n in sizes:
        cursor = len(fake.events)
        listed = list_entries(_StubDB(_uncategorized_rows(n)), user_id=1)
        assert len(listed["entries"]) == n
        assert all(entry["suggestion"] is not None for entry in listed["entries"])
        list_counts[n] = _span_starts(list(fake.events)[cursor:])

        cursor = len(fake.events)
        cleared = clear_posted(
            _StubDB(_uncategorized_rows(n)),
            user_id=1,
            account_id=1,
            items=[
                {"date": "2026-08-01", "amount": "-4.00", "payee": f"ListPayee{i}", "status": "posted"}
                for i in range(n)
            ],
        )
        assert [row["code"] for row in cleared["results"]] == ["cleared"] * n
        clear_counts[n] = _span_starts(list(fake.events)[cursor:])

    assert list_counts[1] > 0
    assert list_counts[1] == list_counts[3] == list_counts[7] == list_counts[20]
    assert clear_counts[1] > 0
    assert clear_counts[1] == clear_counts[3] == clear_counts[7] == clear_counts[20]
    names = {payload.get("name") for kind, payload in fake.events if kind == "start_as_current_observation"}
    assert "rag.retrieve" in names
    assert "rag.suggest" in names


def test_mask_allowlist_bands_money_and_writes_nothing(tmp_path, monkeypatch) -> None:
    from app.domain import tracing

    monkeypatch.chdir(tmp_path)
    before = set(tmp_path.rglob("*"))
    masked = tracing.mask(
        data={
            "operation": "llm.generate",
            "agent": "backend",
            "model": "qwen3:14b",
            "amount": AMOUNT,
            "payee": PAYEE,
            "memo": MEMO,
            "category": CATEGORY,
            "envelope": "CanaryEnvelopeZX91",
            "prompt": f"payee {PAYEE}",
            "household_id": "hh-1",
            "user_id": 42,
            "messages": [
                {"role": "system", "content": "rules"},
                {"role": "user", "content": f"{PAYEE} {MEMO} {AMOUNT}", "payee": PAYEE},
                {"role": "user", "content": "second copy must not add a row"},
            ],
            "item_count": 1,
            "score": 0.91,
        }
    )
    assert masked["operation"] == "llm.generate"
    assert masked["agent"] == "backend"
    assert masked["model"] == "qwen3:14b"
    assert masked["amount_band"] == "-10000-50000"
    assert masked["memo"] == "masked"
    assert masked["category"] == "masked"
    assert masked["envelope"] == "masked"
    assert masked["item_count"] == "0-5"
    assert masked["score"] == "high"
    assert masked["messages"] == [
        {"role": "system", "content": "masked"},
        {"role": "user", "content": "masked"},
    ]
    for dropped in ("payee", "prompt", "amount", "household_id", "user_id"):
        assert dropped not in masked
    blob = json.dumps(masked)
    for canary in CANARIES + ("CanaryEnvelopeZX91",):
        assert canary not in blob
    assert set(tmp_path.rglob("*")) == before


def test_ollama_chat_generation_uses_response_model_and_eval_counts(monkeypatch) -> None:
    from app.domain.generate import post_ollama

    fake = _enable(monkeypatch)

    def fake_post(url: str, **kwargs: Any) -> httpx.Response:
        assert str(url).endswith("/api/chat")
        assert kwargs["json"]["model"] == "qwen3:14b"
        body = {
            "model": "qwen3:14b",
            "message": {"role": "assistant", "content": '{"category":"Groceries","reason":"because"}'},
            "prompt_eval_count": 17,
            "eval_count": 4,
        }
        return httpx.Response(200, json=body, request=httpx.Request("POST", str(url)))

    monkeypatch.setattr(httpx, "post", fake_post)
    assert post_ollama(
        [{"role": "user", "content": f"payee {PAYEE} amount {AMOUNT}"}],
        extra={"amount": AMOUNT},
    )
    updates = [payload for name, payload in fake.events if name == "update" and payload.get("usage_details")]
    assert updates
    usage = updates[-1]["usage_details"]
    assert usage["input"] == 17
    assert usage["prompt_tokens"] == 17
    assert usage["output"] == 4
    assert usage["completion_tokens"] == 4
    assert updates[-1]["model"] == "qwen3:14b"
    starts = [payload for name, payload in fake.events if name == "start_as_current_observation"]
    assert any(payload.get("as_type") == "generation" and payload.get("name") == "llm.generate" for payload in starts)
    blob = json.dumps(fake.events, default=str)
    assert PAYEE not in blob
    assert AMOUNT not in blob
    assert updates[-1]["input"]["amount_band"] == "-10000-50000"
    assert updates[-1]["input"]["messages"] == [{"role": "user", "content": "masked"}]
    assert updates[-1]["metadata"]["agent"] == "backend"


def test_ollama_embed_generation_records_input_tokens_only(monkeypatch) -> None:
    from app.domain.embeddings import embed_texts

    fake = _enable(monkeypatch)
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "ollama")
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    calls = {"n": 0}

    def fake_post(url: str, **kwargs: Any) -> httpx.Response:
        calls["n"] += 1
        assert str(url).endswith("/api/embed")
        assert kwargs["json"]["model"] == "nomic-embed-text"
        assert kwargs["json"]["input"] == [PAYEE, f"other {MEMO}"]
        body = {
            "model": "nomic-embed-text",
            "embeddings": [[3.0, 4.0], [0.0, 5.0]],
            "prompt_eval_count": 11,
            "eval_count": 99,
        }
        return httpx.Response(200, json=body, request=httpx.Request("POST", str(url)))

    monkeypatch.setattr(httpx, "post", fake_post)
    vectors = embed_texts([PAYEE, f"other {MEMO}"])
    assert calls["n"] == 1
    assert len(vectors) == 2
    updates = [payload for name, payload in fake.events if name == "update" and payload.get("model") == "nomic-embed-text"]
    assert len(updates) == 1
    usage = updates[0]["usage_details"]
    assert usage["input"] == 11
    assert usage["prompt_tokens"] == 11
    assert "output" not in usage
    assert "completion_tokens" not in usage
    assert "99" not in json.dumps(usage)
    blob = json.dumps(fake.events, default=str)
    assert PAYEE not in blob
    assert MEMO not in blob
    starts = [payload for name, payload in fake.events if name == "start_as_current_observation"]
    assert len([payload for payload in starts if payload.get("name") == "embedder.embed"]) == 1


def test_sdk_export_masks_bytes_and_sets_service_generation_usage(monkeypatch) -> None:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.domain import tracing
    from app.domain.embeddings import embed_texts
    from app.domain.generate import post_ollama

    exporter = InMemorySpanExporter()
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "ollama")
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    tracing.reset_for_tests()
    tracing.set_span_exporter_for_tests(exporter)

    def fake_post(url: str, **kwargs: Any) -> httpx.Response:
        url = str(url)
        if url.endswith("/api/embed"):
            body = {
                "model": "nomic-embed-text",
                "embeddings": [[3.0, 4.0]],
                "prompt_eval_count": 11,
            }
        else:
            body = {
                "model": "qwen3:14b",
                "message": {"role": "assistant", "content": f"category {CATEGORY} {MEMO}"},
                "prompt_eval_count": 17,
                "eval_count": 4,
            }
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    assert embed_texts([f"{PAYEE} | {AMOUNT} | {MEMO}"])
    assert post_ollama(
        [{"role": "user", "content": f"{PAYEE} {MEMO} {AMOUNT}"}],
        extra={"amount": AMOUNT},
    )
    tracing.flush(wait=5)
    spans = exporter.get_finished_spans()
    by_name = {span.name: span for span in spans}
    assert "llm.generate" in by_name
    assert "embedder.embed" in by_name
    blob = b"".join(
        repr(span.attributes).encode() + repr(dict(span.resource.attributes)).encode()
        for span in spans
    )
    for raw in (PAYEE.encode(), MEMO.encode(), AMOUNT.encode(), b"18473.41", CATEGORY.encode()):
        assert raw not in blob
    for span in by_name.values():
        assert span.resource.attributes["service.name"] == "parse-studios-nmr-v2"
        assert span.attributes["langfuse.observation.type"] == "generation"
        raw_input = span.attributes["langfuse.observation.input"]
        raw_output = span.attributes["langfuse.observation.output"]
        assert raw_input not in (None, "null", "")
        assert raw_output not in (None, "null", "")
        assert json.loads(raw_input)
        assert json.loads(raw_output)
        agent = span.attributes.get("langfuse.observation.metadata.agent")
        assert agent == '"backend"' or span.attributes.get("user.id") == "backend"
    chat = json.loads(by_name["llm.generate"].attributes["langfuse.observation.usage_details"])
    assert by_name["llm.generate"].attributes["langfuse.observation.model.name"] == "qwen3:14b"
    assert chat == {"input": 17, "prompt_tokens": 17, "output": 4, "completion_tokens": 4}
    embedded = json.loads(by_name["embedder.embed"].attributes["langfuse.observation.usage_details"])
    assert by_name["embedder.embed"].attributes["langfuse.observation.model.name"] == "nomic-embed-text"
    assert embedded == {"input": 11, "prompt_tokens": 11}


def test_sdk_span_count_stays_flat_when_the_batch_grows(monkeypatch) -> None:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.domain import tracing
    from app.domain.embeddings import embed_texts

    exporter = InMemorySpanExporter()
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-batch")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-batch")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "ollama")
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    tracing.reset_for_tests()
    tracing.set_span_exporter_for_tests(exporter)
    calls: list[int] = []

    def fake_post(url: str, **kwargs: Any) -> httpx.Response:
        inputs = kwargs["json"]["input"]
        calls.append(len(inputs))
        body = {
            "model": "nomic-embed-text",
            "embeddings": [[1.0, 0.0] for _ in inputs],
            "prompt_eval_count": 3 * len(inputs),
        }
        return httpx.Response(200, json=body, request=httpx.Request("POST", str(url)))

    monkeypatch.setattr(httpx, "post", fake_post)
    counts: dict[int, int] = {}
    for size in (1, 7):
        exporter.clear()
        embed_texts([f"row-{i}" for i in range(size)])
        tracing.flush(wait=5)
        counts[size] = len({
            span.context.span_id
            for span in exporter.get_finished_spans()
            if span.name == "embedder.embed"
        })
    assert counts[1] == 1
    assert counts[7] == 1
    assert calls == [1, 7]
