"""Household system info: version, build date, database, backup.

Commit subjects and bodies are never read. A non-hex git SHA is dropped.
When git info is unavailable, version falls back to the release number.
A non-timestamp build date is dropped instead of being returned.
"""

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.config import get_settings
from app.database import get_engine

RELEASE_VERSION = "0.1.0"
_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")
_WHEN = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?P<zone>Z|[+-]\d{2}:\d{2})$"
)


def _git(repo: Path, *args: str) -> str:
    git = shutil.which("git")
    if git is None:
        return ""
    completed = subprocess.run(
        [git, "-C", str(repo), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def _repo_root() -> Path | None:
    here = Path(__file__).resolve()
    for parent in (here, *here.parents):
        if (parent / ".git").exists():
            return parent
    cwd = Path.cwd()
    for parent in (cwd, *cwd.parents):
        if (parent / ".git").exists():
            return parent
    return None


def _version(raw: str) -> str | None:
    text_value = raw.strip()
    if not _SHA.fullmatch(text_value):
        return None
    return text_value.lower()[:7]


def _timestamp(raw: str) -> str | None:
    match = _WHEN.fullmatch(raw.strip())
    if match is None:
        return None
    zone = match.group("zone")
    if zone == "+00:00":
        zone = "Z"
    return f"{match.group('date')}{zone}"


def _from_env_or_git(env_name: str, git_value: str, parse: Callable[[str], str | None]) -> str | None:
    if env_name in os.environ:
        return parse(os.environ.get(env_name) or "")
    return parse(git_value)


def get_build_info() -> dict[str, Any]:
    repo = _repo_root()
    sha = ""
    committed_at = ""
    if repo is not None:
        sha = _git(repo, "rev-parse", "HEAD")
        committed_at = _git(repo, "log", "-1", "--pretty=%cI")
    version = _from_env_or_git("NMR_GIT_SHA", sha, _version)
    return {
        "version": version or RELEASE_VERSION,
        "build_date": _from_env_or_git("NMR_GIT_COMMITTED_AT", committed_at, _timestamp),
    }


def _database_status() -> str:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        return "unavailable"
    return "ok"


def classify_backup_status(loaded: object) -> dict[str, Any]:
    """Map a status file onto the system card.

    A pin failure is stale even when the last success is still inside the
    stale window, and even when there has never been a success. ``last_error``
    alone is not the alarm: a status file can carry an old error string while
    ``stale`` is false.
    """
    empty = {"status": "none", "last_success_at": None}
    if not isinstance(loaded, dict):
        return empty
    when = loaded.get("last_success_at")
    parsed = _timestamp(when) if isinstance(when, str) else None
    pin_reason = loaded.get("pin_reason")
    pin_failed = isinstance(pin_reason, str) and bool(pin_reason.strip())
    failed = loaded.get("stale") is True or pin_failed
    if parsed is None and not failed:
        return empty
    return {"status": "stale" if failed else "ok", "last_success_at": parsed}


def _backup_status() -> dict[str, Any]:
    empty = {"status": "none", "last_success_at": None}
    path = Path(get_settings().backup_status_path)
    if not path.is_file():
        return empty
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    return classify_backup_status(loaded)


def get_system_info() -> dict[str, Any]:
    build = get_build_info()
    return {
        "version": build["version"],
        "build_date": build["build_date"],
        "database": _database_status(),
        "backup": _backup_status(),
    }
