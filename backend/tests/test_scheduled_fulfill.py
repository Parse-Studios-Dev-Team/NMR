"""NMR-294: a cleared bank row fulfills leftover planned estimates."""

from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from tests.projection_apply import confirmed_apply
from app.domain.scheduled import (
    amounts_close,
    bank_payee_matches,
    instance_payees_agree,
    payees_agree,
    planned_matches_cleared,
    scheduled_payee_covered,
)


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


def _insert(
    engine: Engine,
    account_id: int,
    *,
    amount: str,
    occurred_on,
    payee: str,
    status: str,
    client_id: str,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, :amount, :occurred_on, :payee, :status, 'import',
                    :import_key, :client_id
                )
                """
            ),
            {
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "payee": payee,
                "status": status,
                "import_key": "demo-bank-checking" if status == "cleared" else "v1-migrate",
                "client_id": client_id,
            },
        )


def _payees(client: TestClient, headers: dict[str, str], account_id: int) -> set[str]:
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    return {row["payee"] for row in listed.json()["entries"]}


def _upcoming_payees(body: dict) -> set[str]:
    return {row["payee"] for row in body["upcoming"]}


def test_amounts_close_keeps_roommate_and_rejects_mm_pa_payroll() -> None:
    cash_app = Decimal("1000.00")
    assert amounts_close(cash_app, Decimal("1019.00"))
    assert amounts_close(cash_app, Decimal("1000.00"))
    assert not amounts_close(cash_app, Decimal("1048.00"))


def test_payees_agree_shares_tokens_and_rejects_unrelated() -> None:
    assert payees_agree(
        "CASH APP*ALEX 09/01 PMNT RCVD",
        "PMNT RCVD 09/01 CASH APP*ALEXDEMO*CASH",
    )
    assert payees_agree("NWR ATM 09/01 WITHDRWL", "NWR ATM ATM 09/01 WITHDRWL")
    assert payees_agree(
        "ACH CREDIT ACME NORTH PAYROLL ON 09/04",
        "ACH CREDIT ACME NORTH PAYROLL",
    )
    assert not payees_agree(
        "ACH CREDIT ACME NORTH PAYROLL ON 09/04",
        "CASH APP*ALEX 09/01 PMNT RCVD Oakland CA",
    )
    assert not payees_agree(
        "Riley/Quinn Rent & Utilities",
        "CASH APP*ALEX 09/01 PMNT RCVD",
    )


def test_scheduled_payee_covered_requires_embedded_name() -> None:
    assert scheduled_payee_covered("Savings", "Transfer to Personal Savings")
    assert scheduled_payee_covered("Rent", "Rent")
    assert not scheduled_payee_covered("Acme Card Platinum", "Acme Card Quicksilver")
    assert not scheduled_payee_covered("Savings", "Acme Insurance")


def test_planned_matches_cleared_gates_five_percent_on_payee() -> None:
    today = date(2026, 9, 4)
    cash = Decimal("1000.00")
    payroll = Decimal("1048.00")
    roommate_share = Decimal("1019.00")
    assert planned_matches_cleared(
        cash,
        today + timedelta(days=1),
        "PMNT RCVD 09/01 CASH APP*ALEXDEMO*CASH",
        cash,
        today,
        "CASH APP*ALEX 09/01 PMNT RCVD",
    )
    assert planned_matches_cleared(
        roommate_share,
        today + timedelta(days=2),
        "Riley/Quinn Rent & Utilities",
        cash,
        today,
        "CASH APP*ALEX 09/01 PMNT RCVD",
    )
    assert not planned_matches_cleared(
        payroll,
        today,
        "ACH CREDIT ACME NORTH PAYROLL ON 09/04",
        cash,
        today - timedelta(days=3),
        "CASH APP*ALEX 09/01 PMNT RCVD Oakland CA",
    )
    assert planned_matches_cleared(
        payroll,
        today,
        "ACH CREDIT ACME NORTH PAYROLL ON 09/04",
        cash,
        today - timedelta(days=3),
        "ACH CREDIT ACME NORTH PAYROLL",
    )
    # Exact cents without a payee/alias match is not a fulfill (NMR-403).
    assert not planned_matches_cleared(
        cash,
        today,
        "Roommate leftover",
        cash,
        today,
        "CASH APP*ALEX 09/01 PMNT RCVD",
    )
    assert planned_matches_cleared(
        payroll,
        today,
        "Roommate leftover",
        cash,
        today,
        "CASH APP*ALEX 09/01 PMNT RCVD",
        "demo-bank-checking-2026-09-04",
        "demo-bank-checking-2026-09-04",
    )
    assert not planned_matches_cleared(
        payroll,
        today,
        "Roommate leftover",
        cash,
        today,
        "CASH APP*ALEX 09/01 PMNT RCVD",
        "v1-migrate",
        "demo-bank-checking-2026-09-04",
    )


def test_processing_atm_does_not_match_earlier_cleared_same_amount() -> None:
    """NMR-400: Processing is not an estimate for yesterday's same-amount ATM."""
    amount = Decimal("-60.00")
    north_atm = "NWR ATM 09/15 #XXXXX0001111 WITHDRAWAL RIVERDALE FL"
    south_atm = "NWR ATM 09/14 #XXXXX0002222 WITHDRAWAL OAKRIDGE FL"
    day_n = date(2026, 9, 14)
    day_n1 = date(2026, 9, 15)
    assert payees_agree(north_atm, south_atm)
    assert not instance_payees_agree(north_atm, south_atm)
    assert not planned_matches_cleared(
        amount,
        day_n1,
        north_atm,
        amount,
        day_n,
        south_atm,
        "demo-checking-main",
        "demo-bank-checking",
        planned_is_processing=True,
    )
    assert planned_matches_cleared(
        amount,
        day_n1,
        north_atm,
        amount,
        day_n,
        south_atm,
    )
    assert planned_matches_cleared(
        amount,
        day_n1,
        north_atm,
        amount,
        day_n1 + timedelta(days=1),
        "NWR ATM 09/16 #XXXXX0001111 WITHDRAWAL RIVERDALE FL",
        "demo-checking-main",
        "demo-checking-visible",
        planned_is_processing=True,
    )


def test_projection_fulfills_close_roommate_and_exact_cash_app_leftover(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    _insert(
        db,
        account_id,
        amount="1000.00",
        occurred_on=today,
        payee="CASH APP*ALEX 09/01 PMNT RCVD",
        status="cleared",
        client_id="demo-cash-app",
    )
    _insert(
        db,
        account_id,
        amount="1000.00",
        occurred_on=today + timedelta(days=1),
        payee="PMNT RCVD 09/01 CASH APP*ALEXDEMO*CASH",
        status="planned",
        client_id="v1-cash-app",
    )
    _insert(
        db,
        account_id,
        amount="1019.00",
        occurred_on=today + timedelta(days=2),
        payee="Riley/Quinn Rent & Utilities",
        status="planned",
        client_id="v1-roommate",
    )
    _insert(
        db,
        account_id,
        amount="-80.00",
        occurred_on=today,
        payee="NWR ATM 09/01 WITHDRWL",
        status="cleared",
        client_id="demo-atm",
    )
    _insert(
        db,
        account_id,
        amount="-80.00",
        occurred_on=today + timedelta(days=1),
        payee="NWR ATM ATM 09/01 WITHDRWL",
        status="planned",
        client_id="v1-atm",
    )

    applied = confirmed_apply(client, headers, {"account_id": account_id})
    assert applied.status_code == 200, applied.text
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (today + timedelta(days=14)).isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "Riley/Quinn Rent & Utilities" not in _upcoming_payees(body)
    assert "PMNT RCVD 09/01 CASH APP*ALEXDEMO*CASH" not in _upcoming_payees(body)
    assert "NWR ATM ATM 09/01 WITHDRWL" not in _upcoming_payees(body)
    payees = _payees(client, headers, account_id)
    assert "Riley/Quinn Rent & Utilities" not in payees
    assert "PMNT RCVD 09/01 CASH APP*ALEXDEMO*CASH" not in payees
    assert "NWR ATM ATM 09/01 WITHDRWL" not in payees
    assert "CASH APP*ALEX 09/01 PMNT RCVD" in payees
    dip = today + timedelta(days=2)
    point = next(row for row in body["points"] if row["date"] == dip.isoformat())
    assert Decimal(point["projected"]) == Decimal("5920.00")


def test_fulfill_leaves_payroll_rent_and_far_planned(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    _insert(
        db,
        account_id,
        amount="1000.00",
        occurred_on=today,
        payee="CASH APP*ALEX 09/01 PMNT RCVD",
        status="cleared",
        client_id="demo-cash-app",
    )
    _insert(
        db,
        account_id,
        amount="1600.00",
        occurred_on=today + timedelta(days=2),
        payee="ACH CREDIT ACME NORTH PAYROLL",
        status="planned",
        client_id="v1-payroll",
    )
    _insert(
        db,
        account_id,
        amount="-2500.00",
        occurred_on=today + timedelta(days=1),
        payee="Harbor Flats",
        status="planned",
        client_id="v1-harbor",
    )
    _insert(
        db,
        account_id,
        amount="1019.00",
        occurred_on=today + timedelta(days=10),
        payee="Riley/Quinn Rent & Utilities",
        status="planned",
        client_id="v1-roommate-far",
    )
    _insert(
        db,
        account_id,
        amount="-14.51",
        occurred_on=today - timedelta(days=3),
        payee="Tesla",
        status="cleared",
        client_id="demo-tesla",
    )
    _insert(
        db,
        account_id,
        amount="-14.97",
        occurred_on=today,
        payee="MOBILE PURCHASE 09/02 WAWA 0001",
        status="planned",
        client_id="demo-wawa",
    )

    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (today + timedelta(days=14)).isoformat()},
    )
    assert response.status_code == 200, response.text
    payees = _payees(client, headers, account_id)
    assert "ACH CREDIT ACME NORTH PAYROLL" in payees
    assert "Harbor Flats" in payees
    assert "Riley/Quinn Rent & Utilities" in payees
    assert "MOBILE PURCHASE 09/02 WAWA 0001" in payees


def test_import_batch_does_not_fulfill_mm_pa_payroll_from_cash_app(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    _insert(
        db,
        account_id,
        amount="1048.00",
        occurred_on=today,
        payee="ACH CREDIT ACME NORTH PAYROLL ON 09/04",
        status="planned",
        client_id="v1-payroll",
    )
    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-2026-09-04-processing",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "cash-app",
                    "payee": "CASH APP*ALEX 09/01 PMNT RCVD Oakland CA",
                    "amount": "1000.00",
                    "occurred_on": (today - timedelta(days=3)).isoformat(),
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    payees = _payees(client, headers, account_id)
    assert "ACH CREDIT ACME NORTH PAYROLL ON 09/04" in payees
    assert "CASH APP*ALEX 09/01 PMNT RCVD Oakland CA" in payees


def test_same_payee_near_amount_within_window_fulfills(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    _insert(
        db,
        account_id,
        amount="1048.00",
        occurred_on=today,
        payee="ACH CREDIT ACME NORTH PAYROLL ON 09/04",
        status="planned",
        client_id="v1-payroll",
    )
    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-2026-09-04-visible",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "mm-pa-payroll",
                    "payee": "ACH CREDIT ACME NORTH PAYROLL",
                    "amount": "1000.00",
                    "occurred_on": (today - timedelta(days=3)).isoformat(),
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    payees = _payees(client, headers, account_id)
    assert "ACH CREDIT ACME NORTH PAYROLL ON 09/04" not in payees
    assert "ACH CREDIT ACME NORTH PAYROLL" in payees


def test_scheduled_skips_month_when_cleared_already_fulfills(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    dip = today + timedelta(days=2)
    _insert(
        db,
        account_id,
        amount="1000.00",
        occurred_on=today,
        payee="CASH APP*ALEX 09/01 PMNT RCVD",
        status="cleared",
        client_id="demo-cash-app",
    )
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Riley/Quinn Rent & Utilities",
            "amount": "1019.00",
            "cadence": "monthly",
            "day_of_month": dip.day,
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "Riley/Quinn Rent & Utilities"},
    )
    this_month = [
        row
        for row in listed.json()["entries"]
        if row["occurred_on"][:7] == dip.isoformat()[:7]
    ]
    assert this_month == []


def test_import_batch_fulfills_existing_planned_estimate(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    _insert(
        db,
        account_id,
        amount="1019.00",
        occurred_on=today + timedelta(days=2),
        payee="Riley/Quinn Rent & Utilities",
        status="planned",
        client_id="v1-roommate",
    )
    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-2026-09-02-visible",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "cash-app",
                    "payee": "CASH APP*ALEX 09/01 PMNT RCVD",
                    "amount": "1000.00",
                    "occurred_on": today.isoformat(),
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    payees = _payees(client, headers, account_id)
    assert "Riley/Quinn Rent & Utilities" not in payees
    assert "CASH APP*ALEX 09/01 PMNT RCVD" in payees


def test_fulfill_keeps_later_processing_atm_same_amount_as_earlier_cleared(
    client: TestClient, db: Engine
) -> None:
    """NMR-400: day N+1 Processing ATM is not the estimate for day N's cleared ATM."""
    account_id = _seed_account(db, ending="1200.00")
    headers = _admin_headers(client)
    # Stay inside the NMR-514 stale window so this kept Processing row still
    # reduces available. The payee text keeps the two cities distinct.
    day_n = business_today() - timedelta(days=1)
    day_n1 = business_today()
    _insert(
        db,
        account_id,
        amount="-60.00",
        occurred_on=day_n,
        payee="NWR ATM 09/14 #XXXXX0002222 WITHDRAWAL OAKRIDGE FL",
        status="cleared",
        client_id="2026-09-14|demo-atm-oakridge|-60.00|1",
    )
    payload = {
        "account_id": account_id,
        "import_key": "demo-checking-main",
        "default_status": "planned",
        "entries": [
            {
                "client_id": "2026-09-15|demo-atm-riverdale|-60.00|1",
                "payee": "NWR ATM 09/15 #XXXXX0001111 WITHDRAWAL RIVERDALE FL",
                "amount": "-60.00",
                "occurred_on": day_n1.isoformat(),
            }
        ],
    }
    response = client.post("/api/ledger/batch", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["created"]) == 1
    created_id = body["created"][0]["id"]
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "RIVERDALE"},
    )
    assert listed.status_code == 200, listed.text
    processing = [row for row in listed.json()["entries"] if row["id"] == created_id]
    assert len(processing) == 1
    assert processing[0]["status"] == "planned"
    assert Decimal(processing[0]["amount"]) == Decimal("-60.00")
    assert Decimal(body["snapshot"]["available"]) == Decimal("1080.00")

    replay = client.post("/api/ledger/batch", headers=headers, json=payload)
    assert replay.status_code == 200, replay.text
    replayed = replay.json()
    assert replayed["created"] == []
    assert [row["id"] for row in replayed["existing"]] == [created_id]
    still = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "RIVERDALE"},
    )
    assert any(row["id"] == created_id for row in still.json()["entries"])


def test_fulfill_drops_processing_atm_when_same_city_posts(
    client: TestClient, db: Engine
) -> None:
    """Same Riverdale ATM posting later still fulfills the Processing row."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    day_n = date(2026, 9, 15)
    day_n1 = date(2026, 9, 16)
    first = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-main",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "2026-09-15|demo-atm-riverdale|-60.00|1",
                    "payee": "NWR ATM 09/15 #XXXXX0001111 WITHDRAWAL RIVERDALE FL",
                    "amount": "-60.00",
                    "occurred_on": day_n.isoformat(),
                }
            ],
        },
    )
    assert first.status_code == 200, first.text
    created_id = first.json()["created"][0]["id"]
    posted = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-visible",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "2026-09-16|demo-atm-riverdale|-60.00|1",
                    "payee": "NWR ATM 09/16 #XXXXX0001111 WITHDRAWAL RIVERDALE FL",
                    "amount": "-60.00",
                    "occurred_on": day_n1.isoformat(),
                }
            ],
        },
    )
    assert posted.status_code == 200, posted.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    ids = {row["id"] for row in listed.json()["entries"]}
    assert created_id not in ids
    assert any(
        row["status"] == "cleared" and "RIVERDALE" in row["payee"]
        for row in listed.json()["entries"]
    )


STATE_FARM_BANK = "CHECKCARD 09/15 ACME INSURANCE MUTUAL AUTO BLOOMINGTON IL"
STATE_FARM_ALIAS = "CHECKCARD ACME INSURANCE MUTUAL"


def test_bank_payee_matches_friendly_name_or_stored_alias() -> None:
    assert bank_payee_matches("Acme Insurance", STATE_FARM_BANK)
    assert bank_payee_matches("Acme Insurance", STATE_FARM_BANK, STATE_FARM_ALIAS)
    assert bank_payee_matches("Car insurance", STATE_FARM_BANK, STATE_FARM_ALIAS)
    assert not bank_payee_matches("Car insurance", STATE_FARM_BANK)
    assert not bank_payee_matches("Netflix", STATE_FARM_BANK)
    assert not bank_payee_matches("Netflix", STATE_FARM_BANK, "NETFLIX.COM")


def test_estimate_matches_same_month_despite_amount_and_day() -> None:
    """NMR-402: estimates retire on payee agree; amount and day may differ."""
    assert planned_matches_cleared(
        Decimal("-19.99"),
        date(2026, 9, 8),
        "Spotify",
        Decimal("-21.99"),
        date(2026, 9, 16),
        "SPOTIFY USA",
        is_estimate=True,
    )
    assert planned_matches_cleared(
        Decimal("-450.00"),
        date(2026, 9, 8),
        "Acme Insurance",
        Decimal("-400.00"),
        date(2026, 9, 15),
        STATE_FARM_BANK,
        is_estimate=True,
        bank_payee_alias=STATE_FARM_ALIAS,
    )
    assert planned_matches_cleared(
        Decimal("-450.00"),
        date(2026, 9, 8),
        "Car insurance",
        Decimal("-400.00"),
        date(2026, 9, 15),
        STATE_FARM_BANK,
        is_estimate=True,
        bank_payee_alias=STATE_FARM_ALIAS,
    )


def test_non_estimate_still_requires_amount_and_date_gates() -> None:
    assert not planned_matches_cleared(
        Decimal("-19.99"),
        date(2026, 9, 8),
        "Spotify",
        Decimal("-21.99"),
        date(2026, 9, 8),
        "SPOTIFY USA",
    )
    assert not planned_matches_cleared(
        Decimal("-450.00"),
        date(2026, 9, 8),
        "Acme Insurance",
        Decimal("-400.00"),
        date(2026, 9, 15),
        STATE_FARM_BANK,
        bank_payee_alias=STATE_FARM_ALIAS,
    )
    assert not planned_matches_cleared(
        Decimal("-450.00"),
        date(2026, 9, 8),
        "Acme Insurance",
        Decimal("-450.00"),
        date(2026, 9, 15),
        STATE_FARM_BANK,
    )


def test_estimate_does_not_match_cross_payee() -> None:
    assert not planned_matches_cleared(
        Decimal("-19.99"),
        date(2026, 9, 8),
        "Spotify",
        Decimal("-21.99"),
        date(2026, 9, 8),
        "NETFLIX.COM",
        is_estimate=True,
    )
    assert not planned_matches_cleared(
        Decimal("-450.00"),
        date(2026, 9, 8),
        "Acme Insurance",
        Decimal("-400.00"),
        date(2026, 9, 15),
        "NETFLIX.COM",
        is_estimate=True,
        bank_payee_alias=STATE_FARM_ALIAS,
    )
    assert not planned_matches_cleared(
        Decimal("-450.00"),
        date(2026, 9, 8),
        "Acme Insurance",
        Decimal("400.00"),
        date(2026, 9, 15),
        STATE_FARM_BANK,
        is_estimate=True,
    )


def test_estimate_does_not_relax_processing_atm_identity() -> None:
    """NMR-400: Processing ATM is not an estimate for yesterday's other ATM."""
    amount = Decimal("-60.00")
    north_atm = "NWR ATM 09/15 #XXXXX0001111 WITHDRAWAL RIVERDALE FL"
    south_atm = "NWR ATM 09/14 #XXXXX0002222 WITHDRAWAL OAKRIDGE FL"
    assert not planned_matches_cleared(
        amount,
        date(2026, 9, 15),
        north_atm,
        amount,
        date(2026, 9, 14),
        south_atm,
        "demo-checking-main",
        "demo-bank-checking",
        planned_is_processing=True,
        is_estimate=True,
    )


def _create_estimate(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    payee: str,
    amount: str,
    next_date: date,
    bank_payee_alias: str | None = None,
    source_entry_id: int | None = None,
) -> dict:
    payload: dict = {
        "account_id": account_id,
        "payee": payee,
        "amount": amount,
        "cadence": "monthly",
        "next_date": next_date.isoformat(),
        "is_estimate": True,
    }
    if bank_payee_alias is not None:
        payload["bank_payee_alias"] = bank_payee_alias
    if source_entry_id is not None:
        payload["source_entry_id"] = source_entry_id
    created = client.post("/api/scheduled", headers=headers, json=payload)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["is_estimate"] is True
    return body


def test_estimate_spotify_retires_on_near_amount_same_payee(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.balance.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.ledger.business_today", lambda: date(2026, 9, 8))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = _create_estimate(
        client,
        headers,
        account_id,
        payee="Spotify",
        amount="-19.99",
        next_date=date(2026, 9, 8),
    )
    leftover = [
        row
        for row in client.get(
            "/api/ledger",
            headers=headers,
            params={"account_id": account_id, "status": "planned", "payee": "Spotify"},
        ).json()["entries"]
        if row["occurred_on"] == "2026-09-08"
    ]
    assert leftover
    leftover_id = leftover[0]["id"]
    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-2026-09-16-visible",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "spotify-2199",
                    "payee": "SPOTIFY USA",
                    "amount": "-21.99",
                    "occurred_on": "2026-09-16",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    ids = {row["id"] for row in listed.json()["entries"]}
    assert leftover_id not in ids
    assert any(row["payee"] == "SPOTIFY USA" for row in listed.json()["entries"])
    scheduled = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert scheduled.json()["scheduled"][0]["id"] == created["id"]
    assert scheduled.json()["scheduled"][0]["bank_payee_alias"] == "SPOTIFY USA"


def test_state_farm_estimate_retires_on_processing_with_alias_and_day_skew(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.balance.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.ledger.business_today", lambda: date(2026, 9, 8))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _create_estimate(
        client,
        headers,
        account_id,
        payee="Acme Insurance",
        amount="-450.00",
        next_date=date(2026, 9, 8),
        bank_payee_alias=STATE_FARM_ALIAS,
    )
    leftover = [
        row
        for row in client.get(
            "/api/ledger",
            headers=headers,
            params={"account_id": account_id, "status": "planned"},
        ).json()["entries"]
        if row["payee"] == "Acme Insurance" and row["occurred_on"] == "2026-09-08"
    ]
    assert leftover
    leftover_id = leftover[0]["id"]
    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-main",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "2026-09-15|state-farm|-400.00|1",
                    "payee": STATE_FARM_BANK,
                    "amount": "-400.00",
                    "occurred_on": "2026-09-15",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    entries = listed.json()["entries"]
    ids = {row["id"] for row in entries}
    assert leftover_id not in ids
    processing = [row for row in entries if row["payee"] == STATE_FARM_BANK]
    assert len(processing) == 1
    assert processing[0]["status"] == "planned"
    assert Decimal(processing[0]["amount"]) == Decimal("-400.00")


def test_non_estimate_scheduled_keeps_amount_and_date_gates(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.balance.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.ledger.business_today", lambda: date(2026, 9, 8))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Spotify",
            "amount": "-19.99",
            "cadence": "monthly",
            "next_date": "2026-09-08",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["is_estimate"] is False
    leftover = [
        row
        for row in client.get(
            "/api/ledger",
            headers=headers,
            params={"account_id": account_id, "status": "planned", "payee": "Spotify"},
        ).json()["entries"]
        if row["occurred_on"] == "2026-09-08"
    ]
    assert leftover
    leftover_id = leftover[0]["id"]
    client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-spotify",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "spotify-2199",
                    "payee": "SPOTIFY USA",
                    "amount": "-21.99",
                    "occurred_on": "2026-09-16",
                }
            ],
        },
    )
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    ids = {row["id"] for row in listed.json()["entries"]}
    assert leftover_id in ids
    assert any(row["payee"] == "SPOTIFY USA" for row in listed.json()["entries"])


def test_estimate_does_not_over_fulfill_cross_payee(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.balance.business_today", lambda: date(2026, 9, 8))
    monkeypatch.setattr("app.domain.ledger.business_today", lambda: date(2026, 9, 8))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _create_estimate(
        client,
        headers,
        account_id,
        payee="Acme Insurance",
        amount="-450.00",
        next_date=date(2026, 9, 8),
        bank_payee_alias=STATE_FARM_ALIAS,
    )
    leftover = [
        row
        for row in client.get(
            "/api/ledger",
            headers=headers,
            params={"account_id": account_id, "status": "planned"},
        ).json()["entries"]
        if row["payee"] == "Acme Insurance" and row["occurred_on"] == "2026-09-08"
    ]
    assert leftover
    leftover_id = leftover[0]["id"]
    client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-netflix",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "netflix",
                    "payee": "NETFLIX.COM",
                    "amount": "-15.49",
                    "occurred_on": "2026-09-08",
                }
            ],
        },
    )
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    ids = {row["id"] for row in listed.json()["entries"]}
    assert leftover_id in ids
    assert any(row["payee"] == "NETFLIX.COM" for row in listed.json()["entries"])


APPLE_COM_BILL = "PURCHASE 09/16 APPLE.COM/BILL 800-555-0199 CA"
PARAMOUNT_PREMIUM = "Paramount+ Premium"
FOURTEEN_EIGHTY_ONE = Decimal("-14.81")


def test_exact_amount_does_not_fulfill_unrelated_household_leftover() -> None:
    """NMR-403: exact $14.81 is not enough — Apple must not retire Paramount+."""
    assert not payees_agree(PARAMOUNT_PREMIUM, APPLE_COM_BILL)
    assert not bank_payee_matches(PARAMOUNT_PREMIUM, APPLE_COM_BILL)
    assert not planned_matches_cleared(
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 19),
        PARAMOUNT_PREMIUM,
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 16),
        APPLE_COM_BILL,
    )
    assert not planned_matches_cleared(
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 19),
        "Apple TV Channel",
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 16),
        PARAMOUNT_PREMIUM,
    )


def test_exact_amount_leftover_still_fulfills_when_payee_or_alias_agrees() -> None:
    assert planned_matches_cleared(
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 19),
        PARAMOUNT_PREMIUM,
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 16),
        "PARAMOUNT+ PREMIUM",
    )
    # NMR-468: one shared word ("apple") is not a payee match.
    assert not planned_matches_cleared(
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 19),
        "Apple TV Channel",
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 16),
        APPLE_COM_BILL,
    )
    assert planned_matches_cleared(
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 19),
        "Streaming",
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 16),
        "PARAMOUNT+ PREMIUM",
        bank_payee_alias="PARAMOUNT+",
    )
    assert not planned_matches_cleared(
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 19),
        "Streaming",
        FOURTEEN_EIGHTY_ONE,
        date(2026, 9, 16),
        APPLE_COM_BILL,
        bank_payee_alias="PARAMOUNT+",
    )


def _pin_sep_16(monkeypatch) -> None:
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: date(2026, 9, 16))
    monkeypatch.setattr("app.domain.balance.business_today", lambda: date(2026, 9, 16))
    monkeypatch.setattr("app.domain.ledger.business_today", lambda: date(2026, 9, 16))


def _paramount_leftover_id(
    client: TestClient, headers: dict[str, str], account_id: int
) -> int:
    leftover = [
        row
        for row in client.get(
            "/api/ledger",
            headers=headers,
            params={"account_id": account_id, "status": "planned", "payee": PARAMOUNT_PREMIUM},
        ).json()["entries"]
        if row["occurred_on"] == "2026-09-19"
    ]
    assert leftover
    return leftover[0]["id"]


def test_apple_processing_does_not_retire_paramount_or_stamp_alias(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """NMR-403: Processing Apple.com/bill must not eat Sep 19 Paramount+ leftover."""
    _pin_sep_16(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": PARAMOUNT_PREMIUM,
            "amount": "-14.81",
            "cadence": "monthly",
            "next_date": "2026-09-19",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["is_estimate"] is False
    leftover_id = _paramount_leftover_id(client, headers, account_id)
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-main",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "2026-09-16|apple-bill|-14.81|1",
                    "payee": APPLE_COM_BILL,
                    "amount": "-14.81",
                    "occurred_on": "2026-09-16",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    ids = {row["id"] for row in listed.json()["entries"]}
    assert leftover_id in ids
    assert any(row["payee"] == APPLE_COM_BILL for row in listed.json()["entries"])
    scheduled = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert scheduled.status_code == 200, scheduled.text
    template = scheduled.json()["scheduled"][0]
    assert template["id"] == created.json()["id"]
    assert template["bank_payee_alias"] in (None, "")

    cleared = client.patch(
        f"/api/scheduled/{template['id']}",
        headers=headers,
        json={"bank_payee_alias": ""},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["bank_payee_alias"] in (None, "")
    rematerialized = client.get(
        "/api/scheduled", headers=headers, params={"account_id": account_id}
    )
    assert rematerialized.json()["scheduled"][0]["bank_payee_alias"] in (None, "")
    still = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    still_ids = {row["id"] for row in still.json()["entries"]}
    assert leftover_id in still_ids


def test_paramount_processing_still_fulfills_matching_leftover(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _pin_sep_16(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": PARAMOUNT_PREMIUM,
            "amount": "-14.81",
            "cadence": "monthly",
            "next_date": "2026-09-19",
        },
    )
    assert created.status_code == 200, created.text
    leftover_id = _paramount_leftover_id(client, headers, account_id)
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-main",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "2026-09-16|paramount|-14.81|1",
                    "payee": "PARAMOUNT+ PREMIUM",
                    "amount": "-14.81",
                    "occurred_on": "2026-09-16",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    ids = {row["id"] for row in listed.json()["entries"]}
    assert leftover_id not in ids
    assert any(row["payee"] == "PARAMOUNT+ PREMIUM" for row in listed.json()["entries"])
    scheduled = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert scheduled.json()["scheduled"][0]["id"] == created.json()["id"]
    assert scheduled.json()["scheduled"][0]["bank_payee_alias"] == "PARAMOUNT+ PREMIUM"


def test_create_from_bank_row_persists_payee_alias(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: date(2026, 9, 16))
    monkeypatch.setattr("app.domain.balance.business_today", lambda: date(2026, 9, 16))
    monkeypatch.setattr("app.domain.ledger.business_today", lambda: date(2026, 9, 16))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-main",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "2026-09-15|state-farm|-400.00|1",
                    "payee": STATE_FARM_BANK,
                    "amount": "-400.00",
                    "occurred_on": "2026-09-15",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    entry_id = imported.json()["created"][0]["id"]
    created = _create_estimate(
        client,
        headers,
        account_id,
        payee="Acme Insurance",
        amount="-450.00",
        next_date=date(2026, 10, 8),
        source_entry_id=entry_id,
    )
    assert created["bank_payee_alias"] == STATE_FARM_BANK
    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert listed.json()["scheduled"][0]["bank_payee_alias"] == STATE_FARM_BANK
