"""Forecast smoke (scripts/forecast_smoke.py): the invariants catch the
NMR-514 regressions and the output never names an account. Synthetic rows only."""

from __future__ import annotations

import io
import json
from datetime import date, timedelta
from decimal import Decimal
from importlib.machinery import SourceFileLoader
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "forecast_smoke.py"
TODAY = date(2026, 3, 10)


def _load():
    loader = SourceFileLoader("forecast_smoke_script", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


smoke = _load()


def day(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


def row(n, payee, amount, status="planned", source="manual", **extra):
    return {"occurred_on": day(n), "payee": payee, "amount": str(amount), "status": status,
            "source": source, "import_key": extra.pop("import_key", None), "posted_on": None, **extra}


class FakeApi:
    """Answers the GETs the smoke makes from one synthetic account."""

    def __init__(self, ledger, projection, scheduled=(), balance=None):
        self.ledger = ledger
        self.projection = projection
        self.scheduled = list(scheduled)
        self.balance = balance or {"available": "100.00", "ending_balance": "100.00", "period_end": day(-10)}
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(path)
        if path == "/api/accounts":
            return {"accounts": [{"id": 4417, "name": "Synthetic Checking 4417"}]}
        if path == "/api/projection":
            return self.projection
        if path.endswith("/balance"):
            return self.balance
        if path == "/api/scheduled":
            return {"scheduled": self.scheduled}
        if path == "/api/ledger":
            lo, hi = date.fromisoformat(params["date_from"]), date.fromisoformat(params["date_to"])

            def listed_on(entry: dict) -> date:
                if params.get("date_on") == "effective" and entry.get("posted_on"):
                    return date.fromisoformat(str(entry["posted_on"])[:10])
                return date.fromisoformat(entry["occurred_on"])

            rows = [r for r in self.ledger if r["status"] == params["status"] and lo <= listed_on(r) <= hi]
            return {"entries": rows, "capped": False}
        raise AssertionError(f"unexpected GET {path}")


def projection(points, upcoming, first_negative=None):
    return {
        "from": day(0), "to": day(len(points) - 1),
        "points": [{"date": day(i), "projected": str(v)} for i, v in enumerate(points)],
        "upcoming": upcoming, "processing": [], "overdue": [],
        "summary": {"first_negative": {"date": first_negative} if first_negative else None},
    }


def walk_row(n, payee, amount, after):
    return {"date": day(n), "payee": payee, "amount": str(amount), "projected": str(after)}


LEDGER = [row(2, "Client Payment", "900.00"), row(3, "Rent", "-1200.00")]


def good_projection():
    return projection(
        [100, 100, 1000, -200, -200],
        [walk_row(2, "Client Payment", "900.00", "1000.00"), walk_row(3, "Rent", "-1200.00", "-200.00")],
        first_negative=day(3),
    )


def run_checks(api, known=("Acme Loan",), require_known=False):
    res = smoke.Result()
    smoke.check_account(api, {"id": 4417, "name": "Synthetic Checking 4417"}, res, list(known), require_known)
    return {name: not c["failures"] for name, c in res.checks.items()}, res


def test_consistent_forecast_passes_every_check() -> None:
    ok, res = run_checks(FakeApi(LEDGER, good_projection()))
    assert all(ok.values()), res.checks
    assert res.ok


def test_dropped_manual_income_fails_planned_income_counted() -> None:
    # NMR-514 regression: typed-in income neither moves the points nor the walk.
    dropped = projection([100, 100, 100, -1100, -1100], [walk_row(3, "Rent", "-1200.00", "-1100.00")], day(3))
    ok, _ = run_checks(FakeApi(LEDGER, dropped))
    assert ok["planned_income_counted"] is False
    assert ok["daily_points_match_rows"] is False


def test_first_negative_out_of_walk_order_fails() -> None:
    late = good_projection()
    late["summary"]["first_negative"] = {"date": day(4)}
    ok, _ = run_checks(FakeApi(LEDGER, late))
    assert ok["first_negative_earliest"] is False


def test_posted_debit_dated_later_counts_in_available_formula() -> None:
    """Statement 1000, posted debits 50 today and 15 posted today but dated later.

    available is 935. The 15 is cleared, so the formula has to read its post
    date or it reports 950.
    """
    ledger = [
        row(0, "Grocer", "-50.00", status="cleared", source="import", import_key="g", posted_on=day(0)),
        row(2, "Future Fee", "-15.00", status="cleared", source="import", import_key="f", posted_on=day(0)),
    ]
    proj = projection([935], [])
    ok, res = run_checks(FakeApi(
        ledger, proj,
        balance={"available": "935.00", "ending_balance": "1000.00", "period_end": day(-10)},
    ))
    assert ok["available_formula"] is True, res.checks["available_formula"]


def test_available_must_match_formula() -> None:
    api = FakeApi(LEDGER, good_projection(),
                  balance={"available": "150.00", "ending_balance": "100.00", "period_end": day(-10)})
    ok, _ = run_checks(api)
    assert ok["available_formula"] is False


def test_past_due_outflow_counts_today_and_inflow_does_not() -> None:
    assert smoke.counts_today(row(-3, "Electric", "-120.00"), TODAY)
    assert not smoke.counts_today(row(-3, "Refund", "40.00"), TODAY)
    assert smoke.counts_today(row(-1, "Card refund", "40.00", source="import", import_key="bank-1"), TODAY)
    assert smoke.counts_today(row(-20, "Payroll", "500.00", processing=True), TODAY)
    assert not smoke.counts_today(
        row(-20, "Old deposit", "200.00", source="import", import_key="bank-1"), TODAY
    )
    assert smoke.counts_future(row(5, "Client Payment", "900.00"), TODAY)


def _schedule(amount):
    return [{"active": True, "payee": "Acme Loan", "bank_payee_alias": "RESURGENT CAP",
             "cadence": "monthly", "next_date": day(3), "amount": amount, "occurrences": []}]


def test_scheduled_payment_matched_by_payee_not_amount() -> None:
    ledger = [row(3, "RESURGENT CAP SVCS", "-80.00")]
    proj = projection([100, 100, 100, 20], [walk_row(3, "RESURGENT CAP SVCS", "-80.00", "20.00")])
    ok, _ = run_checks(FakeApi(ledger, proj, scheduled=_schedule("-75.00")), require_known=True)
    assert ok["scheduled_not_dropped"] is True
    assert ok["known_schedule_present"] is True


def test_scheduled_payment_missing_from_forecast_fails_even_if_amount_matches() -> None:
    ledger = [row(3, "Gym", "-75.00")]
    proj = projection([100, 100, 100, 25], [walk_row(3, "Gym", "-75.00", "25.00")])
    ok, _ = run_checks(FakeApi(ledger, proj, scheduled=_schedule("-75.00")))
    assert ok["scheduled_not_dropped"] is False


def test_output_is_pass_fail_lines_without_account_identity(tmp_path) -> None:
    dropped = projection([100, 100, 100, -1100, -1100], [walk_row(3, "Rent", "-1200.00", "-1100.00")], day(3))
    res = smoke.run(FakeApi(LEDGER, dropped), ["Acme Loan"])
    out = io.StringIO()
    smoke.print_lines(res, out)
    lines = out.getvalue().splitlines()
    assert lines and all(line.startswith(("PASS ", "FAIL ")) for line in lines)
    text = out.getvalue()
    for secret in ("4417", "Synthetic Checking", "Client Payment", "900"):
        assert secret not in text


def test_lab_report_masks_payees_and_keeps_history(tmp_path) -> None:
    dropped = projection([100, 100, 100, -1100, -1100], [walk_row(3, "Rent", "-1200.00", "-1100.00")], day(3))
    res = smoke.run(FakeApi(LEDGER, dropped), ["Acme Loan"])
    dated = smoke.write_report(res, tmp_path, {"target": "lab"})
    latest = (tmp_path / "forecast-latest.json").read_text()
    assert dated.parent == tmp_path / "history" and dated.read_text() == latest
    assert "Client Payment" not in latest and "4417" not in latest
    assert json.loads(latest)["ok"] is False


def test_smoke_only_reads() -> None:
    api = FakeApi(LEDGER, good_projection())
    run_checks(api)
    assert not hasattr(smoke.Api, "post")
    assert set(api.calls) <= {"/api/projection", "/api/accounts/4417/balance", "/api/ledger", "/api/scheduled"}


def test_forecast_rows_follow_the_planned_income_rule() -> None:
    # Planned, not posted by today, any source, either sign.
    later_posted = row(4, "Payroll", "500.00", posted_on=day(6))
    assert smoke.counts_future(later_posted, TODAY)
    assert not smoke.counts_future(row(4, "Payroll", "500.00", posted_on=day(0)), TODAY)
    assert not smoke.counts_future(row(4, "Payroll", "500.00", status="cleared"), TODAY)
    # Dated today: only what available(today) leaves out.
    assert smoke.counts_today_forecast_only(row(0, "Client Payment", "300.00"), TODAY)
    assert not smoke.counts_today_forecast_only(row(0, "Payroll", "400.00", processing=True), TODAY)
    assert not smoke.counts_today_forecast_only(row(0, "Electric", "-30.00"), TODAY)
    assert not smoke.counts_today_forecast_only(
        row(0, "Card refund", "40.00", source="import", import_key="bank-1"), TODAY)


def test_manual_income_today_moves_todays_point_not_available() -> None:
    ledger = [row(0, "Client Payment", "300.00"), row(2, "Rent", "-1200.00")]
    proj = projection([400, 400, -800], [walk_row(2, "Rent", "-1200.00", "-800.00")], day(2))
    ok, res = run_checks(FakeApi(ledger, proj))
    assert all(ok.values()), res.checks
    stale = projection([100, 100, -1100], [walk_row(2, "Rent", "-1200.00", "-1100.00")], day(2))
    ok, _ = run_checks(FakeApi(ledger, stale))
    assert ok["available_formula"] is False


def test_walk_closing_balance_must_follow_the_rows() -> None:
    bad = good_projection()
    bad["upcoming"][1]["projected"] = "-300.00"
    ok, _ = run_checks(FakeApi(LEDGER, bad))
    assert ok["walk_running_balance"] is False
