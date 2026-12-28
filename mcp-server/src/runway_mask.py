"""Mask forward-runway tool results for every caller.

Customer deployments band dollars. Personal NMR (``NMR_DEPLOYMENT=personal``)
sends exact cents. Scores become low/med/high, and sensitive counts become
ranges, in both modes. Category and envelope names stay for an owner session and become
"masked" otherwise. Payees and row ids are dropped for every caller. There is
no unmask path.
"""

from __future__ import annotations

from typing import Any

import privacy_gate

_MONEY_KEYS = {
    "starting_balance",
    "projected",
    "low",
    "weekly_average",
    "cash_floor",
    "assigned",
    "remaining",
    "spent",
    "amount",
    "gap",
    "impact",
    "shortfall",
    "ready_to_assign",
    "left_to_assign",
    "next_rent",
    "total_gap",
    "peak_gap",
    "balance",
    "need",
    "funded",
    "gap",
}
_COUNT_KEYS = {"days_left", "paychecks_left", "paycheck_count", "short_months"}
_DROP_KEYS = {
    "payee",
    "id",
    "entry_id",
    "client_id",
    "scheduled_id",
    "debt_id",
    "account_id",
    "activity",
    "memo",
    "notes",
    "import_key",
}
_NAME_KEYS = {"category", "envelope", "envelope_name"}
_PRESSURE = {"CALM": "low", "TIGHT": "med", "SHORT": "high"}


def mask_runway(payload: Any, *, mask_names: bool) -> Any:
    """Return a copy safe for MCP. Exact cents, payees, and row ids are gone."""
    return _walk(payload, None, mask_names)


def _walk(value: Any, key: str | None, mask_names: bool) -> Any:
    if isinstance(value, dict):
        masked: dict[str, Any] = {}
        for child_key, child in value.items():
            if child_key in _DROP_KEYS:
                continue
            masked[child_key] = _walk(child, child_key, mask_names)
        label = masked.get("label")
        if isinstance(label, str) and "pressure" not in masked:
            masked["pressure"] = _PRESSURE.get(label, "med")
        return masked
    if isinstance(value, list):
        return [_walk(item, key, mask_names) for item in value]
    if key in _NAME_KEYS and mask_names and isinstance(value, str):
        kind = "Envelope" if key in {"envelope", "envelope_name"} else "Category"
        return privacy_gate._label_token(value, kind)
    if key in _MONEY_KEYS:
        return privacy_gate._ai_amount(value)
    if key in _COUNT_KEYS:
        return privacy_gate._count_range(value)
    if key is not None and privacy_gate._is_score_key(key):
        return privacy_gate._score_band(value)
    return value
