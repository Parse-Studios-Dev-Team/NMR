"""NMR-545: personal-to-business templates are not reseeded and do not generate rows."""

from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.scheduled import materialize_account, preview_unmaterialized_occurrences
from tests.test_ledger_transfers import _seed_owned_account


def test_blocked_templates_do_not_generate_future_rows(db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    today = business_today()
    next_on = today + timedelta(days=2)
    with db.begin() as conn:
        for scheduled_id, payee, dest in (
            (88, "Rent", None),
            (89, "Owner draw", business),
            (92, "Transfer to Business Checking", None),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO scheduled (
                        id, account_id, payee, amount, cadence, day_of_month, next_date,
                        active, transfer_account_id
                    )
                    VALUES (
                        :id, :account_id, :payee, -300.00, 'monthly', :day, :next_date,
                        true, :transfer_account_id
                    )
                    """
                ),
                {
                    "id": scheduled_id,
                    "account_id": personal,
                    "payee": payee,
                    "day": next_on.day,
                    "next_date": next_on,
                    "transfer_account_id": dest,
                },
            )
        conn.execute(
            text(
                """
                SELECT setval(
                    pg_get_serial_sequence('scheduled', 'id'),
                    (SELECT MAX(id) FROM scheduled)
                )
                """
            )
        )
        materialize_account(conn, personal, today=today)
        blocked = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :account_id"),
            {"account_id": personal},
        ).scalar_one()
        preview = preview_unmaterialized_occurrences(
            conn, personal, today, today + timedelta(days=40)
        )
        conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active
                )
                VALUES (
                    :account_id, 'Netflix', -15.49, 'monthly', :day, :next_date, true
                )
                """
            ),
            {"account_id": personal, "day": next_on.day, "next_date": next_on},
        )
        materialize_account(conn, personal, today=today)
        payees = conn.execute(
            text(
                """
                SELECT payee FROM ledger_entries
                WHERE account_id = :account_id
                ORDER BY id
                """
            ),
            {"account_id": personal},
        ).scalars().all()

    assert int(blocked) == 0
    assert preview == []
    assert payees and set(payees) == {"Netflix"}
