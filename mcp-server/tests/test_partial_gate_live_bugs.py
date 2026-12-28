"""Partial Gate live-test regressions. Fixtures are fictional."""

from __future__ import annotations

import json

import pytest

import local_read
import privacy_gate
from tools import present_morning_snapshot

CHECKING = "Fictional Flats Checking"
BUSINESS = "Side Counter Holdings"
TRANSFER_AMOUNT = "275.40"


def _arm_owner_scope(monkeypatch: pytest.MonkeyPatch, household: str = "21") -> None:
    monkeypatch.setenv(local_read.FLAG, "stdio")
    monkeypatch.setenv(local_read.TRANSPORT_ENV, "stdio")
    monkeypatch.setenv(local_read.ENTRY_ENV, local_read.ENTRY_OWNER)
    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, household)
    monkeypatch.delenv(local_read.RUNTIME_ENV, raising=False)
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    local_read.note_transport("stdio")
    privacy_gate.bind_client(None)


def test_owner_project_read_strips_out_of_scope_linked_transfer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm_owner_scope(monkeypatch)
    payload = {
        "account_id": 21,
        "account_name": CHECKING,
        "entries": [
            {
                "id": 501,
                "account_id": 21,
                "account_name": CHECKING,
                "payee": f"Transfer to {BUSINESS}",
                "memo": f"Move to {BUSINESS}",
                "amount": f"-{TRANSFER_AMOUNT}",
                "occurred_on": "2030-04-08",
                "linked_entry_id": 777,
                "linked": {
                    "id": 777,
                    "account_id": 23,
                    "account_name": BUSINESS,
                    "payee": f"Transfer from {CHECKING}",
                    "amount": TRANSFER_AMOUNT,
                },
            }
        ],
    }
    shown = local_read.project_read(payload)
    blob = json.dumps(shown)
    assert BUSINESS not in blob
    assert '"amount": "275.40"' not in blob
    assert "777" not in blob
    assert shown["entries"][0]["account_id"] == 21
    linked = shown["entries"][0].get("linked")
    assert linked in (None, {"redacted": True})
    assert shown["entries"][0].get("linked_entry_id") in (None, 0) or "linked_entry_id" not in shown["entries"][0]


def test_owner_project_read_hides_out_of_scope_scheduled_transfer_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _arm_owner_scope(monkeypatch)
    payload = {
        "scheduled": [
            {
                "id": 31,
                "account_id": 21,
                "payee": f"Transfer to {BUSINESS}",
                "amount": f"-{TRANSFER_AMOUNT}",
                "transfer_account_id": 23,
                "next_date": "2030-04-12",
            }
        ]
    }
    shown = local_read.project_read(payload)
    blob = json.dumps(shown)
    assert BUSINESS not in blob
    assert shown["scheduled"][0].get("transfer_account_id") in (None,)
    assert shown["scheduled"][0]["account_id"] == 21
    assert shown["scheduled"][0].get("transfer_account_id") != 23


def test_owner_morning_snapshot_marks_overspent_envelopes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    body = {
        "account_id": 21,
        "as_of": "2030-04-08",
        "month": "2030-04",
        "available": "100.00",
        "projected": "80.00",
        "ready_to_assign": "25.00",
        "held_for_next_rent": "0.00",
        "safe_to_assign": {"amount": "25.00", "floor": "10.00"},
        "low_point": {"date": "2030-04-20", "projected": "40.00"},
        "envelopes": [
            {
                "id": 1,
                "category": "Groceries",
                "assigned": "40.00",
                "spent": "55.00",
                "remaining": "-15.00",
                "over": "15.00",
            },
            {
                "id": 2,
                "category": "Dining",
                "assigned": "40.00",
                "spent": "10.00",
                "remaining": "30.00",
                "over": "0.00",
                "status": "ok",
            },
            {
                "id": 3,
                "category": "Fuel",
                "assigned": "20.00",
                "spent": "28.00",
                "remaining": "-8.00",
                "over": "8.00",
                "status": "ok",
            },
        ],
        "envelope_count": 3,
    }
    shown = present_morning_snapshot(body, caller="owner")
    by_category = {row["category"]: row for row in shown["envelopes"]}
    assert by_category["Groceries"]["status"] == "overspent"
    assert by_category["Dining"]["status"] == "ok"
    assert by_category["Fuel"]["status"] == "overspent"
