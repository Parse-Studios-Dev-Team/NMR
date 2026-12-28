#!/usr/bin/env python3
"""Register $0 Langfuse model prices for local NMR models.

Langfuse can compute cost only for models it has a price for. qwen3:14b and
nomic-embed-text are local Ollama models, so this posts a definition with a
$0 input price and a $0 output price. Swap either model in later and the
usage Langfuse already stored (input = prompt_eval_count, output = eval_count)
prices against the new definition.

This file does not talk to a server unless you run it. Tests import
PRICE_DEFINITIONS only.

    NMRV2_LANGFUSE_PUBLIC_KEY=pk-lf-... NMRV2_LANGFUSE_SECRET_KEY=sk-lf-... \\
        python3 scripts/register_langfuse_model_prices.py

Host defaults to http://127.0.0.1:3300. Override with NMRV2_LANGFUSE_HOST.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

# USD per token. Both usage types are priced so a chat model and an embedding
# model can be compared on the same call when one is swapped for the other.
_ZERO = {"input": 0.0, "output": 0.0}

PRICE_DEFINITIONS: list[dict[str, Any]] = [
    {
        "modelName": "qwen3:14b",
        "matchPattern": r"(?i)^(qwen3:14b)$",
        "unit": "TOKENS",
        "pricingTiers": [
            {
                "name": "Standard",
                "isDefault": True,
                "priority": 0,
                "conditions": [],
                "prices": dict(_ZERO),
            }
        ],
    },
    {
        "modelName": "nomic-embed-text",
        "matchPattern": r"(?i)^(nomic-embed-text)$",
        "unit": "TOKENS",
        "pricingTiers": [
            {
                "name": "Standard",
                "isDefault": True,
                "priority": 0,
                "conditions": [],
                "prices": dict(_ZERO),
            }
        ],
    },
    {
        "modelName": "minilm-l6-v2",
        "matchPattern": r"(?i)^(minilm-l6-v2)$",
        "unit": "TOKENS",
        "pricingTiers": [
            {
                "name": "Standard",
                "isDefault": True,
                "priority": 0,
                "conditions": [],
                "prices": dict(_ZERO),
            }
        ],
    },
]


def _host() -> str:
    return (os.environ.get("NMRV2_LANGFUSE_HOST") or "http://127.0.0.1:3300").rstrip("/")


def register(definitions: list[dict[str, Any]] | None = None) -> list[int]:
    """POST each definition. Returns HTTP status codes. Raises if a key is missing."""
    public_key = os.environ.get("NMRV2_LANGFUSE_PUBLIC_KEY") or ""
    secret_key = os.environ.get("NMRV2_LANGFUSE_SECRET_KEY") or ""
    if not public_key or not secret_key:
        raise SystemExit("NMRV2_LANGFUSE_PUBLIC_KEY and NMRV2_LANGFUSE_SECRET_KEY are required")
    token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    statuses: list[int] = []
    for body in definitions or PRICE_DEFINITIONS:
        request = urllib.request.Request(
            f"{_host()}/api/public/models",
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Authorization": f"Basic {token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                statuses.append(int(response.status))
        except urllib.error.HTTPError as exc:
            statuses.append(int(exc.code))
            detail = exc.read().decode("utf-8", "replace")[:500]
            print(f"{body['modelName']}: HTTP {exc.code} {detail}", file=sys.stderr)
    return statuses


def main() -> None:
    statuses = register()
    for definition, status in zip(PRICE_DEFINITIONS, statuses):
        print(f"{definition['modelName']}: HTTP {status}")


if __name__ == "__main__":
    main()
