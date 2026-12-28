"""Adversarial: account numbers and exact amounts must never reach a model (2026-10-21 finding)."""
from decimal import Decimal

import pytest

from app.domain.egress_mask import amount_band, scrub_text
from app.domain.embeddings import build_embedding_text
from app.domain.generate import build_messages

LEAKS = [
    "acct 123456789012",
    "ref 98765432109876543210",
    "card 4111-1111-1111-1111",
    "card 4111 1111 1111 1111",
    "ach 021000021 to 123456789",
    "acct:123456789012.",
    "WIRE 000111222333444",
]


@pytest.mark.parametrize("memo", LEAKS)
def test_scrub_removes_digit_runs(memo: str) -> None:
    out = scrub_text(memo)
    digits = "".join(ch for ch in out if ch.isdigit())
    assert len(digits) <= 8  # at most a last-4 hint per run
    for token in memo.replace(":", " ").replace(".", " ").split():
        if sum(c.isdigit() for c in token) >= 6:
            assert token not in out


@pytest.mark.parametrize("memo", LEAKS)
def test_prompt_never_carries_account_number_or_exact_amount(memo: str) -> None:
    messages = build_messages(
        evidence=[{"id": 1, "payee": f"PAYEE {memo}", "amount": "-1234.56", "category": "Bills"},
                  {"id": 2, "kind": "remaining", "category": "Bills", "remaining": "812.40"}],
        payee=f"Harbor Lane Bakery {memo}",
        amount=Decimal("-1234.56"),
    )
    blob = " ".join(m["content"] for m in messages)
    import re
    for run in re.findall(r"\d(?:[ \-]?\d){5,}", memo):
        assert run not in blob
        assert re.sub(r"\D", "", run) not in re.sub(r"[ \-]", "", blob)
    for figure in ("1234.56", "1,234.56", "812.40"):
        assert figure not in blob
    assert "amount_band=-1000-5000" in blob  # sign kept


def test_embedding_text_masks_memo_and_amount() -> None:
    text = build_embedding_text("ZELLE 123456789012", Decimal("-1234.56"), "acct 123456789012 $45.10")
    assert "123456789012" not in text
    assert "1234.56" not in text and "45.10" not in text
    assert "1000-5000" in text


def test_amount_band_keeps_sign_and_handles_junk() -> None:
    assert amount_band("-17.48") == "-10-50"
    assert amount_band("762.18") == "500-1000"
    assert amount_band("$1,234.56") == "1000-5000"
    assert amount_band("−80.00") == "-50-100"
    assert amount_band("abc") == "unknown"
    assert amount_band("250000") == "100000+"


def test_dates_and_short_numbers_survive() -> None:
    assert scrub_text("Publix 2026-10-21 store 1234") == "Publix 2026-10-21 store 1234"
