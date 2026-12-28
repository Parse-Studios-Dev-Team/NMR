"""MCP tool handlers. Snapshot numbers are copied from HTTP, never computed here."""

from __future__ import annotations

import base64
import json
import re
import threading
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
import local_read
import partial_gate
import personal_mode
import privacy_gate
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient, raise_for_api_status, tool_error
from runway_mask import mask_runway


def reset_current_account() -> None:
    """Test hook. Rules do not default to a session account, so there is nothing to clear."""
    return None


def get_server_capabilities() -> dict[str, Any]:
    return {
        "name": "nmr-v2-mcp",
        "status": "slim",
        "owner": "accountant",
        "identity": "automation",
        "balance": "get_snapshot",
        "clients": ["claude", "cursor", "codex", "any-mcp"],
        "tools": list(REGISTERED_TOOLS),
        "registered": list(REGISTERED_TOOLS),
        "note": "One catalog for every client. MCP does not compute balances.",
        "household_account_ids": (
            "configured" if local_read.household_account_ids() else "missing"
        ),
    }


def get_auth_status(client: NmrHttpClient) -> dict[str, Any]:
    profile = client.me()
    return {
        "authenticated": True,
        "username": profile["username"],
        "mode": "agent",
        "can_write": True,
        "write_scope": "reconciliation",
    }


def add_transactions(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """Import a batch. Matching rows are skipped unless allow_duplicates is true.

    A row matches an existing cleared or in-flight bank row on posted_on or
    occurred_on, amount, and normalized payee (case, punctuation, and extra
    whitespace ignored). The HTTP response reports matched_existing (count)
    and matched_existing_ids. allow_duplicates inserts genuine repeats.
    import_key + client_id replay stays idempotent either way.
    """
    return client.add_transactions(payload)


def list_transactions(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.list_transactions(params)


def read_transactions(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.read_transactions(params)


def read_month_summary(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.read_month_summary(int(params["account_id"]), str(params["month"]))


def read_balances(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.read_balances(params)


def get_transaction(client: NmrHttpClient, entry_id: int) -> dict[str, Any]:
    return client.get_transaction(entry_id)


def apply_projection(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.apply_projection(payload)


_CLOSED_WHAT_IF = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to run what-if scenarios.",
}
_HYPOTHETICAL_CUE = re.compile(
    r"what[\s-]*if|hypothetical|suppose|supposing|"
    r"if\s+i\s+(?:spend|add|pay|save|move|transfer|put|take|withdraw|deposit|earn)|"
    r"(?:can|could)\s+i\s+afford",
    re.IGNORECASE,
)
_MONEY_TOKEN = re.compile(
    r"\$\s*-?\d[\d,]*(?:\.\d+)?|(?<![\d-])-?\d+\.\d+|(?<![\d-])-?\d{1,7}(?![\d-])"
)
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _bearer_is_agent(token: object) -> bool:
    """True when the bearer payload is an agent token. A bad token is not one.

    The signature is not checked here. The HTTP route still requires an owner
    password session, so a forged claim can only refuse a what-if.
    """
    if not isinstance(token, str):
        return False
    parts = token.split(".")
    if len(parts) != 3 or not parts[1]:
        return False
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(payload, dict) and bool(payload.get("agt"))


def _what_if_refused(client: NmrHttpClient) -> bool:
    """Masked sessions do not receive a caller-chosen offset.

    Customer mode also refuses an agent token. Personal mode allows the
    unmasked owner, including that owner's agent and the bootstrap admin.
    """
    if privacy_gate.masks_session(client):
        return True
    if personal_mode.personal_deployment():
        return False
    return _bearer_is_agent(getattr(client, "token", None))


def _hypothetical_amount(question: str) -> bool:
    """A what-if question that names an amount the caller chose."""
    if not _HYPOTHETICAL_CUE.search(question):
        return False
    stripped = _ISO_DATE.sub(" ", question)
    for match in _MONEY_TOKEN.finditer(stripped):
        token = match.group(0).replace("$", "").replace(",", "").strip()
        if re.fullmatch(r"(?:19|20)\d{2}", token):
            continue
        return True
    return False


def forecast_what_if(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """POST /api/projection/what-if. A masked session gets one closed refusal.

    The refusal does not depend on the amount. A personal-mode owner, including
    that owner's agent and the bootstrap admin, gets the forecast the server
    sent. Customer mode still refuses an agent token.
    """
    if _what_if_refused(client):
        return dict(_CLOSED_WHAT_IF)
    body = client.forecast_what_if(payload)
    if isinstance(body, dict) and body.get("status") == 403:
        return dict(_CLOSED_WHAT_IF)
    return body


def forward_runway(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """Read-only cash walk. Masked for every caller, including the owner."""
    if payload.get("account_id") is None:
        return tool_error(400, "BAD_ARGUMENTS", "account_id is required")
    params: dict[str, Any] = {"account_id": int(payload["account_id"])}
    if payload.get("horizon_days") is not None:
        params["horizon_days"] = int(payload["horizon_days"])
    if payload.get("step"):
        params["step"] = str(payload["step"])
    if payload.get("goal_date"):
        params["goal_date"] = str(payload["goal_date"])
    body = client.get_runway(params)
    if isinstance(body, dict) and isinstance(body.get("status"), int) and body["status"] >= 400:
        return body
    if partial_gate.active():
        return body
    return mask_runway(body, mask_names=privacy_gate.masks_session(client))


_CLEAR_CODE = re.compile(r"^[A-Z0-9_]{1,40}$")
_HANDLE_FLOOR = 2**30
_CLOSED_CODES = {"ACCESS_DENIED": "access_denied"}
_ORACLE_CODES = frozenset({"amount_mismatch", "no_match", "ambiguous"})
_DROPPED_ROW_IDS = frozenset({"entryid", "ledgerentryid", "rowid"})
_BAND = re.compile(
    r"^-?(?:0-10|10-50|50-100|100-500|500-1000|1000-5000|5000-10000|"
    r"10000-50000|50000-100000|100000\+)$"
)


def _closed_clear_shell() -> dict[str, Any]:
    return {"account_id": None, "results": []}


def _closed_reason(status_code: int) -> dict[str, Any]:
    """A reason code and nothing else. Detail text does not leave the tool."""
    if status_code == 422:
        code = "too_many_items"
    elif status_code in {403, 404}:
        code = "access_denied"
    elif status_code == 400:
        code = "bad_request"
    else:
        code = "request_failed"
    return {"status": status_code, "code": code}


def _dropped_row_id(name: object) -> bool:
    folded = re.sub(r"[^a-z0-9]", "", str(name).lower())
    return folded in _DROPPED_ROW_IDS


def _clear_posted_error(body: dict[str, Any]) -> bool:
    status_code = body.get("status")
    return isinstance(status_code, int) and not isinstance(status_code, bool) and status_code >= 400 and "code" in body


def _present_error(body: dict[str, Any]) -> dict[str, Any]:
    """Status and code only. Detail is caller text and does not pass through."""
    shown: dict[str, Any] = {}
    status_code = body.get("status")
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        shown["status"] = status_code
    code = body.get("code")
    if isinstance(code, str) and _CLEAR_CODE.fullmatch(code):
        shown["code"] = _CLOSED_CODES.get(code, code)
    if shown.get("code") == "access_denied":
        return _closed_reason(int(shown.get("status") or 403))
    return shown


def _present_clear_item(item: dict[str, Any]) -> dict[str, Any]:
    if item.get("status") == 404 and item.get("code") == "ACCESS_DENIED":
        return {"status": 404, "code": "ACCESS_DENIED", "detail": "Access denied"}
    code = item.get("code")
    if code in _ORACLE_CODES:
        code = "not_cleared"
    row: dict[str, Any] = {}
    if code is not None:
        row["code"] = code
    status = item.get("status")
    personal = privacy_gate._personal_deployment()
    if isinstance(status, str) and _BAND.fullmatch(status) and not personal:
        row["status"] = status
    elif "amount" in item:
        row["status"] = privacy_gate._ai_amount(item.get("amount"))
    if row.get("code") == "cleared":
        handle = item.get("id")
        if privacy_gate.looks_like_sealed_handle(handle):
            row["id"] = handle
    return row


def present_clear_posted(body: dict[str, Any]) -> dict[str, Any]:
    """Verdict only. A cleared row is a new session handle, never a ledger id.

    An error body keeps its code and drops detail. Alias row ids are omitted
    rather than turned into a count band.
    """
    if not isinstance(body, dict):
        return _closed_clear_shell()
    if _clear_posted_error(body):
        return _present_error(body)
    if not privacy_gate.masks_session():
        return body
    results: list[dict[str, Any]] = []
    for item in body.get("results") or []:
        if not isinstance(item, dict):
            continue
        cleaned = {key: value for key, value in item.items() if not _dropped_row_id(key)}
        results.append(_present_clear_item(cleaned))
    return {"account_id": body.get("account_id"), "results": results}


def clear_posted(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """POST /api/ledger/clear-posted. Errors are a reason code, not the backend text."""
    if not isinstance(payload, dict):
        return _closed_clear_shell()
    try:
        body = client.clear_posted(payload)
    except httpx.HTTPStatusError as exc:
        status_code = getattr(exc.response, "status_code", None)
        if isinstance(status_code, int):
            return _closed_reason(status_code)
        return _closed_reason(503)
    except Exception:
        return _closed_reason(503)
    if not isinstance(body, dict):
        return _closed_clear_shell()
    return present_clear_posted(body)


def update_transaction(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    entry_id = payload["id"]
    patch = {key: value for key, value in payload.items() if key != "id"}
    return client.update_transaction(entry_id, patch)


_UNIFORM_DELETE_REFUSAL = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}


def _delete_backend_id(entry_id: object) -> int | None:
    """Ledger id for DELETE. A sealed handle opens to its row. This is not an allow."""
    if isinstance(entry_id, bool):
        return None
    if isinstance(entry_id, int) and entry_id > 0:
        return entry_id
    if not privacy_gate.looks_like_sealed_handle(entry_id):
        return None
    return privacy_gate.delete_row_id(entry_id)


def delete_transaction(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """DELETE /api/ledger/{id}?confirm=true with this client's token.

    The backend authorizes the delete. A refusal becomes the one 403 body.
    The success body is whatever the backend returned; the server masks it
    with the other tool results before the agent sees it.
    """
    if payload.get("confirm") is not True:
        return tool_error(400, "CONFIRM_REQUIRED", "confirm: true is required. Ask the user before deleting.")
    entry_id = _delete_backend_id(payload.get("id"))
    if entry_id is None:
        return dict(_UNIFORM_DELETE_REFUSAL)
    response = client._request(
        "DELETE",
        f"/api/ledger/{entry_id}",
        headers=client._headers,
        params={"confirm": "true"},
    )
    status_code = int(getattr(response, "status_code", 0) or 0)
    if status_code in {403, 404}:
        request = getattr(response, "request", None)
        if request is None:
            request = httpx.Request("DELETE", "http://nmr.invalid/")
        raise httpx.HTTPStatusError(
            json.dumps(_UNIFORM_DELETE_REFUSAL),
            request=request,
            response=response,
        )
    if status_code < 200 or status_code >= 300:
        raise_for_api_status(response)
    body = response.json()
    return body if isinstance(body, dict) else {}


def remove_import_batch(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    body = {
        key: payload[key]
        for key in ("account_id", "import_key", "occurred_on_to", "confirm")
        if key in payload
    }
    return client.remove_import_batch(body)


def dismiss_duplicate_pair(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.dismiss_duplicate_pair(payload)


def budget_guard_rebalance(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """Dry-run unless proposal_id is set, in which case that proposal is applied."""
    if payload.get("proposal_id") is not None:
        return client.apply_budget_guard(payload)
    return client.rebalance_budget_guard(payload)


def assign_envelope(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.assign_envelope(payload)


def list_envelopes(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.get_envelopes(params["account_id"], params["month"])


def list_envelope_history(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.get_envelope_history(params)


def _masked_tool_error(body: dict[str, Any]) -> bool:
    status_code = body.get("status")
    return isinstance(status_code, int) and status_code >= 400 and "code" in body


_NEUTRAL_STATUS = "masked"
_FLOOR_STATUS = frozenset({"floor_ok", "below_floor", "unknown"})
_BAND = re.compile(
    r"^-?(?:0-10|10-50|50-100|100-500|500-1000|1000-5000|5000-10000|"
    r"10000-50000|50000-100000|100000\+)$"
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_CATEGORY_TOKEN = re.compile(r"^Category-\d+$")
# caller -> category name -> Category-N. Not one table for the whole process.
_category_tokens: dict[str, dict[str, str]] = {}
_token_lock = threading.Lock()


def _money(value: object) -> str:
    """Customer deployments keep a dollar range. Personal NMR sends exact cents.

    An existing band stays a band on a customer deployment. Personal NMR does
    not pass a band through. Anything else fails closed.
    """
    if isinstance(value, dict):
        if "status" in value:
            return _money(value.get("status"))
        return "unknown"
    personal = privacy_gate._personal_deployment()
    if isinstance(value, str):
        stripped = value.strip()
        if stripped == "unknown" or (not personal and _BAND.fullmatch(stripped)):
            return stripped
    try:
        return privacy_gate._ai_amount(value)
    except (InvalidOperation, ValueError, TypeError):
        return "unknown"


def _money_status(value: object) -> dict[str, str]:
    """A band under an exact key, so the privacy gate does not turn it into free text."""
    return {"status": _money(value)}


def _exact_decimal(value: object) -> Decimal | None:
    if isinstance(value, dict):
        for key in ("projected", "amount", "status"):
            if key in value:
                return _exact_decimal(value.get(key))
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or _BAND.fullmatch(stripped) or stripped == "unknown":
            return None
        value = stripped.replace(",", "").replace("$", "").replace("\u2212", "-")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _remember_category(caller: str, name: object) -> None:
    """One table per caller. A second caller does not continue the first caller's numbers."""
    if not isinstance(name, str):
        return
    cleaned = name.strip()
    if not cleaned or _CATEGORY_TOKEN.fullmatch(cleaned):
        return
    with _token_lock:
        table = _category_tokens.setdefault(caller, {})
        if cleaned not in table:
            table[cleaned] = f"Category-{len(table) + 1}"


def _date(value: object) -> str | None:
    if isinstance(value, str) and _ISO_DATE.fullmatch(value):
        return value
    return None


def _month(value: object) -> str | None:
    if isinstance(value, str) and _MONTH.fullmatch(value):
        return value
    return None


def _account_id(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _floor_status(projected: object, floor: object, existing: object) -> str:
    left = _exact_decimal(projected)
    right = _exact_decimal(floor)
    if left is not None and right is not None:
        return "floor_ok" if left >= right else "below_floor"
    if isinstance(existing, dict):
        status = existing.get("status")
        if isinstance(status, str) and status in _FLOOR_STATUS:
            return status
    if isinstance(existing, str) and existing in _FLOOR_STATUS:
        return existing
    return "unknown"


def _low_point(low: object) -> dict[str, Any]:
    if not isinstance(low, dict):
        return {"date": None, "status": "unknown"}
    if low.get("projected") is None and "status" in low:
        status = _money(low.get("status"))
    elif low.get("projected") is None:
        status = "unknown"
    else:
        status = _money(low.get("projected"))
    return {"date": _date(low.get("date")), "status": status}


def _closed_snapshot(account_id: object) -> dict[str, Any]:
    """Masked shell. Used when the body cannot be masked. The body is not copied."""
    return {
        "account_id": _account_id(account_id),
        "date": None,
        "month": None,
        "available": {"status": "unknown"},
        "projected": {"status": "unknown"},
        "low_point": {"date": None, "status": "unknown"},
        "floor": {"status": "unknown"},
        "envelopes": [],
        "envelope_count": {"status": "unknown"},
        "ready_to_assign": {"status": "unknown"},
        "held_for_next_rent": {"status": "unknown"},
        "safe_to_assign": {"status": "unknown"},
    }


def _owner_envelope_status(row: dict[str, Any]) -> str:
    """Overspent when remaining is negative, matching the app envelope status."""
    remaining = row.get("remaining")
    try:
        if remaining is not None and Decimal(str(remaining)) < 0:
            return "overspent"
    except (InvalidOperation, ValueError, TypeError):
        pass
    over = row.get("over")
    try:
        if over is not None and Decimal(str(over)) > 0:
            return "overspent"
    except (InvalidOperation, ValueError, TypeError):
        pass
    status = row.get("status")
    if isinstance(status, str) and status.strip() and status.strip() != "ok":
        return status.strip()
    return "ok"


def _owner_morning_envelopes(rows: list[Any]) -> list[dict[str, Any]]:
    shown: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        shown.append(
            {
                "id": row.get("id"),
                "category": row.get("category"),
                "status": _owner_envelope_status(row),
            }
        )
    return shown


def _masked_morning_envelopes(rows: list[Any], caller: str) -> list[dict[str, Any]]:
    shown: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        category = row.get("category")
        _remember_category(caller, category)
        token = category if isinstance(category, str) and _CATEGORY_TOKEN.fullmatch(category) else None
        if token is None:
            token = privacy_gate._label_token(category, "Category")
        shape = {"category": token, "status": _NEUTRAL_STATUS}
        shown.append({"id": privacy_gate._issue_handle(shape, kind="category"), **shape})
    return shown


def present_morning_snapshot(body: dict[str, Any], *, caller: str = "") -> dict[str, Any]:
    """Owner sessions keep real envelopes. Masked sessions keep distinct category tokens.

    Neither path pads the list with identical placeholder rows.
    """
    if _masked_tool_error(body):
        return body
    low = body.get("low_point") if isinstance(body.get("low_point"), dict) else None
    safe = body.get("safe_to_assign") if isinstance(body.get("safe_to_assign"), dict) else {}
    projected = None if low is None else low.get("projected")
    if projected is None and isinstance(low, dict) and "status" in low:
        projected = low.get("status")
    floor = safe.get("floor") if isinstance(safe, dict) else None
    rows = list(body.get("envelopes") or [])
    owner = caller == "owner" or not privacy_gate.masks_session() or partial_gate.active()
    if owner:
        envelopes = _owner_morning_envelopes(rows)
        envelope_count: Any = len(envelopes)
        available = body.get("available")
        projected_value = body.get("projected")
        ready = body.get("ready_to_assign")
        held = body.get("held_for_next_rent")
        amount = safe.get("amount") if isinstance(safe, dict) else body.get("safe_to_assign")
        when = body.get("as_of") if body.get("as_of") is not None else body.get("date")
        return {
            "account_id": _account_id(body.get("account_id")),
            "date": _date(when),
            "month": _month(body.get("month")),
            "available": available,
            "projected": projected_value,
            "low_point": low if isinstance(low, dict) else {"date": None, "projected": None},
            "floor": floor,
            "envelopes": envelopes,
            "envelope_count": envelope_count,
            "ready_to_assign": ready,
            "held_for_next_rent": held,
            "safe_to_assign": amount,
        }
    envelopes = _masked_morning_envelopes(rows, caller)
    envelope_count = privacy_gate._count_range(len(envelopes))
    amount = safe.get("amount") if isinstance(safe, dict) else body.get("safe_to_assign")
    when = body.get("as_of") if body.get("as_of") is not None else body.get("date")
    return {
        "account_id": _account_id(body.get("account_id")),
        "date": _date(when),
        "month": _month(body.get("month")),
        "available": _money_status(body.get("available")),
        "projected": _money_status(body.get("projected")),
        "low_point": _low_point(low),
        "floor": {"status": _floor_status(projected, floor, body.get("floor"))},
        "envelopes": envelopes,
        "envelope_count": {"status": envelope_count},
        "ready_to_assign": _money_status(body.get("ready_to_assign")),
        "held_for_next_rent": _money_status(body.get("held_for_next_rent")),
        "safe_to_assign": _money_status(amount),
    }


def _caller_key(client: Any) -> str:
    """Per-caller bucket. A missing identity does not fall into one shared table."""
    explicit = getattr(client, "caller_id", None)
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    me = getattr(client, "me", None)
    if callable(me):
        try:
            profile = me()
        except Exception:
            profile = None
        if isinstance(profile, dict) and profile.get("id") is not None:
            return "user:" + str(profile["id"])
    return "anon:" + str(id(client))


def morning_snapshot(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    """Masked view of GET /api/accounts/{id}/morning-snapshot. Does not recompute balances.

    Every success body is masked again, including one that is already partly or
    fully banded. A body that cannot be masked is replaced with a closed shell.
    """
    account_id = params.get("account_id")
    previous = privacy_gate.bind_client(client)
    try:
        try:
            body = client.get_morning_snapshot(int(account_id))
        except Exception:
            return _closed_snapshot(account_id)
        if _masked_tool_error(body):
            return body
        if not isinstance(body, dict):
            return _closed_snapshot(account_id)
        try:
            exact = partial_gate.active() or not privacy_gate.masks_session(client)
            caller = "owner" if exact else _caller_key(client)
            return present_morning_snapshot(body, caller=caller)
        except Exception:
            return _closed_snapshot(account_id)
    finally:
        privacy_gate.bind_client(previous)


def get_ready_to_assign(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    body = client.get_envelopes(params["account_id"], params["month"])
    return {
        "account_id": body["account_id"],
        "month": body["month"],
        "ready_to_assign": body["ready_to_assign"],
    }


def close_month(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.close_month(payload)


def upsert_scheduled(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    scheduled_id = payload.get("id")
    if scheduled_id is not None:
        patch = {key: value for key, value in payload.items() if key != "id"}
        return client.update_scheduled(scheduled_id, patch)
    return client.create_scheduled(payload)


def list_scheduled(client: NmrHttpClient, params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    return client.list_scheduled(params.get("account_id"))


def stop_scheduled(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("confirm") is not True:
        return tool_error(
            400,
            "CONFIRM_REQUIRED",
            "confirm: true is required. Ask the user before stopping future planned rows.",
        )
    return client.stop_scheduled_future(payload["id"])


def list_categories(client: NmrHttpClient) -> dict[str, Any]:
    return client.list_categories()


def merge_categories(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.merge_categories(payload)


def list_category_rules(client: NmrHttpClient, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    account_id = None if not payload else payload.get("account_id")
    return client.list_category_rules(account_id)


def create_category_rule(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """Account-scoped only. account_id is required.

    Global rules are an admin HTTP action. This tool never copies a rule onto
    every account the caller owns, and it does not default to the last account.
    """
    if payload.get("is_global"):
        detail = "global rules are an admin HTTP action; this tool requires account_id"
        return tool_error(400, "GLOBAL_RULES_HTTP_ONLY", detail)
    body = {key: value for key, value in payload.items() if key != "is_global"}
    if body.get("account_id") is None:
        detail = "account_id is required. This tool does not apply a rule to every account."
        return tool_error(400, "ACCOUNT_ID_REQUIRED", detail)
    return client.create_category_rule(body)


def explain_category(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.explain_category(payload)


def apply_rules(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"account_id": payload["account_id"]}
    if "scope" in payload:
        body["scope"] = payload["scope"]
    if "dry_run" in payload:
        body["dry_run"] = payload["dry_run"]
    return client.apply_rules(body)


def categorize_rows(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.categorize_rows({"rows": list(payload.get("rows") or [])})


def suggest_category(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.suggest_category(payload)


def suggest_month_plan(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.suggest_month_plan(payload)


_CLOSED_RECONCILE = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to reconcile statements.",
}


def _reconcile_failed(body: object) -> bool:
    if not isinstance(body, dict):
        return True
    status_code = body.get("status")
    return isinstance(status_code, int) and not isinstance(status_code, bool) and status_code >= 400


def reconcile_statement(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """POST /api/statements/reconcile with this client's own token.

    The backend is the only authority. This tool does not read the carve-out,
    the role, or the credential. A masked success is the same banded verdict
    every other masked tool returns. A 403 is one closed refusal. Any other
    backend error is the error the backend returned.
    """
    body = client.reconcile_statement(payload)
    if isinstance(body, dict) and body.get("status") == 403:
        return dict(_CLOSED_RECONCILE)
    if privacy_gate.masks_session(client) and not _reconcile_failed(body):
        return privacy_gate.present_reconcile(body)
    return body


def record_statement(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.record_statement(payload)


def create_client_account(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.create_client_account(payload)


def import_bank_feed(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    return client.import_bank_feed(payload)


def get_reconciliation(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.get_reconciliation(params["account_id"], params["period_end"])


def export_month_package(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.export_month_package(int(params["account_id"]), str(params["month"]))


def send_package_to_accountant(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.send_package_to_accountant(int(params["account_id"]), str(params["month"]))


def answer_cpa_followup(client: NmrHttpClient, params: dict[str, Any]) -> dict[str, Any]:
    return client.answer_cpa_followup(
        int(params["account_id"]),
        str(params["question_type"]),
        str(params["period"]),
    )


def privacy_status(client: NmrHttpClient) -> dict[str, Any]:
    """HTTP body only. MCP does not invent a second privacy report."""
    return client.privacy_status()


def _tool_error(code: str, message: str) -> dict[str, Any]:
    return tool_error(400, code, message)


def _http_status_error(result: dict[str, Any]) -> bool:
    """True for an HTTP error status. A ledger status such as cleared is not one."""
    if result.get("error"):
        return True
    status = result.get("status")
    if isinstance(status, bool) or status is None:
        return False
    if isinstance(status, int):
        return status >= 400
    if isinstance(status, str) and status.isdecimal():
        return int(status) >= 400
    return False


def ask_owner(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("account_id") is None:
        return _tool_error("BAD_ARGUMENTS", "account_id is required")
    body = client.owner_questions(int(payload["account_id"]), payload.get("month"))
    if isinstance(body.get("status"), int) and body["status"] >= 400:
        return body
    return {"ok": True, **body}


def apply_owner_answers(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """File the owner's answers with one categorize_rows call.

    Every call reaches the backend, so the caller's authorization runs.
    Results are not cached across identities.
    """
    answers = payload.get("answers")
    if not isinstance(answers, list) or not answers:
        return _tool_error("BAD_ARGUMENTS", "answers is required")
    rows: list[dict[str, Any]] = []
    for item in answers:
        if not isinstance(item, dict) or item.get("id") is None:
            return _tool_error("BAD_ARGUMENTS", "each answer needs an id")
        row: dict[str, Any] = {"id": int(item["id"])}
        if item.get("category_id") is not None:
            row["category_id"] = int(item["category_id"])
        elif str(item.get("category") or "").strip():
            row["category"] = str(item["category"]).strip()
        else:
            return _tool_error("BAD_ARGUMENTS", "each answer needs a category")
        rows.append(row)
    result = categorize_rows(client, {"rows": rows})
    if _http_status_error(result):
        return result
    changed = result.get("changed")
    return {"ok": True, "changed": changed, "results": result.get("results"), "writes": changed}


def voice_query(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """Read-only. The spoken sentence is the balance or the what-if forecast answer."""
    question = str(payload.get("question") or "").strip()
    if not question:
        return _tool_error("BAD_ARGUMENTS", "question is required")
    if payload.get("account_id") is None:
        return _tool_error("BAD_ARGUMENTS", "account_id is required")
    account_id = int(payload["account_id"])
    what_if = payload.get("what_if")
    if what_if or _hypothetical_amount(question):
        if _what_if_refused(client):
            return dict(_CLOSED_WHAT_IF)
    if what_if:
        forecast = client.forecast_what_if(
            {
                "account_id": account_id,
                "horizon_date": payload.get("horizon") or "2026-12-31",
                "items": what_if,
            }
        )
        if isinstance(forecast, dict) and forecast.get("status") == 403:
            return dict(_CLOSED_WHAT_IF)
        if isinstance(forecast, dict) and isinstance(forecast.get("status"), int) and forecast["status"] >= 400:
            return forecast
        return {
            "ok": True,
            "spoken_answer": forecast.get("answer"),
            "writes": 0,
            "forecast": {
                "baseline_projected": forecast.get("baseline_projected"),
                "what_if_projected": forecast.get("what_if_projected"),
            },
        }
    balances = client.read_balances({"account_id": account_id, "as_of": payload.get("as_of")})
    if isinstance(balances.get("status"), int) and balances["status"] >= 400:
        return balances
    rows = balances.get("accounts") or balances.get("balances") or []
    row = next(
        (item for item in rows if item.get("id", item.get("account_id")) == account_id),
        None,
    )
    available = None if row is None else row.get("available")
    spoken = f"Available is {available}."
    return {"ok": True, "spoken_answer": spoken, "available": available, "writes": 0}


PRIVACY_STATUS_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
    "description": "No arguments. Reads sourced privacy facts for this install.",
}

PRIVACY_STATUS_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "facts",
        "public_internet",
        "public_internet_check",
        "public_internet_basis",
        "status_means",
        "plain_summary",
    ],
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["topic", "status", "statement", "source"],
                "properties": {
                    "topic": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["yes", "no", "partial", "unknown"],
                    },
                    "statement": {"type": "string"},
                    "source": {
                        "type": "string",
                        "description": "A config key, code path, or docs file that supports the statement.",
                    },
                },
            },
        },
        "public_internet": {
            "type": "boolean",
            "description": "Best-effort. True when the bind address or a configured URL host looks public.",
        },
        "public_internet_check": {"type": "string", "const": "best-effort"},
        "public_internet_basis": {"type": "string"},
        "status_means": {"type": "string"},
        "plain_summary": {
            "type": "string",
            "description": "Short sentences for the owner. Same facts as the list above.",
        },
    },
}


def get_snapshot(
    client: NmrHttpClient,
    as_of: date | None = None,
    account_id: int | None = None,
) -> dict[str, Any]:
    day = as_of or date.today()
    accounts = []
    upcoming: list[dict[str, Any]] = []
    envelope_payloads: list[dict[str, Any]] = []
    month = day.strftime("%Y-%m")
    listed = client.list_accounts()
    allowed = local_read.household_account_ids()
    # An empty list is the backend's fail-closed result. Dropping here as well
    # would hide accounts the API still returned, which tests and a password
    # session rely on. A non-empty list is a second check before unmasking.
    if allowed:
        selected = [
            account
            for account in listed
            if isinstance(account.get("id"), int) and account["id"] in allowed
        ]
    else:
        selected = list(listed)
    if account_id is not None:
        selected = [account for account in selected if account.get("id") == account_id]
        if not selected:
            return tool_error(403, "ACCESS_DENIED", "Access denied")
    for account in selected:
        balance = client.get_balance(account["id"], as_of=day)
        accounts.append(
            {
                "id": account["id"],
                "account_id": account["id"],
                "name": account["name"],
                "account_name": account.get("name"),
                "account_type": account.get("type"),
                "available": balance["available"],
                "projected": balance["projected"],
                "statement_period_end": balance["period_end"],
                "statement_ending_balance": balance["ending_balance"],
            }
        )
        projection = client.get_projection(account["id"])
        upcoming.extend(list(projection.get("upcoming") or []))
        envelope_payloads.append(client.get_envelopes(account["id"], month))
    ready_to_assign: Any = "0.00"
    envelopes: list[dict[str, Any]] = []
    if len(envelope_payloads) == 1:
        ready_to_assign = envelope_payloads[0]["ready_to_assign"]
        envelopes = list(envelope_payloads[0]["envelopes"])
    elif envelope_payloads:
        ready_to_assign = [
            {"account_id": item["account_id"], "amount": item["ready_to_assign"]}
            for item in envelope_payloads
        ]
        for item in envelope_payloads:
            envelopes.extend(list(item["envelopes"]))
    return {
        "accounts": accounts,
        "ready_to_assign": ready_to_assign,
        "envelopes": envelopes,
        "upcoming": upcoming,
        "month": month,
    }


def _occurrence_row_id(value: object) -> int | None:
    """Ledger id for one occurrence write. A masked session accepts only a sealed handle."""
    if isinstance(value, bool):
        return None
    if privacy_gate.masks_session():
        if not privacy_gate.looks_like_sealed_handle(value):
            return None
        return privacy_gate.delete_row_id(value)
    if isinstance(value, int) and value > 0:
        return value
    if privacy_gate.looks_like_sealed_handle(value):
        return privacy_gate.delete_row_id(value)
    return None


def _occurrence_call(response: Any, echo: dict[str, Any]) -> dict[str, Any]:
    status_code = int(getattr(response, "status_code", 0) or 0)
    if status_code < 200 or status_code >= 300:
        return privacy_gate.present_occurrence_result(
            {"status": status_code or 503, "code": "not_applied"},
            echo,
        )
    try:
        body = response.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return privacy_gate.present_occurrence_result({"status": 503, "code": "not_applied"}, echo)
    return privacy_gate.present_occurrence_result(body, echo)


def match_scheduled_occurrence(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """POST /api/scheduled/occurrences/match. The backend decides the accounts.

    A masked result is a verdict and the handles the caller already held.
    Exact amounts, payees, dates, and row ids stay on the server.
    """
    if not isinstance(payload, dict) or payload.get("confirm") is not True:
        return privacy_gate.present_occurrence_result(
            {"status": 400, "code": "CONFIRM_REQUIRED"},
            payload if isinstance(payload, dict) else None,
        )
    occurrence_id = _occurrence_row_id(payload.get("occurrence_id"))
    bank_entry_id = _occurrence_row_id(payload.get("bank_entry_id"))
    if occurrence_id is None or bank_entry_id is None:
        return privacy_gate.present_occurrence_result({"status": 403, "code": "ACCESS_DENIED"}, payload)
    response = client.match_scheduled_occurrence(
        occurrence_id,
        bank_entry_id,
        override=payload.get("override") is True,
    )
    return _occurrence_call(response, payload)


def skip_scheduled_occurrence(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """POST /api/scheduled/occurrences/skip. One date, not the schedule."""
    if not isinstance(payload, dict) or payload.get("confirm") is not True:
        return privacy_gate.present_occurrence_result({"status": 400, "code": "CONFIRM_REQUIRED"})
    occurrence_id = _occurrence_row_id(payload.get("occurrence_id"))
    if occurrence_id is None:
        return privacy_gate.present_occurrence_result({"status": 403, "code": "ACCESS_DENIED"}, payload)
    response = client.skip_scheduled_occurrence(occurrence_id)
    return _occurrence_call(response, payload)


def unmatch_scheduled_occurrence(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """POST /api/scheduled/occurrences/unmatch. Restores both rows on the server."""
    if not isinstance(payload, dict) or payload.get("confirm") is not True:
        return privacy_gate.present_occurrence_result({"status": 400, "code": "CONFIRM_REQUIRED"})
    occurrence_id = _occurrence_row_id(payload.get("occurrence_id"))
    if occurrence_id is None:
        return privacy_gate.present_occurrence_result({"status": 403, "code": "ACCESS_DENIED"}, payload)
    response = client.unmatch_scheduled_occurrence(occurrence_id)
    return _occurrence_call(response, payload)


def unskip_scheduled_occurrence(client: NmrHttpClient, payload: dict[str, Any]) -> dict[str, Any]:
    """POST /api/scheduled/occurrences/unskip. A matched date stays matched."""
    if not isinstance(payload, dict) or payload.get("confirm") is not True:
        return privacy_gate.present_occurrence_result({"status": 400, "code": "CONFIRM_REQUIRED"})
    occurrence_id = _occurrence_row_id(payload.get("occurrence_id"))
    if occurrence_id is None:
        return privacy_gate.present_occurrence_result({"status": 403, "code": "ACCESS_DENIED"}, payload)
    response = client.unskip_scheduled_occurrence(occurrence_id)
    return _occurrence_call(response, payload)
