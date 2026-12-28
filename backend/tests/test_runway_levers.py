"""NMR-548: monthly shortfall and ranked levers. Levers are never applied."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.demo_seed import seed_demo_household
from app.domain.runway import monthly_shortfalls, rank_levers


def test_shortfall_is_the_gap_from_the_month_low_back_to_the_floor() -> None:
    rows = monthly_shortfalls(
        [
            {"month": "2026-11", "low": "800.00"},
            {"month": "2026-12", "low": "-1328.38"},
        ]
    )
    assert rows[0]["shortfall"] == "0.00"
    assert rows[1]["shortfall"] == "1378.38"


def test_levers_rank_by_dollar_impact_and_stay_unapplied() -> None:
    ranked = rank_levers(
        [
            {"kind": "subscription", "category": "Entertainment", "payee": "Netflix", "impact": "15.49"},
            {"kind": "hardship", "category": "Debt", "payee": "Card", "impact": "95.00"},
            {"kind": "discretionary", "category": "Dining", "payee": "Dining", "impact": "40.00"},
        ]
    )
    assert [row["payee"] for row in ranked] == ["Card", "Dining", "Netflix"]
    assert all(row["applied"] is False for row in ranked)


def test_demo_lists_hardship_and_stream_box_without_writing(
    client: TestClient, db: Engine
) -> None:
    seeded = seed_demo_household(client)
    headers = seeded["headers"]
    before = client.get("/api/scheduled", headers=headers, params={"account_id": seeded["checking_id"]})
    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": seeded["checking_id"], "horizon_days": 90},
    )
    assert runway.status_code == 200, runway.text
    body = runway.json()
    assert body["auto_apply"] is False
    assert any(Decimal(row["shortfall"]) > 0 for row in body["months"])
    impacts = [Decimal(row["impact"]) for row in body["levers"]]
    assert impacts == sorted(impacts, reverse=True)
    payees = {row["payee"] for row in body["levers"]}
    assert "Harbor Card" in payees
    assert "Student loan" in payees
    assert "Stream Box" in payees
    assert "Car loan" not in payees
    assert all(row["applied"] is False for row in body["levers"])
    after = client.get("/api/scheduled", headers=headers, params={"account_id": seeded["checking_id"]})
    assert after.json() == before.json()
