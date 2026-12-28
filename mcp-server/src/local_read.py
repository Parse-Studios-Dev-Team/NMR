"""Opt-in local read profile for one owner stdio process.

Off unless ``NMR_LOCAL_READ`` is exactly ``stdio``. A missing flag stays on the
masked profile. Local mode also requires all of the following. Anything else
fails closed: the tool returns an error and does not reveal amounts.

- ``NMR_MCP_TRANSPORT`` is exactly ``stdio``, and ``note_transport`` recorded
  that same value. Noting stdio while the variable is unset does not count.
- ``NMR_LOCAL_READ_ENTRY`` is exactly ``owner``. Only ``bin/run-stdio-owner``
  sets that. Louis, the coordinator, the HTTP server, and the Docker image do
  not.
- ``NMR_MCP_RUNTIME`` is unset. The Docker image sets it so the flag is ignored
  there.
- ``GET /health`` says this backend is the personal deployment.
- ``NMR_HOUSEHOLD_ACCOUNT_IDS`` is a non-empty list of account ids. Unset,
  empty, or malformed serves nothing unmasked.

The profile never opens a network listener. Owner writes are allowed only for
account ids on ``NMR_HOUSEHOLD_ACCOUNT_IDS``. Account ids that are not on the
allow list are dropped before a tool result. Nothing here writes amounts or
secrets to logs.
"""

from __future__ import annotations

import os
from typing import Any

FLAG = "NMR_LOCAL_READ"
ENABLED = "stdio"
TRANSPORT_ENV = "NMR_MCP_TRANSPORT"
ENTRY_ENV = "NMR_LOCAL_READ_ENTRY"
ENTRY_OWNER = "owner"
RUNTIME_ENV = "NMR_MCP_RUNTIME"
HOUSEHOLD_IDS_ENV = "NMR_HOUSEHOLD_ACCOUNT_IDS"
MASKED_ACCOUNT_LABEL = "Vendor"
ACCOUNT_TYPES = frozenset({"checking", "savings", "cash"})
WRITE_REFUSAL = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}

_transport: str | None = None


def note_transport(kind: str | None) -> None:
    """Record the transport ``main`` read from ``NMR_MCP_TRANSPORT``."""
    global _transport
    _transport = kind


def flag_mode() -> str:
    """``off``, ``on``, or ``malformed``. Unset and empty stay off."""
    raw = os.environ.get(FLAG)
    if raw is None or raw == "":
        return "off"
    if raw == ENABLED:
        return "on"
    return "malformed"


def transport_is_stdio() -> bool:
    """True only when main recorded stdio and the env names stdio.

    An unset ``NMR_MCP_TRANSPORT`` is not stdio. That keeps a hardcoded note
    from turning the check into a no-op.
    """
    if _transport != "stdio":
        return False
    return os.environ.get(TRANSPORT_ENV) == "stdio"


def owner_launcher() -> bool:
    return os.environ.get(ENTRY_ENV) == ENTRY_OWNER


def hosted_runtime() -> bool:
    """Docker and any other hosted MCP process set ``NMR_MCP_RUNTIME``."""
    return bool((os.environ.get(RUNTIME_ENV) or "").strip())


def household_account_ids() -> frozenset[int]:
    """Same fail-closed parse as the backend allow list.

    Only ASCII digits count. A superscript or other unicode number fails the
    whole value closed and does not raise.
    """
    raw = os.environ.get(HOUSEHOLD_IDS_ENV)
    if raw is None or not raw.strip():
        return frozenset()
    found: list[int] = []
    for piece in raw.split(","):
        token = piece.strip()
        if not token.isascii() or not token.isdecimal():
            return frozenset()
        try:
            value = int(token)
        except ValueError:
            return frozenset()
        if value <= 0:
            return frozenset()
        found.append(value)
    return frozenset(found)


def _personal_deployment() -> bool:
    import personal_mode

    return personal_mode.personal_deployment()


def profile() -> str:
    """``masked``, ``local``, or ``closed``.

    Closed means do not call the backend and do not return ledger amounts.
    """
    mode = flag_mode()
    if mode == "off":
        return "masked"
    if (
        mode != "on"
        or not transport_is_stdio()
        or not owner_launcher()
        or hosted_runtime()
        or not _personal_deployment()
        or not household_account_ids()
    ):
        return "closed"
    return "local"


def write_scope_refusal(arguments: Any) -> dict[str, Any] | None:
    """Refuse a local owner write whose account_id is outside the allow list."""
    allowed = household_account_ids()
    for account_id in _account_ids(arguments):
        if account_id not in allowed:
            return dict(WRITE_REFUSAL)
    return None


def _account_ids(node: Any) -> list[int]:
    found: list[int] = []
    if isinstance(node, dict):
        raw = node.get("account_id")
        if isinstance(raw, int) and not isinstance(raw, bool):
            found.append(raw)
        elif isinstance(raw, str) and raw.isascii() and raw.isdecimal():
            found.append(int(raw))
        for value in node.values():
            found.extend(_account_ids(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_account_ids(item))
    return found


def project_read(payload: Any) -> Any:
    """Household read result. Ids outside the allow list do not leave.

    A top-level account that is not allowlisted becomes the same closed 403
    as a write. Nested rows for those accounts are removed. A stray
    ``business`` key is stripped and is not a filter.
    """
    if isinstance(payload, dict) and isinstance(payload.get("status"), int) and payload["status"] >= 400:
        return payload
    allowed = household_account_ids()
    if _unlisted_account(payload, allowed):
        return dict(WRITE_REFUSAL)
    return _annotate(_drop_unlisted(payload, allowed), masked=False)


def stamp_masked_accounts(payload: Any) -> Any:
    """Masked label beside account fields. Amounts are left as the gate masked them."""
    return _annotate(payload, masked=True)


def _unlisted_account(node: Any, allowed: frozenset[int]) -> bool:
    if not isinstance(node, dict):
        return False
    raw = node.get("account_id")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw not in allowed:
        return True
    if (
        isinstance(node.get("id"), int)
        and not isinstance(node.get("id"), bool)
        and node.get("type") in ACCOUNT_TYPES
        and "payee" not in node
        and "amount" not in node
        and node["id"] not in allowed
    ):
        return True
    return False


def _account_id_value(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.isascii() and raw.isdecimal():
        return int(raw)
    return None


def _scrub_hidden_text(value: Any, hidden_names: list[str], *, blank: bool = False) -> Any:
    if not isinstance(value, str):
        return value
    folded = value.casefold()
    if any(name.casefold() in folded for name in hidden_names if name):
        return None if blank else "Transfer"
    return value


def _drop_unlisted(node: Any, allowed: frozenset[int]) -> Any:
    if isinstance(node, list):
        kept = []
        for item in node:
            if _unlisted_account(item, allowed):
                continue
            kept.append(_drop_unlisted(item, allowed))
        return kept
    if isinstance(node, dict):
        hidden_names: list[str] = []
        linked = node.get("linked")
        linked_hidden = isinstance(linked, dict) and _unlisted_account(linked, allowed)
        if linked_hidden and isinstance(linked.get("account_name"), str):
            hidden_names.append(linked["account_name"])
        transfer_id = _account_id_value(node.get("transfer_account_id"))
        transfer_hidden = transfer_id is not None and transfer_id not in allowed
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "business":
                continue
            if key == "linked" and linked_hidden:
                out[key] = {"redacted": True}
                continue
            if key == "linked_entry_id" and linked_hidden:
                out[key] = None
                continue
            if key == "transfer_account_id" and transfer_hidden:
                out[key] = None
                continue
            out[key] = _drop_unlisted(value, allowed)
        if hidden_names or transfer_hidden:
            out["payee"] = _scrub_hidden_text(out.get("payee"), hidden_names)
            if transfer_hidden:
                out["payee"] = "Transfer"
            if "memo" in out:
                scrubbed = _scrub_hidden_text(out.get("memo"), hidden_names, blank=True)
                if transfer_hidden or scrubbed is None:
                    # Owner read schemas type memo as a string. Drop hidden text
                    # instead of leaving a null the schema rejects.
                    out.pop("memo", None)
                else:
                    out["memo"] = scrubbed
        return out
    return node


def _annotate(node: Any, *, masked: bool) -> Any:
    if isinstance(node, list):
        return [_annotate(item, masked=masked) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _annotate(value, masked=masked) for key, value in node.items()}
    if not _carries_account(out):
        return out
    if masked:
        out["account_name"] = MASKED_ACCOUNT_LABEL
        out.pop("account_type", None)
    else:
        if "account_name" not in out and isinstance(out.get("name"), str):
            out["account_name"] = out["name"]
        kind = out.get("account_type")
        if kind not in ACCOUNT_TYPES:
            kind = out.get("type")
        if kind in ACCOUNT_TYPES:
            out["account_type"] = kind
        if (
            "account_id" not in out
            and isinstance(out.get("id"), int)
            and "available" in out
        ):
            out["account_id"] = out["id"]
    return out


def _carries_account(row: dict[str, Any]) -> bool:
    if "account_id" in row or "account_name" in row or "account_type" in row:
        return True
    if "available" in row and ("name" in row or "account_name" in row):
        return True
    if "payee" in row and "amount" in row:
        return True
    if "entries" in row or "spend_by_category" in row or "envelopes" in row:
        return True
    return False
