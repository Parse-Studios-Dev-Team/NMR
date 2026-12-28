"""Load the shared payroll-classification corpus used by pytest and Vitest."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CORPUS_PATH = (
    Path(__file__).resolve().parents[2]
    / "shared"
    / "fixtures"
    / "payroll_classification_corpus.json"
)


def load_payroll_classification_corpus() -> dict[str, Any]:
    return json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
