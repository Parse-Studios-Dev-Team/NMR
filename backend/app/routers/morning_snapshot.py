"""One read of the figures Louis's morning routines otherwise fetch separately.

Numbers are copied from the balance, envelope, and projection reads. This
route does not compute a second balance.

A non-owner session, including an agent token, sees distinct Category-N
tokens and the real envelope list. An owner password session keeps real
names and exact cents.
"""

import random
import re
import secrets
import threading
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.engine import Connection

from app.auth.deps import bearer_scheme, exact_owner_session, get_current_user
from app.auth.partial_gate import exact_account as partial_gate_exact_account
from app.database import get_db
from app.domain.balance import business_today, snapshot, snapshot_payload
from app.domain.budget_math import month_budget
from app.auth.personal_deployment import personal_deployment
from app.domain.egress_mask import ai_amount, amount_band
from app.domain.projection import account_projection
from app.routers.envelopes import _with_safe_to_assign
from app.utils.account_access import require_owned_account

router = APIRouter()

_HANDLE_FLOOR = 2**30
_NEUTRAL_STATUS = "masked"
_FLOOR_STATUS = frozenset({"floor_ok", "below_floor", "unknown"})
_BAND = re.compile(
    r"^-?(?:0-10|10-50|50-100|100-500|500-1000|1000-5000|5000-10000|"
    r"10000-50000|50000-100000|100000\+)$"
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_CATEGORY_TOKEN = re.compile(r"^Category-\d+$")
# caller id -> category name -> Category-N. Callers do not share one table.
_category_tokens: dict[str, dict[str, str]] = {}
_token_lock = threading.Lock()


def _over(remaining: str) -> str:
    amount = Decimal(str(remaining))
    shortfall = -amount if amount < 0 else Decimal("0.00")
    return f"{shortfall:.2f}"


def _money(value: object) -> str:
    """Customer deployments keep a dollar range. Personal NMR sends exact cents.

    An existing band stays a band on a customer deployment. Personal NMR does
    not pass a band through. Anything else fails closed.
    """
    if isinstance(value, dict):
        if "status" in value:
            return _money(value.get("status"))
        return "unknown"
    personal = personal_deployment()
    if isinstance(value, str):
        stripped = value.strip()
        if stripped == "unknown" or (not personal and _BAND.fullmatch(stripped)):
            return stripped
    try:
        return ai_amount(value)
    except (InvalidOperation, ValueError, TypeError):
        return "unknown"


def _money_status(value: object) -> dict[str, str]:
    return {"status": _money(value)}


def _exact_decimal(value: object) -> Decimal | None:
    """A real figure. Bands and junk are not figures, so a comparison cannot use them."""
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


def _count_band(value: int) -> str:
    """Unsigned count range. Same edges as amount_band, with the sign dropped."""
    band = amount_band(abs(int(value)))
    if band.startswith("-"):
        return band[1:]
    return band


def _remember_category(caller: str, name: object) -> None:
    """Stable Category-N for this caller only. The token does not contain the name."""
    if not isinstance(name, str):
        return
    cleaned = name.strip()
    if not cleaned or _CATEGORY_TOKEN.fullmatch(cleaned):
        return
    with _token_lock:
        table = _category_tokens.setdefault(caller, {})
        if cleaned not in table:
            table[cleaned] = f"Category-{len(table) + 1}"


def _mint_handles(size: int) -> list[int]:
    """Opaque ids. They are not ledger ids, and each slot gets a different one."""
    used: set[int] = set()
    handles: list[int] = []
    while len(handles) < size:
        handle = secrets.randbelow(_HANDLE_FLOOR) + _HANDLE_FLOOR
        if handle not in used:
            used.add(handle)
            handles.append(handle)
    random.shuffle(handles)
    return handles


def _category_token(caller: str, name: object) -> str:
    """Stable Category-N for this caller. An existing token stays as it is."""
    if isinstance(name, str) and _CATEGORY_TOKEN.fullmatch(name.strip()):
        return name.strip()
    _remember_category(caller, name)
    cleaned = str(name or "").strip()
    return _category_tokens.get(caller, {}).get(cleaned, "Category-1")


def _envelope_window(
    rows: list[Any], caller: str, existing_count: object
) -> tuple[list[dict[str, Any]], str]:
    """One masked slot per envelope. Distinct categories stay distinct."""
    del existing_count
    real = [row for row in rows if isinstance(row, dict)]
    handles = _mint_handles(len(real))
    shown = [
        {
            "id": handles[index],
            "category": _category_token(caller, row.get("category")),
            "status": _NEUTRAL_STATUS,
        }
        for index, row in enumerate(real)
    ]
    return shown, _count_band(len(real))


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
    """floor_ok only when both figures are exact. A band is not a comparison."""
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


def mask_morning_snapshot(exact: dict[str, Any], *, caller: str) -> dict[str, Any]:
    """Bands, distinct envelope tokens, and no raw names, cents, or ids.

    Already-banded figures stay bands. A value that cannot be masked becomes
    unknown. This does not raise.
    """
    low = exact.get("low_point") if isinstance(exact.get("low_point"), dict) else None
    safe = exact.get("safe_to_assign") if isinstance(exact.get("safe_to_assign"), dict) else {}
    projected = None if low is None else low.get("projected")
    if projected is None and isinstance(low, dict) and "status" in low:
        projected = low.get("status")
    floor = safe.get("floor") if isinstance(safe, dict) else None
    envelopes, envelope_count = _envelope_window(
        list(exact.get("envelopes") or []),
        caller,
        exact.get("envelope_count"),
    )
    amount = safe.get("amount") if isinstance(safe, dict) else exact.get("safe_to_assign")
    return {
        "account_id": _account_id(exact.get("account_id")),
        "date": _date(exact.get("as_of") if exact.get("as_of") is not None else exact.get("date")),
        "month": _month(exact.get("month")),
        "available": _money_status(exact.get("available")),
        "projected": _money_status(exact.get("projected")),
        "low_point": _low_point(low),
        "floor": {"status": _floor_status(projected, floor, exact.get("floor"))},
        "envelopes": envelopes,
        "envelope_count": {"status": envelope_count},
        "ready_to_assign": _money_status(exact.get("ready_to_assign")),
        "held_for_next_rent": _money_status(exact.get("held_for_next_rent")),
        "safe_to_assign": _money_status(amount),
    }


@router.get("/api/accounts/{account_id}/morning-snapshot")
def get_morning_snapshot(
    account_id: int,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Exact figures for an owner password session. Everyone else gets bands and statuses."""
    require_owned_account(db, current_user["id"], account_id)
    as_of: date = business_today()
    balance = snapshot_payload(snapshot(db, account_id, as_of))
    month = as_of.strftime("%Y-%m")
    budget = _with_safe_to_assign(
        db,
        current_user,
        month_budget(db, current_user["id"], account_id, month, persist=False),
    )
    projection = account_projection(db, current_user["id"], account_id)
    envelopes = [
        {
            "category": row["category"],
            "assigned": row["assigned"],
            "spent": row["spent"],
            "remaining": row["remaining"],
            "over": _over(row["remaining"]),
        }
        for row in budget["envelopes"]
    ]
    exact = {
        "account_id": account_id,
        "as_of": balance["as_of"],
        "month": month,
        "available": balance["available"],
        "projected": balance["projected"],
        "envelopes": envelopes,
        "low_point": (projection.get("summary") or {}).get("low_point"),
        "ready_to_assign": budget["ready_to_assign"],
        "held_for_next_rent": budget["held_for_next_rent"],
        "safe_to_assign": budget["safe_to_assign"],
    }
    if exact_owner_session(current_user, credentials) or partial_gate_exact_account(
        current_user, account_id
    ):
        return exact
    return mask_morning_snapshot(exact, caller=str(current_user["id"]))
