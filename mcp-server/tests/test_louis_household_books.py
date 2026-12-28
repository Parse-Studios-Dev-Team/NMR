"""Louis may read and categorize household accounts 11 and 12.

Account 13 and any business account stay blocked. Another role stays masked.
Fixture names and amounts are fictional. This file does not import the backend
and does not read SECRET_KEY or DATABASE_URL.
"""

from __future__ import annotations

import json
import sys

import httpx
import pytest

import local_read
import privacy_gate
import server
from client import NmrHttpClient
from http_paths import backend_path

PAYEE_SAVINGS = "Cedar Market"
PAYEE_CHECKING = "Pinetop Grocery"
PAYEE_PRIVATE = "Hidden Kiosk"
PAYEE_BUSINESS = "Fictional Workshop"
WHEN = "2030-04-08"
POSTED = "2030-04-09"
AMOUNT = "-18.40"
DENIAL = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}


LOOKALIKE = "\u0412usiness Checking"
BLAND_BUSINESS = "Side Counter Books"


def _row(
    entry_id: int,
    account_id: int,
    account_name: str,
    payee: str,
    *,
    business: bool = False,
) -> dict:
    return {
        "id": entry_id,
        "account_id": account_id,
        "account_name": account_name,
        "business": business,
        "payee": payee,
        "occurred_on": WHEN,
        "posted_on": POSTED,
        "amount": AMOUNT,
        "memo": "fixture",
    }


ROWS = {
    511: _row(511, 11, "Fictional Savings", PAYEE_SAVINGS),
    501: _row(501, 12, "Fictional Checking", PAYEE_CHECKING),
    513: _row(513, 13, "Side Counter", PAYEE_PRIVATE),
    514: _row(514, 14, "Biz Checking", "Cedar Market"),
    515: _row(515, 15, LOOKALIKE, "Pinetop Grocery"),
    516: _row(516, 16, BLAND_BUSINESS, PAYEE_BUSINESS, business=True),
    517: _row(517, 17, "Business Checking", PAYEE_BUSINESS, business=False),
    518: _row(518, 18, "Cedar Jar", "Cedar Market", business=True),
    521: _row(521, 21, BLAND_BUSINESS, PAYEE_BUSINESS, business=True),
}


class _Egress:
    """Identity mask, except envelope payloads, which the pipeline blocks."""

    class EgressBlocked(Exception):
        def __init__(self, kinds: list[str]) -> None:
            self.kinds = kinds

    def mask_outbound(self, scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, keep, cells
        if "list_envelopes" in str(purpose):
            raise self.EgressBlocked(["envelope"])
        return payload

    def restore_inbound(self, scope, payload, runs_root=None):
        del scope, runs_root
        return payload


class _Books:
    def __init__(self, profile: dict) -> None:
        self.profile = profile
        self.calls: list[tuple[str, str, str]] = []
        self.queries: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode() if request.content else ""
        path = backend_path(request.url.path)
        self.calls.append((request.method, path, body))
        self.queries.append(str(request.url.query))
        if path == "/api/auth/me":
            return httpx.Response(200, json=self.profile)
        if path == "/api/accounts" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "accounts": [
                        {"id": 11, "name": "Fictional Savings", "type": "savings", "business": False},
                        {"id": 12, "name": "Fictional Checking", "type": "checking", "business": False},
                        {"id": 13, "name": "Side Counter", "type": "checking", "business": False},
                        {"id": 14, "name": "Biz Checking", "type": "checking", "business": False},
                        {"id": 15, "name": LOOKALIKE, "type": "checking", "business": False},
                        {"id": 16, "name": BLAND_BUSINESS, "type": "checking", "business": True},
                        {"id": 17, "name": "Business Checking", "type": "checking", "business": False},
                        {"id": 18, "name": "Cedar Jar", "type": "checking", "business": True},
                        {"id": 21, "name": BLAND_BUSINESS, "type": "checking", "business": True},
                    ]
                },
            )
        if request.method == "GET" and path.startswith("/api/accounts/") and path.endswith("/transactions"):
            account_id = int(path.split("/")[3])
            entries = [row for row in ROWS.values() if row["account_id"] == account_id]
            if account_id == 12:
                base = dict(ROWS[501])
                entries = []
                for index in range(30):
                    row = dict(base)
                    row["id"] = 7000 + index
                    if index >= 25:
                        row["payee"] = f"Fixture Row {index + 1}"
                    entries.append(row)
            return httpx.Response(
                200,
                json={
                    "account_id": account_id,
                    "entries": entries,
                    "total": len(entries),
                    "limit": 50,
                    "offset": 0,
                },
            )
        if request.method == "GET" and path == "/api/ledger":
            account = request.url.params.get("account_id")
            entries = list(ROWS.values())
            if account is not None:
                entries = [row for row in entries if row["account_id"] == int(account)]
            return httpx.Response(
                200,
                json={"entries": entries, "total": len(entries), "limit": 50, "offset": 0},
            )
        if request.method == "GET" and path == "/api/envelopes":
            account_id = int(request.url.params["account_id"])
            names = {
                11: "Fictional Savings",
                12: "Fictional Checking",
                13: "Side Counter",
                14: "Biz Checking",
                15: LOOKALIKE,
                16: BLAND_BUSINESS,
                21: BLAND_BUSINESS,
            }
            return httpx.Response(
                200,
                json={
                    "account_id": account_id,
                    "month": "2030-04",
                    "account_labels": {
                        "account_name": names[account_id],
                        "account_type": "checking",
                    },
                    "envelopes": [{"name": "Groceries", "assigned": "40.00"}],
                },
            )
        if request.method == "GET" and path.startswith("/api/ledger/"):
            entry_id = int(path.rsplit("/", 1)[-1])
            row = ROWS.get(entry_id)
            if row is None:
                return httpx.Response(404, json={"detail": "Ledger entry not found"})
            return httpx.Response(200, json=dict(row))
        if request.method == "PATCH" and path.startswith("/api/ledger/"):
            entry_id = int(path.rsplit("/", 1)[-1])
            sent = json.loads(body)
            row = dict(ROWS[entry_id])
            if "category" in sent:
                row["splits"] = [{"category": sent["category"], "amount": "18.40"}]
            return httpx.Response(
                200,
                json={"entry": row, "snapshot": {"account_id": row["account_id"]}},
            )
        if request.method == "POST" and path == "/api/ledger/categorize":
            sent = json.loads(body)
            return httpx.Response(
                200,
                json={
                    "changed": len(sent["rows"]),
                    "results": [
                        {
                            "id": item["id"],
                            "category": item.get("category"),
                            "category_id": 4,
                            "ok": True,
                        }
                        for item in sent["rows"]
                    ],
                },
            )
        return httpx.Response(404, json={"detail": "missing"})


def _client(books: _Books) -> NmrHttpClient:
    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(books.handler))
    client = NmrHttpClient(http=http, token="louis-fixture-token")
    client.credential_id = "agent-louis"  # type: ignore[attr-defined]
    return client


def _arm(monkeypatch: pytest.MonkeyPatch, tmp_path, client: NmrHttpClient, household: str = "11,12") -> None:
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_LOCAL_READ", raising=False)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "outside")
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", household)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_PRIVACY_SCOPE", "louis")
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress())
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    privacy_gate.bind_client(client)
    monkeypatch.setattr(server, "_agent_client", lambda: client)


def _invoke(name: str, arguments: dict) -> tuple[str, str]:
    import anyio

    try:
        result = anyio.run(server.call_tool, name, arguments)
    except server._ToolCallError as exc:
        return "error", str(exc)
    content = result[0] if isinstance(result, tuple) else result
    return "ok", content[0].text


def _paths(books: _Books, method: str) -> list[str]:
    return [path for called, path, _body in books.calls if called == method]


@pytest.fixture(autouse=True)
def _no_backend_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    assert "app" not in sys.modules
    assert "sqlalchemy" not in sys.modules


def test_louis_reads_household_ledger_with_payee_and_full_dates(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    for account_id, payee in ((11, PAYEE_SAVINGS), (12, PAYEE_CHECKING)):
        kind, body = _invoke("read_transactions", {"account_id": account_id})
        assert kind == "ok", body
        page = json.loads(body)
        assert page["entries"][0]["payee"] == payee
        assert page["entries"][0]["occurred_on"] == WHEN
        assert page["entries"][0]["posted_on"] == POSTED
        assert "Vendor" not in body


def test_louis_reads_household_envelopes(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("list_envelopes", {"account_id": 12, "month": "2030-04"})
    assert kind == "ok", body
    page = json.loads(body)
    assert page["envelopes"][0]["name"] == "Groceries"
    assert page["account_labels"]["account_name"] == "Fictional Checking"
    assert "PRIVACY_GATE_BLOCKED" not in body


def test_louis_reads_one_household_row_and_a_household_ledger_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("get_transaction", {"id": 501})
    assert kind == "ok", body
    assert json.loads(body)["payee"] == PAYEE_CHECKING
    assert json.loads(body)["occurred_on"] == WHEN
    kind, body = _invoke("list_transactions", {"account_id": 11})
    assert kind == "ok", body
    assert json.loads(body)["entries"][0]["payee"] == PAYEE_SAVINGS
    assert WHEN in body


def test_louis_changes_a_category_on_accounts_11_and_12(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("update_transaction", {"id": 501, "category": "Groceries"})
    assert kind == "ok", body
    assert json.loads(body)["entry"]["payee"] == PAYEE_CHECKING
    assert json.loads(body)["entry"]["splits"][0]["category"] == "Groceries"
    assert any(path == "/api/ledger/501" for path in _paths(books, "PATCH"))
    kind, body = _invoke(
        "categorize_rows",
        {"rows": [{"id": 511, "category": "Groceries"}]},
    )
    assert kind == "ok", body
    assert json.loads(body)["results"][0]["category"] == "Groceries"
    assert "/api/ledger/categorize" in _paths(books, "POST")


def test_louis_category_word_business_is_not_an_account(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("update_transaction", {"id": 501, "category": "Business supplies"})
    assert kind == "ok", body
    assert any(path == "/api/ledger/501" for path in _paths(books, "PATCH"))


def test_account_13_and_business_stay_blocked_for_louis_reads(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    for name, arguments, forbidden in (
        ("read_transactions", {"account_id": 13}, "/api/accounts/13/transactions"),
        ("read_transactions", {"account_id": 21}, "/api/accounts/21/transactions"),
        ("list_envelopes", {"account_id": 13, "month": "2030-04"}, "/api/envelopes"),
        ("list_transactions", {"account_id": 13}, "/api/ledger"),
        ("list_transactions", {}, "/api/ledger"),
    ):
        kind, body = _invoke(name, arguments)
        assert kind == "error", body
        assert json.loads(body) == DENIAL
        assert PAYEE_PRIVATE not in body
        assert PAYEE_BUSINESS not in body
        assert forbidden not in _paths(books, "GET")
    kind, body = _invoke("get_transaction", {"id": 513})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert PAYEE_PRIVATE not in body
    kind, body = _invoke("get_transaction", {"id": 521})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert PAYEE_BUSINESS not in body


def test_account_13_and_business_stay_blocked_for_louis_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    for entry_id, payee in ((513, PAYEE_PRIVATE), (521, PAYEE_BUSINESS)):
        kind, body = _invoke("update_transaction", {"id": entry_id, "category": "Groceries"})
        assert kind == "error", body
        assert json.loads(body) == DENIAL
        assert payee not in body
        kind, body = _invoke("categorize_rows", {"rows": [{"id": entry_id, "category": "Groceries"}]})
        assert kind == "error", body
        assert json.loads(body) == DENIAL
        assert payee not in body
    assert _paths(books, "PATCH") == []
    assert "/api/ledger/categorize" not in _paths(books, "POST")


def test_account_13_stays_blocked_even_when_allowlisted(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books), household="11,12,13")
    kind, body = _invoke("read_transactions", {"account_id": 13})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert PAYEE_PRIVATE not in body
    assert "/api/accounts/13/transactions" not in _paths(books, "GET")
    kind, body = _invoke("update_transaction", {"id": 513, "category": "Groceries"})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert PAYEE_PRIVATE not in body
    assert _paths(books, "PATCH") == []


def test_business_flag_blocks_a_bland_name_and_lookalikes_stay_open(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books), household="11,12,14,15,16,17,18,21")
    kind, body = _invoke("read_transactions", {"account_id": 14})
    assert kind == "ok", body
    assert "Biz Checking" in body
    assert json.loads(body)["entries"][0]["payee"] == "Cedar Market"
    kind, body = _invoke("read_transactions", {"account_id": 17})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert "Business Checking" not in body
    assert PAYEE_BUSINESS not in body
    assert "/api/accounts/17/transactions" not in _paths(books, "GET")
    kind, body = _invoke("update_transaction", {"id": 517, "category": "Groceries"})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert "/api/ledger/517" not in _paths(books, "PATCH")
    kind, body = _invoke("read_transactions", {"account_id": 18})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert "/api/accounts/18/transactions" not in _paths(books, "GET")
    kind, body = _invoke("read_transactions", {"account_id": 15})
    assert kind == "ok", body
    page = json.loads(body)
    assert page["entries"][0]["account_name"] == LOOKALIKE
    assert page["entries"][0]["payee"] == "Pinetop Grocery"
    kind, body = _invoke("update_transaction", {"id": 514, "category": "Groceries"})
    assert kind == "ok", body
    assert any(path == "/api/ledger/514" for path in _paths(books, "PATCH"))
    for account_id, entry_id in ((16, 516), (21, 521)):
        kind, body = _invoke("read_transactions", {"account_id": account_id})
        assert kind == "error", body
        assert json.loads(body) == DENIAL
        assert PAYEE_BUSINESS not in body
        assert f"/api/accounts/{account_id}/transactions" not in _paths(books, "GET")
        kind, body = _invoke("update_transaction", {"id": entry_id, "category": "Groceries"})
        assert kind == "error", body
        assert json.loads(body) == DENIAL
        assert PAYEE_BUSINESS not in body
    assert "/api/ledger/516" not in _paths(books, "PATCH")
    assert "/api/ledger/521" not in _paths(books, "PATCH")


def test_louis_split_update_does_not_reach_the_api(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke(
        "update_transaction",
        {"id": 501, "splits": [{"category": "Groceries", "amount": "18.40"}]},
    )
    assert kind == "error", body
    assert json.loads(body)["status"] == 404
    assert json.loads(body)["code"] == "ACCESS_DENIED"
    assert _paths(books, "PATCH") == []
    kind, body = _invoke(
        "update_transaction",
        {"id": 501, "category": "Groceries", "splits": [{"category": "Groceries", "amount": "18.40"}]},
    )
    assert kind == "error", body
    assert json.loads(body)["status"] == 404
    assert _paths(books, "PATCH") == []


def test_louis_reads_respect_the_page_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("read_transactions", {"account_id": 12, "limit": 100, "offset": 40})
    assert kind == "ok", body
    page = json.loads(body)
    assert len(page["entries"]) == 25
    assert page["entries"][0]["payee"] == PAYEE_CHECKING
    assert "Fixture Row 26" not in body
    assert any("limit=25" in query and "offset=0" in query for query in books.queries)


def test_unicode_digits_in_the_allow_list_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books), household="11,\u00b2")
    assert local_read.household_account_ids() == frozenset()
    kind, body = _invoke("read_transactions", {"account_id": 12})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert "/api/accounts/12/transactions" not in _paths(books, "GET")
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", "\u0661\u0661")
    assert local_read.household_account_ids() == frozenset()


def test_empty_household_list_denies_louis(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books), household="")
    kind, body = _invoke("read_transactions", {"account_id": 12})
    assert kind == "error", body
    assert json.loads(body) == DENIAL
    assert "/api/accounts/12/transactions" not in _paths(books, "GET")
    kind, body = _invoke("categorize_rows", {"rows": [{"id": 501, "category": "Groceries"}]})
    assert kind == "error", body
    assert "/api/ledger/categorize" not in _paths(books, "POST")


def test_other_roles_stay_masked_on_the_household_accounts(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 8, "username": "ada", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("read_transactions", {"account_id": 12})
    assert kind == "ok", body
    assert PAYEE_CHECKING not in body
    assert WHEN not in body
    assert "2030-04" in body
    kind, body = _invoke("list_envelopes", {"account_id": 12, "month": "2030-04"})
    assert kind == "error", body
    assert json.loads(body)["code"] == "PRIVACY_GATE_BLOCKED"
    kind, body = _invoke("update_transaction", {"id": 501, "category": "Groceries"})
    assert kind == "error", body
    parsed = json.loads(body)
    assert parsed["status"] == 404
    assert parsed["code"] == "ACCESS_DENIED"
    assert _paths(books, "PATCH") == []
    kind, body = _invoke("categorize_rows", {"rows": [{"id": 501, "category": "Groceries"}]})
    assert kind == "error", body
    assert json.loads(body)["status"] == 404
    assert "/api/ledger/categorize" not in _paths(books, "POST")


def test_staff_audience_and_automation_louis_stay_masked(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "staff")
    kind, body = _invoke("read_transactions", {"account_id": 12})
    assert kind == "ok", body
    assert PAYEE_CHECKING not in body
    assert WHEN not in body
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": True})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("update_transaction", {"id": 501, "category": "Groceries"})
    assert kind == "error", body
    assert json.loads(body)["status"] == 404
    assert _paths(books, "PATCH") == []


def test_louis_payee_edit_stays_denied(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    books = _Books({"id": 15, "username": "louis", "role": "editor", "is_automation": False})
    _arm(monkeypatch, tmp_path, _client(books))
    kind, body = _invoke("update_transaction", {"id": 501, "payee": "Other Shop"})
    assert kind == "error", body
    assert json.loads(body)["status"] == 404
    assert _paths(books, "PATCH") == []
