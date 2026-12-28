"""NMR-287: pure category rule resolver. Port V1 shape, not V1 rows."""

from decimal import Decimal

from app.domain.category_rules import (
    amount_in_window,
    direction_matches,
    resolve_category,
    text_matches,
)


def test_contains_equals_and_starts_with() -> None:
    assert text_matches("contains", "Publix", "PUBLIX #1234")
    assert not text_matches("equals", "Publix", "PUBLIX #1234")
    assert text_matches("equals", "Publix", "publix")
    assert text_matches("starts_with", "Cash App", "Cash App* Alex")
    assert not text_matches("starts_with", "App", "Cash App")
    assert not text_matches("contains", "", "Publix")
    assert not text_matches("contains", "Publix", "")


def test_amount_window_min_inclusive_max_exclusive() -> None:
    assert amount_in_window(Decimal("-14.99"), None, Decimal("15"))
    assert not amount_in_window(Decimal("-15.00"), None, Decimal("15"))
    assert amount_in_window(Decimal("-15.00"), Decimal("15"), None)
    assert not amount_in_window(Decimal("-14.99"), Decimal("15"), None)
    assert amount_in_window(Decimal("-20"), None, None)
    assert not amount_in_window(None, Decimal("1"), None)


def test_direction_follows_signed_amount() -> None:
    assert direction_matches("any", Decimal("-10"))
    assert direction_matches("debit", Decimal("-10"))
    assert not direction_matches("debit", Decimal("10"))
    assert direction_matches("credit", Decimal("10"))
    assert not direction_matches("credit", Decimal("-10"))
    assert not direction_matches("credit", None)
    assert not direction_matches("debit", Decimal("0"))


def test_highest_priority_wins_then_id() -> None:
    rules = [
        {
            "id": 2,
            "match_text": "Publix",
            "match_type": "contains",
            "category": "Personal",
            "amount_min": None,
            "amount_max": None,
            "direction": "any",
            "priority": 1,
            "enabled": True,
        },
        {
            "id": 1,
            "match_text": "Publix",
            "match_type": "contains",
            "category": "Groceries",
            "amount_min": None,
            "amount_max": None,
            "direction": "any",
            "priority": 10,
            "enabled": True,
        },
    ]
    hit = resolve_category(rules, "Publix Super Market", Decimal("-42.10"))
    assert hit is not None
    assert hit["category"] == "Groceries"
    assert hit["rule_id"] == 1
    assert "Publix" in hit["explanation"]


def test_account_rule_beats_global_rule_at_the_same_priority() -> None:
    rules = [
        {
            "id": 1,
            "match_text": "Publix",
            "match_type": "contains",
            "category": "Groceries",
            "amount_min": None,
            "amount_max": None,
            "direction": "any",
            "priority": 0,
            "enabled": True,
            "account_id": None,
            "is_global": True,
        },
        {
            "id": 2,
            "match_text": "Publix",
            "match_type": "contains",
            "category": "Shop Supplies",
            "amount_min": None,
            "amount_max": None,
            "direction": "any",
            "priority": 0,
            "enabled": True,
            "account_id": 9,
            "is_global": False,
        },
    ]
    hit = resolve_category(rules, "Publix", Decimal("-10"))
    assert hit is not None
    assert hit["category"] == "Shop Supplies"
    assert hit["rule_id"] == 2


def test_higher_priority_global_beats_lower_priority_account_rule() -> None:
    rules = [
        {
            "id": 2,
            "match_text": "Publix",
            "match_type": "contains",
            "category": "Shop Supplies",
            "amount_min": None,
            "amount_max": None,
            "direction": "any",
            "priority": 0,
            "enabled": True,
            "account_id": 9,
            "is_global": False,
        },
        {
            "id": 1,
            "match_text": "Publix",
            "match_type": "contains",
            "category": "Groceries",
            "amount_min": None,
            "amount_max": None,
            "direction": "any",
            "priority": 5,
            "enabled": True,
            "account_id": None,
            "is_global": True,
        },
    ]
    hit = resolve_category(rules, "Publix", Decimal("-10"))
    assert hit is not None
    assert hit["category"] == "Groceries"
    assert hit["rule_id"] == 1


def test_no_match_returns_none() -> None:
    rules = [
        {
            "id": 1,
            "match_text": "Wawa",
            "match_type": "contains",
            "category": "Gas",
            "amount_min": None,
            "amount_max": None,
            "direction": "debit",
            "priority": 0,
            "enabled": True,
        }
    ]
    assert resolve_category(rules, "Unknown Payee", Decimal("-10")) is None
    assert resolve_category(rules, "Wawa", Decimal("10")) is None
    disabled = [{**rules[0], "enabled": False}]
    assert resolve_category(disabled, "Wawa", Decimal("-10")) is None
