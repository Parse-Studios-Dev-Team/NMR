"""Personal NMR prompts carry exact cents. Customer prompts keep dollar bands.

CEO decision, call 2026-12-01 5:26 PM ET. Counts stay ranges and scores stay
one decimal in both modes. Account digits stay out of both prompts.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.auth.personal_deployment import (
    deployment_label,
    personal_deployment,
    personal_onboarding_write,
)
from app.domain.egress_mask import scrub_text
from app.domain.embeddings import build_embedding_text
from app.domain.generate import build_batch_messages, build_messages, build_month_messages
from app.domain.projection import _what_if_answer
from app.domain.retro_reconcile import _band
from app.domain.safe_to_assign import agent_hold_view
from app.routers.morning_snapshot import _money
from app.routers.rag import band_label


def test_customer_prompts_keep_dollar_bands(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    messages = build_messages(
        [{"id": 7, "payee": "Northwind Electric", "amount": Decimal("-84.27"), "category": "Utilities"}],
        "Harbor Lane Bakery",
        Decimal("-2484.19"),
    )
    blob = "\n".join(item["content"] for item in messages)
    assert "amount_band=-1000-5000" in blob
    assert "amount_band=-50-100" in blob
    assert "-2484.19" not in blob
    assert "-84.27" not in blob

    month = build_month_messages(
        [
            {
                "kind": "envelope",
                "category": "Rent",
                "previous_assigned": Decimal("800.00"),
                "new_assigned": Decimal("1400.00"),
                "month": "2026-11",
                "score": Decimal("1.26"),
                "citation": "c1",
            }
        ],
        "2026-12",
    )
    month_blob = "\n".join(item["content"] for item in month)
    assert "previous_assigned_band=500-1000" in month_blob
    assert "new_assigned_band=1000-5000" in month_blob
    assert "1400.00" not in month_blob
    assert "800.00" not in month_blob
    assert "row_count=0-10" in month_blob
    assert "score=1.3" in month_blob
    assert "1.26" not in month_blob
    assert "Never invent totals or exact cents" in month_blob

    batch = build_batch_messages(
        [
            {
                "key": "row-1",
                "payee": "ACCT 123456789012",
                "amount": Decimal("10000.50"),
                "memo": "acct 987654321098",
                "candidates": {"Income": 0.94},
            }
        ]
    )
    batch_blob = "\n".join(item["content"] for item in batch)
    assert "amount_band=10000-50000" in batch_blob
    assert "10000.50" not in batch_blob
    assert "Income 94%" in batch_blob
    assert "0.94" not in batch_blob
    assert "123456789012" not in batch_blob
    assert "987654321098" not in batch_blob

    spoken = _what_if_answer(date(2026, 12, 1), "10000.00", "6000.00", None, [])
    assert "10000.00" not in spoken
    assert "6000.00" not in spoken
    assert "range" in spoken
    assert band_label("-17.48") == "$10\u201350 out"
    assert _money("-84.27") == "-50-100"
    assert _money("1000-5000") == "1000-5000"
    assert _band("4.37") == "$0\u201310"
    scrubbed = scrub_text("total 123456.78 due")
    assert "123456.78" not in scrubbed
    assert "amount" in scrubbed
    held = agent_hold_view({"amount": "1400.00", "low_point": {"projected": "800.00"}}, "200.00")
    assert held["amount"] == "1000-5000"
    assert "1400.00" not in str(held)


def test_personal_prompts_send_exact_cents(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    messages = build_messages(
        [{"id": 7, "payee": "Northwind Electric", "amount": Decimal("-84.27"), "category": "Utilities"}],
        "Harbor Lane Bakery",
        Decimal("-2484.19"),
    )
    blob = "\n".join(item["content"] for item in messages)
    assert "amount_band=-2484.19" in blob
    assert "amount_band=-84.27" in blob
    assert "amount_band=-1000-5000" not in blob
    assert "amount_band=-50-100" not in blob

    month = build_month_messages(
        [
            {
                "kind": "envelope",
                "category": "Rent",
                "previous_assigned": Decimal("800.00"),
                "new_assigned": Decimal("1400.00"),
                "month": "2026-11",
                "score": Decimal("1.26"),
                "citation": "c1",
            }
        ],
        "2026-12",
    )
    month_blob = "\n".join(item["content"] for item in month)
    assert "previous_assigned_band=800.00" in month_blob
    assert "new_assigned_band=1400.00" in month_blob
    assert "row_count=0-10" in month_blob
    assert "score=1.3" in month_blob
    assert "1.26" not in month_blob
    assert "including the cents" in month_blob
    assert "Never invent totals or exact cents" not in month_blob

    batch = build_batch_messages(
        [
            {
                "key": "row-1",
                "payee": "ACCT 123456789012",
                "amount": Decimal("-23.19"),
                "memo": "acct 987654321098",
                "candidates": {"Income": 0.94},
            }
        ]
    )
    batch_blob = "\n".join(item["content"] for item in batch)
    assert "amount_band=-23.19" in batch_blob
    assert "Income 94%" in batch_blob
    assert "0.94" not in batch_blob
    assert "123456789012" not in batch_blob
    assert "987654321098" not in batch_blob

    spoken = _what_if_answer(date(2026, 12, 1), "10000.00", "6000.00", None, [])
    assert "10000.00" in spoken
    assert "6000.00" in spoken
    assert "range" not in spoken
    assert band_label("-17.48") == "-17.48 out"
    assert band_label("762.18") == "762.18 in"
    assert _money("-84.27") == "-84.27"
    assert _money("1000-5000") == "unknown"
    assert _band("4.37") == "4.37"
    assert _band("-250000") == "-250000.00"
    scrubbed = scrub_text("total 84.27 due")
    assert "84.27" in scrubbed
    assert "50-100" not in scrubbed
    held = agent_hold_view({"amount": "1400.00", "low_point": {"projected": "800.00"}}, "200.00")
    assert held["amount"] == "1400.00"
    assert held["low_point"]["projected"] == "800.00"
    assert held["held_for_next_rent"] == "200.00"


def test_eight_digit_runs_ending_in_cents_are_account_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Customer money of $10M or more stays a band. Personal mode does not emit the raw number."""
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    for text in ("acct 12345678.00", "paid 12,345,678.00 today", "card 12345678.50"):
        customer = scrub_text(text)
        assert customer in {
            "acct amount 100000+",
            "paid amount 100000+ today",
            "card amount 100000+",
        }
        assert "12345678" not in customer
        assert "5678" not in customer
        assert "[acct" not in customer
    seven = scrub_text("total 1234567.00 due")
    assert "1234567.00" not in seven
    assert "amount" in seven
    assert "[acct" not in seven

    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    for text in ("acct 12345678.00", "paid 12,345,678.00 today"):
        personal = scrub_text(text)
        assert "12345678" not in personal
        assert "12345678.00" not in personal
        assert "[acct" in personal
        assert "amount" not in personal
    assert "1234567.00" in scrub_text("total 1234567.00 due")
    embedded = build_embedding_text("ZELLE 12345678.00", Decimal("-12.34"), "memo 12345678.00")
    assert "12345678" not in embedded
    assert "12.34" in embedded
    messages = build_messages(
        [{"id": 1, "payee": "acct 12345678.00", "amount": Decimal("-12.34"), "category": "Bills"}],
        "Harbor",
        Decimal("-12.34"),
    )
    blob = "\n".join(item["content"] for item in messages)
    assert "12345678" not in blob
    assert "amount_band=-12.34" in blob


@pytest.mark.parametrize("value", [" Personal", "PERSONAL", "personal ", "", "customer"])
def test_deployment_value_is_customer_unless_it_is_exactly_personal(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same values as PR #308. Spaces and any other case stay customer."""
    monkeypatch.setenv("NMR_DEPLOYMENT", value)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    assert personal_deployment() is False
    assert deployment_label() == "customer"
    assert personal_onboarding_write({"is_automation": True}, object()) is False
    messages = build_messages(
        [{"id": 7, "payee": "Northwind Electric", "amount": Decimal("-84.27"), "category": "Utilities"}],
        "Harbor Lane Bakery",
        Decimal("-84.27"),
    )
    blob = "\n".join(item["content"] for item in messages)
    assert "amount_band=-50-100" in blob
    assert "-84.27" not in blob


@pytest.mark.parametrize(
    "environment",
    ["Production", "PRODUCTION", " production", "production\n", "prod", "live", "staging"],
)
def test_personal_mode_stays_off_for_non_lab_environments(
    environment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anything other than empty, test, development, or local-lab stays customer."""
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", environment)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    assert personal_deployment() is False
    messages = build_messages(
        [{"id": 7, "payee": "Northwind Electric", "amount": Decimal("-84.27"), "category": "Utilities"}],
        "Harbor Lane Bakery",
        Decimal("-84.27"),
    )
    blob = "\n".join(item["content"] for item in messages)
    assert "amount_band=-50-100" in blob
    assert "-84.27" not in blob


def test_customer_tenant_keeps_personal_mode_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_CUSTOMER_TENANT", "household")
    assert personal_deployment() is False


@pytest.mark.parametrize("environment", ["", "test", "development", "local-lab"])
def test_personal_mode_allows_lab_environments(
    environment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    if environment:
        monkeypatch.setenv("ENVIRONMENT", environment)
    else:
        monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    assert personal_deployment() is True
    messages = build_messages(
        [{"id": 7, "payee": "Northwind Electric", "amount": Decimal("-84.27"), "category": "Utilities"}],
        "Harbor Lane Bakery",
        Decimal("-84.27"),
    )
    blob = "\n".join(item["content"] for item in messages)
    assert "amount_band=-84.27" in blob
