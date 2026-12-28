"""NMR-427: local RAG JSONL log. Wipe after 12 hours. No write when unset."""

import json
import time
from pathlib import Path

from app.domain.rag_log import WIPE_AFTER_SECONDS, append_rag_log, rag_log_path


def test_append_rag_log_is_noop_when_path_unset(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("NMR_RAG_LOG_PATH", raising=False)
    append_rag_log({"event": "generate", "kind": "category"})
    assert list(tmp_path.iterdir()) == []


def test_append_rag_log_writes_json_line(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "rag.jsonl"
    monkeypatch.setenv("NMR_RAG_LOG_PATH", str(path))
    assert rag_log_path() == path
    append_rag_log(
        {
            "event": "generate",
            "kind": "category",
            "payee": "Publix",
            "amount": "-20.10",
            "duration_ms": 10132,
            "result": {"category": "Groceries"},
        }
    )
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["event"] == "generate"
    assert rows[0]["payee"].startswith("payee#")
    assert "Publix" not in path.read_text()
    assert rows[0]["amount"] == "redacted"
    assert rows[0]["result"]["category"] == "Groceries"
    assert "ts" in rows[0]


def test_append_rag_log_wipes_after_twelve_hours(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "rag.jsonl"
    stamp = path.with_name(f"{path.name}.since")
    monkeypatch.setenv("NMR_RAG_LOG_PATH", str(path))
    path.write_text('{"event":"old"}\n')
    stamp.write_text(str(time.time() - WIPE_AFTER_SECONDS - 60))
    append_rag_log({"event": "http", "path": "/api/rag/suggest"})
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["event"] for row in rows] == ["http"]
    started = float(stamp.read_text())
    assert time.time() - started < 5


def test_append_rag_log_masks_prompt_previews(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "rag.jsonl"
    monkeypatch.setenv("NMR_RAG_LOG_PATH", str(path))
    monkeypatch.delenv("NMR_RAG_LOG_RAW", raising=False)
    append_rag_log({"event": "generate", "prompt_preview": "Payee: Publix -20.10", "raw_preview": "Groceries"})
    text_on_disk = path.read_text()
    assert "Publix" not in text_on_disk and "20.10" not in text_on_disk
    row = json.loads(text_on_disk.splitlines()[0])
    assert row["prompt_preview"] == "<20 chars redacted>"


def test_append_rag_log_raw_opt_in_is_refused_in_production(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "rag.jsonl"
    monkeypatch.setenv("NMR_RAG_LOG_PATH", str(path))
    monkeypatch.setenv("NMR_RAG_LOG_RAW", "1")
    monkeypatch.setenv("ENVIRONMENT", "production")
    append_rag_log({"event": "http", "payee": "Publix"})
    assert "Publix" not in path.read_text()
