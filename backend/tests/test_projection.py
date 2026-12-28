"""NMR-266: scheduled templates materialize planned rows; projection walks projected()."""

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password
from app.domain.balance import available, business_today, projected
from app.domain.projection import account_projection
from tests.projection_apply import confirmed_apply


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, ending: str = "5000.00") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', :ending)
                """
            ),
            {"account_id": account_id, "ending": ending},
        )
    return account_id


def _planned_count(engine: Engine, scheduled_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE scheduled_id = :scheduled_id AND status = 'planned'"),
                {"scheduled_id": scheduled_id},
            ).scalar_one()
        )


def test_rent_and_reimbursement_on_day_three_dip_in_projection(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    dip = today + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    assert created.status_code == 200, created.text

    reimbursement = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1019.00",
            "occurred_on": dip.isoformat(),
            "payee": "Reimbursement",
            "status": "planned",
        },
    )
    assert reimbursement.status_code == 200, reimbursement.text

    to = today + timedelta(days=14)
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": to.isoformat()},
    )
    assert response.status_code == 200, response.text
    points = {row["date"]: Decimal(str(row["projected"])) for row in response.json()["points"]}
    assert points[(today + timedelta(days=1)).isoformat()] == Decimal("5000.00")
    # The planned manual reimbursement is in the forecast (5000 + 1019 - 2500).
    assert points[dip.isoformat()] == Decimal("3519.00")
    body = response.json()
    assert points[today.isoformat()] == Decimal("5000.00")
    assert body["summary"]["low_point"] == {"date": dip.isoformat(), "projected": "3519.00"}
    assert body["summary"]["first_negative"] is None
    assert Decimal(str(body["summary"]["inflow"])) == Decimal("1019.00")
    assert Decimal(str(body["summary"]["outflow"])) == Decimal("-2500.00")
    upcoming = [row for row in body["upcoming"] if row["date"] == dip.isoformat()]
    assert [row["payee"] for row in upcoming] == ["Reimbursement", "Rent"]
    assert upcoming[0]["projected"] == "6019.00"
    assert upcoming[1]["projected"] == "3519.00"
    assert upcoming[-1]["projected"] == str(points[dip.isoformat()])


def test_forward_upcoming_excludes_past_planned_and_keeps_today_in_available(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db, ending="1500.00")
    headers = _admin_headers(client)
    today = business_today()
    paid = today - timedelta(days=1)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -422.25, :occurred_on, 'Verizon Wireless', 'planned', 'manual')
                """
            ),
            {"account_id": account_id, "occurred_on": paid},
        )
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (today + timedelta(days=7)).isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(str(body["points"][0]["projected"])) == Decimal("1077.75")
    verizon = [row for row in body["upcoming"] if row["payee"] == "Verizon Wireless"]
    assert verizon == []
    overdue = [row for row in body["overdue"] if row["payee"] == "Verizon Wireless"]
    assert overdue
    assert overdue[0]["date"] == paid.isoformat()
    assert overdue[0]["amount"] == "-422.25"
    assert Decimal(str(overdue[0]["projected"])) == Decimal("1077.75")


def test_forward_upcoming_starts_today_and_walks_running_balance(db: Engine) -> None:
    """NMR-302: pinned mid-month today so the suite does not go dark on the 1st."""
    today = date(2026, 9, 3)
    account_id = _seed_account(db, ending="2353.43")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        entries = [
            (date(2026, 9, 1), "-5.26", "Small fee"),
            (date(2026, 9, 2), "300.00", "Deposit"),
            (date(2026, 9, 2), "-9.06", "Coffee"),
            (date(2026, 9, 3), "-14.97", "Subscription"),
            (date(2026, 9, 3), "-2500.00", "Rent"),
            (date(2026, 9, 4), "100.00", "Refund"),
        ]
        for occurred_on, amount, payee in entries:
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, payee, status, source
                    )
                    VALUES (:account_id, :amount, :occurred_on, :payee, 'planned', 'manual')
                    """
                ),
                {
                    "account_id": account_id,
                    "amount": amount,
                    "occurred_on": occurred_on,
                    "payee": payee,
                },
            )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 10, 3),
            today=today,
        )

    upcoming = body["upcoming"]
    overdue = body["overdue"]
    assert upcoming
    assert all(row["date"] >= today.isoformat() for row in upcoming)
    assert "2026-09-01" not in {row["date"] for row in upcoming}
    assert "2026-09-02" not in {row["date"] for row in upcoming}
    assert [row["payee"] for row in overdue] == ["Small fee", "Coffee"]
    assert all(row["date"] < today.isoformat() for row in overdue)
    assert "Deposit" in {row["payee"] for row in body["processing"]}
    assert Decimal(overdue[0]["projected"]) == Decimal("133.20")
    assert Decimal(overdue[1]["projected"]) == Decimal("124.14")

    today_rows = [row for row in upcoming if row["date"] == today.isoformat()]
    assert [row["payee"] for row in today_rows] == ["Subscription", "Rent"]
    assert Decimal(today_rows[0]["projected"]) == Decimal("124.14")
    assert Decimal(today_rows[1]["projected"]) == Decimal("124.14")

    # A planned manual refund dated after today is in the forecast.
    refund = next(row for row in upcoming if row["payee"] == "Refund")
    assert Decimal(refund["projected"]) == Decimal("224.14")

    assert Decimal(str(body["points"][0]["projected"])) == Decimal("124.14")
    assert body["summary"]["first_negative"] is None
    assert body["summary"]["low_point"]["projected"] == "124.14"


def test_forward_upcoming_summary_flags_insolvency_from_row_walk(db: Engine) -> None:
    today = date(2026, 9, 3)
    account_id = _seed_account(db, ending="200.00")
    rent_day = today + timedelta(days=1)
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -2500.00, :occurred_on, 'Rent', 'planned', 'manual')
                """
            ),
            {"account_id": account_id, "occurred_on": rent_day},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=today + timedelta(days=14),
            today=today,
        )

    rent = next(row for row in body["upcoming"] if row["payee"] == "Rent")
    assert Decimal(rent["projected"]) == Decimal("-2300.00")
    assert body["overdue"] == []
    assert body["summary"]["first_negative"] == {
        "date": rent_day.isoformat(),
        "projected": "-2300.00",
    }
    assert body["summary"]["low_point"] == {
        "date": rent_day.isoformat(),
        "projected": "-2300.00",
    }


def test_forward_overdue_is_not_deducted_again_in_upcoming_walk(db: Engine) -> None:
    today = date(2026, 9, 3)
    account_id = _seed_account(db, ending="1500.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, -422.25, :overdue_on, 'Verizon Wireless', 'planned', 'manual'),
                    (:account_id, -50.00, :future_on, 'Wawa', 'planned', 'manual')
                """
            ),
            {
                "account_id": account_id,
                "overdue_on": date(2026, 9, 1),
                "future_on": date(2026, 9, 4),
            },
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 9, 17),
            today=today,
        )

    verizon = body["overdue"]
    assert [row["payee"] for row in verizon] == ["Verizon Wireless"]
    assert verizon[0]["date"] == "2026-09-01"
    assert Decimal(verizon[0]["projected"]) == Decimal("1077.75")
    assert all(row["payee"] != "Verizon Wireless" for row in body["upcoming"])
    wawa = next(row for row in body["upcoming"] if row["payee"] == "Wawa")
    assert Decimal(wawa["projected"]) == Decimal("1027.75")
    assert Decimal(str(body["points"][0]["projected"])) == Decimal("1077.75")


def test_forward_processing_is_bank_import_not_overdue_or_upcoming(db: Engine) -> None:
    """NMR-331: uncleared bank import stays in processing, not Past due / Upcoming."""
    today = date(2026, 9, 5)
    account_id = _seed_account(db, ending="1500.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -8.00, '2026-09-03', NULL,
                     'FUEL STOP #123', 'planned', 'import',
                     'demo-bank-checking-2026-09-05-processing', 'demo-bp'),
                    (:account_id, -3.00, '2026-09-05', NULL,
                     'Apple', 'planned', 'import',
                     'demo-bank-checking-2026-09-05-processing', 'demo-apple'),
                    (:account_id, -422.25, '2026-09-01', NULL,
                     'Verizon Wireless', 'planned', 'manual', NULL, NULL),
                    (:account_id, -80.00, '2026-09-05', NULL,
                     'Spectrum', 'planned', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 9, 19),
            today=today,
        )

    processing_payees = [row["payee"] for row in body["processing"]]
    assert processing_payees == ["FUEL STOP #123", "Apple"]
    assert [row["amount"] for row in body["processing"]] == ["-8.00", "-3.00"]
    assert [row["payee"] for row in body["overdue"]] == ["Verizon Wireless"]
    assert [row["payee"] for row in body["upcoming"]] == ["Spectrum"]
    assert all(row["payee"] not in processing_payees for row in body["overdue"])
    assert all(row["payee"] not in processing_payees for row in body["upcoming"])
    with db.connect() as conn:
        today_available = available(conn, account_id, today, today=today)
        today_projected = projected(conn, account_id, today, today=today)
    processing_last = Decimal(body["processing"][-1]["projected"])
    verizon = body["overdue"][0]
    spectrum = body["upcoming"][0]
    assert processing_last == today_available
    assert Decimal(verizon["projected"]) == today_available
    assert Decimal(verizon["projected"]) != Decimal(body["processing"][0]["projected"])
    assert Decimal(spectrum["projected"]) == today_available
    assert Decimal(spectrum["projected"]) == today_projected


def test_forward_upcoming_continues_after_same_day_processing(db: Engine) -> None:
    """A same-day manual charge is already in available, so upcoming does not subtract it again."""
    today = date(2026, 9, 5)
    account_id = _seed_account(db, ending="1500.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                 )
                VALUES
                    (:account_id, -70.00, '2026-09-05', NULL,
                     'PURCHASE 09/05 SPECTRUM', 'planned', 'import',
                     'demo-bank-checking-2026-09-05-processing', 'demo-spectrum'),
                    (:account_id, -1.99, '2026-09-05', NULL,
                     'Gmail Storage Sam', 'planned', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 9, 15),
            today=today,
        )

    processing_last = Decimal(body["processing"][-1]["projected"])
    upcoming_first = body["upcoming"][0]
    assert upcoming_first["payee"] == "Gmail Storage Sam"
    assert Decimal(upcoming_first["projected"]) == processing_last
    assert Decimal(body["points"][0]["projected"]) == Decimal(upcoming_first["projected"])


def test_forward_summary_low_point_includes_processing_on_dip_day(db: Engine) -> None:
    """NMR-379: Next dip / Room must match today's available() when Processing is in flight."""
    today = date(2026, 9, 12)
    account_id = _seed_account(db, ending="4800.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES (
                    :account_id, -54.22, :today, NULL,
                    'Amazon', 'planned', 'import',
                    'demo-bank-checking-2026-09-12-processing', 'demo-amazon'
                )
                """
            ),
            {"account_id": account_id, "today": today},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 9, 26),
            today=today,
        )
        today_available = available(conn, account_id, today, today=today)

    assert today_available == Decimal("4745.78")
    assert Decimal(str(body["points"][0]["projected"])) == today_available
    assert [row["payee"] for row in body["processing"]] == ["Amazon"]
    assert Decimal(body["processing"][-1]["projected"]) == today_available
    assert body["summary"]["low_point"] == {
        "date": today.isoformat(),
        "projected": "4745.78",
    }
    assert Decimal(body["summary"]["low_point"]["projected"]) == today_available
    assert Decimal(body["summary"]["low_point"]["projected"]) < Decimal("4800.00")


def test_forward_summary_low_point_keeps_later_dip_below_processing(db: Engine) -> None:
    """NMR-379: a later upcoming trough still wins when it is below today's Processing."""
    today = date(2026, 9, 12)
    dip = date(2026, 9, 15)
    account_id = _seed_account(db, ending="4800.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -54.22, :today, NULL,
                     'Amazon', 'planned', 'import',
                     'demo-bank-checking-2026-09-12-processing', 'demo-amazon'),
                    (:account_id, -200.00, :dip, NULL,
                     'Acme Insurance', 'planned', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id, "today": today, "dip": dip},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 9, 26),
            today=today,
        )
        today_available = available(conn, account_id, today, today=today)

    assert today_available == Decimal("4745.78")
    assert Decimal(str(body["points"][0]["projected"])) == today_available
    assert body["summary"]["low_point"] == {
        "date": dip.isoformat(),
        "projected": "4545.78",
    }
    assert Decimal(body["summary"]["low_point"]["projected"]) < today_available


def test_future_processing_does_not_pull_onto_an_earlier_next_dip(db: Engine) -> None:
    """A later processing row keeps its own date. It must not lower today's next dip."""
    today = date(2026, 9, 26)
    later = date(2026, 10, 2)
    account_id = _seed_account(db, ending="1000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -10.00, :today, NULL,
                     'Wawa', 'planned', 'import',
                     'demo-bank-checking-processing', 'wawa'),
                    (:account_id, -100.00, :today, NULL,
                     'Acme Auto', 'planned', 'manual', NULL, NULL),
                    (:account_id, -150.00, :later, NULL,
                     'Parse Studios Member Loan Repayment', 'planned', 'import',
                     'louis-member-loan', 'repay')
                """
            ),
            {"account_id": account_id, "today": today, "later": later},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=later,
            today=today,
        )
        today_projected = projected(conn, account_id, today, today=today)
        later_projected = projected(conn, account_id, later, today=today)
        back = account_projection(
            conn,
            admin_id,
            account_id,
            start=date(2026, 9, 1),
            to=today,
            today=today,
        )

    assert today_projected == Decimal("890.00")
    assert later_projected == Decimal("740.00")
    acme_auto = next(row for row in body["upcoming"] if row["payee"] == "Acme Auto")
    repayment = next(
        row for row in body["processing"] if row["payee"] == "Parse Studios Member Loan Repayment"
    )
    wawa = next(row for row in body["processing"] if row["payee"] == "Wawa")
    assert wawa["date"] == today.isoformat()
    assert repayment["date"] == later.isoformat()
    assert all(row["payee"] != "Parse Studios Member Loan Repayment" for row in body["upcoming"])
    assert Decimal(acme_auto["projected"]) == today_projected
    assert Decimal(repayment["projected"]) == later_projected
    assert Decimal(str(body["points"][0]["projected"])) == today_projected
    assert body["summary"]["low_point"] == {
        "date": later.isoformat(),
        "projected": "740.00",
    }
    assert [row["payee"] for row in back["processing"]] == ["Wawa"]
    assert all(row["payee"] != "Wawa" for row in back["upcoming"])
    assert back["summary"]["low_point"]["date"] <= today.isoformat()
    assert all(point["date"] <= today.isoformat() for point in back["points"])


def test_next_dip_does_not_subtract_processing_credit_already_in_available(db: Engine) -> None:
    """NMR-489: processing already in available() is not replayed into the next dip.

    Outflows dated before the processing credit sort first. Replaying them, or
    backing that credit out of the opening, reports available minus the credit.
    That figure is not a future low. The next dip is the projected balance
    after the next planned bill that is not processing.
    """
    today = date(2026, 9, 30)
    debit_day = date(2026, 9, 28)
    bill_day = date(2026, 10, 2)
    credit = Decimal("1000.00")
    account_id = _seed_account(db, ending="50.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -10.00, :debit_day, NULL,
                     'Tesla', 'planned', 'import',
                     'checking-processing', 'tesla'),
                    (:account_id, -70.00, :later_debit, NULL,
                     'Publix', 'planned', 'import',
                     'checking-processing', 'publix'),
                    (:account_id, :credit, :today, NULL,
                     'Acme payroll', 'planned', 'import',
                     'checking-processing', 'payroll'),
                    (:account_id, -100.00, :bill_day, NULL,
                     'Verizon Wireless', 'planned', 'manual', NULL, NULL)
                """
            ),
            {
                "account_id": account_id,
                "debit_day": debit_day,
                "later_debit": date(2026, 9, 29),
                "today": today,
                "credit": credit,
                "bill_day": bill_day,
            },
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 10, 3),
            today=today,
        )
        today_available = available(conn, account_id, today, today=today)
        bill_projected = projected(conn, account_id, bill_day, today=today)

    assert today_available == Decimal("970.00")
    assert bill_projected == Decimal("870.00")
    assert bill_projected == today_available - Decimal("100.00")
    replayed_dip = today_available - credit
    assert replayed_dip == Decimal("-30.00")
    assert [row["payee"] for row in body["processing"]] == ["Tesla", "Publix", "Acme payroll"]
    assert Decimal(body["processing"][-1]["projected"]) == today_available
    assert body["summary"]["low_point"]["projected"] != str(replayed_dip)
    assert body["summary"]["low_point"] == {
        "date": bill_day.isoformat(),
        "projected": str(bill_projected),
    }
    assert Decimal(body["summary"]["low_point"]["projected"]) > Decimal("0")
    assert body["summary"]["first_negative"] is None


def test_forward_summary_low_point_ignores_processing_before_today(db: Engine) -> None:
    """NMR-409: past Processing can still list, but Next dip is on or after today."""
    today = date(2026, 9, 18)
    past = date(2026, 9, 15)
    account_id = _seed_account(db, ending="4800.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES (
                    :account_id, -54.22, :past, NULL,
                    'Amazon', 'planned', 'import',
                    'demo-bank-checking-2026-09-15-processing', 'demo-amazon'
                )
                """
            ),
            {"account_id": account_id, "past": past},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 10, 18),
            today=today,
        )
        today_available = available(conn, account_id, today, today=today)

    assert [row["payee"] for row in body["processing"]] == ["Amazon"]
    assert body["processing"][0]["date"] == past.isoformat()
    assert Decimal(body["processing"][0]["projected"]) == today_available
    assert body["from"] == today.isoformat()
    assert body["summary"]["low_point"] == {
        "date": today.isoformat(),
        "projected": str(today_available),
    }
    assert body["summary"]["low_point"]["date"] >= body["from"]


def test_forward_processing_is_empty_when_no_bank_import_planned(db: Engine) -> None:
    today = date(2026, 9, 5)
    account_id = _seed_account(db, ending="1500.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, -422.25, '2026-09-01', 'Verizon Wireless', 'planned', 'manual'),
                    (:account_id, -80.00, '2026-09-05', 'Spectrum', 'planned', 'manual')
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 9, 19),
            today=today,
        )

    assert body["processing"] == []
    assert [row["payee"] for row in body["overdue"]] == ["Verizon Wireless"]
    assert [row["payee"] for row in body["upcoming"]] == ["Spectrum"]


def test_projection_first_negative_is_the_first_day_below_zero(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db, ending="200.00")
    headers = _admin_headers(client)
    today = business_today()
    dip = today + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    assert created.status_code == 200, created.text
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (today + timedelta(days=14)).isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["first_negative"] == {"date": dip.isoformat(), "projected": "-2300.00"}
    assert body["summary"]["low_point"] == {"date": dip.isoformat(), "projected": "-2300.00"}


def test_materialize_skips_imported_planned_with_same_payee_amount_date(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    dip = today + timedelta(days=2)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -2500.00, :occurred_on, 'Rent', 'planned', 'import',
                    'v1-migrate', 'v1-rent'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": dip},
        )
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "Rent"},
    )
    assert listed.status_code == 200, listed.text
    same_day = [
        row
        for row in listed.json()["entries"]
        if row["occurred_on"] == dip.isoformat() and row["payee"] == "Rent"
    ]
    assert len(same_day) == 1
    assert same_day[0]["amount"] == "-2500.00"


def test_materialize_skips_imported_planned_when_template_amount_differs(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    dip = today + timedelta(days=2)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -2400.00, :occurred_on, 'Harbor Flats', 'planned', 'import',
                    'v1-migrate', 'v1-harbor'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": dip},
        )
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Harbor Flats",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "Harbor Flats"},
    )
    same_day = [
        row for row in listed.json()["entries"] if row["occurred_on"] == dip.isoformat()
    ]
    assert len(same_day) == 1
    assert same_day[0]["amount"] == "-2400.00"


def test_materialize_skips_when_same_payee_already_planned_later_in_month(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    early = today + timedelta(days=1)
    later = today + timedelta(days=2)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -450.00, :occurred_on, 'Acme Insurance', 'planned', 'import',
                    'v1-migrate', 'v1-state-farm'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": later},
        )
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Insurance",
            "amount": "-450.00",
            "cadence": "monthly",
            "day_of_month": early.day,
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "Acme Insurance"},
    )
    dates = [row["occurred_on"] for row in listed.json()["entries"]]
    assert later.isoformat() in dates
    assert early.isoformat() not in dates


def test_materialize_skips_months_before_next_booked_planned(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    early = today + timedelta(days=2)
    booked = today + timedelta(days=20)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -125.00, :occurred_on, 'Acme Loan', 'planned', 'import',
                    'v1-migrate', 'v1-acme-loan'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": booked},
        )
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Loan",
            "amount": "-125.00",
            "cadence": "monthly",
            "day_of_month": early.day,
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "Acme Loan"},
    )
    dates = [row["occurred_on"] for row in listed.json()["entries"]]
    assert booked.isoformat() in dates
    assert early.isoformat() not in dates


def _future_same_month_dates(today: date, early_day: int, late_day: int) -> tuple[date, date]:
    year, month = today.year, today.month
    last = monthrange(year, month)[1]
    early = date(year, month, min(early_day, last))
    late = date(year, month, min(late_day, last))
    if early <= today:
        month = 1 if month == 12 else month + 1
        year = year + 1 if month == 1 else year
        last = monthrange(year, month)[1]
        early = date(year, month, min(early_day, last))
        late = date(year, month, min(late_day, last))
    assert early <= late
    return early, late


def test_materialize_skips_month_when_import_payee_agrees(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    early, later = _future_same_month_dates(today, 20, 28)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -500.00, :occurred_on, 'Transfer to Personal Savings', 'planned',
                    'import', 'v1-migrate', 'v1-savings'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": later},
        )
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Savings",
            "amount": "-500.00",
            "cadence": "monthly",
            "day_of_month": early.day,
            "category": "Transfer",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    assert created.json()["next_date"] != early.isoformat()
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned"},
    )
    savings_rows = [
        row
        for row in listed.json()["entries"]
        if row.get("scheduled_id") == scheduled_id and row["payee"] == "Savings"
    ]
    assert all(row["occurred_on"] != early.isoformat() for row in savings_rows)


def test_materialize_prunes_scheduled_row_when_import_covers_month(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    early, later = _future_same_month_dates(today, 20, 28)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Savings",
            "amount": "-500.00",
            "cadence": "monthly",
            "day_of_month": early.day,
            "category": "Transfer",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -500.00, :occurred_on, 'Transfer to Personal Savings', 'planned',
                    'import', 'v1-migrate', 'v1-savings'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": later},
        )
    applied = confirmed_apply(
        client,
        headers,
        {"account_id": account_id},
    )
    assert applied.status_code == 200, applied.text
    with db.connect() as conn:
        remaining = conn.execute(
            text(
                """
                SELECT occurred_on FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                """
            ),
            {"scheduled_id": scheduled_id},
        ).scalars().all()
    assert early.isoformat() not in [value.isoformat() for value in remaining]


def test_materialize_twice_does_not_duplicate_planned_rows(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    dip = business_today() + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    first = _planned_count(db, scheduled_id)
    assert first >= 1
    client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (business_today() + timedelta(days=14)).isoformat()},
    )
    client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (business_today() + timedelta(days=14)).isoformat()},
    )
    assert _planned_count(db, scheduled_id) == first


def test_deactivating_removes_planned_and_stops_materialization(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    dip = business_today() + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    scheduled_id = created.json()["id"]
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "status": "planned"})
    ids = [row["id"] for row in listed.json()["entries"]]
    assert ids

    deactivated = client.patch(f"/api/scheduled/{scheduled_id}", headers=headers, json={"active": False})
    assert deactivated.status_code == 200, deactivated.text
    still = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "status": "planned"})
    assert [row["id"] for row in still.json()["entries"]] == []
    assert _planned_count(db, scheduled_id) == 0

    client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (business_today() + timedelta(days=14)).isoformat()},
    )
    assert _planned_count(db, scheduled_id) == 0


def test_projection_idor(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('stranger', 'stranger@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("StrangerPassword123!")},
        )
    stranger = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/login",
                json={"username": "stranger", "password": "StrangerPassword123!"},
            ).json()["access_token"]
        )
    }
    response = client.get(
        "/api/projection",
        headers=stranger,
        params={"account_id": account_id, "to": (business_today() + timedelta(days=14)).isoformat()},
    )
    assert response.status_code == 403


def test_year_to_includes_planned_past_default_horizon_in_points(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    far = today + timedelta(days=60)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -100.00, :occurred_on, 'Acme Loan', 'planned', 'manual')
                """
            ),
            {"account_id": account_id, "occurred_on": far},
        )
    year_to = today + timedelta(days=365)
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": year_to.isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    assert body["to"] == year_to.isoformat()
    assert points[today.isoformat()] == Decimal("5000.00")
    assert points[(today + timedelta(days=30)).isoformat()] == Decimal("5000.00")
    assert points[far.isoformat()] == Decimal("4900.00")
    assert points[year_to.isoformat()] == Decimal("4900.00")
    acme_loan = [row for row in body["upcoming"] if row["payee"] == "Acme Loan"]
    assert len(acme_loan) == 1
    row = acme_loan[0]
    assert row["account_id"] == account_id
    assert row["date"] == far.isoformat()
    assert row["amount"] == "-100.00"
    assert row["projected"] == "4900.00"
    assert row["status"] == "planned"
    assert row["scheduled_id"] is None
    assert row["posted_on"] is None


def test_projection_to_beyond_one_year_is_clamped(client: TestClient, db: Engine) -> None:
    """NMR-498: a `to` past the cap shortens to today + 365 instead of 400."""
    account_id = _seed_account(db)
    today = business_today()
    too_far = today + timedelta(days=366)
    response = client.get(
        "/api/projection",
        headers=_admin_headers(client),
        params={"account_id": account_id, "to": too_far.isoformat()},
    )
    assert response.status_code == 200, response.text
    assert response.json()["to"] == (today + timedelta(days=365)).isoformat()


def test_year_to_materializes_scheduled_past_default_horizon(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Spectrum",
            "amount": "-70.00",
            "cadence": "monthly",
            "day_of_month": 15,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    default = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id},
    )
    assert default.status_code == 200, default.text
    default_count = _planned_count(db, scheduled_id)
    assert default_count <= 2

    year_to = today + timedelta(days=365)
    rejected = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": False, "to": year_to.isoformat()},
    )
    assert rejected.status_code == 422, rejected.text
    capped = today + timedelta(days=90)
    applied = confirmed_apply(
        client,
        headers,
        {"account_id": account_id, "to": capped.isoformat()},
    )
    assert applied.status_code == 200, applied.text
    written = _planned_count(db, scheduled_id)
    assert written < 12
    assert written >= default_count
    year = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": year_to.isoformat()},
    )
    assert year.status_code == 200, year.text


def test_year_projection_includes_unmaterialized_schedules_without_writing(
    client: TestClient, db: Engine
) -> None:
    """A year view shows synthetic schedules past the 31-day materialize cap and does not write."""
    account_id = _seed_account(db, ending="400.00")
    headers = _admin_headers(client)
    today = business_today()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Fictional Flats",
            "amount": "-40.00",
            "cadence": "monthly",
            "day_of_month": 15,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    planned_before = _planned_count(db, scheduled_id)
    assert planned_before <= 2

    year_to = today + timedelta(days=365)
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": today.isoformat(), "to": year_to.isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["to"] == year_to.isoformat()
    assert body["from"] == today.isoformat()
    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    assert year_to.isoformat() in points
    assert len(body["points"]) == 366
    near = today + timedelta(days=31)
    far = today + timedelta(days=300)
    assert points[far.isoformat()] <= points[near.isoformat()] - Decimal("320.00")
    drops = 0
    previous = None
    for day in sorted(points):
        if previous is not None and points[previous] - points[day] >= Decimal("40.00"):
            drops += 1
        previous = day
    assert drops >= 12
    assert _planned_count(db, scheduled_id) == planned_before


def test_lookback_activity_after_walks_rows_inside_statement_window(db: Engine) -> None:
    """NMR-600: the last activity row on a day equals that day's chart point."""
    today = date(2026, 9, 3)
    account_id = _seed_account(db, ending="1500.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -2.76, '2026-01-02', '2026-01-02', 'Demo Gas',
                     'cleared', 'import', 'demo-checking-2024-01-to-2024-12', 'demo-shell'),
                    (:account_id, -6.46, '2026-01-02', '2026-01-02', 'Demo Fuel',
                     'cleared', 'import', 'demo-checking-2024-01-to-2024-12', 'demo-racetrac'),
                    (:account_id, -10.50, '2026-01-15', '2026-01-15', 'Demo Toll',
                     'cleared', 'import', 'demo-checking-2024-01-to-2024-12', 'demo-sunpass'),
                    (:account_id, -50.00, :today, NULL, 'Wawa', 'cleared', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id, "today": today},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            start=date(2026, 1, 1),
            to=today,
            today=today,
        )
        today_available = available(conn, account_id, today, today=today)
        jan_1 = available(conn, account_id, date(2026, 1, 1), today=today)
        jan_2 = available(conn, account_id, date(2026, 1, 2), today=today)
        jan_15 = available(conn, account_id, date(2026, 1, 15), today=today)

    assert today_available == Decimal("1450.00")

    activity = body["history"] + body["upcoming"]
    shell = next(row for row in activity if row["payee"] == "Demo Gas")
    racetrac = next(row for row in activity if row["payee"] == "Demo Fuel")
    sunpass = next(row for row in activity if row["payee"] == "Demo Toll")
    wawa = next(row for row in body["upcoming"] if row["payee"] == "Wawa")

    assert [row["payee"] for row in activity] == ["Demo Gas", "Demo Fuel", "Demo Toll", "Wawa"]
    assert [row["payee"] for row in body["upcoming"]] == ["Wawa"]
    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    last_on_day: dict[str, Decimal] = {}
    for row in activity:
        last_on_day[row["date"]] = Decimal(str(row["projected"]))
    for day, amount in last_on_day.items():
        assert amount == points[day]
    assert last_on_day["2026-01-02"] == jan_2
    assert last_on_day["2026-01-02"] != today_available
    assert Decimal(racetrac["projected"]) == jan_2
    assert Decimal(shell["projected"]) == jan_2 - Decimal(racetrac["amount"])
    assert Decimal(sunpass["projected"]) == jan_15
    assert Decimal(wawa["projected"]) == today_available
    assert Decimal(activity[-1]["projected"]) == today_available
    assert len({Decimal(str(row["projected"])) for row in activity}) == 4
    assert body["points"][0]["date"] == "2026-01-01"
    # NMR-497: the curve is available()/projected(), not a walk back from today.
    assert points["2026-01-01"] == jan_1
    assert points["2026-01-02"] == jan_2
    assert points["2026-01-15"] == jan_15
    assert points[today.isoformat()] == today_available
    assert Decimal(str(body["points"][-1]["projected"])) == today_available


def test_lookback_year_lists_cleared_activity_through_today(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    year_start = date(today.year, 1, 1)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, 1800.00, :payroll_on, 'Acme Demo Payroll', 'cleared', 'manual'),
                    (:account_id, -50.00, :today, 'Wawa', 'cleared', 'manual')
                """
            ),
            {
                "account_id": account_id,
                "payroll_on": today - timedelta(days=2),
                "today": today,
            },
        )
    response = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": year_start.isoformat(),
            "to": today.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["from"] == year_start.isoformat()
    assert body["to"] == today.isoformat()
    assert body["points"][0]["date"] == year_start.isoformat()
    with db.connect() as conn:
        year_open = available(conn, account_id, year_start, today=today)
    assert Decimal(str(body["points"][0]["projected"])) == year_open
    assert body["points"][-1]["date"] == today.isoformat()
    history_payees = [row["payee"] for row in body["history"]]
    upcoming_payees = [row["payee"] for row in body["upcoming"]]
    assert "Acme Demo Payroll" in history_payees
    assert "Acme Demo Payroll" not in upcoming_payees
    assert "Wawa" in upcoming_payees
    wawa = next(row for row in body["upcoming"] if row["payee"] == "Wawa")
    assert Decimal(str(wawa["projected"])) == Decimal("6750.00")
    assert Decimal(str(body["points"][-1]["projected"])) == Decimal("6750.00")


def test_lookback_curve_starts_reconstructed_not_unanchored_zero(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    year_start = date(today.year, 1, 1)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, -2.76, :jan, 'Demo Gas', 'cleared', 'manual'),
                    (:account_id, -6.46, :jan, 'Demo Fuel', 'cleared', 'manual'),
                    (:account_id, -50.00, :today, 'Wawa', 'cleared', 'manual')
                """
            ),
            {"account_id": account_id, "jan": date(today.year, 1, 2), "today": today},
        )
    response = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": year_start.isoformat(),
            "to": today.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    payees = [row["payee"] for row in body["upcoming"]]
    assert "Demo Gas" not in payees
    assert "Demo Fuel" not in payees
    wawa = next(row for row in body["upcoming"] if row["payee"] == "Wawa")
    assert Decimal(str(wawa["projected"])) == Decimal("4950.00")
    assert body["points"][0]["date"] == year_start.isoformat()
    with db.connect() as conn:
        year_open = available(conn, account_id, year_start, today=today)
    assert Decimal(str(body["points"][0]["projected"])) == year_open
    assert body["points"][-1]["date"] == today.isoformat()
    assert Decimal(str(body["points"][-1]["projected"])) == Decimal("4950.00")


def test_lookback_bank_curve_uses_posted_on_not_purchase_date(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    year_start = date(today.year, 1, 1)
    purchased = date(today.year, 1, 2)
    posted = date(today.year, 1, 5)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance, import_key)
                VALUES (:account_id, '2025-03-02', 2500.00, 'demo-checking-opening-2024-01-02')
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -2.76, :purchased, :posted, 'DEMOUTIL*BILL PAY 01/02 PURCHASE',
                     'cleared', 'import', 'demo-checking-2024-01-to-2024-12', 'demo-vz'),
                    (:account_id, -50.00, :today, NULL, 'Wawa', 'cleared', 'manual', NULL, NULL)
                """
            ),
            {
                "account_id": account_id,
                "purchased": purchased,
                "posted": posted,
                "today": today,
            },
        )
    response = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": year_start.isoformat(),
            "to": today.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    jan_2 = next(point for point in body["points"] if point["date"] == purchased.isoformat())
    jan_5 = next(point for point in body["points"] if point["date"] == posted.isoformat())
    with db.connect() as conn:
        purchased_balance = available(conn, account_id, purchased, today=today)
        posted_balance = available(conn, account_id, posted, today=today)
    assert Decimal(str(jan_2["projected"])) == purchased_balance
    assert Decimal(str(jan_5["projected"])) == posted_balance
    verizon = next(row for row in body["history"] if "DEMOUTIL" in row["payee"])
    assert verizon["date"] == posted.isoformat()
    assert Decimal(str(verizon["projected"])) == posted_balance
    assert Decimal(str(body["points"][-1]["projected"])) == Decimal("4950.00")


def test_lookback_ignores_v1_migrate_duplicates_on_the_bank_curve(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    year_start = date(today.year, 1, 1)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance, import_key)
                VALUES (:account_id, '2025-03-02', 2500.00, 'demo-checking-opening-2024-01-02')
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES
                    (:account_id, -2.76, :jan, 'Demo Gas', 'cleared', 'import',
                     'demo-checking-2024-01-to-2024-12', 'demo-shell'),
                    (:account_id, -2.76, :jan, 'DEMO GAS OIL', 'cleared', 'import',
                     'v1-migrate', 'v1-shell'),
                    (:account_id, 1200.00, :jan, 'Transfer from Personal Savings', 'cleared',
                     'manual', NULL, NULL),
                    (:account_id, -50.00, :today, 'Wawa', 'cleared', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id, "jan": date(today.year, 1, 2), "today": today},
        )
    response = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": year_start.isoformat(),
            "to": today.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    history_payees = [row["payee"] for row in body["history"]]
    upcoming_payees = [row["payee"] for row in body["upcoming"]]
    assert "Demo Gas" in history_payees
    assert "Demo Gas" not in upcoming_payees
    assert "DEMO GAS OIL" not in history_payees
    assert "Transfer from Personal Savings" not in history_payees
    shell = next(row for row in body["history"] if row["payee"] == "Demo Gas")
    jan_2 = next(
        point for point in body["points"] if point["date"] == date(today.year, 1, 2).isoformat()
    )
    with db.connect() as conn:
        jan_balance = available(conn, account_id, date(today.year, 1, 2), today=today)
    assert Decimal(str(jan_2["projected"])) == jan_balance
    assert Decimal(str(shell["projected"])) == jan_balance
    assert Decimal(str(body["points"][-1]["projected"])) == Decimal("4950.00")


def test_lookback_walks_window_rows_to_available_today(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    year_start = date(today.year, 1, 1)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2025-03-02', 2500.00)
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES
                    (:account_id, -2.76, :jan, 'Demo Gas', 'cleared', 'import',
                     'demo-checking-2024-01-to-2024-12', 'demo-shell'),
                    (:account_id, -6.46, :jan, 'Demo Fuel', 'cleared', 'import',
                     'demo-checking-2024-01-to-2024-12', 'demo-racetrac'),
                    (:account_id, -50.00, :today, 'Wawa', 'cleared', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id, "jan": date(today.year, 1, 2), "today": today},
        )
    response = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": account_id,
            "from": year_start.isoformat(),
            "to": today.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["points"][0]["date"] == year_start.isoformat()
    with db.connect() as conn:
        year_open = available(conn, account_id, year_start, today=today)
        jan_balance = available(conn, account_id, date(today.year, 1, 2), today=today)
    assert Decimal(str(body["points"][0]["projected"])) == year_open
    jan_2 = next(
        point for point in body["points"] if point["date"] == date(today.year, 1, 2).isoformat()
    )
    assert Decimal(str(jan_2["projected"])) == jan_balance
    activity = body["history"] + body["upcoming"]
    shell = next(row for row in activity if row["payee"] == "Demo Gas")
    racetrac = next(row for row in activity if row["payee"] == "Demo Fuel")
    wawa = next(row for row in body["upcoming"] if row["payee"] == "Wawa")
    assert "Demo Gas" not in {row["payee"] for row in body["upcoming"]}
    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    last_on_day: dict[str, Decimal] = {}
    for row in activity:
        last_on_day[row["date"]] = Decimal(str(row["projected"]))
    for day, amount in last_on_day.items():
        assert amount == points[day]
    assert Decimal(str(racetrac["projected"])) == jan_balance
    assert Decimal(str(shell["projected"])) == jan_balance - Decimal(str(racetrac["amount"]))
    assert Decimal(str(wawa["projected"])) == Decimal("4950.00")
    assert Decimal(str(body["points"][-1]["projected"])) == Decimal("4950.00")


def test_projection_from_beyond_one_year_ago_is_rejected(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    too_old = business_today() - timedelta(days=366)
    response = client.get(
        "/api/projection",
        headers=_admin_headers(client),
        params={
            "account_id": account_id,
            "from": too_old.isoformat(),
            "to": business_today().isoformat(),
        },
    )
    assert response.status_code == 400


def test_projection_future_from_walks_projected_for_selected_month(db: Engine) -> None:
    today = date(2026, 9, 13)
    october_start = date(2026, 10, 1)
    october_end = date(2026, 10, 31)
    account_id = _seed_account(db, ending="1000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        for occurred_on, amount, payee in (
            (date(2026, 9, 20), Decimal("-80.00"), "September Spectrum"),
            (date(2026, 10, 11), Decimal("-2500.00"), "October Rent"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, payee, status, source
                    )
                    VALUES (:account_id, :amount, :occurred_on, :payee, 'planned', 'manual')
                    """
                ),
                {
                    "account_id": account_id,
                    "amount": amount,
                    "occurred_on": occurred_on,
                    "payee": payee,
                },
            )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            start=october_start,
            to=october_end,
            today=today,
        )
        oct_1 = projected(conn, account_id, october_start, today=today)
        oct_11 = projected(conn, account_id, date(2026, 10, 11), today=today)

    assert body["from"] == "2026-10-01"
    assert body["to"] == "2026-10-31"
    assert body["points"][0]["date"] == "2026-10-01"
    assert body["points"][-1]["date"] == "2026-10-31"
    assert Decimal(str(body["points"][0]["projected"])) == oct_1
    payees = [row["payee"] for row in body["upcoming"]]
    assert "October Rent" in payees
    assert "September Spectrum" not in payees
    rent = next(row for row in body["upcoming"] if row["payee"] == "October Rent")
    assert Decimal(str(rent["projected"])) == oct_11
    assert body["summary"]["low_point"]["date"].startswith("2026-10")
    assert body["overdue"] == []
    assert body["processing"] == []


def test_projection_future_month_does_not_leak_open_month_processing(
    db: Engine,
) -> None:
    today = date(2030, 1, 15)
    account_id = _seed_account(db, ending="1500.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -8.00, '2030-01-03', NULL,
                     'FUEL STOP #123', 'planned', 'import',
                     'demo-bank-checking-2030-01-processing', 'demo-bp'),
                    (:account_id, -422.25, '2030-01-01', NULL,
                     'Verizon Wireless', 'planned', 'manual', NULL, NULL),
                    (:account_id, -2500.00, '2030-04-15', NULL,
                     'Sample Rent', 'planned', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            start=date(2030, 4, 1),
            to=date(2030, 4, 30),
            today=today,
        )

    assert body["processing"] == []
    assert body["overdue"] == []
    assert [row["payee"] for row in body["upcoming"]] == ["Sample Rent"]


def test_past_month_points_walk_available_not_today_flatline(db: Engine) -> None:
    """NMR-405: a closed past month is that month's available() book, not today's cash."""
    today = date(2026, 9, 17)
    account_id = _seed_account(db, ending="5000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, -2500.00, '2026-08-03', 'August Rent', 'cleared', 'manual'),
                    (:account_id, 1800.00, '2026-08-15', 'August Payroll', 'cleared', 'manual'),
                    (:account_id, -50.00, '2026-09-10', 'Wawa', 'cleared', 'manual')
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-09-05', 4700.00)
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            start=date(2026, 8, 1),
            to=date(2026, 8, 31),
            today=today,
            month=date(2026, 8, 1),
        )
        today_available = available(conn, account_id, today, today=today)
        aug_1 = available(conn, account_id, date(2026, 8, 1), today=today)
        aug_3 = available(conn, account_id, date(2026, 8, 3), today=today)
        aug_15 = available(conn, account_id, date(2026, 8, 15), today=today)
        aug_31 = available(conn, account_id, date(2026, 8, 31), today=today)

    assert today_available == Decimal("4650.00")
    assert aug_1 == Decimal("5000.00")
    assert aug_3 == Decimal("2500.00")
    assert aug_15 == Decimal("4300.00")
    assert aug_31 == Decimal("4300.00")

    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    assert body["from"] == "2026-08-01"
    assert body["to"] == "2026-08-31"
    assert body["points"][0]["date"] == "2026-08-01"
    assert body["points"][-1]["date"] == "2026-08-31"
    assert points["2026-08-01"] == aug_1
    assert points["2026-08-03"] == aug_3
    assert points["2026-08-15"] == aug_15
    assert points["2026-08-31"] == aug_31
    assert today_available not in set(points.values())
    assert body["summary"]["low_point"] == {"date": "2026-08-03", "projected": "2500.00"}
    assert body["processing"] == []
    assert body["overdue"] == []
    assert [row["payee"] for row in body["upcoming"] if row["payee"] == "Wawa"] == []


def test_projection_from_beyond_one_year_ahead_is_rejected(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    from app.domain import projection as projection_mod

    monkeypatch.setattr(projection_mod, "business_today", lambda: date(2026, 9, 13))
    account_id = _seed_account(db)
    too_far = date(2026, 9, 13) + timedelta(days=366)
    response = client.get(
        "/api/projection",
        headers=_admin_headers(client),
        params={
            "account_id": account_id,
            "from": too_far.isoformat(),
            "to": (too_far + timedelta(days=30)).isoformat(),
        },
    )
    assert response.status_code == 400


def test_windows_that_cross_today_agree_and_do_not_replay_future_plans(db: Engine) -> None:
    """Future plans must not shift earlier days when the window grows.

    Pinned to 2026-10-01, the day after a closed September, with the checking
    statement reconciled through today. Month, quarter, and year requests that
    share a start have to print the same balance on every shared day. Days
    after today are projected(), so a year of paychecks cannot drag September
    negative or pin the far end to today's cash.
    """
    today = date(2026, 10, 1)
    account_id = _seed_account(db, ending="2000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance, import_key)
                VALUES (:account_id, '2026-10-01', 1435.00, 'checking-2026-10-01')
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, 400.00, '2026-09-02', '2026-09-02', 'September Payroll',
                     'cleared', 'import', 'checking-2026-09', 'sep-payroll'),
                    (:account_id, -200.00, '2026-09-29', '2026-09-29', 'September Rent',
                     'cleared', 'import', 'checking-2026-09', 'sep-rent'),
                    (:account_id, 2000.00, '2026-10-15', NULL, 'October Payroll',
                     'planned', 'manual', NULL, NULL),
                    (:account_id, -800.00, '2026-11-01', NULL, 'November Rent',
                     'planned', 'manual', NULL, NULL),
                    (:account_id, 24000.00, '2027-04-08', NULL, 'Year Payroll',
                     'planned', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id},
        )

    windows = {
        "month": date(2026, 10, 1),
        "quarter": date(2026, 11, 30),
        "year": date(2027, 9, 1),
    }
    with db.connect() as conn:
        bodies = {
            name: account_projection(
                conn,
                admin_id,
                account_id,
                start=date(2026, 9, 1),
                to=end,
                today=today,
            )
            for name, end in windows.items()
        }
        oct_15 = projected(conn, account_id, date(2026, 10, 15), today=today)
        apr_8 = projected(conn, account_id, date(2027, 4, 8), today=today)
        year_end = projected(conn, account_id, date(2027, 9, 1), today=today)
        today_projected = projected(conn, account_id, today, today=today)
        sep_2 = available(conn, account_id, date(2026, 9, 2), today=today)
        sep_29 = available(conn, account_id, date(2026, 9, 29), today=today)
        forward = account_projection(
            conn,
            admin_id,
            account_id,
            start=today,
            to=date(2027, 10, 1),
            today=today,
        )

    def point_map(body: dict) -> dict[str, Decimal]:
        return {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}

    month = point_map(bodies["month"])
    quarter = point_map(bodies["quarter"])
    year = point_map(bodies["year"])
    for day in ("2026-09-01", "2026-09-02", "2026-09-29", "2026-10-01"):
        assert month[day] == quarter[day] == year[day], day
    assert month["2026-09-02"] == sep_2
    assert month["2026-09-29"] == sep_29
    assert month["2026-10-01"] == Decimal("1435.00")
    assert quarter["2026-10-15"] == year["2026-10-15"] == oct_15
    # October Payroll is a planned manual paycheck after today: the forecast counts it.
    assert oct_15 == Decimal("3435.00")
    assert year["2027-04-08"] == apr_8
    assert year["2027-09-01"] == year_end
    assert year["2027-09-01"] != Decimal("1435.00")
    assert forward["from"] == "2026-10-01"
    assert forward["points"][0]["date"] == "2026-10-01"
    assert Decimal(str(forward["points"][0]["projected"])) == today_projected
    assert forward["summary"]["low_point"]["date"] >= today.isoformat()
    if forward["summary"]["first_negative"] is not None:
        assert forward["summary"]["first_negative"]["date"] >= today.isoformat()


def test_backward_past_days_follow_available_and_today_matches_forward(db: Engine) -> None:
    """NMR-497: a plan inside the window must not rewrite an earlier day.

    Past days are available() as of that day. Today is projected(), the same
    number Forward draws. A past-dated manual paycheck counts once its date
    arrives. The grocery charge dated today does.
    """
    today = date(2026, 10, 1)
    account_id = _seed_account(db, ending="0.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-09-30', 0.00)
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, 3200.00, '2026-09-30', 'Paycheck', 'planned', 'manual'),
                    (:account_id, -200.00, '2026-10-01', 'Groceries', 'planned', 'manual')
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        sep_28 = available(conn, account_id, date(2026, 9, 28), today=today)
        sep_30 = available(conn, account_id, date(2026, 9, 30), today=today)
        oct_1 = projected(conn, account_id, today, today=today)
        backward = account_projection(
            conn,
            admin_id,
            account_id,
            start=date(2026, 9, 28),
            to=today,
            today=today,
        )
        forward = account_projection(
            conn,
            admin_id,
            account_id,
            start=today,
            to=date(2026, 10, 4),
            today=today,
        )
        wider = account_projection(
            conn,
            admin_id,
            account_id,
            start=date(2026, 9, 1),
            to=date(2026, 10, 31),
            today=today,
        )

    assert sep_28 == Decimal("0.00")
    assert sep_30 == Decimal("3200.00")
    assert oct_1 == Decimal("3000.00")
    backward_points = {row["date"]: Decimal(str(row["projected"])) for row in backward["points"]}
    forward_points = {row["date"]: Decimal(str(row["projected"])) for row in forward["points"]}
    wider_points = {row["date"]: Decimal(str(row["projected"])) for row in wider["points"]}
    assert backward_points["2026-09-28"] == sep_28
    assert backward_points["2026-09-30"] == sep_30
    assert backward_points["2026-10-01"] == oct_1
    assert forward_points["2026-10-01"] == oct_1
    assert wider_points["2026-09-28"] == backward_points["2026-09-28"]
    assert wider_points["2026-10-01"] == backward_points["2026-10-01"]


def test_backward_month_with_a_later_today_matches_available_not_projected_offset(
    db: Engine,
) -> None:
    """NMR-497: when today is month-end, earlier days are the cleared ledger."""
    today = date(2026, 10, 31)
    account_id = _seed_account(db, ending="1000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-09-30', 4000.00)
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, -200.00, '2026-10-01', 'Groceries', 'planned', 'manual'),
                    (:account_id, -1650.00, '2026-10-05', 'Rent', 'planned', 'manual'),
                    (:account_id, 3200.00, '2026-10-15', 'Paycheck', 'planned', 'manual')
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            start=date(2026, 10, 1),
            to=today,
            today=today,
        )
        expected = {
            day: (
                available(conn, account_id, day, today=today)
                if day < today
                else projected(conn, account_id, day, today=today)
            )
            for day in (date(2026, 10, 1), date(2026, 10, 5), date(2026, 10, 15), today)
        }

    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    for day, balance in expected.items():
        assert points[day.isoformat()] == balance, day


def test_next_dip_matches_plotted_end_of_day_when_today_nets_an_inflow(db: Engine) -> None:
    """NMR-495: the chart low is an end-of-day projected() point.

    The past-due charge is already in available. The planned manual paycheck
    dated today is also in available, so today's end-of-day point is that
    cash, not an intra-day low before the paycheck.
    """
    today = date(2026, 10, 15)
    payday_gap = Decimal("1000.00")
    paycheck = Decimal("3000.00")
    later_bill = Decimal("500.00")
    account_id = _seed_account(db, ending="8000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES
                    (:account_id, :overdue, '2026-10-14', 'Past due bill', 'planned', 'manual'),
                    (:account_id, :paycheck, :today, 'Paycheck', 'planned', 'manual'),
                    (:account_id, :bill, '2026-10-20', 'Utilities', 'planned', 'manual')
                """
            ),
            {
                "account_id": account_id,
                "overdue": -payday_gap,
                "paycheck": paycheck,
                "today": today,
                "bill": -later_bill,
            },
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 10, 31),
            today=today,
        )
        today_projected = projected(conn, account_id, today, today=today)
        bill_projected = projected(conn, account_id, date(2026, 10, 20), today=today)
        cash_now = available(conn, account_id, today, today=today)

    assert cash_now == Decimal("10000.00")
    assert today_projected == cash_now
    assert today_projected != cash_now - paycheck
    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    assert points[today.isoformat()] == today_projected
    low = body["summary"]["low_point"]
    assert Decimal(low["projected"]) == points[low["date"]]
    assert Decimal(low["projected"]) != cash_now - payday_gap
    assert low == {"date": "2026-10-20", "projected": str(bill_projected)}


def test_forward_year_from_a_future_month_clamps_within_365_days(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """NMR-498: November Year must not 400 when today is October 1."""
    from app.domain import projection as projection_mod

    today = date(2026, 10, 1)
    monkeypatch.setattr(projection_mod, "business_today", lambda: today)
    account_id = _seed_account(db)
    response = client.get(
        "/api/projection",
        headers=_admin_headers(client),
        params={
            "account_id": account_id,
            "from": "2026-11-01",
            "to": "2027-11-01",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["from"] == "2026-11-01"
    assert body["to"] == "2027-10-01"
    assert body["points"][0]["date"] == "2026-11-01"
    assert body["points"][-1]["date"] == "2027-10-01"


def test_monthly_bills_due_next_month_materialize_through_the_quarter(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """NMR-496: the 1st of next month is 31 days out, past the 30-day horizon.

    A quarter window still has to show each active due date. A paused row does not.
    """
    today = date(2026, 10, 1)
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: today)
    monkeypatch.setattr("app.domain.projection.business_today", lambda: today)
    monkeypatch.setattr("app.domain.balance.business_today", lambda: today)
    account_id = _seed_account(db, ending="5000.00")
    headers = _admin_headers(client)
    for payee, amount in (("Rent", "-1650.00"), ("Netflix", "-15.49"), ("Gym", "-45.00")):
        created = client.post(
            "/api/scheduled",
            headers=headers,
            json={
                "account_id": account_id,
                "payee": payee,
                "amount": amount,
                "cadence": "monthly",
                "next_date": "2026-11-01",
            },
        )
        assert created.status_code == 200, created.text
        if payee == "Gym":
            paused = client.patch(
                f"/api/scheduled/{created.json()['id']}",
                headers=headers,
                json={"active": False},
            )
            assert paused.status_code == 200, paused.text

    listed = client.get(
        "/api/scheduled",
        headers=headers,
        params={"account_id": account_id},
    )
    assert listed.status_code == 200, listed.text
    by_payee = {row["payee"]: row for row in listed.json()["scheduled"]}
    assert "2026-11-01" in {row["occurred_on"] for row in by_payee["Rent"]["occurrences"]}
    assert "2026-11-01" in {row["occurred_on"] for row in by_payee["Netflix"]["occurrences"]}
    assert by_payee["Gym"]["occurrences"] == []

    applied = confirmed_apply(
        client,
        headers,
        {"account_id": account_id, "to": "2026-12-30"},
    )
    assert applied.status_code == 200, applied.text
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": "2026-10-01", "to": "2026-12-30"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    upcoming_dates = {}
    for row in body["upcoming"]:
        upcoming_dates.setdefault(row["payee"], set()).add(row["date"])
    assert {"2026-11-01", "2026-12-01"} <= upcoming_dates["Rent"]
    assert {"2026-11-01", "2026-12-01"} <= upcoming_dates["Netflix"]
    assert "Gym" not in upcoming_dates
    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    with db.connect() as conn:
        nov_1 = projected(conn, account_id, date(2026, 11, 1), today=today)
        oct_31 = projected(conn, account_id, date(2026, 10, 31), today=today)
    assert points["2026-11-01"] == nov_1
    assert points["2026-11-01"] < points["2026-10-31"]
    assert points["2026-10-31"] == oct_31


def test_past_due_after_balance_is_its_own_sequence_not_a_processing_row(db: Engine) -> None:
    """NMR-482: Past due walks bank cash on its own. It must not copy Processing."""
    today = date(2026, 9, 28)
    account_id = _seed_account(db, ending="5000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -23.11, '2026-09-27', NULL,
                     'CVS', 'planned', 'import',
                     'demo-processing', 'cvs'),
                    (:account_id, -54.22, '2026-09-28', NULL,
                     'Amazon', 'planned', 'import',
                     'demo-processing', 'amazon'),
                    (:account_id, -89.00, '2026-09-02', NULL,
                     'Verizon Wireless', 'planned', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id},
        )

    with db.connect() as conn:
        body = account_projection(
            conn,
            admin_id,
            account_id,
            to=date(2026, 10, 15),
            today=today,
        )
        cash = available(conn, account_id, today, today=today)

    assert cash == Decimal("4833.67")
    cvs = next(row for row in body["processing"] if row["payee"] == "CVS")
    amazon = next(row for row in body["processing"] if row["payee"] == "Amazon")
    verizon = body["overdue"][0]
    assert verizon["payee"] == "Verizon Wireless"
    assert Decimal(verizon["amount"]) == Decimal("-89.00")
    assert Decimal(verizon["projected"]) == cash
    assert Decimal(verizon["projected"]) == Decimal("4833.67")
    assert Decimal(cvs["projected"]) == Decimal("4887.89")
    assert Decimal(amazon["projected"]) == cash
    assert Decimal(amazon["projected"]) == Decimal("4833.67")
    assert Decimal(verizon["projected"]) != Decimal(cvs["projected"])
    assert Decimal(amazon["projected"]) == Decimal(verizon["projected"])


def test_month_window_opening_is_the_prior_day_and_past_due_stays_planned(db: Engine) -> None:
    """Cash flow Start reads summary.opening. A planned row before today is past due."""
    today = date(2026, 9, 13)
    account_id = _seed_account(db, ending="4000.00")
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source, scheduled_id)
                VALUES (:account_id, -43.21, '2026-09-02', 'Acme Power', 'planned', 'manual', NULL)
                """
            ),
            {"account_id": account_id},
        )
    with db.connect() as conn:
        body = account_projection(
            conn,
            int(admin_id),
            account_id,
            start=date(2026, 9, 1),
            to=date(2026, 9, 30),
            today=today,
        )
        prior = available(conn, account_id, date(2026, 8, 31), today=today)
    assert body["summary"]["opening_on"] == "2026-08-31"
    assert Decimal(body["summary"]["opening"]) == prior
    overdue = [row for row in body["overdue"] if row["payee"] == "Acme Power"]
    assert len(overdue) == 1
    assert overdue[0]["status"] == "planned"
    assert overdue[0]["date"] == "2026-09-02"
    history = [row for row in body["history"] if row["payee"] == "Acme Power"]
    assert len(history) == 1
