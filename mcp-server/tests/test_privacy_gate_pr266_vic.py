"""NMR-540 PR 266 re-test. Vic's probes at 9222afd. Fake values only.

A masked serialize_entry page must not carry real ledger, account, scheduled,
debt, or import identifiers, including nested linked and split ids. A non-owner
get or update accepts only a bool-excluded int that this caller was issued.
Strings, floats, and guessed handles never reach /api/ledger.
"""

from __future__ import annotations

import json
import re
from typing import Any

import anyio
import httpx
import pytest

from client import NmrHttpClient
from http_paths import backend_path
from test_privacy_gate_partition_nmr539 import _PartitionEgress, _server, _text

_PAYEE = "QZXFAKEPAYEE"
_MEMO = "QZXFAKEMEMO"
_CATEGORY = "QZXFAKECATEGORY"
_DEBT = "QZXFAKEDEBT"
_LINKED_PAYEE = "QZXFAKELINKED"
_ACCOUNT_NAME = "Joint Checking"
_IMPORT_KEY = "imp-501"
_HANDLE_LOW = 2**30


def _sealed(value: object) -> bool:
    import privacy_gate

    return privacy_gate.looks_like_sealed_handle(value)
_TEXT_NEEDLES = (
    _PAYEE,
    _MEMO,
    _CATEGORY,
    _DEBT,
    _LINKED_PAYEE,
    _ACCOUNT_NAME,
    _IMPORT_KEY,
)
_ID_TOKENS = ("501", "777", "42")


def _absent(blob: str, needle: str) -> None:
    """Fail without echoing the masked payload."""
    if needle in blob:
        raise AssertionError("masked result still contains a real value")


_OPAQUE_HANDLE = re.compile(r"[A-Za-z0-9_-]{100}")


def _absent_id(blob: str, number: str) -> None:
    """A real id token. Digits inside an opaque handle are not that token."""
    if _OPAQUE_HANDLE.fullmatch(number):
        if number in blob:
            raise AssertionError("masked result still contains a real id")
        return
    visible = _OPAQUE_HANDLE.sub(" ", blob)
    if re.search(rf"(?<!\d){re.escape(number)}(?!\d)", visible):
        raise AssertionError("masked result still contains a real id")


def _row() -> dict[str, Any]:
    """One backend serialize_entry. Ids and names are the Vic probes."""
    return {
        "id": 501,
        "account_id": 6,
        "amount": "-84.27",
        "occurred_on": "2026-03-04",
        "posted_on": "2026-03-05",
        "payee": _PAYEE,
        "memo": _MEMO,
        "status": "cleared",
        "source": "manual",
        "import_key": _IMPORT_KEY,
        "processing": False,
        "splits": [{"id": 42, "category": _CATEGORY, "amount": "12.50"}],
        "suggestion": None,
        "linked_entry_id": 777,
        "scheduled_id": 9,
        "debt_id": 3,
        "debt_name": _DEBT,
        "debt_applied_amount": "4.00",
        "linked": {
            "id": 777,
            "account_id": 8,
            "account_name": _ACCOUNT_NAME,
            "payee": _LINKED_PAYEE,
            "amount": "-40.00",
        },
        "stale": False,
    }


def _page() -> dict[str, Any]:
    return {
        "account_id": 6,
        "entries": [_row()],
        "total": 1,
        "limit": 50,
        "offset": 0,
        "has_more": False,
    }


class _Hits:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.scheduled_items: list[dict[str, Any]] | None = None

    def add(self, request: httpx.Request) -> None:
        self.calls.append((request.method, backend_path(request.url.path)))

    def ledger(self) -> list[tuple[str, str]]:
        return [item for item in self.calls if item[1].startswith("/api/ledger")]

    def scheduled(self) -> list[tuple[str, str]]:
        return [item for item in self.calls if item[1].startswith("/api/scheduled")]

    def budget_apply(self) -> list[tuple[str, str]]:
        return [item for item in self.calls if item[1] == "/api/budget-guard/apply"]

    def clear(self) -> None:
        self.calls.clear()


def _template() -> dict[str, Any]:
    return {
        "id": 501,
        "account_id": 6,
        "payee": _PAYEE,
        "amount": "-12.00",
        "ledgerId": 640,
        "accountId": 641,
        "scheduledIds": [642],
    }


def _backend(hits: _Hits, request: httpx.Request, *, role: str, user: str = "suite") -> httpx.Response:
    hits.add(request)
    path = backend_path(request.url.path)
    method = request.method
    if path == "/api/auth/me":
        return httpx.Response(200, json={"id": user, "username": user, "role": role})
    if path == "/api/accounts":
        return httpx.Response(200, json={"accounts": [{"id": 6, "name": "Ops"}]})
    if path == "/api/categories":
        return httpx.Response(200, json={"categories": []})
    if path == "/api/accounts/6/transactions":
        return httpx.Response(200, json=_page())
    if path.startswith("/api/ledger/"):
        return httpx.Response(200, json=_row())
    if path == "/api/scheduled" and method == "GET":
        items = [_template()] if hits.scheduled_items is None else hits.scheduled_items
        return httpx.Response(200, json={"scheduled": items})
    if path == "/api/scheduled" and method == "POST":
        return httpx.Response(200, json={"id": 88, "payee": "Created", "amount": "-1.00"})
    if path == "/api/scheduled/501" and method == "PATCH":
        return httpx.Response(200, json={"id": 501, "payee": _PAYEE, "amount": "-1.00"})
    if path == "/api/scheduled/501/future" and method == "DELETE":
        return httpx.Response(200, json={"id": 501, "active": False})
    if path == "/api/budget-guard/rebalance" and method == "POST":
        return httpx.Response(200, json={"proposal_id": 77, "month": "2026-03"})
    if path == "/api/budget-guard/apply" and method == "POST":
        return httpx.Response(200, json={"proposal_id": 77, "applied": True})
    return httpx.Response(404, json={"detail": "missing"})


def _client(hits: _Hits, *, role: str, user: str = "suite", secret: str = "agent-a") -> NmrHttpClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return _backend(hits, request, role=role, user=user)

    http = httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(handler))
    client = NmrHttpClient(http=http, token="suite-token")
    client.secret_id = secret  # type: ignore[attr-defined]
    client.credential_id = secret  # type: ignore[attr-defined]
    return client


def _loaded(monkeypatch: pytest.MonkeyPatch, tmp_path, *, role: str = "editor"):
    loaded, privacy_gate = _server(monkeypatch, tmp_path, _PartitionEgress())
    hits = _Hits()
    monkeypatch.setattr(loaded, "_agent_client", lambda: _client(hits, role=role))
    return loaded, privacy_gate, hits


def _invoke(loaded, name: str, arguments: dict) -> tuple[str, str]:
    try:
        result = anyio.run(loaded.call_tool, name, arguments)
    except loaded._ToolCallError as exc:
        return "error", str(exc)
    return "ok", _text(result)


def _no_real_identifiers(value: Any, key: str | None = None) -> None:
    """A handle may occupy id. Every other identifier is gone."""
    if isinstance(value, dict):
        for name, item in value.items():
            _no_real_identifiers(item, str(name))
        return
    if isinstance(value, list):
        for item in value:
            _no_real_identifiers(item, key)
        return
    if key is None:
        return
    identifier = (
        key == "id"
        or key == "import_key"
        or key.endswith("_id")
        or key.endswith("_ids")
        or key.endswith("Id")
        or key.endswith("Ids")
    )
    if not identifier:
        return
    if key == "id" and _sealed(value):
        return
    raise AssertionError("masked result still contains a real identifier")


@pytest.fixture(autouse=True)
def _restore(monkeypatch: pytest.MonkeyPatch):
    yield
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_SCOPE", raising=False)
    import importlib

    import privacy_gate
    import server

    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    importlib.reload(server)


def test_masked_serialize_entry_drops_nested_identifiers(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N1: a cloned slot keeps no real ledger, account, debt, scheduled, or import id."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    kind, body = _invoke(loaded, "read_transactions", {"account_id": 6})
    assert kind == "ok", body
    parsed = json.loads(body)
    entries = parsed["entries"]
    assert entries
    for needle in _TEXT_NEEDLES:
        _absent(body, needle)
    for number in _ID_TOKENS:
        _absent_id(body, number)
    for row in entries:
        _no_real_identifiers(row)
        assert type(row["id"]) is str
        assert _sealed(row["id"])
        splits = row.get("splits")
        assert not isinstance(splits, list)
    _no_real_identifiers(parsed)
    assert not any(path.startswith("/api/ledger/") for _method, path in hits.calls)


def test_non_int_ids_do_not_reach_the_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N2: string, float, and bool ids are refused before any /api/ledger call."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    probes = (501, "501", 501.0, True, False)
    tools = (
        "get_transaction",
        "update_transaction",
        "delete_transaction",
    )
    for entry_id in probes:
        for name in tools:
            hits.clear()
            arguments: dict[str, Any] = {"id": entry_id}
            if name == "delete_transaction":
                arguments["confirm"] = True
            if name == "update_transaction":
                arguments["memo"] = "note"
            kind, body = _invoke(loaded, name, arguments)
            assert kind == "error", body
            assert hits.ledger() == []
            _absent(body, _PAYEE)
            _absent_id(body, "501")
            parsed = json.loads(body)
            if name == "delete_transaction":
                assert parsed == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
            else:
                assert parsed["status"] == 404
                assert parsed["code"] == "ACCESS_DENIED"


def test_string_linked_id_does_not_reach_the_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """N2: after a page that contained linked.id 777, the string does not fetch it."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    kind, body = _invoke(loaded, "read_transactions", {"account_id": 6})
    assert kind == "ok", body
    _absent_id(body, "777")
    for name in ("get_transaction", "update_transaction"):
        hits.clear()
        arguments: dict[str, Any] = {"id": "777"}
        if name == "update_transaction":
            arguments["memo"] = "note"
        kind, follow = _invoke(loaded, name, arguments)
        assert kind == "error", follow
        assert hits.ledger() == []
        _absent(follow, _PAYEE)
        _absent(follow, _LINKED_PAYEE)
        _absent_id(follow, "777")


def test_guessed_handle_is_not_found(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """An in-range handle this caller was never issued is a 404 with no ledger hit."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    kind, body = _invoke(loaded, "read_transactions", {"account_id": 6})
    assert kind == "ok", body
    issued = {row["id"] for row in json.loads(body)["entries"]}
    guess = _HANDLE_LOW + 17
    while guess in issued:
        guess += 1
    for name in ("get_transaction", "update_transaction"):
        hits.clear()
        arguments: dict[str, Any] = {"id": guess}
        if name == "update_transaction":
            arguments["memo"] = "note"
        kind, follow = _invoke(loaded, name, arguments)
        assert kind == "error", follow
        assert hits.ledger() == []
        parsed = json.loads(follow)
        assert parsed["status"] == 404
        _absent(follow, _PAYEE)


def test_owner_keeps_real_transaction_ids(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """The owner session still reads and writes the ledger id."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path, role="owner")
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    hits.clear()
    kind, body = _invoke(loaded, "get_transaction", {"id": 501})
    assert kind == "ok", body
    assert ("GET", "/api/ledger/501") in hits.ledger()
    parsed = json.loads(body)
    assert parsed["id"] == 501
    assert parsed["payee"] == _PAYEE
    hits.clear()
    kind, body = _invoke(loaded, "update_transaction", {"id": 501, "memo": "note"})
    assert kind == "ok", body
    assert ("PATCH", "/api/ledger/501") in hits.ledger()
    assert json.loads(body)["id"] == 501


def _refused(parsed: dict[str, Any]) -> None:
    assert parsed["status"] == 404
    assert parsed["code"] == "ACCESS_DENIED"


_SCHEDULED_APP_DETAIL = "Use the NMR app to stop or edit a scheduled item."


def _scheduled_app_refusal(body: str) -> None:
    """One closed body. No id, name, or count."""
    parsed = json.loads(body)
    assert parsed == {
        "status": 403,
        "code": "ACCESS_DENIED",
        "detail": _SCHEDULED_APP_DETAIL,
    }
    assert set(parsed) == {"status", "code", "detail"}
    assert not any(character.isdigit() for character in parsed["detail"])


def test_scheduled_ids_require_this_callers_scheduled_handle(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A guessed id, another caller's handle, and this caller's handle do not write.

    Stop and edit are refused before /api/scheduled. A create with no id still posts.
    """
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    kind, body = _invoke(loaded, "list_scheduled", {})
    assert kind == "ok", body
    _absent(body, _PAYEE)
    for number in ("501", "640", "641", "642"):
        _absent_id(body, number)
    parsed = json.loads(body)
    _no_real_identifiers(parsed)
    slots = parsed["scheduled"]
    assert slots
    handle = slots[0]["id"]
    assert all(
        type(row["id"]) is str and _sealed(row["id"]) for row in slots
    )

    ledger_kind, ledger_body = _invoke(loaded, "read_transactions", {"account_id": 6})
    assert ledger_kind == "ok", ledger_body
    ledger_handle = json.loads(ledger_body)["entries"][0]["id"]
    other = _client(hits, role="editor", user="other", secret="agent-b")
    other_box = {"client": other}

    def use_other():
        return other_box["client"]

    probes = (
        501,
        0,
        -1,
        _HANDLE_LOW + 19,
        ledger_handle,
    )
    stop_seen: list[str] = []
    edit_seen: list[str] = []
    for entry_id in probes:
        for name, arguments in (
            ("stop_scheduled", {"id": entry_id, "confirm": True}),
            ("upsert_scheduled", {"id": entry_id, "amount": "-1.00"}),
        ):
            hits.clear()
            kind, follow = _invoke(loaded, name, arguments)
            assert kind == "error", follow
            assert hits.scheduled() == []
            _scheduled_app_refusal(follow)
            _absent(follow, _PAYEE)
            if name == "stop_scheduled":
                stop_seen.append(follow)
            else:
                edit_seen.append(follow)
    assert len(set(stop_seen)) == 1
    assert len(set(edit_seen)) == 1
    assert stop_seen[0] == edit_seen[0]

    hits.clear()
    monkeypatch.setattr(loaded, "_agent_client", use_other)
    kind, follow = _invoke(loaded, "stop_scheduled", {"id": handle, "confirm": True})
    assert kind == "error", follow
    assert hits.scheduled() == []
    assert follow == stop_seen[0]
    kind, follow = _invoke(loaded, "upsert_scheduled", {"id": handle, "amount": "-1.00"})
    assert kind == "error", follow
    assert hits.scheduled() == []
    assert follow == edit_seen[0]

    monkeypatch.setattr(loaded, "_agent_client", lambda: _client(hits, role="editor"))
    hits.clear()
    kind, follow = _invoke(loaded, "get_transaction", {"id": handle})
    assert kind == "error", follow
    assert hits.ledger() == []
    _refused(json.loads(follow))

    hits.clear()
    kind, follow = _invoke(loaded, "stop_scheduled", {"id": handle, "confirm": True})
    assert kind == "error", follow
    assert hits.scheduled() == []
    assert follow == stop_seen[0]
    _absent(follow, _PAYEE)
    _absent_id(follow, "501")
    _absent_id(follow, str(handle))

    hits.clear()
    kind, follow = _invoke(loaded, "upsert_scheduled", {"id": handle, "amount": "-1.00"})
    assert kind == "error", follow
    assert hits.scheduled() == []
    assert follow == edit_seen[0]
    _absent(follow, _PAYEE)
    _absent_id(follow, "501")
    _absent_id(follow, str(handle))

    hits.clear()
    kind, follow = _invoke(loaded, "upsert_scheduled", {"account_id": 6, "payee": "Shop", "amount": "-1.00"})
    assert kind == "ok", follow
    assert ("POST", "/api/scheduled") in hits.scheduled()
    _absent_id(follow, "88")

    hits.clear()
    kind, follow = _invoke(
        loaded,
        "upsert_scheduled",
        {"account_id": 6, "payee": "Shop", "amount": "-1.00", "debt_id": 3},
    )
    assert kind == "error", follow
    assert hits.scheduled() == []
    _refused(json.loads(follow))


def test_proposal_id_requires_an_issued_handle(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """A guessed proposal id does not reach apply. An issued handle is a write and is refused."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    kind, body = _invoke(loaded, "budget_guard_rebalance", {"account_id": 6, "month": "2026-03"})
    assert kind == "ok", body
    _absent_id(body, "77")
    proposal = json.loads(body)["proposal_id"]
    assert type(proposal) is str
    assert _sealed(proposal)
    hits.clear()
    kind, follow = _invoke(loaded, "budget_guard_rebalance", {"proposal_id": 77})
    assert kind == "error", follow
    assert hits.budget_apply() == []
    _refused(json.loads(follow))
    hits.clear()
    kind, follow = _invoke(loaded, "budget_guard_rebalance", {"proposal_id": proposal})
    assert kind == "error", follow
    assert hits.budget_apply() == []
    _refused(json.loads(follow))
    assert "77" not in follow


def test_owner_scheduled_id_stays_real(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """The owner session still stops and edits the real scheduled id."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path, role="owner")
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    hits.clear()
    kind, body = _invoke(loaded, "stop_scheduled", {"id": 501, "confirm": True})
    assert kind == "ok", body
    assert ("DELETE", "/api/scheduled/501/future") in hits.scheduled()
    assert json.loads(body)["id"] == 501
    hits.clear()
    kind, body = _invoke(loaded, "upsert_scheduled", {"id": 501, "amount": "-1.00"})
    assert kind == "ok", body
    assert ("PATCH", "/api/scheduled/501") in hits.scheduled()
    parsed = json.loads(body)
    assert parsed["id"] == 501
    assert parsed["payee"] == _PAYEE


def _scheduled_handle(body: str) -> str:
    handle = json.loads(body)["scheduled"][0]["id"]
    assert type(handle) is str
    assert _sealed(handle)
    return handle


def test_masked_stop_scheduled_refuses_and_names_the_nmr_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """R3N1: a masked stop is one refusal and does not call DELETE."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    kind, listed = _invoke(loaded, "list_scheduled", {})
    assert kind == "ok", listed
    handle = _scheduled_handle(listed)
    seen: list[str] = []
    for arguments in (
        {"id": handle, "confirm": True},
        {"id": handle},
        {"id": 501, "confirm": True},
        {"confirm": True},
        {},
    ):
        hits.clear()
        kind, follow = _invoke(loaded, "stop_scheduled", arguments)
        assert kind == "error", follow
        assert hits.scheduled() == []
        _scheduled_app_refusal(follow)
        _absent(follow, _PAYEE)
        _absent_id(follow, "501")
        _absent_id(follow, str(handle))
        seen.append(follow)
    assert len(set(seen)) == 1


def test_masked_upsert_with_id_or_handle_refuses_and_create_still_posts(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """R3N1: an id or a handle is refused. Omitting id still creates."""
    loaded, _privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    kind, listed = _invoke(loaded, "list_scheduled", {})
    assert kind == "ok", listed
    handle = _scheduled_handle(listed)
    seen: list[str] = []
    for arguments in (
        {"id": handle, "amount": "-1.00"},
        {"id": 501, "amount": "-1.00", "payee": _PAYEE},
        {"id": "501", "amount": "-1.00"},
    ):
        hits.clear()
        kind, follow = _invoke(loaded, "upsert_scheduled", arguments)
        assert kind == "error", follow
        assert hits.scheduled() == []
        _scheduled_app_refusal(follow)
        _absent(follow, _PAYEE)
        _absent_id(follow, "501")
        _absent_id(follow, str(handle))
        seen.append(follow)
    assert len(set(seen)) == 1
    hits.clear()
    kind, follow = _invoke(
        loaded,
        "upsert_scheduled",
        {"account_id": 6, "payee": "Shop", "amount": "-1.00"},
    )
    assert kind == "ok", follow
    assert ("POST", "/api/scheduled") in hits.scheduled()
    assert [item for item in hits.scheduled() if item[0] != "POST"] == []
    _absent_id(follow, "88")
    _absent(follow, _PAYEE)


def test_masked_scheduled_refusal_matches_for_empty_and_nonempty_lists(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Stop and edit refusals are the same when the scheduled list is empty."""
    loaded, privacy_gate, hits = _loaded(monkeypatch, tmp_path)

    def refusals() -> tuple[str, str, str]:
        kind, listed = _invoke(loaded, "list_scheduled", {})
        assert kind == "ok", listed
        handle = _scheduled_handle(listed)
        hits.clear()
        stop_kind, stop_body = _invoke(
            loaded, "stop_scheduled", {"id": handle, "confirm": True}
        )
        edit_kind, edit_body = _invoke(
            loaded, "upsert_scheduled", {"id": handle, "amount": "-1.00"}
        )
        assert stop_kind == "error", stop_body
        assert edit_kind == "error", edit_body
        assert hits.scheduled() == []
        return listed, stop_body, edit_body

    hits.scheduled_items = []
    empty_list, empty_stop, empty_edit = refusals()
    privacy_gate._memories.clear()
    hits.clear()
    hits.scheduled_items = [_template()]
    full_list, full_stop, full_edit = refusals()
    assert empty_list != full_list
    assert "-0-10" in empty_list
    assert "-10-50" in full_list
    assert empty_stop == full_stop
    assert empty_edit == full_edit
    assert empty_stop == empty_edit
    _scheduled_app_refusal(empty_stop)
    _scheduled_app_refusal(full_edit)
    _absent(full_stop, _PAYEE)
    _absent(full_edit, _PAYEE)
    for number in ("501", "640", "641", "642", "88"):
        _absent_id(empty_stop, number)
        _absent_id(full_stop, number)
        _absent_id(empty_edit, number)
        _absent_id(full_edit, number)
    hits.clear()
    kind, bare = _invoke(loaded, "stop_scheduled", {"id": 501, "confirm": True})
    assert kind == "error", bare
    assert hits.scheduled() == []
    assert bare == empty_stop


# Large ids that are not handles. 1073741832 is 2**30 + 8, inside the handle span.
_CATEGORY_ROW_ID = 3000000001
_HUGE_ID = 4111111111111111
_LINKED_ROW_ID = 1073741832


def _mask(loaded, privacy_gate, client, payload: dict[str, Any]) -> str:
    privacy_gate.bind_client(client)
    try:
        result = loaded._tool_call_result("list_categories", payload)
    finally:
        privacy_gate.bind_client(None)
    return _text(result)


def test_second_pass_drops_unissued_ids_of_any_size(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """R4N1: 3000000001, 4111111111111111, and linked.id 1073741832 are not handles.

    A second mask keeps an id only when this caller was issued that handle.
    The linked id must not be copied onto the cloned rows.
    """
    loaded, privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    client = _client(hits, role="editor")
    monkeypatch.setattr(loaded, "_agent_client", lambda: client)
    kind, page = _invoke(loaded, "read_transactions", {"account_id": 6})
    assert kind == "ok", page
    issued = json.loads(page)["entries"][0]["id"]
    body = _mask(
        loaded,
        privacy_gate,
        client,
        {
            "entries": [
                {
                    "id": 4,
                    "payee": "Shop",
                    "amount": "-4.00",
                    "linked": {"id": _LINKED_ROW_ID, "payee": "Shop"},
                }
            ],
            "categories": [{"id": _CATEGORY_ROW_ID, "name": "Groceries"}],
            "Id": _HUGE_ID,
            "ID": _CATEGORY_ROW_ID,
            "shown": {"id": issued, "Id": issued, "ID": issued},
        },
    )
    for number in (str(_CATEGORY_ROW_ID), str(_HUGE_ID), str(_LINKED_ROW_ID)):
        _absent_id(body, number)
    parsed = json.loads(body)
    assert parsed["shown"] == {"id": issued, "Id": issued, "ID": issued}
    slots = parsed["entries"]
    assert len(slots) >= 10
    for slot in slots:
        linked = slot.get("linked")
        if isinstance(linked, dict):
            assert linked.get("id") != _LINKED_ROW_ID
            assert "id" not in linked


def test_second_pass_drops_a_handle_issued_to_another_caller(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """R4N1: another caller's handle is not this caller's id, whatever its size."""
    loaded, privacy_gate, hits = _loaded(monkeypatch, tmp_path)
    owner_of_handle = _client(hits, role="editor", user="suite", secret="agent-a")
    monkeypatch.setattr(loaded, "_agent_client", lambda: owner_of_handle)
    kind, page = _invoke(loaded, "read_transactions", {"account_id": 6})
    assert kind == "ok", page
    issued = json.loads(page)["entries"][0]["id"]
    assert _sealed(issued)
    other = _client(hits, role="editor", user="other", secret="agent-b")
    foreign = _mask(loaded, privacy_gate, other, {"id": issued, "linked": {"id": issued}})
    _absent_id(foreign, str(issued))
    kept = _mask(loaded, privacy_gate, owner_of_handle, {"id": issued})
    assert json.loads(kept)["id"] == issued
