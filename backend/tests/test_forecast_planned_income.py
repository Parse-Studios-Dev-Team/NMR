"""Forecast counts planned income, honors a future posted_on, and walks by date.

Synthetic books shaped like the 10/25 report: a past-due charge already in
available, a manual paycheck after today, a future Processing charge listed
on its own list, and an imported planned charge whose posted_on is still
ahead. Due planned income counts in available; later planned income stays in the forecast.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import available, forecast_counts, projected
from app.domain.projection import account_projection

TODAY = date(2026, 10, 25)
END = date(2026, 11, 24)


def _seed(engine: Engine) -> tuple[int, int]:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                "INSERT INTO accounts (name, type, active) "
                "VALUES ('Checking', 'checking', true) RETURNING id"
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
            {"u": admin_id, "a": account_id},
        )
        conn.execute(
            text(
                "INSERT INTO statements (account_id, period_end, ending_balance) "
                "VALUES (:a, '2026-08-01', 1000.00)"
            ),
            {"a": account_id},
        )
        rows = [
            # amount, occurred_on, posted_on, payee, source, import_key
            ("-100.00", "2026-10-23", None, "Past due bill", "manual", None),
            ("500.00", "2026-10-24", None, "Stale manual deposit", "manual", None),
            ("-1000.00", "2026-10-29", None, "Rent", "manual", None),
            ("1600.00", "2026-11-01", None, "Paycheck", "manual", None),
            ("-300.00", "2026-10-31", None, "Cash App", "import", "chk-cashapp"),
            ("-40.00", "2026-11-02", "2026-10-20", "Already posted", "import", "chk-posted"),
            ("-250.00", "2026-11-15", "2026-11-15", "Collections", "import", "chk-future-post"),
        ]
        for amount, occurred, posted, payee, source, key in rows:
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status,
                        source, import_key
                    )
                    VALUES (:a, :amount, :occurred, :posted, :payee, 'planned',
                            :source, :key)
                    """
                ),
                {
                    "a": account_id,
                    "amount": amount,
                    "occurred": occurred,
                    "posted": posted,
                    "payee": payee,
                    "source": source,
                    "key": key,
                },
            )
    return admin_id, account_id


def _body(engine: Engine) -> tuple[dict, dict[str, Decimal], int]:
    admin_id, account_id = _seed(engine)
    with engine.connect() as conn:
        body = account_projection(conn, admin_id, account_id, to=END, today=TODAY)
    points = {row["date"]: Decimal(str(row["projected"])) for row in body["points"]}
    return body, points, account_id


def test_available_stays_bank_like(db: Engine) -> None:
    _admin, account_id = _seed(db)
    with db.connect() as conn:
        # 1000 - 100 past-due charge + 500 due manual deposit.
        assert available(conn, account_id, TODAY, today=TODAY) == Decimal("1400.00")
        assert projected(conn, account_id, TODAY, today=TODAY) == Decimal("1400.00")


def test_manual_paycheck_after_today_counts_in_forecast(db: Engine) -> None:
    body, points, account_id = _body(db)
    assert points["2026-10-31"] == Decimal("100.00")
    assert points["2026-11-01"] == Decimal("1700.00")
    paycheck = next(row for row in body["upcoming"] if row["payee"] == "Paycheck")
    assert Decimal(paycheck["projected"]) == Decimal("1700.00")
    # Listed rows carry no internal flags.
    assert all("_counted" not in row for row in body["upcoming"])


def test_future_posted_on_is_still_planned(db: Engine) -> None:
    body, points, account_id = _body(db)
    assert points["2026-11-14"] == Decimal("1700.00")
    assert points["2026-11-15"] == Decimal("1450.00")
    collections = next(row for row in body["upcoming"] if row["payee"] == "Collections")
    assert Decimal(collections["projected"]) == Decimal("1450.00")
    # posted_on on or before today is not planned cash: it does not move.
    posted = next(row for row in body["upcoming"] if row["payee"] == "Already posted")
    assert Decimal(posted["projected"]) == Decimal("1700.00")
    assert points["2026-11-02"] == Decimal("1700.00")


def test_first_negative_and_low_walk_by_date_across_lists(db: Engine) -> None:
    body, points, _account_id = _body(db)
    # Due manual income is already in available. The 10/31 Processing charge
    # stays on its own list. The walk stays positive after the due deposit.
    assert points["2026-10-29"] == Decimal("400.00")
    processing_payees = [row["payee"] for row in body["processing"]]
    assert "Cash App" in processing_payees
    cash_app = next(row for row in body["processing"] if row["payee"] == "Cash App")
    assert Decimal(cash_app["projected"]) == Decimal("100.00")
    assert body["summary"]["first_negative"] is None
    assert body["summary"]["low_point"] == {"date": "2026-10-31", "projected": "100.00"}


def test_summary_flows_match_rows_the_series_counts(db: Engine) -> None:
    body, points, _account_id = _body(db)
    inflow = Decimal(str(body["summary"]["inflow"]))
    outflow = Decimal(str(body["summary"]["outflow"]))
    # Paycheck in; Rent, future Cash App, Collections out. The already-posted
    # row is listed but not counted. The due deposit is already in available.
    assert inflow == Decimal("1600.00")
    assert outflow == Decimal("-1550.00")
    assert Decimal("1400.00") + inflow + outflow == points[END.isoformat()]


def test_forecast_counts_rule() -> None:
    def row(amount, occurred, posted=None, source="manual", key=None, status="planned"):
        return {
            "amount": Decimal(amount),
            "occurred_on": occurred,
            "posted_on": posted,
            "source": source,
            "import_key": key,
            "status": status,
        }

    tomorrow = date(2026, 10, 26)
    yesterday = date(2026, 10, 24)
    assert forecast_counts(row("80", tomorrow), TODAY)
    assert forecast_counts(row("-80", tomorrow), TODAY)
    assert forecast_counts(row("-80", tomorrow, posted=date(2026, 11, 1), source="import", key="k"), TODAY)
    assert not forecast_counts(row("-80", tomorrow, posted=TODAY, source="import", key="k"), TODAY)
    assert not forecast_counts(row("80", tomorrow, status="cleared"), TODAY)
    assert not forecast_counts(row("80", yesterday), TODAY)
    assert not forecast_counts(row("-80", yesterday), TODAY)
    # Today: a manual inflow is already in available, so the forecast does not add it again.
    assert not forecast_counts(row("80", TODAY), TODAY)
    # Today: an unposted charge and fresh Processing are already in available.
    assert not forecast_counts(row("-80", TODAY), TODAY)
    assert not forecast_counts(row("80", TODAY, source="import", key="k"), TODAY)
    # Today with a future posted_on is not in available yet.
    assert forecast_counts(row("-80", TODAY, posted=tomorrow, source="import", key="k"), TODAY)
