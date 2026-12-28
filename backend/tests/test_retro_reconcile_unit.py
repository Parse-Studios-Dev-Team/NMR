"""Retro reconciliation, DB-free: selector validation, protected skips, deltas,
hash stability, masking, inverse, HTTP route is plan-only and masked for staff."""
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.domain import retro_reconcile as rr


def row(split_id, entry_id, account_id, cat, amount="-4.00", payee="Shell", cat_id=7, linked=None, debt=None,
        status="cleared", d=date(2026, 3, 5)):
    return {"split_id": split_id, "entry_id": entry_id, "account_id": account_id, "category": cat,
            "category_id": cat_id, "split_amount": Decimal(amount.lstrip("-")), "entry_amount": Decimal(amount),
            "payee": payee, "occurred_on": d, "status": status, "linked_entry_id": linked, "debt_id": debt}


def test_selector_requires_target_and_narrowing():
    with pytest.raises(rr.RetroError):
        rr.Selector.from_dict({"payee_pattern": "shell"})
    with pytest.raises(rr.RetroError):
        rr.Selector.from_dict({"target_category": "Vehicle"})  # too broad
    with pytest.raises(rr.RetroError):
        rr.Selector.from_dict({"target_category": "Vehicle", "categories": ["Dining"], "direction": "sideways"})
    sel = rr.Selector.from_dict({"target_category": "Vehicle", "categories": ["Dining"], "amount_min": "25",
                                 "date_from": "2026-01-01"})
    assert sel.amount_min == Decimal("25") and sel.date_from == date(2026, 1, 1)


def test_protected_rows_and_account_always_skipped():
    rows = [row(1, 15751, 12, "Dining"), row(2, 4711, 12, "Dining"), row(3, 900, 13, "Dining"),
            row(4, 901, 12, "Dining", linked=55), row(5, 902, 12, "Dining", debt=3),
            row(6, 903, 12, "Conveniences"), row(7, 904, 12, "Dining")]
    moves, skipped = rr.classify_rows(rows, "Conveniences", rr.protected_entry_ids(), rr.protected_account_ids())
    assert [m["split_id"] for m in moves] == [7]
    assert skipped == {"protected_row": 2, "protected_account": 1, "transfer": 1, "debt_payment": 1,
                       "already_target": 1}


def test_default_protected_ids_and_env_override(monkeypatch):
    assert rr.protected_entry_ids() == frozenset({15751, 4711, 4712, 4629, 15837, 15838})
    monkeypatch.setenv("NMR_RETRO_PROTECTED_ENTRY_IDS", "1,2")
    monkeypatch.setenv("NMR_RETRO_PROTECTED_ACCOUNT_IDS", "99")
    assert rr.protected_entry_ids() == frozenset({1, 2}) and rr.protected_account_ids() == frozenset({99})


def test_month_deltas_move_actuals_only_for_outflows():
    moves = [row(1, 1, 12, "Dining", "-4.00"), row(2, 2, 12, "Dining", "-6.00", d=date(2026, 3, 20)),
             row(3, 3, 12, "Dining", "-40.00", d=date(2026, 4, 2)), row(4, 4, 12, "Dining", "12.00")]
    deltas = rr.month_deltas(moves, "Conveniences")
    assert deltas[(12, date(2026, 3, 1))] == {"Dining": Decimal("-10.00"), "Conveniences": Decimal("10.00")}
    assert deltas[(12, date(2026, 4, 1))]["Conveniences"] == Decimal("40.00")
    assert len(deltas) == 2  # the inflow does not count toward spend


def test_plan_hash_is_order_independent_and_target_bound():
    a = [row(1, 1, 12, "Dining"), row(2, 2, 12, "Dining")]
    assert rr.plan_hash("X", a) == rr.plan_hash("X", list(reversed(a)))
    assert rr.plan_hash("X", a) != rr.plan_hash("Y", a)
    assert rr.plan_hash("X", a) != rr.plan_hash("X", a[:1])


def _plan():
    return {"selector": {"target_category": "Conveniences", "payee_pattern": "shell|exxon", "entry_ids": [6493],
                         "account_ids": [12]},
            "target_category": "Conveniences",
            "moves": [{"split_id": 77, "entry_id": 6493, "account_id": 12, "date": "2026-03-05", "payee": "Shell 123456",
                       "amount": "4.37", "entry_amount": "-4.37", "from_category": "Dining", "from_category_id": 7,
                       "to_category": "Conveniences"}],
            "move_count": 1, "skipped": {"protected_row": 1},
            "months": [{"account_id": 12, "month": "2026-03-01", "locked": True, "has_budget": True,
                        "categories": [{"category": "Dining", "assigned": "210.00", "actual_before": "198.12",
                                        "actual_after": "193.75", "delta": "-4.37",
                                        "variance_before": "11.88", "variance_after": "16.25"}]}],
            "plan_hash": "ab" * 32}


def test_masked_plan_has_no_payees_ids_or_amounts():
    masked = rr.mask_plan(_plan())
    blob = str(masked)
    for raw in ("Shell", "123456", "6493", "4.37", "198.12", "193.75", "210.00", "shell|exxon", "'account_id'"):
        assert raw not in blob
    assert masked["moves"][0]["amount_band"] == "$0\u201310"
    assert masked["months"][0]["categories"][0]["delta_band"] == "\u2212$0\u201310"
    assert masked["moves"][0]["merchant"].startswith("merchant_") and masked["masked"] is True


def test_inverse_restores_original_categories():
    assert rr.inverse_of(_plan(), target_id=31) == [[77, 31, 7]]


def test_http_plan_route_masks_for_staff_and_has_no_apply(monkeypatch):
    from app.auth.deps import get_current_user
    from app.auth.jwt import create_access_token
    from app.database import get_db
    from app.main import app
    from app.routers import retro_reconcile as route

    class Conn:
        def rollback(self):
            pass

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://postgres:postgres@127.0.0.1:5432/nmr_v2_test",
    )
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-testing-only-minimum-32-chars")
    headers = {"Authorization": f"Bearer {create_access_token(1, agent=False)}"}
    monkeypatch.setattr(route, "build_plan", lambda db, uid, sel: _plan())
    app.dependency_overrides[get_db] = lambda: Conn()
    try:
        for role, masked_q, expect_masked in [("editor", "false", True), ("owner", "true", True), ("owner", "false", False)]:
            app.dependency_overrides[get_current_user] = lambda role=role: {"id": 1, "role": role, "is_automation": False}
            body = TestClient(app).post(
                f"/api/reconcile/retro/plan?masked={masked_q}",
                headers=headers,
                json={"target_category": "Conveniences", "categories": ["Dining"]},
            ).json()
            assert body.get("masked", False) is expect_masked
        paths = {r.path for r in app.routes}
        assert "/api/reconcile/retro/apply" not in paths and "/api/reconcile/retro/undo" not in paths
        app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "owner", "is_automation": False}
        bad = TestClient(app).post("/api/reconcile/retro/plan", headers=headers, json={"payee_pattern": "x"})
        assert bad.status_code == 422
    finally:
        app.dependency_overrides.clear()



def test_ledger_config_defaults_on_for_new_clients():
    from app.domain.ledger_config import DEFAULT
    assert DEFAULT.cstore_default and DEFAULT.fuel_threshold == Decimal("25") and DEFAULT.history_first
    assert DEFAULT.require_row_approval and DEFAULT.cstore_force == ()


def test_bulk_apply_refused_on_row_approval_ledger(monkeypatch):
    plan = _plan()
    plan["moves"] = plan["moves"] * 2
    plan["move_count"] = 2
    plan["row_approval_ledgers"] = [12]
    monkeypatch.setattr(rr, "build_plan", lambda db, uid, sel: plan)
    called = []
    monkeypatch.setattr(rr, "_require_approval", lambda *a: called.append(a))
    sel = rr.Selector.from_dict({"target_category": "Conveniences", "categories": ["Dining"]})
    with pytest.raises(rr.RetroError, match="row-by-row"):
        rr.apply_plan(object(), 1, sel, plan["plan_hash"], 5, "bulk")
    assert called == []  # refused before any approval is consumed or row touched


def test_single_row_plan_passes_row_guard(monkeypatch):
    plan = _plan()
    plan["row_approval_ledgers"] = [12]
    monkeypatch.setattr(rr, "build_plan", lambda db, uid, sel: plan)
    monkeypatch.setattr(rr, "_require_approval", lambda *a: (_ for _ in ()).throw(rr.RetroError("approval checked")))
    sel = rr.Selector.from_dict({"target_category": "Conveniences", "entry_ids": [6493]})
    with pytest.raises(rr.RetroError, match="approval checked"):
        rr.apply_plan(object(), 1, sel, plan["plan_hash"], 5, "one row")
