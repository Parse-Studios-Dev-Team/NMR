"""NMR-548: pattern alerts appear only when the pattern applies."""

from decimal import Decimal

from app.domain.runway import CASH_FLOOR, pattern_alerts


def _envelopes():
    return [
        {"category": "Groceries", "assigned": "350.00", "remaining": "-20.00"},
        {"category": "Dining", "assigned": "80.00", "remaining": "4.00"},
        {"category": "Housing", "assigned": "1650.00", "remaining": "0.00"},
    ]


def _variable():
    return [
        {"category": "Groceries", "weekly_average": "100.00"},
        {"category": "Vehicle", "weekly_average": "40.00"},
    ]


def _ids(**kwargs):
    return [row["id"] for row in pattern_alerts(**kwargs)]


def test_spent_envelopes_alert_names_days_and_paychecks_left() -> None:
    alerts = pattern_alerts(
        envelopes=_envelopes(),
        days_left=19,
        paychecks_left=1,
        ready_to_assign=Decimal("400.00"),
        next_rent=Decimal("1650.00"),
        variable_spend=[],
        month_lows=[],
    )
    card = next(row for row in alerts if row["id"] == "envelopes_spent")
    assert card["days_left"] == 19
    assert card["paychecks_left"] == 1


def test_spent_envelopes_alert_hides_when_a_paycheck_or_day_is_not_left() -> None:
    common = dict(
        envelopes=_envelopes(),
        ready_to_assign=Decimal("0"),
        next_rent=None,
        variable_spend=[],
        month_lows=[],
    )
    assert "envelopes_spent" not in _ids(days_left=0, paychecks_left=1, **common)
    assert "envelopes_spent" not in _ids(days_left=10, paychecks_left=0, **common)


def test_spent_envelopes_alert_hides_when_an_envelope_still_has_room() -> None:
    roomy = _envelopes() + [{"category": "Dining out", "assigned": "80.00", "remaining": "40.00"}]
    assert "envelopes_spent" not in _ids(
        envelopes=roomy,
        days_left=10,
        paychecks_left=1,
        ready_to_assign=Decimal("0"),
        next_rent=None,
        variable_spend=[],
        month_lows=[],
    )


def test_essentials_alert_when_the_envelope_cannot_cover_the_trailing_average() -> None:
    alerts = pattern_alerts(
        envelopes=[{"category": "Groceries", "assigned": "100.00", "remaining": "10.00"}],
        days_left=14,
        paychecks_left=0,
        ready_to_assign=Decimal("0"),
        next_rent=None,
        variable_spend=_variable(),
        month_lows=[],
    )
    card = next(row for row in alerts if row["id"] == "essentials_underfunded")
    groceries = next(row for row in card["categories"] if row["category"] == "Groceries")
    assert Decimal(groceries["gap"]) == Decimal("190.00")
    vehicle = next(row for row in card["categories"] if row["category"] == "Vehicle")
    assert Decimal(vehicle["funded"]) == Decimal("0.00")
    assert Decimal(vehicle["gap"]) == Decimal("80.00")


def test_essentials_alert_hides_when_the_envelope_covers_the_average() -> None:
    assert "essentials_underfunded" not in _ids(
        envelopes=[{"category": "Groceries", "assigned": "500.00", "remaining": "500.00"}],
        days_left=7,
        paychecks_left=0,
        ready_to_assign=Decimal("0"),
        next_rent=None,
        variable_spend=[{"category": "Groceries", "weekly_average": "100.00"}],
        month_lows=[],
    )


def test_rta_alert_when_ready_to_assign_is_fully_held_for_rent() -> None:
    alerts = pattern_alerts(
        envelopes=[],
        days_left=0,
        paychecks_left=0,
        ready_to_assign=Decimal("1500.00"),
        next_rent=Decimal("1650.00"),
        variable_spend=[],
        month_lows=[],
    )
    card = next(row for row in alerts if row["id"] == "rta_held_for_rent")
    assert card["ready_to_assign"] == "1500.00"
    assert card["next_rent"] == "1650.00"


def test_rta_alert_hides_when_ready_to_assign_exceeds_the_next_rent() -> None:
    assert "rta_held_for_rent" not in _ids(
        envelopes=[],
        days_left=0,
        paychecks_left=0,
        ready_to_assign=Decimal("2000.00"),
        next_rent=Decimal("1650.00"),
        variable_spend=[],
        month_lows=[],
    )
    assert "rta_held_for_rent" not in _ids(
        envelopes=[],
        days_left=0,
        paychecks_left=0,
        ready_to_assign=Decimal("40.00"),
        next_rent=Decimal("1650.00"),
        variable_spend=[],
        month_lows=[],
    )


def test_shortfall_month_alert_names_the_first_month_below_the_floor() -> None:
    alerts = pattern_alerts(
        envelopes=[],
        days_left=0,
        paychecks_left=0,
        ready_to_assign=Decimal("0"),
        next_rent=None,
        variable_spend=[],
        month_lows=[
            {"month": "2026-11", "low": "800.00"},
            {"month": "2027-01", "low": "-2597.61"},
            {"month": "2027-02", "low": "-7398.80"},
        ],
        floor=CASH_FLOOR,
    )
    card = next(row for row in alerts if row["id"] == "shortfall_month")
    assert card["month"] == "2027-01"
    assert card["low"] == "-2597.61"
    assert card["short_months"] == 2


def test_shortfall_month_alert_hides_when_every_month_clears_the_floor() -> None:
    assert "shortfall_month" not in _ids(
        envelopes=[],
        days_left=0,
        paychecks_left=0,
        ready_to_assign=Decimal("0"),
        next_rent=None,
        variable_spend=[],
        month_lows=[{"month": "2027-01", "low": "50.00"}],
    )
