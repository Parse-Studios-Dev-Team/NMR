"""Pin failure record that is not status.json.

Deleting status.json must not clear a pin failure. The sidecar writes this
file beside it and clears the reason only after a pin check succeeds.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nmr_backup.atomic import write_json_atomic

PIN_STATE_NAME = "pin-state.json"
PIN_FAILURE_LIMIT = 3


def read_pin_state(backup_root: Path) -> dict[str, Any]:
    path = backup_root / PIN_STATE_NAME
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def note_pin_failure(backup_root: Path, reason: str) -> int:
    """Record one more pin failure. Returns the consecutive count."""
    state = read_pin_state(backup_root)
    try:
        count = int(state.get("consecutive_failures") or 0) + 1
    except (TypeError, ValueError):
        count = 1
    write_json_atomic(
        backup_root / PIN_STATE_NAME,
        {"pin_reason": reason, "consecutive_failures": count},
    )
    return count


def note_pin_ok(backup_root: Path) -> None:
    write_json_atomic(
        backup_root / PIN_STATE_NAME,
        {"pin_reason": None, "consecutive_failures": 0},
    )
