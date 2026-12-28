"""NMR-354: SIMPLE-cf signed PDF presentation. Pure layout — no DB."""

from datetime import date
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from app.domain.export_layout import (
    SAFETY_FLOOR,
    cashflow_window,
    friendly_date,
    money,
    path_dips_below_floor,
    presentation,
    reconstruct_cashflow,
    remaining_envelopes,
    safe_to_spend,
    window_label,
)
from app.domain.export_pdf import render_pdf


LOCK_PAYLOAD = {
    "schema": "nmr.export.v1",
    "generated_at": "2026-09-07T14:23:51.275840+00:00",
    "generated_by": {"id": 1, "username": "admin", "role": "admin"},
    "account_ids": [1],
    "as_of": "2026-09-07",
    "month": "2026-09",
    "date_from": "2026-09-07",
    "date_to": "2026-09-30",
    "accounts": [
        {
            "id": 1,
            "name": "Personal Checking",
            "type": "checking",
            "available": "400.00",
            "projected": "400.00",
            "ready_to_assign": "99.00",
            "envelopes": [
                {
                    "category": "Groceries",
                    "assigned": "400.00",
                    "spent": "30.00",
                    "remaining": "370.00",
                },
                {
                    "category": "Vehicle",
                    "assigned": "200.00",
                    "spent": "40.00",
                    "remaining": "160.00",
                },
                {
                    "category": "Allocated",
                    "assigned": "10.00",
                    "spent": "10.00",
                    "remaining": "0.00",
                },
                {
                    "category": "Overspent",
                    "assigned": "5.00",
                    "spent": "8.00",
                    "remaining": "-3.00",
                },
            ],
        }
    ],
    "ledger": [
        {
            "id": 9,
            "account_id": 1,
            "amount": "-900.00",
            "occurred_on": "2026-09-15",
            "posted_on": None,
            "payee": "Northwind Collections payment confirmation DEMO1",
            "status": "planned",
        }
    ],
    "cashflow": {
        "account_id": 1,
        "from": "2026-09-07",
        "to": "2026-09-30",
        "points": [
            {"date": "2026-09-07", "projected": "400.00"},
            {"date": "2026-09-15", "projected": "-500.00"},
            {"date": "2026-09-30", "projected": "-500.00"},
        ],
        "upcoming": [
            {
                "account_id": 1,
                "date": "2026-09-15",
                "payee": "Northwind",
                "amount": "-900.00",
                "projected": "-500.00",
            }
        ],
        "summary": {
            "low_point": {"date": "2026-09-15", "projected": "-500.00"},
            "first_negative": {"date": "2026-09-15", "projected": "-500.00"},
        },
    },
    "checksum": "a" * 64,
    "signature": "b" * 64,
}


def _pdf_text(raw: bytes) -> str:
    reader = PdfReader(BytesIO(raw))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def test_safe_to_spend_is_max_zero_lowest_minus_floor() -> None:
    assert SAFETY_FLOOR == Decimal("50.00")
    assert safe_to_spend(Decimal("400.00")) == Decimal("350.00")
    assert safe_to_spend(Decimal("50.00")) == Decimal("0.00")
    assert safe_to_spend(Decimal("-500.00")) == Decimal("0.00")
    assert safe_to_spend(Decimal("10.00")) == Decimal("0.00")
    assert path_dips_below_floor(Decimal("-500.00")) is True
    assert path_dips_below_floor(Decimal("49.99")) is True
    assert path_dips_below_floor(Decimal("50.00")) is False
    assert path_dips_below_floor(Decimal("400.00")) is False


def test_remaining_envelopes_keep_positive_and_overspent() -> None:
    rows = remaining_envelopes(LOCK_PAYLOAD["accounts"][0]["envelopes"])
    assert [row["category"] for row in rows] == ["Groceries", "Vehicle", "Overspent"]
    assert rows[0]["remaining"] == "370.00"
    assert rows[-1]["remaining"] == "-3.00"


def test_remaining_envelopes_keep_overspent_row() -> None:
    rows = remaining_envelopes(
        [
            {
                "category": "Groceries",
                "assigned": "400.00",
                "spent": "450.00",
                "remaining": "-50.00",
            },
            {
                "category": "Allocated",
                "assigned": "10.00",
                "spent": "10.00",
                "remaining": "0.00",
            },
        ]
    )
    assert [row["category"] for row in rows] == ["Groceries"]
    assert rows[0]["remaining"] == "-50.00"


def test_remaining_envelopes_skip_transfer() -> None:
    rows = remaining_envelopes(
        [
            {
                "category": "Transfer",
                "assigned": "0.00",
                "spent": "525.00",
                "remaining": "-525.00",
            },
            {
                "category": "Groceries",
                "assigned": "400.00",
                "spent": "450.00",
                "remaining": "-50.00",
            },
            {
                "category": "Vehicle",
                "assigned": "200.00",
                "spent": "40.00",
                "remaining": "160.00",
            },
        ]
    )
    assert [row["category"] for row in rows] == ["Groceries", "Vehicle"]
    assert rows[0]["remaining"] == "-50.00"


def test_cashflow_window_defaults_to_remaining_month() -> None:
    start, end = cashflow_window(date(2026, 9, 7), None, None)
    assert start == date(2026, 9, 7)
    assert end == date(2026, 9, 30)
    assert window_label(start, end) == "Sep 7–30"
    start, end = cashflow_window(date(2026, 9, 7), date(2026, 9, 7), date(2026, 9, 30))
    assert (start, end) == (date(2026, 9, 7), date(2026, 9, 30))


def test_friendly_date_and_money_match_lock() -> None:
    assert friendly_date("2026-09-07") == "Mon Sep 7"
    assert friendly_date("2026-09-15") == "Tue Sep 15"
    assert money("-500.00") == "-500.00"
    assert money(Decimal("0")) == "0.00"


def test_presentation_builds_simple_cf_view() -> None:
    view = presentation(LOCK_PAYLOAD)
    assert view.current_balance == Decimal("400.00")
    assert view.safe_to_spend == Decimal("0.00")
    assert view.dips_below_floor is True
    assert view.hero_account_name == "Personal Checking"
    assert view.direction == "Forward"
    assert view.range_chip == "Month"
    assert view.window_label == "Sep 7–30"
    assert view.low_point == {"date": "2026-09-15", "projected": "-500.00"}
    assert [chip.id for chip in view.chips] == ["start", "next-dip", "floor"]
    assert view.chips[0].value == "400.00"
    assert view.chips[0].detail == "Mon Sep 7"
    assert view.chips[1].value == "-500.00"
    assert "Tue Sep 15" in view.chips[1].detail
    assert "Northwind" in view.chips[1].detail
    assert view.chips[2].value == "50.00"
    assert view.chips[2].detail == "NMR Home"
    assert [row["category"] for row in view.envelopes] == ["Groceries", "Vehicle", "Overspent"]
    assert view.envelopes[-1]["remaining"] == "-3.00"
    assert view.next_dip_callout == "-500.00 · Tue Sep 15"


def test_presentation_reconstructs_cashflow_from_ledger_when_missing() -> None:
    payload = dict(LOCK_PAYLOAD)
    payload = {key: value for key, value in payload.items() if key != "cashflow"}
    view = presentation(payload)
    assert view.points[0] == {"date": "2026-09-07", "projected": "400.00"}
    dip = next(point for point in view.points if point["date"] == "2026-09-15")
    assert Decimal(dip["projected"]) == Decimal("-500.00")
    assert view.safe_to_spend == Decimal("0.00")
    assert view.dips_below_floor is True


def test_render_pdf_is_one_page_simple_cf() -> None:
    raw = render_pdf(LOCK_PAYLOAD)
    reader = PdfReader(BytesIO(raw))
    assert len(reader.pages) == 1
    text_layer = _pdf_text(raw)
    assert "No More Regret" in text_layer
    assert "Signed snapshot" in text_layer
    assert "A file the owner sends. Not a live share link." in text_layer
    assert "CURRENT BALANCE" in text_layer
    assert "SAFE TO SPEND" in text_layer
    assert "400.00" in text_layer
    assert "0.00" in text_layer
    assert "planned path dips below floor" in text_layer
    assert "Projected cash flow" in text_layer
    assert "Forward" in text_layer
    assert "Month" in text_layer
    assert "Sep 7" in text_layer
    assert "-500.00" in text_layer
    assert "Tue Sep 15" in text_layer
    assert "Floor (NMR Home)" in text_layer or "50 Floor (NMR Home)" in text_layer
    assert "START" in text_layer
    assert "NEXT DIP" in text_layer
    assert "FLOOR" in text_layer
    assert "NMR Home" in text_layer
    assert "Groceries" in text_layer
    assert "370.00" in text_layer
    assert "Vehicle" in text_layer
    assert "Overspent" in text_layer
    assert "-3.00" in text_layer
    assert "Allocated" not in text_layer
    assert "Available" not in text_layer
    assert "Ready to assign" not in text_layer.lower()
    assert "Ready to Assign" not in text_layer
    assert "HMAC-signed" in text_layer
    assert "read-only" in text_layer
    assert LOCK_PAYLOAD["checksum"] in text_layer
    assert "SECRET_KEY" not in text_layer
    assert "canonical JSON" not in text_layer
    assert "Northwind Collections payment confirmation DEMO1" not in text_layer
    assert "99.00" not in text_layer


def test_render_pdf_above_floor_has_no_dip_warning() -> None:
    payload = {
        **LOCK_PAYLOAD,
        "accounts": [
            {
                **LOCK_PAYLOAD["accounts"][0],
                "available": "400.00",
                "projected": "400.00",
                "ready_to_assign": "0.00",
                "envelopes": [
                    {
                        "category": "Groceries",
                        "assigned": "100.00",
                        "spent": "20.00",
                        "remaining": "80.00",
                    }
                ],
            }
        ],
        "ledger": [],
        "cashflow": {
            "points": [
                {"date": "2026-09-07", "projected": "400.00"},
                {"date": "2026-09-30", "projected": "350.00"},
            ],
            "upcoming": [],
            "summary": {"low_point": {"date": "2026-09-30", "projected": "350.00"}},
        },
    }
    view = presentation(payload)
    assert view.safe_to_spend == Decimal("300.00")
    assert view.dips_below_floor is False
    text_layer = _pdf_text(render_pdf(payload))
    assert "300.00" in text_layer
    assert "planned path dips below floor" not in text_layer
    assert "as of today" in text_layer


HOUSEHOLD_PAYLOAD = {
    **LOCK_PAYLOAD,
    "account_ids": [1, 2, 3],
    "accounts": [
        {
            **LOCK_PAYLOAD["accounts"][0],
            "id": 1,
            "name": "Personal Checking",
            "type": "checking",
            "available": "4700.00",
            "projected": "4700.00",
            "envelopes": [
                {
                    "category": "Groceries",
                    "assigned": "400.00",
                    "spent": "450.00",
                    "remaining": "-50.00",
                },
                {
                    "category": "Transfer",
                    "assigned": "0.00",
                    "spent": "525.00",
                    "remaining": "-525.00",
                },
                {
                    "category": "Allocated",
                    "assigned": "10.00",
                    "spent": "10.00",
                    "remaining": "0.00",
                },
            ],
        },
        {
            "id": 2,
            "name": "Demo Savings",
            "type": "savings",
            "available": "8600.00",
            "projected": "8600.00",
            "ready_to_assign": "0.00",
            "envelopes": [],
        },
        {
            "id": 3,
            "name": "Wallet",
            "type": "cash",
            "available": "180.00",
            "projected": "180.00",
            "ready_to_assign": "0.00",
            "envelopes": [],
        },
    ],
    "ledger": [],
    "cashflow": {
        "account_id": 1,
        "from": "2026-09-07",
        "to": "2026-09-30",
        "points": [
            {"date": "2026-09-07", "projected": "4700.00"},
            {"date": "2026-09-15", "projected": "3800.00"},
            {"date": "2026-09-30", "projected": "3800.00"},
        ],
        "upcoming": [
            {
                "account_id": 1,
                "date": "2026-09-15",
                "payee": "Northwind",
                "amount": "-900.00",
                "projected": "3800.00",
            }
        ],
        "summary": {"low_point": {"date": "2026-09-15", "projected": "3800.00"}},
    },
}


def test_presentation_heroes_sum_selected_accounts() -> None:
    view = presentation(HOUSEHOLD_PAYLOAD)
    assert view.account_count == 3
    assert view.current_balance == Decimal("13480.00")
    assert view.safe_to_spend == Decimal("12530.00")
    assert {name for name in view.account_names} == {
        "Personal Checking",
        "Demo Savings",
        "Wallet",
    }
    assert view.hero_account_name != "Personal Checking"
    assert [row["category"] for row in view.envelopes] == ["Groceries"]
    assert view.envelopes[0]["remaining"] == "-50.00"
    assert Decimal(view.points[0]["projected"]) == Decimal("13480.00")
    assert Decimal(view.low_point["projected"]) == Decimal("12580.00")


def test_render_pdf_household_heroes_match_selected_accounts() -> None:
    text_layer = _pdf_text(render_pdf(HOUSEHOLD_PAYLOAD))
    assert "Accounts 3" in text_layer
    assert "13480.00" in text_layer
    assert "12530.00" in text_layer
    assert "Demo Savings" in text_layer
    assert "Wallet" in text_layer
    assert "Groceries" in text_layer
    assert "-50.00" in text_layer
    assert "Transfer" not in text_layer
    assert "-525.00" not in text_layer
    assert "Allocated" not in text_layer


def test_reconstruct_cashflow_sums_selected_accounts() -> None:
    payload = {key: value for key, value in HOUSEHOLD_PAYLOAD.items() if key != "cashflow"}
    payload = {
        **payload,
        "ledger": [
            {
                "id": 9,
                "account_id": 1,
                "amount": "-900.00",
                "occurred_on": "2026-09-15",
                "posted_on": None,
                "payee": "Northwind",
                "status": "planned",
            }
        ],
    }
    cashflow = reconstruct_cashflow(payload)
    assert Decimal(cashflow["points"][0]["projected"]) == Decimal("13480.00")
    dip = next(point for point in cashflow["points"] if point["date"] == "2026-09-15")
    assert Decimal(dip["projected"]) == Decimal("12580.00")
