"""Privacy-gate salvage: distinct category rows, personal ledger pages, projection cents.

Synthetic fixtures only. Customer pages stay a cloned window. Personal NMR
returns each real row once, with masked payees and exact cents.
"""

from __future__ import annotations

import json

import handle_seal
import pytest


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _IdentityEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload


class _Editor:
    token = "suite-token"
    credential_id = "suite-token"

    def me(self) -> dict:
        return {"id": "suite", "username": "suite", "role": "editor"}


# Twelve categories. Ten or more used to become a 25-slot clone of the first
# row, which is zero on purpose so a clone hides every later amount.
_CATEGORIES = [
    ("Fixture Alpha", "0.00", "0.00"),
    ("Fixture Cafe", "78.70", "39.21"),
    ("Fixture Transit", "12.00", "40.00"),
    ("Fixture Tools", "4.50", "15.00"),
    ("Fixture Power", "61.10", "55.00"),
    ("Fixture Rent", "900.00", "900.00"),
    ("Fixture Phone", "45.00", "45.00"),
    ("Fixture Market", "22.15", "80.00"),
    ("Fixture Fuel", "30.00", "60.00"),
    ("Fixture Pets", "18.40", "25.00"),
    ("Fixture Gifts", "0.00", "20.00"),
    ("Fixture Misc", "3.25", "10.00"),
]


def _gate(monkeypatch: pytest.MonkeyPatch, tmp_path, *, personal: bool):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    if personal:
        monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    else:
        monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    import personal_mode
    import privacy_gate

    personal_mode.reset_health_cache()
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    return privacy_gate


def _month_summary() -> dict:
    return {
        "account_id": 21,
        "account_name": "Fixture Checking",
        "month": "2030-06",
        "income": "0.00",
        "planned_income": "0.00",
        "ready_to_assign": "0.00",
        "from_last_month": "0.00",
        "to_next_month": "0.00",
        "spend_by_category": [
            {
                "category": name,
                "amount": spent,
                "spent": spent,
                "returned": "0.00",
                "planned": "0.00",
                "budgeted": budgeted,
                "remaining": budgeted,
            }
            for name, spent, budgeted in _CATEGORIES
        ],
    }


def _ledger_row(row_id: int, amount: str, payee: str, day: str) -> dict:
    return {
        "id": row_id,
        "account_id": 11,
        "amount": amount,
        "occurred_on": day,
        "posted_on": day,
        "payee": payee,
        "memo": "fixture memo",
        "status": "cleared",
        "category": "Fixture Cafe",
    }


def _scheduled_row(row_id: int, amount: str, payee: str) -> dict:
    return {
        "id": row_id,
        "account_id": 11,
        "amount": amount,
        "payee": payee,
        "notes": "fixture note",
    }


def _projection() -> dict:
    return {
        "account_id": 11,
        "today": "2030-06-15",
        "from": "2030-06-15",
        "to": "2030-07-15",
        "summary": {
            "low_point": {"date": "2030-06-20", "projected": "410.25"},
            "first_negative": None,
            "inflow": "2915.73",
            "outflow": "-1840.16",
        },
    }


def _handles(rows: list[dict]) -> list[str]:
    ids = [row["id"] for row in rows]
    assert all(handle_seal.looks_like_sealed_handle(item) for item in ids)
    assert len(ids) == len(set(ids))
    return ids


def test_masked_spend_by_category_keeps_each_category_row(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A month summary is not a ledger page. Each category keeps its own figures."""
    customer = _gate(monkeypatch, tmp_path, personal=False)
    masked = customer.mask_result(_month_summary(), "mcp:read_month_summary")
    rows = masked["spend_by_category"]
    blob = json.dumps(masked)

    assert len(rows) == len(_CATEGORIES)
    assert len(rows) not in {10, 25}
    _handles(rows)
    spent = [row["spent"] for row in rows]
    budgeted = [row["budgeted"] for row in rows]
    assert len(set(spent)) > 1
    assert spent[0] != spent[1]
    assert budgeted[0] != budgeted[5]
    assert all(str(row["category"]).startswith("Category-") for row in rows)
    assert "Fixture Cafe" not in blob
    assert "Fixture Checking" not in blob
    assert "78.70" not in blob
    assert "900.00" not in blob

    personal = _gate(monkeypatch, tmp_path, personal=True)
    exact = personal.mask_result(_month_summary(), "mcp:read_month_summary")
    exact_rows = exact["spend_by_category"]
    exact_blob = json.dumps(exact)
    assert len(exact_rows) == len(_CATEGORIES)
    _handles(exact_rows)
    assert [row["spent"] for row in exact_rows] == [spent for _name, spent, _budgeted in _CATEGORIES]
    assert [row["budgeted"] for row in exact_rows] == [
        budgeted for _name, _spent, budgeted in _CATEGORIES
    ]
    assert "Fixture Cafe" not in exact_blob
    assert "Fixture Checking" not in exact_blob


def test_personal_list_transactions_returns_each_row_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Personal NMR lists each ledger row. It does not clone the first row."""
    gate = _gate(monkeypatch, tmp_path, personal=True)
    page = {
        "entries": [
            _ledger_row(101, "-18.40", "Westlake Financial", "2030-06-02"),
            _ledger_row(202, "-64.15", "Harbor Lane Bakery", "2030-06-09"),
            _ledger_row(303, "-9.05", "Northwind Electric", "2030-06-20"),
        ],
        "limit": 50,
        "capped": False,
    }
    masked = gate.mask_result(page, "mcp:list_transactions", account="11")
    rows = masked["entries"]
    blob = json.dumps(masked)

    assert len(rows) == 3
    assert [row["amount"] for row in rows] == ["-18.40", "-64.15", "-9.05"]
    _handles(rows)
    assert "Westlake" not in blob
    assert "Harbor" not in blob
    assert "Northwind" not in blob
    assert "fixture memo" not in blob
    assert all(row["memo"] == "masked" for row in rows)
    assert all(str(row["payee"]).startswith("Vendor") or row["payee"] == "masked" for row in rows)
    assert all(not str(row["id"]).isdigit() for row in rows)


def test_customer_list_transactions_stays_a_cloned_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    gate = _gate(monkeypatch, tmp_path, personal=False)
    page = {
        "entries": [
            _ledger_row(101, "-18.40", "Westlake Financial", "2030-06-02"),
            _ledger_row(202, "-64.15", "Harbor Lane Bakery", "2030-06-09"),
            _ledger_row(303, "-9.05", "Northwind Electric", "2030-06-20"),
        ]
    }
    masked = gate.mask_result(page, "mcp:list_transactions", account="11")
    rows = masked["entries"]
    assert len(rows) == 10
    bare = [{key: value for key, value in row.items() if key != "id"} for row in rows]
    assert all(item == bare[0] for item in bare)
    assert "-18.40" not in json.dumps(masked)


def test_personal_list_scheduled_returns_each_row_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Personal NMR lists each scheduled row. It does not clone the first row."""
    gate = _gate(monkeypatch, tmp_path, personal=True)
    payload = {
        "scheduled": [
            _scheduled_row(7, "-95.00", "Northwind Card"),
            _scheduled_row(8, "-42.10", "Fixture Phone Co"),
            _scheduled_row(9, "1200.00", "Fixture Payroll"),
        ]
    }
    masked = gate.mask_result(payload, "mcp:list_scheduled", account="11")
    rows = masked["scheduled"]
    blob = json.dumps(masked)

    assert len(rows) == 3
    assert [row["amount"] for row in rows] == ["-95.00", "-42.10", "1200.00"]
    _handles(rows)
    assert "Northwind" not in blob
    assert "Fixture Phone" not in blob
    assert "Fixture Payroll" not in blob
    assert "fixture note" not in blob
    assert all(row.get("notes") == "masked" for row in rows)


def test_customer_list_scheduled_stays_a_cloned_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    gate = _gate(monkeypatch, tmp_path, personal=False)
    payload = {
        "scheduled": [
            _scheduled_row(7, "-95.00", "Northwind Card"),
            _scheduled_row(8, "-42.10", "Fixture Phone Co"),
            _scheduled_row(9, "1200.00", "Fixture Payroll"),
        ]
    }
    masked = gate.mask_result(payload, "mcp:list_scheduled", account="11")
    rows = masked["scheduled"]
    assert len(rows) == 10
    bare = [{key: value for key, value in row.items() if key != "id"} for row in rows]
    assert all(item == bare[0] for item in bare)
    assert "-95.00" not in json.dumps(masked)


def test_personal_projection_inflow_and_outflow_keep_exact_cents(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """GET /api/projection summary inflow and outflow stay cents on personal NMR."""
    personal = _gate(monkeypatch, tmp_path, personal=True)
    masked = personal.mask_result(_projection(), "mcp:get_snapshot")
    blob = json.dumps(masked)
    assert masked["summary"]["inflow"] == "2915.73"
    assert masked["summary"]["outflow"] == "-1840.16"
    assert "1000-5000" not in blob

    customer = _gate(monkeypatch, tmp_path, personal=False)
    banded = customer.mask_result(_projection(), "mcp:get_snapshot")
    banded_blob = json.dumps(banded)
    assert banded["summary"]["inflow"] == "1000-5000"
    assert banded["summary"]["outflow"] == "-1000-5000"
    assert "2915.73" not in banded_blob
    assert "1840.16" not in banded_blob


def _tainted_summary() -> dict:
    return {
        "summary": {
            "id": 501,
            "account_id": 11,
            "entry_id": 202,
            "account_type": "checking",
            "has_more": True,
            "inflow": "2915.73",
            "outflow": "-1840.16",
            "entries": [
                _ledger_row(101, "-18.40", "Westlake Financial", "2030-06-02"),
                _ledger_row(202, "-64.15", "Harbor Lane Bakery", "2030-06-09"),
                _ledger_row(303, "-9.05", "Northwind Electric", "2030-06-20"),
            ],
            "scheduled": [
                _scheduled_row(7, "-95.00", "Northwind Card"),
                _scheduled_row(8, "-42.10", "Fixture Phone Co"),
                _scheduled_row(9, "1200.00", "Fixture Payroll"),
            ],
        }
    }


def test_summary_dict_strips_identifiers_and_windows_customer_lists(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A summary object uses the same identifier strip and customer windows as any dict."""
    customer = _gate(monkeypatch, tmp_path, personal=False)
    masked = customer.mask_result(_tainted_summary(), "mcp:get_snapshot")
    summary = masked["summary"]
    blob = json.dumps(masked)

    assert "id" not in summary
    assert "account_id" not in summary
    assert "entry_id" not in summary
    assert "account_type" not in summary
    assert "has_more" not in summary
    assert summary["inflow"] == "1000-5000"
    assert summary["outflow"] == "-1000-5000"
    assert "2915.73" not in blob
    assert "1840.16" not in blob
    assert '"id": 501' not in blob
    assert '"account_id": 11' not in blob
    assert '"entry_id": 202' not in blob
    assert "checking" not in blob
    assert "Westlake" not in blob
    assert "Northwind" not in blob

    entries = summary["entries"]
    scheduled = summary["scheduled"]
    assert len(entries) == 10
    assert len(scheduled) == 10
    entry_bare = [{key: value for key, value in row.items() if key != "id"} for row in entries]
    scheduled_bare = [{key: value for key, value in row.items() if key != "id"} for row in scheduled]
    assert all(item == entry_bare[0] for item in entry_bare)
    assert all(item == scheduled_bare[0] for item in scheduled_bare)
    _handles(entries)
    _handles(scheduled)

    personal = _gate(monkeypatch, tmp_path, personal=True)
    exact = personal.mask_result(_tainted_summary(), "mcp:get_snapshot")
    exact_summary = exact["summary"]
    exact_blob = json.dumps(exact)
    assert "id" not in exact_summary
    assert "account_id" not in exact_summary
    assert "entry_id" not in exact_summary
    assert "account_type" not in exact_summary
    assert "has_more" not in exact_summary
    assert exact_summary["inflow"] == "2915.73"
    assert exact_summary["outflow"] == "-1840.16"
    assert "1000-5000" not in exact_blob
    assert len(exact_summary["entries"]) == 3
    assert len(exact_summary["scheduled"]) == 3
    assert [row["amount"] for row in exact_summary["entries"]] == ["-18.40", "-64.15", "-9.05"]
    assert [row["amount"] for row in exact_summary["scheduled"]] == ["-95.00", "-42.10", "1200.00"]
    _handles(exact_summary["entries"])
    _handles(exact_summary["scheduled"])
