"""Louis's categorize findings: merchant rules, split-neighbor review, speed
(batched embeddings, model skipped when decided), masked reasons/citations, bands."""
import time
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth.deps import get_current_user
from app.database import get_db
from app.domain.merchant_rules import match_merchant
from app.main import app
from app.routers import rag as rag_router


def n(i, payee, cat, amount="-40.00", score=0.9):
    return {"id": i, "account_id": 1, "payee": payee, "amount": amount, "category": cat,
            "kind": "neighbor", "score": score}


EVIDENCE: dict[str, list[dict[str, Any]]] = {
    # Shell history copied from mis-filed rows: two Dining, which used to give Dining at 1.00.
    "shell": [n(6493, "Shell", "Dining"), n(4849, "Shell", "Dining")],
    "shell_ok": [n(5111, "Shell", "Vehicle"), n(5212, "Shell", "Vehicle"), n(5214, "Shell", "Vehicle")],
    "circle k": [n(16463, "Circle K", "Nicotine", "-12.00", 0.9), n(16464, "Circle K", "Dining", "-9.00", 0.8),
                 n(16465, "Circle K", "Vehicle", "-41.00", 0.7)],
    "wawa": [n(700, "Wawa", "Dining", "-8.00"), n(701, "Wawa", "Dining", "-7.00"), n(702, "Wawa", "Medication", "-14.00")],
    "netflix": [n(800 + k, "Netflix", "Subscriptions", "-15.49") for k in range(4)],
    "publix": [n(900, "Publix", "Groceries", "-50.00"), n(901, "Publix", "Groceries", "-60.00"),
               n(902, "Publix", "Dining", "-9.00")],
    "mystery": [n(1000, "Thing A", "Shopping", score=0.5), n(1001, "Thing B", "Personal", score=0.5)],
    "uber": [n(1100, "Uber", "Income", "18.40"), n(1101, "Uber", "Income", "22.00"), n(1102, "Uber", "Income", "9.00")],
    "lyft": [n(1200, "Lyft", "Income", "30.00"), n(1201, "Lyft", "Transportation", "-12.00")],
    "walgreens": [n(1300, "Walgreens", "Medication", "-12.00"), n(1301, "Walgreens", "Medication", "-9.00"),
                  n(1302, "Walgreens", "Medication", "-15.00"), n(1303, "Walgreens", "Medication", "-11.00"),
                  n(1304, "Walgreens", "Healthcare", "-30.00"), n(1300, "Walgreens", "Medication", "-12.00")],
    "wawa hist": [n(1600, "Wawa Hist", "Dining", "-9.00"), n(1601, "Wawa Hist", "Dining", "-8.00"),
                  n(1602, "Wawa Hist", "Dining", "-11.00")],
    "circle k hist": [n(1800, "Circle K Hist", "Nicotine", "-9.00"), n(1801, "Circle K Hist", "Nicotine", "-8.00"),
                      n(1802, "Circle K Hist", "Nicotine", "-11.00")],
    "target": [n(1400, "Target", "Shopping", score=0.9), n(1401, "Target", "Shopping", score=0.9),
               n(1402, "Target", "Groceries", score=0.9), n(1403, "Target", "Groceries", score=0.9)],
}


class FakeConn:
    def execute(self, *a, **k):  # pragma: no cover
        raise AssertionError("no direct DB use")

    def rollback(self):
        pass


@pytest.fixture
def harness(monkeypatch):
    calls: dict[str, Any] = {"embed": [], "generate": []}

    def fake_embed(texts):
        calls["embed"].append(list(texts))
        return [[0.0] * 4 for _ in texts]

    def fake_retrieve(db, user_id, payee, amount, limit=5, as_of=None, query_vector=None):
        assert query_vector is not None, "batch path must pass the pre-computed vector"
        return [dict(r) for r in EVIDENCE.get(payee.strip().lower(), [])]

    def fake_batch(items):
        calls["generate"].append(items[0]["payee"] if len(items) == 1 else [i["payee"] for i in items])
        calls.setdefault("batches", []).append([i["payee"] for i in items])
        if calls.get("fail"):
            return None
        return {i["key"]: sorted(i["candidates"])[0] for i in items}

    monkeypatch.setattr(rag_router, "config_for_user", lambda db, uid, account_id=None: rag_router.DEFAULT_RULES)
    monkeypatch.setattr(rag_router, "_AI_EST_S", [])
    monkeypatch.setattr(rag_router, "embed_texts", fake_embed)
    monkeypatch.setattr(rag_router, "retrieve_evidence", fake_retrieve)
    monkeypatch.setattr(rag_router, "default_generate_batch", fake_batch)
    app.dependency_overrides[get_db] = lambda: FakeConn()
    app.dependency_overrides[get_current_user] = lambda: {"id": 77, "username": "louis", "role": "user",
                                                          "is_automation": False}
    yield TestClient(app), calls
    app.dependency_overrides.clear()


def post(tc, rows):
    res = tc.post("/api/rag/categorize", json=rows)
    assert res.status_code == 200
    return {r["id"]: r for r in res.json()["results"]}


# 1. merchant rules --------------------------------------------------------

@pytest.mark.parametrize("payee", ["Shell", "SHELL OIL 57444", "Exxon", "BP", "Chevron", "Tesla Supercharger",
                                   "PURCHASE 09/02 TESLA SUPERCHARGER US"])
def test_pure_fuel_is_hard_mapped(payee):
    hit = match_merchant(payee, None, Decimal("-40"))
    assert hit and hit.kind == "fixed" and hit.category == "Vehicle"


@pytest.mark.parametrize("payee", ["Circle K", "WAWA 0123", "RaceTrac", "7-Eleven", "QuikTrip", "Sheetz"])
def test_convenience_stores_are_never_hard_mapped(payee):
    small = match_merchant(payee, None, Decimal("-8.50"))
    assert small and small.kind == "hint" and small.category == "Conveniences"
    fuel = match_merchant(payee, "UNLEADED PUMP 4", Decimal("-8.50"))
    assert fuel.kind == "hint" and fuel.category == "Vehicle"
    big = match_merchant(payee, None, Decimal("-45"))
    assert big.kind == "hint" and big.category == "Vehicle"


@pytest.mark.parametrize("payee", ["Shell Shack Seafood", "Publix", "Mobile Purchase Target"])
def test_no_false_fuel_hits(payee):
    assert match_merchant(payee, None, Decimal("-40")) is None


def test_shell_rule_beats_misfiled_history_and_flags(harness):
    tc, calls = harness
    r = post(tc, [{"id": "s", "payee": "Shell", "amount": -40}])["s"]
    assert r["suggested_category"] == "Vehicle"
    assert r["needs_review"] is True and "rule_disagrees_with_history" in r["review_flags"]
    assert r["confidence"] < 1.0 and r["rag_path"] == "rule"
    assert calls["generate"] == []


def test_shell_rule_agreeing_history_not_flagged(harness):
    tc, _ = harness
    r = post(tc, [{"id": "s", "payee": "Shell", "amount": -40}])["s"]
    assert r["suggested_category"] == "Vehicle"
    EVIDENCE["shell"], saved = EVIDENCE["shell_ok"], EVIDENCE["shell"]
    try:
        r = post(tc, [{"id": "s", "payee": "Shell", "amount": -40}])["s"]
    finally:
        EVIDENCE["shell"] = saved
    assert r["needs_review"] is False and 0.9 <= r["confidence"] <= 0.97
    assert r["reason"] == "Fuel merchant rule: Vehicle. Past rows agree: Vehicle 100%."


def test_circle_k_defaults_to_convenience_store_flagged(harness):
    tc, calls = harness
    r = post(tc, [{"id": "c", "payee": "Circle K", "amount": "-12.00"}])["c"]
    assert r["suggested_category"] == "Conveniences"  # no fuel signal; never a fuel hard-map
    assert r["needs_review"] is True
    assert "convenience_store_fuel_seller" in r["review_flags"] and "neighbors_split" in r["review_flags"]
    assert r["confidence"] < 0.6 and calls["generate"] == []


def test_wawa_pump_sized_is_vehicle_but_flagged(harness):
    tc, _ = harness
    r = post(tc, [{"id": "w", "payee": "Wawa", "amount": "-30.00"}])["w"]
    assert r["suggested_category"] == "Vehicle" and r["needs_review"] is True
    assert "pump-sized" in r["reason"].lower()


# 2. confidence / split neighbors --------------------------------------------

def test_split_neighbors_flag_review(harness):
    tc, _ = harness
    r = post(tc, [{"id": "m", "payee": "Mystery", "amount": -40}])["m"]
    assert r["needs_review"] is True and "neighbors_split" in r["review_flags"]


def test_publix_two_thirds_is_flagged(harness):
    tc, _ = harness
    r = post(tc, [{"id": "p", "payee": "Publix", "amount": -55}])["p"]
    assert r["needs_review"] is True  # 67% < 70% top share


def test_confidence_never_one(harness):
    tc, _ = harness
    out = post(tc, [{"id": k, "payee": k, "amount": -15.49} for k in ("Netflix", "Shell", "Publix", "Circle K")])
    assert all(r["confidence"] < 1.0 for r in out.values())
    assert out["Netflix"]["confidence"] <= rag_router.CONFIDENCE_CAP and out["Netflix"]["needs_review"] is False


def test_shares_and_split_helpers():
    shares = rag_router.neighbor_shares(EVIDENCE["circle k"])
    assert rag_router.neighbors_split(shares)
    assert not rag_router.neighbors_split(rag_router.neighbor_shares(EVIDENCE["netflix"]))


# 3. speed -------------------------------------------------------------------

def test_one_embedding_call_per_batch_and_model_skipped_when_decided(harness):
    tc, calls = harness
    rows = [{"id": str(i), "payee": p, "amount": -10} for i, p in
            enumerate(["Shell", "Circle K", "Wawa", "Netflix", "Netflix", "Exxon", "Mystery"])]
    post(tc, rows)
    assert len(calls["embed"]) == 1 and len(calls["embed"][0]) == 7
    assert calls["batches"] == [["Mystery"]]


def test_model_time_budget_falls_back_flagged(harness, monkeypatch):
    tc, _ = harness
    monkeypatch.setattr(rag_router, "LLM_BUDGET_S", -1.0)
    r = post(tc, [{"id": "m", "payee": "Mystery", "amount": -40}])["m"]
    assert r["rag_path"] == "vote_model_fallback" and r["needs_review"] is True
    assert "model_time_budget" in r["review_flags"]


def test_hundred_rows_fast_with_fakes(harness):
    tc, calls = harness
    rows = [{"id": str(i), "payee": "Netflix", "amount": -15.49} for i in range(100)]
    t = time.perf_counter()
    post(tc, rows)
    assert time.perf_counter() - t < 5 and len(calls["embed"]) == 1


# 4. masking -------------------------------------------------------------------

def test_reason_and_citations_have_no_raw_ids(harness):
    tc, _ = harness
    blob = tc.post("/api/rag/categorize", json=[
        {"id": "a", "payee": "Shell", "amount": -40}, {"id": "b", "payee": "Circle K", "amount": -12},
        {"id": "c", "payee": "Mystery", "amount": -40}]).text
    for raw in ("6493", "4849", "16463", "16464", "1000", "1001"):
        assert raw not in blob
    out = post(tc, [{"id": "c", "payee": "Mystery", "amount": -40}])["c"]
    assert all(c.startswith("ref_") and len(c) == 14 for c in out["citation_ids"])
    assert all("id" not in nb for nb in out["top_k"])
    refs = {nb["ref"] for nb in out["top_k"]}
    assert set(out["citation_ids"]) <= refs


def test_clean_reason():
    assert rag_router.clean_reason("Rows 16463, 6493 and 4849 use Dining (#6493).", [6493]) == "use Dining."


# 5. bands -------------------------------------------------------------------

@pytest.mark.parametrize("value,label", [("-4", "$0\u201310 out"), ("4", "$0\u201310 in"),
                                         ("-17.48", "$10\u201350 out"), ("762.18", "$500\u20131000 in"),
                                         ("-250000", "$100000+ out"), ("abc", "unknown")])
def test_band_label(value, label):
    assert rag_router.band_label(value) == label


def test_reason_bands_are_readable():
    out = rag_router.clean_reason("The amount band is -0-10 and 500-1000.", [])
    assert out == "The amount band is $0\u201310 out and $500\u20131000 in."



# Round 2 (Louis re-test of ff6f003) -----------------------------------------

def test_outflow_never_categorized_from_inflows(harness):
    tc, _ = harness
    r = post(tc, [{"id": "u", "payee": "Uber", "amount": "-18.40"}])["u"]
    assert r["suggested_category"] is None and r["needs_review"] is True
    assert "only_opposite_direction" in r["review_flags"] and "Income" in r["reason"]
    inflow = post(tc, [{"id": "u", "payee": "Uber", "amount": "18.40"}])["u"]
    assert inflow["suggested_category"] == "Income"


def test_opposite_direction_neighbors_dropped_from_vote(harness):
    tc, _ = harness
    r = post(tc, [{"id": "l", "payee": "Lyft", "amount": "-15.00"}])["l"]
    assert r["suggested_category"] == "Transportation"
    assert "opposite_direction_ignored" in r["review_flags"] and "Income" not in r["reason"]


def test_split_direction_helper():
    same, opp = rag_router.split_direction(EVIDENCE["lyft"], Decimal("-1"))
    assert [x["category"] for x in same] == ["Transportation"] and [x["category"] for x in opp] == ["Income"]


def test_wawa_fuel_memo_suggests_vehicle_flagged(harness):
    tc, _ = harness
    r = post(tc, [{"id": "w", "payee": "Wawa", "amount": "-42", "memo": "fuel"}])["w"]
    assert r["suggested_category"] == "Vehicle" and r["needs_review"] is True
    assert r["reason"].startswith("Fuel memo at a convenience store: Vehicle.")


def test_suggestion_and_reason_follow_weighted_evidence(harness):
    tc, _ = harness
    EVIDENCE["cvs"] = [n(1500, "CVS", "Personal", score=0.4), n(1501, "CVS", "Medication", score=1.0),
                       n(1502, "CVS", "Medication", score=0.9)]
    r = post(tc, [{"id": "c", "payee": "CVS", "amount": "-12.00"}])["c"]
    shares = rag_router.neighbor_shares(EVIDENCE["cvs"])
    assert r["suggested_category"] == max(shares, key=shares.get) == "Medication"
    assert r["reason"].startswith("Past rows, same direction: Medication 74%, Personal 26%.")


def test_walgreens_single_outlier_and_duplicate_not_split(harness):
    tc, _ = harness
    r = post(tc, [{"id": "g", "payee": "Walgreens", "amount": "-12.30"}])["g"]
    assert r["suggested_category"] == "Medication"
    assert "neighbors_split" not in r["review_flags"] and r["needs_review"] is False
    assert rag_router._counts(EVIDENCE["walgreens"]) == {"Medication": 4, "Healthcare": 1}


def test_split_needs_two_backed_rivals():
    assert not rag_router.neighbors_split({"Medication": 0.8, "Healthcare": 0.2}, {"Medication": 4, "Healthcare": 1})
    assert rag_router.neighbors_split({"A": 0.75, "B": 0.25}, {"A": 6, "B": 2})
    assert rag_router.neighbors_split({"A": 0.6, "B": 0.4}, {"A": 1, "B": 1})


def test_model_failure_retries_once_then_falls_back_flagged(harness):
    tc, calls = harness
    calls["fail"] = True
    out = post(tc, [{"id": "m", "payee": "Mystery", "amount": -40}, {"id": "n", "payee": "Netflix", "amount": -15.49}])
    assert len(calls["batches"]) == 2  # first try + one retry
    m = out["m"]
    assert m["suggested_category"] in ("Shopping", "Personal") and m["needs_review"] is True
    assert "model_unavailable" in m["review_flags"] and m["rag_path"] == "vote_model_fallback"
    assert out["n"]["needs_review"] is False  # other rows unaffected


def test_parse_batch_rejects_junk_and_invented_categories():
    from app.domain.generate import parse_batch
    items = [{"key": "k0", "candidates": {"A": 0.5, "B": 0.5}}, {"key": "k1", "candidates": {"C": 1.0}}]
    assert parse_batch("not json", items) is None
    assert parse_batch('{"results": [{"key": "k0", "category": "Z"}, {"key": "k1", "category": "C"}]}', items) == {"k1": "C"}


def test_one_model_call_for_many_split_rows(harness):
    tc, calls = harness
    rows = [{"id": f"r{i}", "payee": p, "amount": -40} for i, p in enumerate(["Mystery", "Target", "Publix", "Shell", "Netflix"])]
    out = post(tc, rows)
    assert len(calls["batches"]) == 1 and sorted(calls["batches"][0]) == ["Mystery", "Publix", "Target"]
    assert out["r1"]["rag_path"] == "vote_model_tiebreak" and out["r1"]["needs_review"] is True


def test_model_tiebreak_cannot_override_clear_lead(harness, monkeypatch):
    tc, _ = harness
    monkeypatch.setattr(rag_router, "default_generate_batch", lambda items: {i["key"]: "Dining" for i in items})
    r = post(tc, [{"id": "p", "payee": "Publix", "amount": -55}])["p"]
    assert r["suggested_category"] == "Groceries"  # Dining is 33% vs 67%: outside the tie window



# Conveniences (CEO, Oct 21) ---------------------------------------------

@pytest.mark.parametrize("payee,memo,amount,cat", [
    ("Shell", None, "-4.25", "Conveniences"),     # soda at the pump store
    ("Shell", "fuel", "-4.25", "Vehicle"),              # fuel memo wins
    ("Shell", None, "-40", "Vehicle"),
    ("Tesla Supercharger", None, "-6", "Vehicle"),      # EV charging is never in-store
    ("Circle K", None, "-6.50", "Conveniences"),
    ("Wawa", "gas pump 3", "-12", "Vehicle"),
    ("RaceTrac", None, "-31", "Vehicle"),
])
def test_convenience_store_rules(payee, memo, amount, cat):
    hit = match_merchant(payee, memo, Decimal(amount))
    assert hit is not None and hit.category == cat
    if cat == "Conveniences":
        assert hit.kind == "hint"


def test_convenience_store_rows_always_flagged(harness):
    tc, _ = harness
    # no consistent history for these payees, so the default rule applies
    out = post(tc, [{"id": "a", "payee": "Sunoco", "amount": "-3.50"}, {"id": "b", "payee": "Circle K", "amount": "-6.50"}])
    for r in out.values():
        assert r["suggested_category"] == "Conveniences" and r["needs_review"] is True


def test_schema_seeds_convenience_store_category():
    from app.schema import SCHEMA_STATEMENTS
    assert any("'Conveniences'" in stmt and "NOT EXISTS" in stmt for stmt in SCHEMA_STATEMENTS)



# Round 3 (Louis re-test of 2bd8e68) + the owner's 1:42 PM decision -------------
from app.domain.ledger_config import RuleConfig  # noqa: E402

# the owner's ledger: history-first, no blanket c-store default, Circle K forced to
# Conveniences (flagged) even against history, row-by-row retro approval.
MAINTAINER = RuleConfig(cstore_default=False, history_first=True, require_row_approval=True, cstore_force=("circle k",))


def _with_config(monkeypatch, cfg):
    monkeypatch.setattr(rag_router, "config_for_user", lambda db, uid, account_id=None: cfg)


def test_consistent_history_beats_cstore_default_and_flags_disagreement(harness):
    tc, _ = harness
    r = post(tc, [{"id": "w", "payee": "Wawa Hist", "amount": "-9.08"}])["w"]
    assert r["suggested_category"] == "Dining" and r["rag_path"] == "history_first"
    assert r["needs_review"] is True and "rule_disagrees_with_history" in r["review_flags"]


def test_wawa_history_first_unflagged_on_the_maintainers_ledger(harness, monkeypatch):
    tc, _ = harness
    _with_config(monkeypatch, MAINTAINER)
    r = post(tc, [{"id": "w", "payee": "Wawa Hist", "amount": "-9.08"}])["w"]
    assert r["suggested_category"] == "Dining" and r["needs_review"] is False and r["review_flags"] == []


def test_circle_k_forced_to_conveniences_even_against_history(harness, monkeypatch):
    tc, _ = harness
    _with_config(monkeypatch, MAINTAINER)
    out = post(tc, [{"id": "a", "payee": "Circle K Hist", "amount": "-9.08"},
                    {"id": "b", "payee": "Circle K", "amount": "-12.00"}])
    for r in out.values():
        assert r["suggested_category"] == "Conveniences" and r["needs_review"] is True
    assert match_merchant("Circle K", None, Decimal("-40"), cstore_force=("circle k",)).category == "Vehicle"


def test_fuel_memo_still_beats_history(harness):
    tc, _ = harness
    r = post(tc, [{"id": "w", "payee": "Wawa Hist", "amount": "-9.08", "memo": "fuel"}])["w"]
    assert r["suggested_category"] == "Vehicle" and r["needs_review"] is True


def test_consistent_history_needs_two_rows_and_80_percent():
    one = [n(1, "X", "Dining")]
    assert rag_router.consistent_history(one, "X") is None
    split = [n(1, "X", "Dining"), n(2, "X", "Dining"), n(3, "X", "Nicotine")]
    assert rag_router.consistent_history(split, "X") is None
    assert rag_router.consistent_history(EVIDENCE["wawa hist"], "Wawa Hist") == "Dining"


def test_no_cstore_default_keeps_vote_and_flags(harness, monkeypatch):
    tc, _ = harness
    _with_config(monkeypatch, RuleConfig(cstore_default=False))
    r = post(tc, [{"id": "c", "payee": "Circle K", "amount": "-12.00"}])["c"]
    assert r["suggested_category"] == "Nicotine" and r["needs_review"] is True
    assert "no default on this ledger" in r["reason"]


def test_fuel_threshold_is_per_ledger(harness, monkeypatch):
    tc, _ = harness
    _with_config(monkeypatch, RuleConfig(fuel_threshold=Decimal("50")))
    r = post(tc, [{"id": "w", "payee": "Wawa", "amount": "-30.00"}])["w"]
    assert r["suggested_category"] == "Conveniences"
    assert match_merchant("Wawa", None, Decimal("-30"), fuel_threshold=Decimal("50")).category == "Conveniences"
    assert match_merchant("Wawa", None, Decimal("-30")).category == "Vehicle"


def test_misfiled_wording_only_when_history_majority_disagrees(harness):
    tc, _ = harness
    EVIDENCE["exxon"] = [n(1700, "Exxon", "Vehicle", score=1.0), n(1701, "Exxon", "Vehicle", score=1.0),
                         n(1702, "Exxon", "Dining", score=1.0)]
    r = post(tc, [{"id": "e", "payee": "Exxon", "amount": -40}, {"id": "s", "payee": "Shell", "amount": -40}])
    assert "mis-filed" not in r["e"]["reason"] and "mostly agree" in r["e"]["reason"]
    assert "the Dining rows may be mis-filed" in r["s"]["reason"]


def test_fast_mode_never_calls_ai(harness):
    tc, calls = harness
    res = tc.post("/api/rag/categorize?fast=true", json=[{"id": "m", "payee": "Mystery", "amount": -40}])
    assert res.status_code == 200 and calls["generate"] == []
    assert res.json()["results"][0]["needs_review"] is True


def test_ai_skipped_when_expected_time_exceeds_limit(harness, monkeypatch):
    tc, calls = harness
    monkeypatch.setattr(rag_router, "_AI_EST_S", [4.0])
    r = post(tc, [{"id": "m", "payee": "Mystery", "amount": -40}])["m"]
    assert calls["generate"] == [] and "model_time_budget" in r["review_flags"]
    res = tc.post("/api/rag/categorize?ai_limit_s=10", json=[{"id": "m", "payee": "Mystery", "amount": -40}])
    assert calls["batches"] == [["Mystery"]] and res.json()["results"][0]["rag_path"] == "vote_model_tiebreak"


def test_default_ai_limit_is_three_seconds():
    assert rag_router.LLM_BUDGET_S == 3.0


def test_rename_migration_renames_row_not_duplicate():
    from app.schema import SCHEMA_STATEMENTS
    joined = " ".join(SCHEMA_STATEMENTS)
    assert "UPDATE categories SET name = 'Conveniences'" in joined and "WHERE name = 'Convenience Store'" in joined
    assert joined.index("SET name = 'Conveniences'") < joined.index("SELECT 'Conveniences'")
