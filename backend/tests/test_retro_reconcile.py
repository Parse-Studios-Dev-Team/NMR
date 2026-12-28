"""Retro reconciliation against the test database: dry run never writes, apply
needs an approval bound to the plan hash, protected rows are skipped, undo restores."""
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain import retro_reconcile as rr
from tests.test_rag import _seed_owned_account


def _ids(conn):
    admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
    return admin


def _cat_of(conn, entry_id):
    return conn.execute(text("""SELECT c.name FROM ledger_splits s JOIN categories c ON c.id = s.category_id
                                WHERE s.entry_id = :e"""), {"e": entry_id}).scalar_one()


@pytest.fixture
def seeded(db: Engine, monkeypatch):
    with db.begin() as conn:
        admin = _ids(conn)
        small = _seed_owned_account(conn, payee="Shell", amount="-4.37", category="Dining")
        big = _seed_owned_account(conn, payee="Exxon", amount="-41.00", category="Dining")
        prot = _seed_owned_account(conn, payee="Shell", amount="-3.10", category="Dining")
        other = _seed_owned_account(conn, payee="Chipotle", amount="-12.00", category="Dining")
    monkeypatch.setenv("NMR_RETRO_PROTECTED_ENTRY_IDS", str(prot))
    return {"admin": admin, "small": small, "big": big, "prot": prot, "other": other}


SEL = {"target_category": "Conveniences", "payee_pattern": "^(shell|exxon)", "categories": ["Dining"],
       "direction": "out", "amount_max": "25"}


def test_dry_run_never_writes_and_skips_protected(db: Engine, seeded):
    counts = "SELECT (SELECT COUNT(*) FROM ledger_splits WHERE category_id IN (SELECT id FROM categories WHERE name='Dining'))"
    with db.connect() as conn:
        before = conn.execute(text(counts)).scalar()
        plan = rr.build_plan(conn, seeded["admin"], rr.Selector.from_dict(SEL))
        conn.rollback()
        after = conn.execute(text(counts)).scalar()
    assert before == after and plan["wrote"] is False
    assert [m["entry_id"] for m in plan["moves"]] == [seeded["small"]]
    assert plan["skipped"].get("protected_row") == 1


def test_apply_requires_bound_approval_then_undo_restores(db: Engine, seeded):
    sel = rr.Selector.from_dict(SEL)
    with db.connect() as conn:
        plan = rr.build_plan(conn, seeded["admin"], sel)
        conn.rollback()
    with pytest.raises(rr.RetroError):
        with db.begin() as conn:
            wrong = rr.create_approval(conn, seeded["admin"], rr.approval_entity("0" * 64))
            rr.apply_plan(conn, seeded["admin"], sel, plan["plan_hash"], wrong, "test")
    with db.begin() as conn:
        appr = rr.create_approval(conn, seeded["admin"], rr.approval_entity(plan["plan_hash"]))
        out = rr.apply_plan(conn, seeded["admin"], sel, plan["plan_hash"], appr, "gas station snacks")
    with db.connect() as conn:
        assert _cat_of(conn, seeded["small"]) == "Conveniences"
        assert _cat_of(conn, seeded["prot"]) == "Dining" and _cat_of(conn, seeded["big"]) == "Dining"
        targets = conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar()
    with pytest.raises(rr.RetroError):  # approval is single use
        with db.begin() as conn:
            rr.apply_plan(conn, seeded["admin"], sel, plan["plan_hash"], appr, "again")
    with db.begin() as conn:
        undo_appr = rr.create_approval(conn, seeded["admin"], rr.undo_entity(out["run_id"]))
        rr.undo_apply(conn, seeded["admin"], out["run_id"], undo_appr, "test undo")
    with db.connect() as conn:
        assert _cat_of(conn, seeded["small"]) == "Dining"
        assert conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar() == targets
    with pytest.raises(rr.RetroError):
        with db.begin() as conn:
            again = rr.create_approval(conn, seeded["admin"], rr.undo_entity(out["run_id"]))
            rr.undo_apply(conn, seeded["admin"], out["run_id"], again, "twice")


def test_stale_plan_hash_refused(db: Engine, seeded):
    sel = rr.Selector.from_dict(SEL)
    with pytest.raises(rr.RetroError):
        with db.begin() as conn:
            appr = rr.create_approval(conn, seeded["admin"], rr.approval_entity("f" * 64))
            rr.apply_plan(conn, seeded["admin"], sel, "f" * 64, appr, "stale")
    with db.connect() as conn:
        assert _cat_of(conn, seeded["small"]) == "Dining"
