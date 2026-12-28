"""Proof: with the privacy gate on, nothing Louis receives contains a real value.

Fake data only. A fake NMR backend (httpx MockTransport) serves fake payees, memos,
account names/numbers, a person and an email. The test drives the real MCP server
over the MCP protocol (in-memory client session), captures everything the client
receives (instructions, tool list, every TextContent and structuredContent, error
bodies), searches it for every fake original (expects zero hits), checks that
amounts arrive as bands, that tokens in Louis's arguments reach the backend as
real values, and that the audit log has one success line per result with raw_hits 0
and no values.

A masked list is a window of issued handles. Those handles are what Louis uses
on a follow-up read. A call that needs a real ledger id runs as the owner.

Needs PARSE_PIPELINE_ROOT (a parse-langgraph-pipeline checkout with
egress.mask_outbound); skipped otherwise.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
from pathlib import Path

import httpx
import privacy_gate
import pytest
from cryptography.fernet import Fernet
from http_paths import backend_path

def _require_pipeline() -> None:
    """A missing checkout fails the proof. Skipping would hide a real egress."""
    root = os.environ.get("PARSE_PIPELINE_ROOT", "")
    if not Path(root, "pipeline", "privacy", "egress.py").is_file():
        pytest.fail("real egress missing; this proof must run, not skip")

ACCOUNT = {"id": 1, "name": "Maple Ridge Checking", "type": "checking"}
ENTRIES = [
    {"id": 501, "account_id": 1, "occurred_on": "2026-10-03", "posted_on": "2026-10-04",
     "amount": "-84.27", "payee": "POS HARBOR LANE BAKERY #4410", "memo": "cake for Jane Quill party",
     "category": "Groceries", "status": "cleared"},
    {"id": 502, "account_id": 1, "occurred_on": "2026-10-05", "posted_on": "2026-10-05",
     "amount": "-1250.00", "payee": "ZELLE TO JANE QUILL", "memo": "rent split acct 123456789012",
     "category": "Rent", "status": "cleared"},
    {"id": 503, "account_id": 1, "occurred_on": "2026-10-09", "posted_on": None,
     "amount": "2310.55", "payee": "Oakmont Fabrication LLC", "memo": "",
     "category": "Income", "status": "pending"},
]
FAKE_ORIGINALS = [
    "Maple Ridge", "HARBOR LANE", "Harbor Lane", "4410", "Jane", "JANE", "Quill", "QUILL",
    "123456789012", "Oakmont", "Fabrication", "Northwind", "4111", "louis.fake", "fake-owner@example.test",
    "cake for", "rent split",
]

patches: list[dict] = []
posted: list[dict] = []
_LEDGER_IDS = {501, 502, 503}
_ERROR_PROBE = "__error__"


def _backend(request: httpx.Request) -> httpx.Response:
    path, method = backend_path(request.url.path), request.method
    if path == "/api/agent/auth":
        return httpx.Response(
            200,
            json={"access_token": "fake-token", "token_type": "bearer", "credential_id": "env:current"},
        )
    if path == "/api/auth/me":
        body = {"id": 9, "username": "louis.fake", "email": "fake-owner@example.test"}
        if os.environ.get("NMR_SESSION_AUDIENCE", "").strip().lower() == "owner":
            body["role"] = "owner"
        return httpx.Response(200, json=body)
    if path == "/api/accounts":
        return httpx.Response(200, json={"accounts": [ACCOUNT]})
    if path == "/api/accounts/1/balance":
        return httpx.Response(200, json={"available": "1906.28", "projected": "976.28",
                                         "period_end": "2026-09-30", "ending_balance": "2001.00"})
    if path == "/api/projection":
        return httpx.Response(200, json={"upcoming": [{"payee": "Oakmont Fabrication LLC", "amount": "2310.55",
                                                       "date": "2026-11-09"}]})
    if path == "/api/envelopes":
        return httpx.Response(200, json={"account_id": 1, "ready_to_assign": "120.00",
                                         "envelopes": [{"category": "Groceries", "assigned": "400.00"}]})
    if path == "/api/ledger" and method == "GET":
        if request.url.params.get("payee") == _ERROR_PROBE:
            return httpx.Response(
                422,
                json={"detail": "payee ZELLE TO JANE QUILL is locked on account Maple Ridge Checking"},
            )
        return httpx.Response(200, json={"entries": [dict(e) for e in ENTRIES], "limit": 50, "capped": False})
    if path == "/api/ledger/502" and method == "PATCH":
        body = json.loads(request.content)
        patches.append(body)
        return httpx.Response(200, json={**ENTRIES[1], **body})
    if path == "/api/ledger/999":
        return httpx.Response(422, json={"detail": "payee ZELLE TO JANE QUILL is locked on account Maple Ridge Checking"})
    if method == "GET" and path.startswith("/api/ledger/"):
        ident = path.rsplit("/", 1)[-1]
        for entry in ENTRIES:
            if str(entry["id"]) == ident:
                return httpx.Response(200, json=dict(entry))
    if path == "/api/scheduled" and method == "POST":
        posted.append(json.loads(request.content))
        return httpx.Response(200, json={"id": 8, "active": True})
    if path == "/api/scheduled":
        return httpx.Response(200, json={"scheduled": [{"id": 7, "payee": "Northwind Card", "amount": "-95.00",
                                                        "notes": "card 4111 1111 1111 1111 autopay"}]})
    if path == "/api/category-rules":
        return httpx.Response(200, json={"rules": [{"id": 3, "match_text": "HARBOR LANE", "category": "Groceries",
                                                    "account_id": 1}]})
    if path == "/api/categories":
        return httpx.Response(200, json={"categories": [{"id": 1, "name": "Groceries"}, {"id": 2, "name": "Rent"},
                                                        {"id": 3, "name": "Income"}]})
    return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture()
def gated(tmp_path, monkeypatch):
    monkeypatch.setenv("NMR_PRIVACY_GATE", "on")
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "outside")
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    key = tmp_path / "louis.key"
    key.write_bytes(Fernet.generate_key())
    key.chmod(0o600)
    monkeypatch.setenv("PARSE_VAULT_KEY_FILE", str(key))
    monkeypatch.delenv("PARSE_VAULT_KEY", raising=False)
    monkeypatch.setenv("NMR_AGENT_USER_SECRET", "fake-secret")
    import client as client_mod
    import privacy_gate
    import server

    privacy_gate._labels.clear()
    privacy_gate._primed = False
    privacy_gate._memories.clear()
    privacy_gate._egress = None
    server = importlib.reload(server)

    def fake_client():
        http = httpx.Client(base_url="http://fake-nmr", transport=httpx.MockTransport(_backend))
        body = http.post("/api/agent/auth", json={"agent_secret": "x"}).json()
        return client_mod.NmrHttpClient(
            http=http, token=body["access_token"], credential_id=body["credential_id"]
        )

    monkeypatch.setattr(server, "_agent_client", fake_client)
    patches.clear()
    posted.clear()
    yield server
    monkeypatch.delenv("NMR_PRIVACY_GATE")
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    importlib.reload(server)


async def _session_run(server, calls):
    from mcp.shared.memory import create_connected_server_and_client_session

    seen: list[str] = []
    results = []
    async with create_connected_server_and_client_session(server.server) as session:
        init = getattr(session, "_server_info_for_test", None)
        tools = await session.list_tools()
        seen.append(tools.model_dump_json())
        for name, args in calls:
            res = await session.call_tool(name, args)
            seen.append(res.model_dump_json())
            results.append(res)
    return seen, results


_LABEL_WORDS = ("Groceries", "Rent", "Income")


def _no_raw(blob: str) -> None:
    leaked = [raw for raw in FAKE_ORIGINALS if raw in blob]
    if leaked:
        raise AssertionError("masked session still contains a real value")


def _no_labels(blob: str) -> None:
    """Real category and envelope names stay out of the masked text."""
    for word in _LABEL_WORDS:
        if word in blob:
            raise AssertionError("masked session still contains a label name")


def _partition_audit(server) -> Path:
    """Audit file in this caller's per-scope vault folder.

    Scope ids are not legacy job names. The pipeline maps them to
    scope- plus the leading sha256 hex of the id.
    """
    client = server._agent_client()
    previous = privacy_gate.bind_client(client)
    try:
        partition = privacy_gate.vault_scope()
    finally:
        privacy_gate.bind_client(previous)
    path = privacy_gate.egress().audit_path(privacy_gate.privacy_root(), partition)
    folder = path.parent.parent.name
    if ":" not in partition or not folder.startswith("scope-"):
        raise AssertionError("scope id was not stored in a scope directory")
    return path


def _issued_window(entries: list[dict]) -> dict:
    """One cloned slot on the fixed window. The length is not the ledger count.

    Fewer than 10 real rows use the short window and 10 or more use the long
    one. Real ledger ids are absent. The category is a Category-N token that
    does not contain the name. The helper does not record the slot's text.
    """
    if len(entries) not in {10, 25} or len(entries) == len(ENTRIES):
        raise AssertionError("masked page length is not the fixed window")
    ids = [row.get("id") for row in entries]
    if len(ids) != len(set(ids)) or not _LEDGER_IDS.isdisjoint(ids):
        raise AssertionError("masked page still carries ledger ids")
    if not all(isinstance(row_id, str) and row_id.isdigit() is False for row_id in ids):
        raise AssertionError("masked page is missing opaque handles")
    slot = entries[0]
    bare = {key: value for key, value in slot.items() if key != "id"}
    if any({key: value for key, value in row.items() if key != "id"} != bare for row in entries):
        raise AssertionError("masked page is not one cloned slot")
    amount = str(slot.get("amount"))
    if "." in amount or ("-" not in amount and not amount.endswith("+")):
        raise AssertionError("masked amount is not a range")
    for cents in ("84.27", "1250.00", "2310.55"):
        if cents in amount:
            raise AssertionError("masked amount still has exact cents")
    payee = str(slot.get("payee"))
    if not payee.startswith("Vendor-"):
        raise AssertionError("masked payee is not a vendor token")
    if slot.get("memo") != "masked":
        raise AssertionError("masked memo was not the placeholder")
    category = str(slot.get("category"))
    if not category.startswith("Category-") or not category.removeprefix("Category-").isdigit():
        raise AssertionError("masked category is not a Category token")
    if any(word in category for word in _LABEL_WORDS):
        raise AssertionError("category token contains a real name")
    return slot


def test_louis_sees_no_fake_original_and_audit_proves_it(gated):
    _require_pipeline()
    server = gated
    import privacy_gate

    seen_instr = server.server.instructions
    calls = [
        ("get_auth_status", {}),
        ("get_snapshot", {"as_of": "2026-10-27"}),
        ("list_transactions", {"account_id": 1}),
        ("list_scheduled", {}),
        ("list_category_rules", {}),
        ("list_categories", {}),
    ]
    seen, results = asyncio.run(_session_run(server, calls))
    page = results[2].content[0].text
    entries = json.loads(page)["entries"]
    _issued_window(entries)
    follow, fetched = asyncio.run(
        _session_run(server, [("get_transaction", {"id": row["id"]}) for row in entries])
    )
    follow_text = []
    for row, result in zip(entries, fetched):
        if result.isError:
            raise AssertionError("issued handle was not readable")
        body = result.content[0].text
        follow_text.append(body)
        if json.loads(body) != row:
            raise AssertionError("issued handle did not return its slot")
    result_text = "\n".join(item.content[0].text for item in results)
    blob = "\n".join(seen + follow + [seen_instr])
    _no_raw(blob)
    _no_labels(result_text)
    _no_labels("\n".join(follow_text))
    assert "Privacy gate (on)" in seen_instr

    audit = _partition_audit(server)
    lines = [json.loads(x) for x in audit.read_text().splitlines()]
    # Each issued handle is opened with mcp:get_transaction, which refetches
    # and writes one more audit line after the original calls.
    handle_opens = ["mcp:get_transaction"] * len(entries)
    assert [line["purpose"] for line in lines] == [f"mcp:{name}" for name, _ in calls] + handle_opens
    assert len(lines) == len(calls) + len(entries)
    assert all(line["blocked"] is False and line["raw_hits"] == 0 and line["amounts"] == "exact" for line in lines)
    log_text = audit.read_text()
    assert [raw for raw in FAKE_ORIGINALS + ["84.27", "1250.00"] if raw in log_text] == []


def test_louis_tokens_reach_backend_as_real_values(gated, monkeypatch):
    _require_pipeline()
    server = gated
    seen, results = asyncio.run(_session_run(server, [("list_transactions", {"account_id": 1})]))
    slot = _issued_window(json.loads(results[0].content[0].text)["entries"])
    seen2, _results2 = asyncio.run(_session_run(server, [
        ("upsert_scheduled", {
            "account_id": 1,
            "payee": slot["payee"],
            "amount": "-1.00",
            "memo": f"see {slot['memo']}",
            "category": "Rent",
        }),
    ]))
    # Free text is the placeholder, not a vault token, so the echo does not
    # restore the original memo. The payee token still does.
    assert posted == [{
        "account_id": 1,
        "payee": ENTRIES[0]["payee"],
        "amount": "-1.00",
        "memo": "see masked",
        "category": "Rent",
    }]
    _no_raw("\n".join(seen + seen2))

    # A masked update of a ledger id is refused and never reaches the row.
    # The owner session is the one that writes the real id.
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    _owner_seen, owner_rows = asyncio.run(_session_run(server, [("list_transactions", {"account_id": 1})]))
    by_id = {row["id"]: row for row in json.loads(owner_rows[0].content[0].text)["entries"]}
    assert set(by_id) == _LEDGER_IDS
    asyncio.run(_session_run(server, [
        ("update_transaction", {
            "id": 502,
            "payee": by_id[502]["payee"],
            "memo": f"see {by_id[501]['memo']}",
            "category": "Rent",
        }),
    ]))
    assert patches == [{
        "payee": "ZELLE TO JANE QUILL",
        "memo": "see cake for Jane Quill party",
        "category": "Rent",
    }]


def test_backend_error_body_is_masked_too(gated):
    _require_pipeline()
    server = gated
    _seen, listed = asyncio.run(_session_run(server, [("list_transactions", {"account_id": 1})]))
    _issued_window(json.loads(listed[0].content[0].text)["entries"])
    seen, results = asyncio.run(
        _session_run(server, [("list_transactions", {"account_id": 1, "payee": _ERROR_PROBE})])
    )
    assert results[0].isError
    blob = "\n".join(seen)
    body = json.loads(results[0].content[0].text)
    assert body["detail"] == "masked"
    assert "JANE" not in blob and "Maple Ridge" not in blob
    _no_raw(blob)


def test_gate_fails_closed_without_key(gated, monkeypatch):
    _require_pipeline()
    server = gated
    monkeypatch.setenv("PARSE_VAULT_KEY_FILE", "/nonexistent/louis.key")
    seen, results = asyncio.run(_session_run(server, [("list_transactions", {"account_id": 1})]))
    assert results[0].isError
    blob = "\n".join(seen)
    assert "PRIVACY_GATE_UNAVAILABLE" in blob
    _no_raw(blob)


def test_seed_fills_louis_vault_from_backend_without_audit_or_values(gated, capsys):
    _require_pipeline()
    import privacy_gate
    import seed_vault

    client = gated._agent_client()
    previous = privacy_gate.bind_client(client)
    try:
        payloads = seed_vault.collect(client, months_back=2, today=__import__("datetime").date(2026, 10, 27))
        counts = privacy_gate.seed(payloads)
    finally:
        privacy_gate.bind_client(previous)
    assert counts.get("Vendor", 0) >= 4 and counts.get("Acct", 0) >= 1 and counts.get("Person", 0) >= 1
    assert not _partition_audit(gated).exists()  # nothing left NMR, so no audit line
    out = json.dumps(counts)
    _no_raw(out)
    # first call after seeding: a backend message naming a payee and account is covered
    seen, results = asyncio.run(
        _session_run(gated, [("list_transactions", {"account_id": 1, "payee": _ERROR_PROBE})])
    )
    assert results[0].isError
    blob = "\n".join(seen)
    _no_raw(blob)
    assert json.loads(results[0].content[0].text)["detail"] == "masked"
