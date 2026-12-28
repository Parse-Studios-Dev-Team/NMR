"""Payroll classification follows the shared payee-classification corpus."""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.domain.floor_line import is_paycheck
from app.domain.income_type import classify_income_type
from app.domain.payroll_marks import (
    _NON_PAYROLL_PHRASES,
    _NON_PAYROLL_TOKENS,
    _PAYROLL_CATEGORIES,
    _PAYROLL_PHRASES,
    _PAYROLL_TOKENS,
    _TRANSFER_TOKENS,
)
from tests.payroll_classification_corpus import load_payroll_classification_corpus

CORPUS = load_payroll_classification_corpus()
JS_INCOME_TYPE = Path(__file__).resolve().parents[2] / "frontend" / "src" / "incomeType.js"


def _js_runtime_constants() -> dict[str, list[str]]:
    source = JS_INCOME_TYPE.read_text(encoding="utf-8")

    def _array(name: str) -> list[str]:
        match = re.search(
            rf"(?:export )?const {name} = (?:new Set\()?(\[[^\]]+\])\)?;",
            source,
        )
        assert match, f"{name} is not declared in incomeType.js"
        return json.loads(match.group(1))

    constants = {
        "payroll_tokens": _array("PAYROLL_TOKENS"),
        "payroll_phrases": _array("PAYROLL_PHRASES"),
        "payroll_categories": _array("PAYROLL_CATEGORIES"),
        "non_payroll_tokens": _array("NON_PAYROLL_TOKENS"),
        "non_payroll_phrases": _array("NON_PAYROLL_PHRASES"),
        "transfer_tokens": _array("TRANSFER_TOKENS"),
    }
    bonus = re.search(r"(?:export )?const BONUS_TOKENS = (\[[^\]]+\]);", source)
    if bonus:
        constants["bonus_tokens"] = json.loads(bonus.group(1))
    return constants


def test_corpus_is_versioned_and_lists_matching_rules() -> None:
    assert CORPUS["version"] == 1
    assert CORPUS["matching_rules"]
    assert CORPUS["cases"]
    assert CORPUS["contract"]
    assert CORPUS["contract_matching_rules"]


def test_runtime_matching_constants_match_the_corpus_contract() -> None:
    contract = CORPUS["contract"]
    assert list(_PAYROLL_TOKENS) == contract["payroll_tokens"]
    assert list(_PAYROLL_PHRASES) == contract["payroll_phrases"]
    assert sorted(_PAYROLL_CATEGORIES) == sorted(contract["payroll_categories"])
    assert list(_NON_PAYROLL_TOKENS) == contract["non_payroll_tokens"]
    assert list(_NON_PAYROLL_PHRASES) == contract["non_payroll_phrases"]
    assert list(_TRANSFER_TOKENS) == contract["transfer_tokens"]
    js_constants = _js_runtime_constants()
    assert js_constants["payroll_tokens"] == contract["payroll_tokens"]
    assert js_constants["payroll_phrases"] == contract["payroll_phrases"]
    assert sorted(js_constants["payroll_categories"]) == sorted(contract["payroll_categories"])
    assert js_constants["non_payroll_tokens"] == contract["non_payroll_tokens"]
    assert js_constants["non_payroll_phrases"] == contract["non_payroll_phrases"]
    assert js_constants["transfer_tokens"] == contract["transfer_tokens"]
    if "bonus_tokens" in contract:
        assert js_constants.get("bonus_tokens") == contract["bonus_tokens"]


def test_every_matching_rule_has_positive_and_negative_corpus_examples() -> None:
    seen: dict[str, set[str]] = {rule: set() for rule in CORPUS["matching_rules"]}
    for case in CORPUS["cases"]:
        for rule, polarity in case.get("covers", {}).items():
            assert rule in seen, f"{case['id']} covers unknown rule {rule}"
            assert polarity in {"positive", "negative"}, (case["id"], rule, polarity)
            seen[rule].add(polarity)
    missing = {
        rule: sorted({"positive", "negative"} - polarities)
        for rule, polarities in seen.items()
        if polarities != {"positive", "negative"}
    }
    assert missing == {}


def test_every_contract_rule_is_covered_by_matching_rules() -> None:
    coverage = CORPUS["contract_matching_rules"]
    assert set(coverage) == set(CORPUS["contract"])
    covered_rules = {rule for rules in coverage.values() for rule in rules}
    assert covered_rules <= set(CORPUS["matching_rules"])
    seen: dict[str, set[str]] = {rule: set() for rule in CORPUS["matching_rules"]}
    for case in CORPUS["cases"]:
        for rule, polarity in case.get("covers", {}).items():
            seen[rule].add(polarity)
    for contract_rule, matching_rules in coverage.items():
        assert matching_rules, contract_rule
        for rule in matching_rules:
            assert seen[rule] == {"positive", "negative"}, (contract_rule, rule)


def test_creation_helper_matches_corpus() -> None:
    for case in CORPUS["cases"]:
        actual = classify_income_type(
            amount=case["amount"],
            payee=case["payee"],
            category=case["category"],
            transfer_account_id=case["transfer_account_id"],
            income_type=case["income_type"],
        )
        assert actual == case["expected_income_type"], case["id"]


def test_floor_line_fallback_matches_corpus() -> None:
    for case in CORPUS["cases"]:
        names = [case["category"]] if case["category"] else []
        actual = is_paycheck(names, case["payee"])
        assert actual is case["expected_paycheck"], case["id"]
