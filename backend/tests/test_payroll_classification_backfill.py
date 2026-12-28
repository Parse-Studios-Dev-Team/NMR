"""Startup backfill follows the shared payroll corpus and preserves stored types."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.schema import apply_schema
from tests.payroll_classification_corpus import load_payroll_classification_corpus
from tests.test_statements import _seed_account

CORPUS = load_payroll_classification_corpus()


def _category_id(conn, name: str | None) -> int | None:
    if not name:
        return None
    existing = conn.execute(
        text("SELECT id FROM categories WHERE name = :name"),
        {"name": name},
    ).scalar_one_or_none()
    if existing is not None:
        return int(existing)
    return int(
        conn.execute(
            text("INSERT INTO categories (name) VALUES (:name) RETURNING id"),
            {"name": name},
        ).scalar_one()
    )


def _insert_case(conn, account_id: int, case: dict, income_type: str | None) -> int:
    transfer_account_id = None
    if case["transfer_account_id"] is not None:
        transfer_account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Savings', 'savings', true)
                RETURNING id
                """
            )
        ).scalar_one()
    return int(
        conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, category_id, amount, cadence, active,
                    transfer_account_id, income_type
                )
                VALUES (
                    :account_id, :payee, :category_id, :amount, 'monthly', true,
                    :transfer_account_id, :income_type
                )
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "payee": case["payee"],
                "category_id": _category_id(conn, case["category"]),
                "amount": case["amount"],
                "transfer_account_id": transfer_account_id,
                "income_type": income_type,
            },
        ).scalar_one()
    )


def _types_by_id(db: Engine, ids: dict[str, int]) -> dict[str, str | None]:
    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT id, income_type FROM scheduled WHERE id = ANY(:ids)"),
            {"ids": list(ids.values())},
        ).mappings().all()
    by_pk = {int(row["id"]): row["income_type"] for row in rows}
    return {case_id: by_pk[pk] for case_id, pk in ids.items()}


def test_legacy_null_rows_backfill_from_the_shared_corpus(db: Engine) -> None:
    account_id = _seed_account(db)
    ids: dict[str, int] = {}
    with db.begin() as conn:
        for case in CORPUS["cases"]:
            if case["income_type"] is not None:
                continue
            ids[case["id"]] = _insert_case(conn, account_id, case, None)
    apply_schema(db)
    actual = _types_by_id(db, ids)
    for case in CORPUS["cases"]:
        if case["income_type"] is not None:
            continue
        assert actual[case["id"]] == case["expected_income_type"], case["id"]


def test_explicit_overrides_stay_untouched_on_startup(db: Engine) -> None:
    account_id = _seed_account(db)
    ids: dict[str, int] = {}
    stored = {
        "explicit_other_overrides_salary": "other",
        "explicit_shared_bill_overrides_salary": "shared_bill",
        "salaryman_books_payee": "other",
        "salary_payee": "payroll",
    }
    cases = {case["id"]: case for case in CORPUS["cases"]}
    with db.begin() as conn:
        for case_id, income_type in stored.items():
            ids[case_id] = _insert_case(conn, account_id, cases[case_id], income_type)
        ids["already_payroll_salaryman"] = _insert_case(
            conn,
            account_id,
            cases["salaryman_books_payee"],
            "payroll",
        )
    apply_schema(db)
    actual = _types_by_id(db, ids)
    assert actual["explicit_other_overrides_salary"] == "other"
    assert actual["explicit_shared_bill_overrides_salary"] == "shared_bill"
    assert actual["salaryman_books_payee"] == "other"
    assert actual["salary_payee"] == "payroll"
    assert actual["already_payroll_salaryman"] == "payroll"


_BACKFILL_FLAG = "salary_direct_deposit_payroll_backfill"


def _flag_present(db: Engine) -> bool:
    with db.connect() as conn:
        return (
            conn.execute(
                text("SELECT 1 FROM schema_flags WHERE name = :name"),
                {"name": _BACKFILL_FLAG},
            ).scalar_one_or_none()
            is not None
        )


def test_one_time_other_backfill_runs_when_the_flag_is_cleared(db: Engine) -> None:
    account_id = _seed_account(db)
    cases = {case["id"]: case for case in CORPUS["cases"]}
    stored_other = {
        "salary_payee": cases["salary_payee"],
        "direct_deposit_three_spaces": cases["direct_deposit_three_spaces"],
        "direct_deposit_tab": cases["direct_deposit_tab"],
        "salary_mixed_case": cases["salary_mixed_case"],
        "salaryman_books_payee": cases["salaryman_books_payee"],
        "indirect_deposit_not_payroll": cases["indirect_deposit_not_payroll"],
        "direct_deposits_plural_not_phrase": cases["direct_deposits_plural_not_phrase"],
    }
    ids: dict[str, int] = {}
    with db.begin() as conn:
        conn.execute(
            text("DELETE FROM schema_flags WHERE name = :name"),
            {"name": _BACKFILL_FLAG},
        )
        for case_id, case in stored_other.items():
            ids[case_id] = _insert_case(conn, account_id, case, "other")
        padded_transfer = {
            **cases["salary_payee"],
            "category": "  Transfer  ",
        }
        ids["padded_transfer_salary"] = _insert_case(conn, account_id, padded_transfer, "other")
    assert _flag_present(db) is False

    apply_schema(db)
    assert _flag_present(db) is True
    first = _types_by_id(db, ids)
    assert first["salary_payee"] == "payroll"
    assert first["direct_deposit_three_spaces"] == "payroll"
    assert first["direct_deposit_tab"] == "payroll"
    assert first["salary_mixed_case"] == "payroll"
    assert first["salaryman_books_payee"] == "other"
    assert first["indirect_deposit_not_payroll"] == "other"
    assert first["direct_deposits_plural_not_phrase"] == "other"
    assert first["padded_transfer_salary"] == "other"

    with db.begin() as conn:
        conn.execute(
            text("UPDATE scheduled SET income_type = 'other' WHERE id = :id"),
            {"id": ids["salary_payee"]},
        )
        conn.execute(
            text("UPDATE scheduled SET income_type = 'other' WHERE id = :id"),
            {"id": ids["direct_deposit_three_spaces"]},
        )
    apply_schema(db)
    again = _types_by_id(db, ids)
    assert again["salary_payee"] == "other"
    assert again["direct_deposit_three_spaces"] == "other"
    assert again["direct_deposit_tab"] == "payroll"
    assert again["salaryman_books_payee"] == "other"
    assert again["padded_transfer_salary"] == "other"


def test_second_startup_preserves_a_later_manual_other(db: Engine) -> None:
    account_id = _seed_account(db)
    cases = {case["id"]: case for case in CORPUS["cases"]}
    with db.begin() as conn:
        salary_id = _insert_case(conn, account_id, cases["salary_payee"], None)
        books_id = _insert_case(conn, account_id, cases["salaryman_books_payee"], None)
        deposit_id = _insert_case(conn, account_id, cases["direct_deposit_three_spaces"], None)
    apply_schema(db)
    first = _types_by_id(
        db,
        {
            "salary_payee": salary_id,
            "salaryman_books_payee": books_id,
            "direct_deposit_three_spaces": deposit_id,
        },
    )
    assert first["salary_payee"] == "payroll"
    assert first["salaryman_books_payee"] == "other"
    assert first["direct_deposit_three_spaces"] == "payroll"

    with db.begin() as conn:
        conn.execute(
            text("UPDATE scheduled SET income_type = 'other' WHERE id = :id"),
            {"id": salary_id},
        )
        conn.execute(
            text("UPDATE scheduled SET income_type = 'other' WHERE id = :id"),
            {"id": deposit_id},
        )
    apply_schema(db)
    again = _types_by_id(
        db,
        {
            "salary_payee": salary_id,
            "salaryman_books_payee": books_id,
            "direct_deposit_three_spaces": deposit_id,
        },
    )
    assert again["salary_payee"] == "other"
    assert again["direct_deposit_three_spaces"] == "other"
    assert again["salaryman_books_payee"] == "other"
