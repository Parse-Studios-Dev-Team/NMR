#!/usr/bin/env python3
"""Send one privacy-safe MCP tool span to local NMR-V2 Langfuse and check it landed.

Does not start or restart the live MCP server. Uses a standalone script, no
payloads or secrets printed. Exit 0 if an observation named mcp:langfuse_smoke
appears under the NMR-V2 project.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import tracing  # noqa: E402

SMOKE_TOOL = "langfuse_smoke"
OBSERVATION_NAME = f"mcp:{SMOKE_TOOL}"


def _load_keys() -> tuple[str, str, str]:
    tracing.load_nmrv2_env_from_file()
    public = os.environ.get(tracing.PUBLIC_KEY_ENV) or ""
    secret = os.environ.get(tracing.SECRET_KEY_ENV) or ""
    host = os.environ.get(tracing.HOST_ENV) or tracing.default_host()
    if not public or not secret:
        print("smoke: NMR-V2 Langfuse keys are not set; not sending a trace")
        sys.exit(2)
    return public, secret, host.rstrip("/")


def _query_observations(public: str, secret: str, host: str) -> list[dict]:
    now = datetime.now(timezone.utc)
    query = urllib.parse.urlencode(
        {
            "name": OBSERVATION_NAME,
            "limit": 10,
            "fields": "core,basic,trace_context",
            "fromStartTime": (now - timedelta(minutes=15)).isoformat(),
            "toStartTime": (now + timedelta(minutes=1)).isoformat(),
        }
    )
    url = f"{host}/api/public/v2/observations?{query}"
    auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Basic {auth}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        print(f"smoke: observations HTTP {exc.code}")
        return []
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"smoke: observations error {type(exc).__name__}")
        return []
    data = body.get("data") if isinstance(body, dict) else body
    return data if isinstance(data, list) else []


def _safe_summary(rows: list[dict]) -> dict:
    if not rows:
        return {"found": 0}
    row = rows[0]
    # Report only non-payload fields.
    input_value = row.get("input")
    output_value = row.get("output")
    return {
        "found": len(rows),
        "name": row.get("name"),
        "type": row.get("type") or row.get("observationType"),
        "level": row.get("level"),
        "input_is_null": input_value in (None, {}, ""),
        "output_is_null": output_value in (None, {}, ""),
        "has_id": bool(row.get("id") or row.get("observationId")),
    }


def main() -> int:
    public, secret, host = _load_keys()
    record = tracing.emit_smoke_span(SMOKE_TOOL)
    # Never print the record if a hook added unexpected keys; filter it.
    safe = {k: record[k] for k in ("tool", "status", "duration_ms", "entries_count", "total") if k in record}
    print("smoke: emitted", safe)
    deadline = time.time() + 20
    rows: list[dict] = []
    while time.time() < deadline:
        rows = _query_observations(public, secret, host)
        if rows:
            break
        time.sleep(1.5)
    summary = _safe_summary(rows)
    print("smoke: nmr-v2 observations", summary)
    if summary.get("found", 0) < 1:
        print("smoke: no observation landed in NMR-V2")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
