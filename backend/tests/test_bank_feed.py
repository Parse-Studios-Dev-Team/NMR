"""Bank-feed files map onto NMR rows. No bank API is called."""

from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.domain.bank_feed import parse_bank_feed

CENTS = Decimal("0.01")


def test_plaid_positive_amount_is_an_outflow() -> None:
    parsed = parse_bank_feed(
        "plaid_json",
        """
        {"transactions": [{
          "transaction_id": "fake-out-1",
          "amount": "12.50",
          "date": "2026-09-03",
          "authorized_date": "2026-09-02",
          "name": "FAKE CAFE",
          "merchant_name": "Fake Cafe",
          "pending": false
        }]}
        """,
    )
    assert parsed.errors == []
    row = parsed.entries[0]
    assert row["client_id"] == "fake-out-1"
    assert row["amount"] == Decimal("-12.50")
    assert row["payee"] == "Fake Cafe"
    assert row["occurred_on"].isoformat() == "2026-09-02"
    assert row["posted_on"].isoformat() == "2026-09-03"
    assert row["status"] == "cleared"


def test_plaid_negative_amount_is_an_inflow() -> None:
    parsed = parse_bank_feed(
        "plaid_json",
        """
        {"added": [{
          "transaction_id": "fake-in-1",
          "amount": -40,
          "date": "2026-09-04",
          "name": "FAKE REFUND",
          "pending": false
        }]}
        """,
    )
    row = parsed.entries[0]
    assert row["amount"] == Decimal("40.00")
    assert row["occurred_on"].isoformat() == "2026-09-04"
    assert row["posted_on"].isoformat() == "2026-09-04"


def test_plaid_pending_row_stays_unposted() -> None:
    parsed = parse_bank_feed(
        "plaid_json",
        """
        {"transactions": [{
          "transaction_id": "fake-pend-1",
          "amount": "8.00",
          "date": "2026-09-05",
          "authorized_date": "2026-09-05",
          "name": "FAKE PENDING",
          "pending": true,
          "pending_transaction_id": null
        }], "removed": [{"transaction_id": "fake-gone-1"}]}
        """,
    )
    row = parsed.entries[0]
    assert row["amount"] == Decimal("-8.00")
    assert row["posted_on"] is None
    assert row["status"] == "planned"
    assert parsed.removed_pending_ids == ["fake-gone-1"]


def test_plaid_row_without_amount_is_an_error() -> None:
    parsed = parse_bank_feed(
        "plaid_json",
        '{"transactions": [{"transaction_id": "fake-bad", "date": "2026-09-01", "name": "X"}]}',
    )
    assert parsed.entries == []
    assert len(parsed.errors) == 1
    assert "amount" in parsed.errors[0]["detail"].lower()


def test_csv_amount_column_keeps_nmr_sign() -> None:
    parsed = parse_bank_feed(
        "csv",
        "occurred_on,posted_on,payee,amount\n"
        "2026-09-02,2026-09-03,Fake Supplies,-25.50\n"
        "2026-09-04,2026-09-04,Fake Refund,10.00\n",
    )
    assert parsed.errors == []
    assert [row["amount"] for row in parsed.entries] == [Decimal("-25.50"), Decimal("10.00")]
    assert parsed.entries[0]["occurred_on"].isoformat() == "2026-09-02"
    assert parsed.entries[0]["posted_on"].isoformat() == "2026-09-03"
    assert parsed.entries[0]["status"] == "cleared"


def test_csv_debit_and_credit_columns() -> None:
    parsed = parse_bank_feed(
        "csv",
        "date,description,debit,credit\n"
        "09/02/2026,Fake Supplies,15.00,\n"
        "09/04/2026,Fake Deposit,,30.00\n",
    )
    assert [row["amount"] for row in parsed.entries] == [Decimal("-15.00"), Decimal("30.00")]
    assert parsed.entries[0]["payee"] == "Fake Supplies"


def test_csv_and_plaid_reject_a_third_decimal_and_an_amount_past_the_cap() -> None:
    csv_fine = parse_bank_feed(
        "csv",
        "occurred_on,payee,amount\n2026-09-02,Fine Cafe,12.50\n2026-09-03,Too fine,1.239\n",
    )
    assert [row["amount"] for row in csv_fine.entries] == [Decimal("12.50")]
    assert csv_fine.errors[0]["detail"] == "Use at most 2 decimal places."
    csv_cap = parse_bank_feed(
        "csv",
        "occurred_on,payee,amount\n2026-09-04,Too big,1000000.01\n",
    )
    assert csv_cap.entries == []
    assert csv_cap.errors[0]["detail"] == "Amount must be at most 1,000,000.00."
    plaid = parse_bank_feed(
        "plaid_json",
        """
        {"transactions": [
          {"transaction_id": "fine", "amount": "8.00", "date": "2026-09-02", "name": "Fine", "pending": false},
          {"transaction_id": "fine-cents", "amount": "1.239", "date": "2026-09-03", "name": "Fine cents", "pending": false},
          {"transaction_id": "over", "amount": "1000000.01", "date": "2026-09-04", "name": "Over", "pending": false}
        ]}
        """,
    )
    assert [row["client_id"] for row in plaid.entries] == ["fine"]
    assert plaid.entries[0]["amount"] == Decimal("-8.00")
    assert [row["detail"] for row in plaid.errors] == [
        "Use at most 2 decimal places.",
        "Amount must be at most 1,000,000.00.",
    ]


def test_unknown_format_and_invalid_json_name_the_problem() -> None:
    with pytest.raises(HTTPException) as unknown:
        parse_bank_feed("ofx", "<ofx/>")
    assert unknown.value.status_code == 400
    assert "csv" in str(unknown.value.detail)
    assert "plaid_json" in str(unknown.value.detail)

    with pytest.raises(HTTPException) as broken:
        parse_bank_feed("plaid_json", "{not json")
    assert broken.value.status_code == 400
    assert "JSON" in str(broken.value.detail)


def test_oversized_bank_feed_content_is_rejected() -> None:
    oversized = "occurred_on,payee,amount\n" + ("2026-09-02,Fake Cafe,-1.00\n" * 200_000)
    assert len(oversized) > 5_000_000
    with pytest.raises(HTTPException) as caught:
        parse_bank_feed("csv", oversized)
    assert caught.value.status_code in {413, 422}
    assert "content" in str(caught.value.detail).lower() or "large" in str(caught.value.detail).lower()


def test_bank_feed_import_model_rejects_oversized_content() -> None:
    from pydantic import ValidationError

    from app.models.accounts import BankFeedImport

    with pytest.raises(ValidationError):
        BankFeedImport(account_id=1, format="csv", content="x" * 5_000_001)


def test_bank_feed_module_does_not_call_a_bank_api() -> None:
    source = Path(__file__).resolve().parents[1] / "app" / "domain" / "bank_feed.py"
    text = source.read_text(encoding="utf-8")
    assert "plaid.com" not in text
    assert "httpx" not in text
    assert "urllib" not in text
    assert "requests" not in text
