"""NMR-263: MCP get_snapshot matches HTTP balance. MCP does not compute math."""

from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from client import NmrHttpClient
from catalog import FORBIDDEN_TOOLS, REGISTERED_TOOLS
from server import tool_definitions
from tools import get_auth_status, get_server_capabilities, get_snapshot


def _seed_account(engine: Engine) -> int:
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
        for username in ("admin", "automation"):
            user_id = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username},
            ).scalar_one()
            conn.execute(
                text(
                    """
                    INSERT INTO user_accounts (user_id, account_id)
                    VALUES (:user_id, :account_id)
                    """
                ),
                {"user_id": user_id, "account_id": account_id},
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
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -50.00, '2026-08-02', 'Wawa', 'cleared', 'manual')
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def test_get_snapshot_available_equals_http_balance(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    as_of = date(2026, 8, 15)
    http = client.get(
        f"/api/mcp/accounts/{account_id}/balance",
        headers=_agent_client(client)._headers,
        params={"as_of": as_of.isoformat()},
    )
    assert http.status_code == 200
    mcp_client = _agent_client(client)
    snap = get_snapshot(mcp_client, as_of=as_of)
    account = next(item for item in snap["accounts"] if item["id"] == account_id)
    assert Decimal(str(account["available"])) == Decimal(str(http.json()["available"]))
    assert Decimal(str(account["projected"])) == Decimal(str(http.json()["projected"]))
    assert account["statement_period_end"] == http.json()["period_end"]
    assert Decimal(str(account["statement_ending_balance"])) == Decimal(
        str(http.json()["ending_balance"])
    )
    assert Decimal(str(snap["ready_to_assign"])) == Decimal("0")
    assert snap["envelopes"] == []
    assert snap["upcoming"] == []
    assert snap["month"] == "2026-08"


def test_get_auth_status_reports_agent_session(client: TestClient, db: Engine) -> None:
    del db
    status = get_auth_status(_agent_client(client))
    assert status["authenticated"] is True
    assert status["username"] == "automation"
    assert status["mode"] == "agent"


def test_registered_tools_are_slim() -> None:
    assert len(REGISTERED_TOOLS) == 53
    assert "match_scheduled_occurrence" in REGISTERED_TOOLS
    assert "skip_scheduled_occurrence" in REGISTERED_TOOLS
    assert "unmatch_scheduled_occurrence" in REGISTERED_TOOLS
    assert "unskip_scheduled_occurrence" in REGISTERED_TOOLS
    assert "forward_runway" in REGISTERED_TOOLS
    assert "morning_snapshot" in REGISTERED_TOOLS
    assert "clear_posted" in REGISTERED_TOOLS
    assert "reconcile_statement" in REGISTERED_TOOLS
    assert "apply_rules" in REGISTERED_TOOLS
    assert "categorize_rows" in REGISTERED_TOOLS
    assert "export_month_package" in REGISTERED_TOOLS
    assert "send_package_to_accountant" in REGISTERED_TOOLS
    assert "answer_cpa_followup" in REGISTERED_TOOLS
    assert "forecast_what_if" in REGISTERED_TOOLS
    assert "privacy_status" in REGISTERED_TOOLS
    assert "bank_feed" not in REGISTERED_TOOLS
    assert "categorize" not in REGISTERED_TOOLS
    assert "apply_category_rules" not in REGISTERED_TOOLS
    assert "monthly_package" not in REGISTERED_TOOLS
    assert "ask_owner" in REGISTERED_TOOLS
    assert "apply_owner_answers" in REGISTERED_TOOLS
    assert "voice_query" in REGISTERED_TOOLS
    assert "send_feedback" in REGISTERED_TOOLS
    assert "get_auth_status" in REGISTERED_TOOLS
    assert "get_snapshot" in REGISTERED_TOOLS
    assert "get_server_capabilities" in REGISTERED_TOOLS
    assert "list_transactions" in REGISTERED_TOOLS
    caps = get_server_capabilities()
    listed = [tool.name for tool in tool_definitions()]
    assert "add_transactions" in caps["tools"]
    assert caps["tools"] == listed
    assert caps["registered"] == listed
    assert len(caps["tools"]) == len(listed)


def test_no_plaid_or_v1_balance_tools() -> None:
    forbidden = FORBIDDEN_TOOLS | {
        "calibrate_account_balance",
        "set_balance_checkpoint",
        "recalculate_account_balance",
        "sync_plaid_transactions",
        "link_plaid_account",
        "csv_import",
    }
    overlap = set(REGISTERED_TOOLS) & forbidden
    assert overlap == set()
    needles = ("plaid", "calibrate", "csv")
    for name in REGISTERED_TOOLS:
        lowered = name.lower()
        assert not any(needle in lowered for needle in needles)
    server_src = Path(__file__).resolve().parents[2] / "mcp-server" / "src" / "server.py"
    text_src = server_src.read_text()
    for name in forbidden:
        assert name not in text_src
