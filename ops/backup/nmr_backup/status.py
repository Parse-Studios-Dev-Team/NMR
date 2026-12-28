"""CURRENT pointer and status.json written after each run."""

from pathlib import Path
from typing import Any

from nmr_backup.atomic import write_bytes_atomic, write_json_atomic

CURRENT_NAME = "CURRENT"
STATUS_NAME = "status.json"


def point_current(backup_root: Path, backup_id: str) -> None:
    write_bytes_atomic(backup_root / CURRENT_NAME, f"{backup_id}\n".encode("utf-8"))


def read_current(backup_root: Path) -> str | None:
    path = backup_root / CURRENT_NAME
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text or None


def write_status(backup_root: Path, payload: dict[str, Any]) -> None:
    write_json_atomic(backup_root / STATUS_NAME, payload)
