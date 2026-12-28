"""NMR-548: survive-until reports the gap to close and the peak-gap date."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.demo_seed import seed_demo_household
from app.domain.balance import business_today
from app.domain.runway import CASH_FLOOR, goal_gap
from tests.test_runway_walk import _admin_headers, _seed_account


def test_peak_gap_is_the_deepest_day_under_the_floor_earliest_on_a_tie() -> None:
    points = [
        {"date": "2026-11-11", "projected": "100.00"},
        {"date": "2026-12-01", "projected": "-10.00"},
        {"date": "2026-12-02", "projected": "-10.00"},
        {"date": "2027-01-04", "projected": "-40.00"},
    ]
    gap = goal_gap(points)
    assert gap["total_gap"] == "90.00"
    assert gap["peak_gap"] == "90.00"
    assert gap["peak_gap_date"] == "2027-01-04"
    tied = goal_gap(
        [
            {"date": "2026-12-02", "projected": "-10.00"},
            {"date": "2026-12-01", "projected": "-10.00"},
        ]
    )
    assert tied["peak_gap_date"] == "2026-12-01"
    assert goal_gap([{"date": "2026-11-11", "projected": "80.00"}])["total_gap"] == "0.00"
    assert goal_gap([{"date": "2026-11-11", "projected": "80.00"}])["peak_gap_date"] is None


def test_goal_date_on_a_calm_account_has_no_gap(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    goal = today + timedelta(days=30)
    plain = client.get("/api/runway", headers=headers, params={"account_id": account_id, "horizon_days": 30})
    aimed = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "goal_date": goal.isoformat()},
    )
    assert plain.json()["goal"] is None
    body = aimed.json()
    assert body["goal"]["date"] == goal.isoformat()
    assert body["goal"]["total_gap"] == "0.00"
    assert body["goal"]["peak_gap_date"] is None
    assert body["through"] == goal.isoformat()
    too_early = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "goal_date": (today - timedelta(days=1)).isoformat()},
    )
    assert too_early.status_code == 400


def test_demo_goal_gap_matches_the_low_point(client: TestClient, db: Engine) -> None:
    seeded = seed_demo_household(client)
    today = business_today()
    goal = today + timedelta(days=90)
    runway = client.get(
        "/api/runway",
        headers=seeded["headers"],
        params={"account_id": seeded["checking_id"], "goal_date": goal.isoformat()},
    )
    assert runway.status_code == 200, runway.text
    body = runway.json()
    low = Decimal(body["low_point"]["projected"])
    expected = max(Decimal("0"), CASH_FLOOR - low)
    assert Decimal(body["goal"]["total_gap"]) == expected
    assert Decimal(body["goal"]["peak_gap"]) == expected
    assert body["goal"]["peak_gap_date"] == body["low_point"]["date"]
    assert body["auto_apply"] is False
