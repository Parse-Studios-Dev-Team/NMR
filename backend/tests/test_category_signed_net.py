"""Signed net for one month-summary category. No database."""

from decimal import Decimal

from app.domain.budget_math import category_signed_net


def test_category_signed_net_is_outflow_minus_return() -> None:
    assert category_signed_net(Decimal("280.00"), Decimal("120.00")) == Decimal("160.00")
    assert category_signed_net(Decimal("0.00"), Decimal("120.00")) == Decimal("-120.00")
    assert category_signed_net(Decimal("40.00"), Decimal("0")) == Decimal("40.00")
