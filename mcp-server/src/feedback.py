"""Host-local tool feedback. No network and no audit-log writes.

A note that contains a number or an account detail is refused. Intent that
fails the same check is omitted. Neither value is sent anywhere.
"""

from __future__ import annotations

import copy
import fcntl
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from catalog import REGISTERED_TOOLS

INTENT_MAX_LENGTH = 120
NOTE_MAX_LENGTH = 200
FEEDBACK_MAX_BYTES = 1_000_000
FEEDBACK_KINDS = ("bug", "wrong_answer", "confusing", "slow", "other")

INTENT_DESCRIPTION = "Optional reason for this call; it does not change authorization."

_ZERO_WIDTH = dict.fromkeys(
    (
        0x00AD,
        0x034F,
        0x061C,
        0x180E,
        0x200B,
        0x200C,
        0x200D,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2060,
        0x2061,
        0x2062,
        0x2063,
        0x2064,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
        0xFEFF,
    )
)

_NUMBER_WORDS = (
    "zero three four five six seven eight nine ten "
    "eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen "
    "twenty thirty forty fifty sixty seventy eighty ninety "
    "hundred hundreds thousand thousands million millions billion billions "
    "trillion trillions"
).split()

_CURRENCY_WORDS = (
    "dollar dollars cent cents usd eur gbp euro euros pound pounds yen yuan "
    "rupee rupees buck bucks"
).split()

_DETAIL_WORDS = ("card", "cards", "accounts", "acct", "routing", "ssn")

_WORD = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(word) for word in (*_NUMBER_WORDS, *_CURRENCY_WORDS, *_DETAIL_WORDS)
    )
    + r")\b",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?:\+?\d[\d\s().-]{6,}\d)")
_CURRENCY_SYMBOL = re.compile(r"[$€£¥₹₩₽¢]")

NOTE_REJECTED = "note must not contain numbers or account details"
NOT_RECORDED = "feedback was not recorded"


class IntentError(ValueError):
    """The optional intent is not a short string."""


class _NotRecorded(Exception):
    """The local file was left unchanged."""


def intent_property() -> dict[str, Any]:
    return {
        "type": "string",
        "maxLength": INTENT_MAX_LENGTH,
        "description": INTENT_DESCRIPTION,
    }


def with_intent(schema: dict[str, Any]) -> dict[str, Any]:
    """Copy a tool schema and declare optional intent. Does not mutate the catalog."""
    copied = copy.deepcopy(schema)
    properties = copied.get("properties")
    if not isinstance(properties, dict):
        properties = {}
        copied["properties"] = properties
    properties["intent"] = intent_property()
    return copied


def feedback_schema() -> dict[str, Any]:
    return with_intent(
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind", "tool", "note"],
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": list(FEEDBACK_KINDS),
                    "description": "bug, wrong_answer, confusing, slow, or other.",
                },
                "tool": {
                    "type": "string",
                    "maxLength": 64,
                    "description": "Registered tool name.",
                },
                "note": {
                    "type": "string",
                    "maxLength": NOTE_MAX_LENGTH,
                    "description": "At most 200 characters. Numbers and account details are rejected.",
                },
            },
        }
    )


def feedback_description() -> str:
    return (
        "Report a tool problem. Stored only in a local file on this host after sign-in. "
        "kind is required: bug, wrong_answer, confusing, slow, or other. "
        "tool is a registered tool name. "
        "note is at most 200 characters. "
        "Notes that contain numbers or account details are rejected. "
        "Do not include merchant or payee names."
    )


def intent_error() -> dict[str, Any]:
    return {
        "status": 400,
        "code": "VALIDATION_ERROR",
        "detail": f"intent must be a string of at most {INTENT_MAX_LENGTH} characters",
    }


def take_intent(arguments: dict[str, Any]) -> str | None:
    """Remove intent from a tool payload. Never forwards it."""
    if "intent" not in arguments:
        return None
    value = arguments.pop("intent")
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > INTENT_MAX_LENGTH:
        raise IntentError(value if isinstance(value, str) else "")
    stripped = value.strip()
    return stripped or None


def normalize_text(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).translate(_ZERO_WIDTH)
    return "".join(char for char in folded if unicodedata.category(char) != "Cf")


def text_rejected(value: str) -> bool:
    cleaned = normalize_text(value)
    if any(unicodedata.category(char).startswith("N") for char in cleaned):
        return True
    if _CURRENCY_SYMBOL.search(cleaned):
        return True
    if _EMAIL.search(cleaned):
        return True
    if _PHONE.search(cleaned):
        return True
    return _WORD.search(cleaned) is not None


def build_feedback(arguments: dict[str, Any], intent: str | None) -> dict[str, Any]:
    kind = arguments.get("kind")
    tool = arguments.get("tool")
    note = arguments.get("note")
    if kind not in FEEDBACK_KINDS:
        return _invalid("kind must be bug, wrong_answer, confusing, slow, or other")
    if not isinstance(tool, str) or tool not in REGISTERED_TOOLS:
        return _invalid("tool must be a registered tool name")
    if not isinstance(note, str) or not note.strip():
        return _invalid("note is required")
    if len(note) > NOTE_MAX_LENGTH:
        return _invalid(f"note must be at most {NOTE_MAX_LENGTH} characters")
    if text_rejected(note):
        return _invalid(NOTE_REJECTED)
    record: dict[str, Any] = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "kind": kind,
        "tool": tool,
        "note": note.strip(),
    }
    if intent and not text_rejected(intent):
        record["intent"] = intent
    try:
        _append_jsonl(record)
    except _NotRecorded:
        return _invalid(NOT_RECORDED)
    return {"logged": True}


def feedback_path() -> Path:
    override = os.environ.get("NMR_MCP_FEEDBACK_LOG", "").strip()
    if override:
        return Path(override)
    root = os.environ.get("NMR_DATA_DIR", "").strip()
    base = Path(root) if root else Path(__file__).resolve().parents[1] / "data"
    return base / "mcp-feedback.jsonl"


def _invalid(detail: str) -> dict[str, Any]:
    return {"status": 400, "code": "VALIDATION_ERROR", "detail": detail}


def _contains_symlink(path: Path) -> bool:
    if path.is_absolute():
        current = Path(path.anchor)
        parts = path.parts[1:]
    else:
        current = Path()
        parts = path.parts
    for part in parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def _json_line(record: dict[str, Any]) -> bytes:
    """One JSON object, with line separators escaped so splitlines() stays one record."""
    text = json.dumps(record, ensure_ascii=False)
    pieces: list[str] = []
    for char in text:
        if char.splitlines() != [char]:
            pieces.append(f"\\u{ord(char):04x}")
        else:
            pieces.append(char)
    line = "".join(pieces)
    if line.splitlines() != [line]:
        raise _NotRecorded
    return (line + "\n").encode("utf-8")


def _append_jsonl(record: dict[str, Any]) -> None:
    path = feedback_path()
    if _contains_symlink(path):
        raise _NotRecorded
    parent = path.parent
    created_parent = False
    try:
        parent.mkdir(mode=0o700, parents=True, exist_ok=False)
        created_parent = True
    except FileExistsError:
        if parent.is_symlink() or not parent.is_dir():
            raise _NotRecorded
    except OSError as exc:
        raise _NotRecorded from exc
    if _contains_symlink(path):
        raise _NotRecorded
    line = _json_line(record)
    if len(line) > FEEDBACK_MAX_BYTES:
        raise _NotRecorded
    dir_flags = os.O_RDONLY
    file_flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_DIRECTORY"):
        dir_flags |= os.O_DIRECTORY
    if hasattr(os, "O_NOFOLLOW"):
        dir_flags |= os.O_NOFOLLOW
        file_flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        dir_flags |= os.O_CLOEXEC
        file_flags |= os.O_CLOEXEC
    try:
        dirfd = os.open(os.fspath(parent), dir_flags)
    except OSError as exc:
        raise _NotRecorded from exc
    try:
        if created_parent:
            os.fchmod(dirfd, 0o700)
        fd = os.open(path.name, file_flags, 0o600, dir_fd=dirfd)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            os.fchmod(fd, 0o600)
            if os.fstat(fd).st_size + len(line) > FEEDBACK_MAX_BYTES:
                raise _NotRecorded
            view = line
            while view:
                count = os.write(fd, view)
                if count <= 0:
                    raise _NotRecorded
                view = view[count:]
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
    except OSError as exc:
        raise _NotRecorded from exc
    finally:
        os.close(dirfd)
