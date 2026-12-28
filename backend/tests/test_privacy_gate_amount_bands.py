"""Staff-session dollar bands use the same edges as egress_mask.amount_band."""

import pytest

from app.domain.egress_mask import amount_band
from privacy_gate import _amount_band


@pytest.mark.parametrize(
    "value",
    ["-17.48", "762.18", "-84.27", "$1,234.56", "\u221280.00", "250000", "abc", "0"],
)
def test_privacy_gate_amount_band_matches_egress(value: str) -> None:
    assert _amount_band(value) == amount_band(value)
