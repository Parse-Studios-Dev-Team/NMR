"""NMR-337: linked transfers write both accounts and delete as a pair."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_owned_account(engine: Engine, name: str) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": name},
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
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def test_create_transfer_writes_linked_counterpart(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    occurred = (business_today() + timedelta(days=14)).isoformat()

    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": personal,
            "amount": "-300.00",
            "occurred_on": occurred,
            "payee": "Transfer to Business Checking",
            "transfer_account_id": business,
            "splits": [{"category": "Transfer", "amount": "300.00"}],
        },
    )
    assert created.status_code == 200, created.text
    source = created.json()["entry"]
    linked = source["linked"]
    assert linked["account_id"] == business
    assert linked["account_name"] == "Business Checking"
    assert linked["payee"] == "Transfer from Personal Checking"
    assert _money(linked["amount"]) == Decimal("300.00")
    assert source["linked_entry_id"] == linked["id"]

    dest_list = client.get("/api/ledger", headers=headers, params={"account_id": business})
    dest_entries = dest_list.json()["entries"]
    assert len(dest_entries) == 1
    dest = dest_entries[0]
    assert dest["id"] == linked["id"]
    assert dest["payee"] == "Transfer from Personal Checking"
    assert _money(dest["amount"]) == Decimal("300.00")
    assert dest["status"] == "planned"
    assert dest["occurred_on"] == occurred
    assert dest["linked_entry_id"] == source["id"]
    assert dest["linked"]["account_name"] == "Personal Checking"
    assert dest["splits"] == [{"category": "Transfer", "amount": "300.00"}]


def test_delete_transfer_removes_both_sides(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    occurred = (business_today() + timedelta(days=14)).isoformat()
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": personal,
            "amount": "-300.00",
            "occurred_on": occurred,
            "payee": "Transfer to Business Checking",
            "transfer_account_id": business,
        },
    )
    source_id = created.json()["entry"]["id"]
    dest_id = created.json()["entry"]["linked"]["id"]

    deleted = client.delete(f"/api/ledger/{source_id}", headers=headers, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_linked"]["id"] == dest_id
    assert deleted.json()["deleted_linked"]["account_name"] == "Business Checking"

    personal_list = client.get("/api/ledger", headers=headers, params={"account_id": personal})
    business_list = client.get("/api/ledger", headers=headers, params={"account_id": business})
    assert personal_list.json()["entries"] == []
    assert business_list.json()["entries"] == []


def test_scheduled_transfer_materializes_linked_counterpart(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    next_date = (business_today() + timedelta(days=2)).isoformat()

    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": personal,
            "payee": "Transfer to Ally Savings",
            "amount": "-300.00",
            "cadence": "monthly",
            "next_date": next_date,
            "category": "Transfer",
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["transfer_account_id"] == business
    assert len(body["occurrences"]) >= 1

    personal_list = client.get("/api/ledger", headers=headers, params={"account_id": personal})
    business_list = client.get("/api/ledger", headers=headers, params={"account_id": business})
    source = personal_list.json()["entries"][0]
    dest = business_list.json()["entries"][0]
    assert source["payee"] == "Transfer to Ally Savings"
    assert dest["payee"] == "Transfer from Personal Checking"
    assert _money(source["amount"]) == Decimal("-300.00")
    assert _money(dest["amount"]) == Decimal("300.00")
    assert source["linked_entry_id"] == dest["id"]
    assert dest["linked_entry_id"] == source["id"]
    assert source["occurred_on"] == dest["occurred_on"]


def test_fulfilling_planned_transfer_removes_counterpart(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    occurred = business_today().isoformat()
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": personal,
            "amount": "-300.00",
            "occurred_on": occurred,
            "payee": "Transfer to Business Checking",
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    dest_id = created.json()["entry"]["linked"]["id"]

    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": personal,
            "import_key": "demo-bank-checking",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "bank-transfer-1",
                    "amount": "-300.00",
                    "occurred_on": occurred,
                    "payee": "Transfer to Business Checking",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text

    personal_list = client.get("/api/ledger", headers=headers, params={"account_id": personal})
    business_list = client.get("/api/ledger", headers=headers, params={"account_id": business})
    personal_entries = personal_list.json()["entries"]
    assert [row["status"] for row in personal_entries] == ["cleared"]
    assert all(row["id"] != dest_id for row in business_list.json()["entries"])
    assert business_list.json()["entries"] == []


def test_apply_schema_twice_does_not_recreate_an_archived_transfer(
    client: TestClient, db: Engine
) -> None:
    """Startup schema apply must not resurrect an archived Personal→Business transfer.

    The owner archived the template. A later process start runs apply_schema
    again. That start must not insert another scheduled row or more ledger rows.
    """
    from app.schema import apply_schema

    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date,
                    active, archived_at, transfer_account_id
                )
                VALUES (
                    :account_id, 'Transfer to Business Checking', -300.00, 'monthly', 19,
                    '2026-09-19', false, CURRENT_TIMESTAMP, :transfer_account_id
                )
                """
            ),
            {"account_id": personal, "transfer_account_id": business},
        )
        scheduled_ids = [
            int(row)
            for row in conn.execute(text("SELECT id FROM scheduled ORDER BY id")).scalars().all()
        ]
        ledger_ids = [
            int(row)
            for row in conn.execute(text("SELECT id FROM ledger_entries ORDER BY id")).scalars().all()
        ]
    apply_schema(db)
    with db.connect() as conn:
        scheduled_after = [
            int(row)
            for row in conn.execute(text("SELECT id FROM scheduled ORDER BY id")).scalars().all()
        ]
        ledger_after = [
            int(row)
            for row in conn.execute(text("SELECT id FROM ledger_entries ORDER BY id")).scalars().all()
        ]
        active = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM scheduled
                WHERE account_id = :account_id
                  AND active = true
                  AND archived_at IS NULL
                """
            ),
            {"account_id": personal},
        ).scalar_one()
    assert scheduled_after == scheduled_ids
    assert ledger_after == ledger_ids
    assert int(active) == 0


def test_repair_does_not_reseed_or_delete_personal_to_business_rows(
    client: TestClient, db: Engine
) -> None:
    from app.domain.transfers import repair_checking_transfer_orphans

    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, -300.00, '2026-09-19', 'Transfer to Business Checking',
                    'planned', 'import', 'v1-migrate', 'v1-personal-0'
                )
                """
            ),
            {"account_id": personal},
        )
        report = repair_checking_transfer_orphans(conn)
        scheduled = conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one()
        ledger = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()

    assert report == {
        "repaired": False,
        "reason": "personal_to_business_not_reseeded",
        "deleted": 0,
        "scheduled_id": None,
    }
    assert int(scheduled) == 0
    assert int(ledger) == 1
    listed = client.get("/api/ledger", headers=headers, params={"account_id": personal})
    assert listed.status_code == 200
    assert listed.json()["entries"][0]["payee"] == "Transfer to Business Checking"
    refused = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": personal,
            "payee": "Transfer to Business Checking",
            "amount": "-300.00",
            "cadence": "monthly",
            "next_date": "2026-11-19",
            "transfer_account_id": business,
        },
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "personal-to-business transfers are not scheduled"


def _create_linked_transfer(
    client: TestClient,
    headers: dict[str, str],
    source_id: int,
    dest_id: int,
    *,
    payee: str = "Transfer to Business Checking",
    amount: str = "-300.00",
    status: str = "planned",
) -> dict:
    occurred = (business_today() + timedelta(days=14)).isoformat()
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": source_id,
            "amount": amount,
            "occurred_on": occurred,
            "payee": payee,
            "status": status,
            "transfer_account_id": dest_id,
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["entry"]


def _account_entry(client: TestClient, headers: dict[str, str], account_id: int, entry_id: int) -> dict:
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    return next(row for row in listed.json()["entries"] if row["id"] == entry_id)


def _household_projected(
    client: TestClient,
    headers: dict[str, str],
    as_of: str,
    account_ids: list[int],
) -> Decimal:
    snapshot = client.get(
        "/api/snapshot",
        headers=headers,
        params={"as_of": as_of, "account_id": account_ids},
    )
    assert snapshot.status_code == 200, snapshot.text
    return sum((_money(row["projected"]) for row in snapshot.json()["accounts"]), Decimal("0.00"))


def test_patch_transfer_account_moves_counterpart(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    source = _create_linked_transfer(client, headers, personal, business)
    old_dest_id = source["linked"]["id"]

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={"transfer_account_id": savings},
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert entry["linked"]["account_id"] == savings
    assert entry["linked"]["account_name"] == "Ally Savings"
    assert entry["linked"]["id"] != old_dest_id
    assert entry["linked_entry_id"] == entry["linked"]["id"]
    assert _money(entry["linked"]["amount"]) == Decimal("300.00")
    assert entry["linked"]["payee"] == "Transfer from Personal Checking"

    business_list = client.get("/api/ledger", headers=headers, params={"account_id": business})
    savings_list = client.get("/api/ledger", headers=headers, params={"account_id": savings})
    assert business_list.json()["entries"] == []
    assert len(savings_list.json()["entries"]) == 1
    dest = savings_list.json()["entries"][0]
    assert dest["id"] == entry["linked"]["id"]
    assert dest["linked_entry_id"] == source["id"]
    assert dest["payee"] == "Transfer from Personal Checking"


def test_patch_transfer_account_null_clears_link(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    source = _create_linked_transfer(client, headers, personal, business)
    dest_id = source["linked"]["id"]

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={"transfer_account_id": None},
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert entry["id"] == source["id"]
    assert entry["linked"] is None
    assert entry["linked_entry_id"] is None
    assert _money(entry["amount"]) == Decimal("-300.00")

    personal_list = client.get("/api/ledger", headers=headers, params={"account_id": personal})
    business_list = client.get("/api/ledger", headers=headers, params={"account_id": business})
    assert len(personal_list.json()["entries"]) == 1
    assert personal_list.json()["entries"][0]["id"] == source["id"]
    assert business_list.json()["entries"] == []
    assert all(row["id"] != dest_id for row in personal_list.json()["entries"])


def test_patch_omitting_transfer_account_id_leaves_link(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    source = _create_linked_transfer(client, headers, personal, business)

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={"payee": "Transfer to Business Checking (edited)"},
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert entry["payee"] == "Transfer to Business Checking (edited)"
    assert entry["linked_entry_id"] == source["linked"]["id"]
    assert entry["linked"]["account_id"] == business


def test_patch_transfer_account_links_unlinked_entry(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": personal,
            "amount": "-150.00",
            "occurred_on": business_today().isoformat(),
            "payee": "Transfer to Ally Savings",
        },
    )
    assert created.status_code == 200, created.text
    source_id = created.json()["entry"]["id"]
    assert created.json()["entry"]["linked"] is None

    patched = client.patch(
        f"/api/ledger/{source_id}",
        headers=headers,
        json={"transfer_account_id": savings},
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert entry["linked"]["account_id"] == savings
    assert entry["linked"]["account_name"] == "Ally Savings"
    assert _money(entry["linked"]["amount"]) == Decimal("150.00")
    assert entry["splits"] == [{"category": "Transfer", "amount": "150.00"}]

    savings_list = client.get("/api/ledger", headers=headers, params={"account_id": savings})
    dest = savings_list.json()["entries"][0]
    assert dest["id"] == entry["linked"]["id"]
    assert dest["linked_entry_id"] == source_id
    assert dest["splits"] == [{"category": "Transfer", "amount": "150.00"}]


def test_patch_transfer_account_rejects_same_account(client: TestClient, db: Engine) -> None:
    personal = _seed_owned_account(db, "Personal Checking")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    source = _create_linked_transfer(client, headers, personal, business)

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={"transfer_account_id": personal},
    )
    assert patched.status_code == 400
    assert patched.json()["detail"] == "transfer_account_id must be a different account"
    still = client.get("/api/ledger", headers=headers, params={"account_id": personal})
    assert still.json()["entries"][0]["linked"]["account_id"] == business


def test_patch_linked_amount_syncs_counterpart(client: TestClient, db: Engine) -> None:
    checking = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    source = _create_linked_transfer(
        client,
        headers,
        checking,
        savings,
        payee="Transfer to Ally Savings",
        amount="-50.00",
    )
    dest_id = source["linked"]["id"]
    # Both planned sides are in the forecast, so the household total holds.
    statement_total = Decimal("2000.00")
    assert _household_projected(client, headers, source["occurred_on"], [checking, savings]) == statement_total

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={
            "amount": "-90.00",
            "transfer_account_id": savings,
            "splits": [{"category": "Transfer", "amount": "90.00"}],
        },
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert _money(entry["amount"]) == Decimal("-90.00")
    assert entry["linked_entry_id"] == dest_id
    assert entry["linked"]["id"] == dest_id
    assert entry["linked"]["account_id"] == savings
    assert _money(entry["linked"]["amount"]) == Decimal("90.00")

    dest = _account_entry(client, headers, savings, dest_id)
    assert _money(dest["amount"]) == Decimal("90.00")
    assert dest["status"] == "planned"
    assert dest["linked_entry_id"] == source["id"]
    assert dest["splits"] == [{"category": "Transfer", "amount": "90.00"}]
    assert _household_projected(client, headers, source["occurred_on"], [checking, savings]) == statement_total


def test_patch_linked_amount_without_transfer_account_id_syncs_counterpart(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    source = _create_linked_transfer(
        client,
        headers,
        checking,
        savings,
        payee="Transfer to Ally Savings",
        amount="-50.00",
    )
    dest_id = source["linked"]["id"]

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={
            "amount": "-90.00",
            "splits": [{"category": "Transfer", "amount": "90.00"}],
        },
    )
    assert patched.status_code == 200, patched.text
    dest = _account_entry(client, headers, savings, dest_id)
    assert _money(dest["amount"]) == Decimal("90.00")
    assert dest["linked_entry_id"] == source["id"]


def test_patch_linked_amount_only_resizes_splits_and_counterpart(
    client: TestClient, db: Engine
) -> None:
    """NMR-406: sample amount-only PATCH on a split Checking↔Savings transfer."""
    checking = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    source = _create_linked_transfer(
        client,
        headers,
        checking,
        savings,
        payee="Transfer to Ally Savings",
        amount="-40.00",
    )
    dest_id = source["linked"]["id"]
    assert source["splits"] == [{"category": "Transfer", "amount": "40.00"}]
    statement_total = Decimal("2000.00")
    assert _household_projected(client, headers, source["occurred_on"], [checking, savings]) == statement_total

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={"amount": "-55.00"},
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert _money(entry["amount"]) == Decimal("-55.00")
    assert entry["splits"] == [{"category": "Transfer", "amount": "55.00"}]
    assert entry["linked_entry_id"] == dest_id
    assert entry["linked"]["id"] == dest_id
    assert _money(entry["linked"]["amount"]) == Decimal("55.00")

    dest = _account_entry(client, headers, savings, dest_id)
    assert _money(dest["amount"]) == Decimal("55.00")
    assert dest["status"] == "planned"
    assert dest["linked_entry_id"] == source["id"]
    assert dest["splits"] == [{"category": "Transfer", "amount": "55.00"}]
    assert _household_projected(client, headers, source["occurred_on"], [checking, savings]) == statement_total


def test_patch_linked_amount_only_from_destination_resizes_source(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    source = _create_linked_transfer(
        client,
        headers,
        checking,
        savings,
        payee="Transfer to Ally Savings",
        amount="-40.00",
    )
    dest_id = source["linked"]["id"]

    patched = client.patch(
        f"/api/ledger/{dest_id}",
        headers=headers,
        json={"amount": "70.00"},
    )
    assert patched.status_code == 200, patched.text
    dest = patched.json()["entry"]
    assert _money(dest["amount"]) == Decimal("70.00")
    assert dest["splits"] == [{"category": "Transfer", "amount": "70.00"}]
    assert _money(dest["linked"]["amount"]) == Decimal("-70.00")

    source_again = _account_entry(client, headers, checking, source["id"])
    assert _money(source_again["amount"]) == Decimal("-70.00")
    assert source_again["splits"] == [{"category": "Transfer", "amount": "70.00"}]


def test_patch_linked_amount_only_rejects_multi_split_with_actionable_error(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    occurred = (business_today() + timedelta(days=14)).isoformat()
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-40.00",
            "occurred_on": occurred,
            "payee": "Transfer to Ally Savings",
            "transfer_account_id": savings,
            "splits": [
                {"category": "Transfer", "amount": "25.00"},
                {"category": "Savings", "amount": "15.00"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    source_id = created.json()["entry"]["id"]
    dest_id = created.json()["entry"]["linked"]["id"]

    patched = client.patch(
        f"/api/ledger/{source_id}",
        headers=headers,
        json={"amount": "-55.00"},
    )
    assert patched.status_code == 400, patched.text
    detail = patched.json()["detail"]
    assert "split" in detail.lower()
    assert "amount-only" in detail.lower() or "send splits" in detail.lower()

    source_again = _account_entry(client, headers, checking, source_id)
    dest_again = _account_entry(client, headers, savings, dest_id)
    assert _money(source_again["amount"]) == Decimal("-40.00")
    assert _money(dest_again["amount"]) == Decimal("40.00")
    assert source_again["splits"] == [
        {"category": "Transfer", "amount": "25.00"},
        {"category": "Savings", "amount": "15.00"},
    ]


def test_patch_linked_status_syncs_counterpart(client: TestClient, db: Engine) -> None:
    checking = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    headers = _admin_headers(client)
    source = _create_linked_transfer(
        client,
        headers,
        checking,
        savings,
        payee="Transfer to Ally Savings",
        amount="-50.00",
    )
    dest_id = source["linked"]["id"]
    statement_total = Decimal("2000.00")

    cleared = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={"status": "cleared", "transfer_account_id": savings},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["entry"]["status"] == "cleared"
    dest = _account_entry(client, headers, savings, dest_id)
    assert dest["status"] == "cleared"
    assert dest["id"] == dest_id
    assert _household_projected(client, headers, source["occurred_on"], [checking, savings]) == statement_total

    planned = client.patch(
        f"/api/ledger/{dest_id}",
        headers=headers,
        json={"status": "planned"},
    )
    assert planned.status_code == 200, planned.text
    assert planned.json()["entry"]["status"] == "planned"
    source_again = _account_entry(client, headers, checking, source["id"])
    assert source_again["status"] == "planned"
    assert _household_projected(client, headers, source["occurred_on"], [checking, savings]) == statement_total


def test_patch_linked_amount_then_retarget_rebuilds_counterpart(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_owned_account(db, "Personal Checking")
    savings = _seed_owned_account(db, "Ally Savings")
    business = _seed_owned_account(db, "Business Checking")
    headers = _admin_headers(client)
    source = _create_linked_transfer(
        client,
        headers,
        checking,
        savings,
        payee="Transfer to Ally Savings",
        amount="-50.00",
    )
    old_dest_id = source["linked"]["id"]

    patched = client.patch(
        f"/api/ledger/{source['id']}",
        headers=headers,
        json={
            "amount": "-90.00",
            "transfer_account_id": business,
            "splits": [{"category": "Transfer", "amount": "90.00"}],
        },
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert entry["linked"]["account_id"] == business
    assert entry["linked"]["id"] != old_dest_id
    assert _money(entry["linked"]["amount"]) == Decimal("90.00")
    assert entry["linked"]["payee"] == "Transfer from Personal Checking"

    savings_list = client.get("/api/ledger", headers=headers, params={"account_id": savings})
    business_list = client.get("/api/ledger", headers=headers, params={"account_id": business})
    assert savings_list.json()["entries"] == []
    dest = business_list.json()["entries"][0]
    assert dest["id"] == entry["linked"]["id"]
    assert dest["status"] == "planned"
    assert dest["linked_entry_id"] == source["id"]
    assert dest["splits"] == [{"category": "Transfer", "amount": "90.00"}]


def test_inbound_transfer_marks_has_ledger_activity_without_budget(client: TestClient, db: Engine) -> None:
    checking = _seed_owned_account(db, "Checking")
    wallet = _seed_owned_account(db, "Wallet")
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": wallet,
            "amount": "-225.00",
            "occurred_on": "2026-09-17",
            "payee": "Transfer to Checking",
            "transfer_account_id": checking,
            "splits": [{"category": "Transfer", "amount": "225.00"}],
        },
    )
    assert created.status_code == 200, created.text

    september = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": checking, "month": "2026-09"},
    )
    assert september.status_code == 200, september.text
    body = september.json()
    assert body["has_ledger_activity"] is True
    assert Decimal(str(body["month_income"])) == Decimal("225.00")
    # The August statement is cash carried in. The linked transfer is not Ready.
    assert Decimal(str(body["ready_to_assign"])) == Decimal("1000.00")
    assert all(Decimal(str(row.get("assigned", "0"))) == Decimal("0") for row in body["envelopes"])

    october = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": checking, "month": "2026-10"},
    )
    assert october.status_code == 200, october.text
    assert october.json()["has_ledger_activity"] is False
