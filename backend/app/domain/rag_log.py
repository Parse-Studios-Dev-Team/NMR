"""Local JSONL log for RAG HTTP + Ollama generate. Not a second balance function."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

WIPE_AFTER_SECONDS = 12 * 60 * 60
PREVIEW_CHARS = 1200


def rag_log_path() -> Path | None:
    raw = (os.environ.get("NMR_RAG_LOG_PATH") or "").strip()
    if not raw:
        return None
    return Path(raw)


def preview_text(value: Any, limit: int = PREVIEW_CHARS) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


SENSITIVE_KEYS = ("payee", "amount", "prompt_preview", "raw_preview", "memo")


def _raw_allowed() -> bool:
    return (
        (os.environ.get("NMR_RAG_LOG_RAW") or "").strip() == "1"
        and (os.environ.get("ENVIRONMENT") or "").strip().lower() != "production"
    )


def mask_event(event: dict[str, Any]) -> dict[str, Any]:
    """Never write raw payee/amount/prompt text to disk (deep review item 4).
    Payee becomes a stable short hash so repeats can still be correlated;
    previews keep only their length. NMR_RAG_LOG_RAW=1 (non-production) opts out
    for local debugging on synthetic data."""
    if _raw_allowed():
        return dict(event)
    out = dict(event)
    for key in SENSITIVE_KEYS:
        value = out.get(key)
        if value is None:
            continue
        if key == "payee":
            digest = hashlib.sha256(str(value).strip().casefold().encode()).hexdigest()[:10]
            out[key] = f"payee#{digest}"
        elif key == "amount":
            out[key] = "redacted"
        else:
            out[key] = f"<{len(str(value))} chars redacted>"
    return out


def append_rag_log(event: dict[str, Any]) -> None:
    path = rag_log_path()
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = path.with_name(f"{path.name}.since")
    now = time.time()
    if stamp.exists():
        try:
            started = float(stamp.read_text().strip())
        except ValueError:
            started = 0.0
        if now - started >= WIPE_AFTER_SECONDS:
            path.write_text("")
            stamp.write_text(str(now))
    else:
        stamp.write_text(str(now))
    payload = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
        **mask_event(event),
    }
    cleaned = {key: value for key, value in payload.items() if value is not None}
    with path.open("a") as handle:
        handle.write(json.dumps(cleaned, default=str) + "\n")
