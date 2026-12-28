"""NMR-548: forward_runway never returns exact cents, payees, or row ids."""

from __future__ import annotations

import json
import re

import pytest

import privacy_gate
import server
from runway_mask import mask_runway
from tools import forward_runway

FAKE_PAYEE = "Harbor Lane Bakery"
ROW_ID = 424242
CENTS = re.compile(r"\d+\.\d{2}")

LEAKY = {
    "account_id": 7,
    "id": ROW_ID,
    "entry_id": ROW_ID,
    "payee": FAKE_PAYEE,
    "starting_balance": "2001.44",
    "cash_floor": "50.00",
    "low_point": {"date": "2026-12-01", "projected": "-2484.19", "id": ROW_ID},
    "first_below_floor": {"date": "2026-11-20", "projected": "12.04"},
    "periods": [
        {
            "start": "2026-11-11",
            "end": "2026-11-17",
            "projected": "1800.00",
            "low": "40.50",
            "label": "SHORT",
            "payee": FAKE_PAYEE,
        }
    ],
    "variable_spend": [
        {"category": "Groceries", "weekly_average": "87.50", "lookback_days": 90}
    ],
    "envelopes": [
        {
            "category": "Groceries",
            "assigned": "350.00",
            "remaining": "-74.46",
            "spent": "424.46",
            "activity": [{"payee": FAKE_PAYEE, "id": ROW_ID, "amount": "-18.65"}],
        }
    ],
    "score": 0.91,
    "goal": {"date": "2027-02-09", "total_gap": "9492.91", "peak_gap": "9492.91", "peak_gap_date": "2027-02-09", "payee": FAKE_PAYEE, "id": ROW_ID},
    "alerts": [
        {
            "id": "essentials_underfunded",
            "categories": [{"category": "Groceries", "gap": "342.10", "payee": FAKE_PAYEE}],
        },
        {
            "id": "rta_held_for_rent",
            "ready_to_assign": "1600.00",
            "next_rent": "1650.00",
        },
        {"id": "envelopes_spent", "days_left": 19, "paychecks_left": 1},
        {"id": "shortfall_month", "month": "2027-01", "low": "-2597.61", "short_months": 2},
    ],
}


class _Client:
    def __init__(self, role: str) -> None:
        self.role = role

    def me(self) -> dict:
        return {"id": "1", "username": "ada", "role": self.role, "is_automation": False}

    def get_runway(self, params: dict) -> dict:
        del params
        return json.loads(json.dumps(LEAKY))


def _assert_no_leak(blob: str) -> None:
    assert FAKE_PAYEE not in blob
    assert str(ROW_ID) not in blob
    assert CENTS.search(blob) is None
    assert "2001.44" not in blob
    assert "-2484.19" not in blob
    assert "87.50" not in blob
    assert "342.10" not in blob
    assert "1600.00" not in blob
    assert "2597.61" not in blob


def test_owner_mcp_keeps_category_names_and_hides_cents_payees_and_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    privacy_gate.bind_client(None)
    client = _Client("owner")
    masked = forward_runway(client, {"account_id": 7})
    blob = json.dumps(masked)
    _assert_no_leak(blob)
    assert masked["variable_spend"][0]["category"] == "Groceries"
    assert masked["envelopes"][0]["category"] == "Groceries"
    assert masked["periods"][0]["pressure"] == "high"
    assert masked["score"] == "high"
    assert "payee" not in blob
    assert "account_id" not in masked
    assert "activity" not in masked["envelopes"][0]


def test_non_owner_mcp_also_masks_category_and_envelope_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    privacy_gate.bind_client(None)
    masked = forward_runway(_Client("editor"), {"account_id": 7})
    blob = json.dumps(masked)
    _assert_no_leak(blob)
    assert "Groceries" not in blob
    assert str(masked["variable_spend"][0]["category"]).startswith("Category-")
    assert str(masked["envelopes"][0]["category"]).startswith("Category-")


def test_dispatch_masks_an_owner_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    monkeypatch.setenv("NMR_AGENT_SECRET", "test-agent-shared-secret-32chars")
    privacy_gate.bind_client(None)
    monkeypatch.setattr(server, "_agent_client", lambda: _Client("owner"))
    result = server._call_tool("forward_runway", {"account_id": 7, "horizon_days": 90})
    content = result[0] if isinstance(result, tuple) else result
    blob = content[0].text
    _assert_no_leak(blob)
    body = json.loads(blob)
    assert body["variable_spend"][0]["category"] == "Groceries"
    assert body["low_point"]["projected"] != "-2484.19"
    again = mask_runway(body, mask_names=False)
    _assert_no_leak(json.dumps(again))
