"""NMR-291: local Ollama generate. Offline. Never answers balances."""

from decimal import Decimal

from app.domain.budget_plan import suggest_month_plan
from app.domain.generate import (
    build_messages,
    build_month_messages,
    default_generate_month,
    parse_generated,
    parse_generated_month,
)
from app.domain.rag import default_generate, suggest_category


def test_generate_prompt_forbids_balance_questions() -> None:
    messages = build_messages(
        evidence=[
            {"id": 10, "payee": "Wawa", "amount": "-4.50", "category": "Nicotine"},
            {"id": 5, "kind": "remaining", "category": "Nicotine", "remaining": "40.00"},
        ],
        payee="Wawa",
        amount=Decimal("-4.50"),
    )
    blob = " ".join(item["content"] for item in messages).lower()
    assert "available" in blob
    assert "projected" in blob
    assert "never" in blob
    assert "citation_ids" in blob
    assert "wawa" in blob
    assert "remaining" in blob
    assert "40.00" not in blob  # remaining is banded, never exact
    assert "remaining_band=10-50" in blob
    assert "invent" in blob


def test_parse_generated_reads_json_and_strips_think() -> None:
    raw = (
        "<think>ignore balances</think>\n"
        '{"category":"Nicotine","reason":"Small Wawa matches nicotine.","citation_ids":[10]}'
    )
    parsed = parse_generated(raw)
    assert parsed == {
        "category": "Nicotine",
        "reason": "Small Wawa matches nicotine.",
        "citation_ids": [10],
    }


def test_parse_generated_rejects_empty() -> None:
    assert parse_generated("") is None
    assert parse_generated("not json") is None


def test_default_generate_returns_none_when_backend_off(monkeypatch) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    assert (
        default_generate(
            evidence=[{"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries"}],
            payee="Publix",
            amount=Decimal("-17.48"),
        )
        is None
    )


def test_default_generate_uses_local_post(monkeypatch) -> None:
    monkeypatch.delenv("NMR_RAG_GENERATE", raising=False)

    def fake_post(messages, **_kwargs):
        assert messages
        return '{"category":"Groceries","reason":"Cited Publix grocery rows.","citation_ids":[10]}'

    monkeypatch.setattr("app.domain.generate.post_ollama", fake_post)
    generated = default_generate(
        evidence=[{"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries"}],
        payee="Publix",
        amount=Decimal("-17.48"),
    )
    assert generated["category"] == "Groceries"
    assert generated["citation_ids"] == [10]
    result = suggest_category(
        [{"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries"}],
        payee="Publix",
        amount=Decimal("-17.48"),
        generate=lambda **kwargs: generated,
    )
    assert result["model_available"] is True
    assert result["ok"] is True
    assert result["wrote"] is False
    assert "available" not in result["reason"].lower()


def test_month_generate_prompt_forbids_balance_and_invented_totals() -> None:
    messages = build_month_messages(
        evidence=[
            {
                "id": 2,
                "kind": "history",
                "envelope_id": 10,
                "category": "Groceries",
                "previous_assigned": "800.00",
                "new_assigned": "1400.00",
                "month": "2026-08",
            }
        ],
        target_month="2026-09",
    )
    blob = " ".join(item["content"] for item in messages).lower()
    assert "available" in blob
    assert "projected" in blob
    assert "ready to assign" in blob
    assert "never" in blob
    assert "citation_ids" in blob
    assert "1400" not in blob
    assert "800" not in blob
    assert "1000-5000" in blob
    assert "invent" in blob


def test_parse_generated_month_reads_plan_and_strips_think() -> None:
    raw = (
        "<think>do not compute rta</think>\n"
        '{"reason":"Keep the Groceries revision.","plan":[{"category":"Groceries","assigned":"1400.00","citation_ids":[2]}]}'
    )
    parsed = parse_generated_month(raw)
    assert parsed == {
        "reason": "Keep the Groceries revision.",
        "plan": [{"category": "Groceries", "assigned": "1400.00", "citation_ids": [2]}],
    }


def test_parse_generated_month_rejects_empty() -> None:
    assert parse_generated_month("") is None
    assert parse_generated_month("not json") is None


def test_default_generate_month_returns_none_when_backend_off(monkeypatch) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    assert (
        default_generate_month(
            evidence=[
                {
                    "id": 2,
                    "kind": "history",
                    "category": "Groceries",
                    "previous_assigned": "800.00",
                    "new_assigned": "1400.00",
                }
            ],
            target_month="2026-09",
        )
        is None
    )


def test_default_generate_month_uses_local_post(monkeypatch) -> None:
    monkeypatch.delenv("NMR_RAG_GENERATE", raising=False)

    def fake_post(messages, **_kwargs):
        assert messages
        return '{"reason":"Keep the Groceries revision.","plan":[{"category":"Groceries","assigned":"1400.00","citation_ids":[2]}]}'

    monkeypatch.setattr("app.domain.generate.post_ollama", fake_post)
    generated = default_generate_month(
        evidence=[
            {
                "id": 2,
                "kind": "history",
                "category": "Groceries",
                "previous_assigned": "800.00",
                "new_assigned": "1400.00",
            }
        ],
        target_month="2026-09",
    )
    assert generated["plan"][0]["assigned"] == "1400.00"
    result = suggest_month_plan(
        [
            {
                "id": 2,
                "kind": "history",
                "envelope_id": 10,
                "category": "Groceries",
                "previous_assigned": "800.00",
                "new_assigned": "1400.00",
                "month": "2026-08",
            }
        ],
        generate=lambda **kwargs: generated,
    )
    assert result["model_available"] is True
    assert result["ok"] is True
    assert result["wrote"] is False
    assert "available" not in result["reason"].lower()
    assert "projected" not in result["reason"].lower()
    assert "ready to assign" not in result["reason"].lower()


class _Resp:
    def __init__(self, status: int, body: dict | None = None):
        self.status_code = status
        self._body = body or {}

    def raise_for_status(self) -> None:
        import httpx

        if self.status_code >= 400:
            req = httpx.Request("POST", "http://x")
            raise httpx.HTTPStatusError("err", request=req, response=httpx.Response(self.status_code, request=req))

    def json(self) -> dict:
        return self._body


def _patch_post(monkeypatch, chat_results):
    import httpx

    calls = {"chat": 0, "warm": 0}
    results = list(chat_results)

    def fake_post(url, json=None, timeout=None):
        if url.endswith("/api/generate"):
            calls["warm"] += 1
            assert json["options"]["num_predict"] == 1 and json["keep_alive"]
            return _Resp(200, {"response": "o"})
        calls["chat"] += 1
        item = results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("NMR_RAG_RETRY_DELAYS", "0,0")
    monkeypatch.setattr("app.domain.generate.append_rag_log", lambda row: None)
    return calls


OK_BODY = {"message": {"content": '{"category":"Groceries","reason":"r","citation_ids":[10]}'}}


def test_post_ollama_retries_after_connect_error_and_warms(monkeypatch) -> None:
    import httpx
    from app.domain.generate import post_ollama

    calls = _patch_post(monkeypatch, [httpx.ConnectError("down"), _Resp(200, OK_BODY)])
    assert post_ollama([{"role": "user", "content": "x"}]) is not None
    assert calls == {"chat": 2, "warm": 1}


def test_post_ollama_retries_timeout_and_model_not_found(monkeypatch) -> None:
    import httpx
    from app.domain.generate import post_ollama

    calls = _patch_post(monkeypatch, [httpx.ReadTimeout("slow"), _Resp(404), _Resp(200, OK_BODY)])
    assert post_ollama([{"role": "user", "content": "x"}]) is not None
    assert calls == {"chat": 3, "warm": 2}


def test_post_ollama_gives_up_after_three_tries_and_rag_stays_mandatory(monkeypatch) -> None:
    import httpx
    import pytest
    from app.domain.rag import RagUnavailable

    calls = _patch_post(monkeypatch, [httpx.ConnectError("down")] * 3)
    monkeypatch.delenv("NMR_RAG_GENERATE", raising=False)
    evidence = [{"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries"}]
    with pytest.raises(RagUnavailable):
        suggest_category(evidence, payee="Publix", amount=Decimal("-17.48"), generate=default_generate)
    assert calls == {"chat": 3, "warm": 2}


def test_post_ollama_does_not_retry_client_errors(monkeypatch) -> None:
    from app.domain.generate import post_ollama

    calls = _patch_post(monkeypatch, [_Resp(400)])
    assert post_ollama([{"role": "user", "content": "x"}]) is None
    assert calls == {"chat": 1, "warm": 0}
