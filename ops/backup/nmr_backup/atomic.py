"""Atomic file promote: write a partial, fsync, rename."""

import json
import os
from pathlib import Path
from typing import Any


def write_bytes_atomic(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    with partial.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    partial.replace(dest)


def write_json_atomic(dest: Path, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    write_bytes_atomic(dest, raw.encode("utf-8"))


def promote_partial(partial: Path, dest: Path) -> None:
    if not partial.exists():
        raise FileNotFoundError(str(partial))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with partial.open("rb") as handle:
        os.fsync(handle.fileno())
    partial.replace(dest)
