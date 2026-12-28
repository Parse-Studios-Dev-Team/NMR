"""NMR-538: masked paging must not reveal an exact total.

Vic's F1 probe at cb3e4d0 binary-searched a hidden total of 237. Fake rows only.
The owner session still receives exact offset, limit, has_more, and total.
"""

from __future__ import annotations

import importlib
import json

import anyio
import jsonschema
import pytest
from catalog import TOOL_CATALOG
import handle_seal

_HIDDEN_TOTAL = 237
_PROBE_OFFSETS = (256, 128, 192, 224, 240, 232, 236, 238, 237)


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _FakeEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload

    @staticmethod
    def restore_inbound(scope, arguments, runs_root=None):
        del scope, runs_root
        return arguments


def _text(content) -> str:
    block = content[0] if isinstance(content, list) else content[0][0]
    return block.text


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path, *, audience: str | None = None, keep_unmask: bool = False):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    if audience is None:
        monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    else:
        monkeypatch.setenv("NMR_SESSION_AUDIENCE", audience)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _FakeEgress)
    if not keep_unmask:
        monkeypatch.setattr(privacy_gate, "unmask_arguments", lambda arguments: arguments)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)

    class _Suite:
        token = "suite-token"
        credential_id = "suite-token"

        def me(self) -> dict:
            role = "owner" if audience == "owner" else "editor"
            return {"id": "suite", "username": "suite", "role": role}

    privacy_gate.bind_client(_Suite())
    return importlib.reload(server)


@pytest.fixture(autouse=True)
def _restore(monkeypatch: pytest.MonkeyPatch):
    yield
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    import privacy_gate
    import server

    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    importlib.reload(server)


def _rows(total: int) -> list[dict]:
    return [
        {"id": (index * 17 + 3) % 9973, "payee": "Shop", "amount": "-1.00"}
        for index in range(total)
    ]


def _install_ledger(monkeypatch: pytest.MonkeyPatch, loaded, total: int) -> list[tuple[int, int]]:
    rows = _rows(total)
    queries: list[tuple[int, int]] = []

    def read_transactions(_client, params):
        offset = int(params.get("offset") or 0)
        limit = int(params.get("limit") or 100)
        queries.append((offset, limit))
        page = rows[offset:offset + limit] if offset < total else []
        return {
            "account_id": 1,
            "entries": page,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + limit < total,
            "page_size": limit,
        }

    monkeypatch.setattr(loaded, "read_transactions", read_transactions)

    class _Client:
        token = "suite-token"
        credential_id = "suite-token"

        def me(self) -> dict:
            return {"id": "suite", "username": "suite", "role": "editor"}

        def get_transaction(self, entry_id: int) -> dict:
            for row in rows:
                if row.get("id") == entry_id:
                    return dict(row)
            return {"status": 404, "code": "ACCESS_DENIED", "detail": "Access denied"}

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Client())
    return queries


def _page(loaded, **params) -> dict:
    result = anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1, **params})
    return json.loads(_text(result))


def _assert_no_paging_metadata(page: dict) -> None:
    assert "has_more" not in page
    assert "limit" not in page
    assert "offset" not in page
    assert "page_size" not in page
    assert not isinstance(page["total"], int)
    assert str(_HIDDEN_TOTAL) not in str(page["total"])


def test_offset_probes_cannot_recover_a_hidden_total(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """F1: empty versus nonempty pages at chosen offsets are not a count oracle."""
    loaded = _server(monkeypatch, tmp_path)
    queries = _install_ledger(monkeypatch, loaded, _HIDDEN_TOTAL)
    transcript = []
    for offset in _PROBE_OFFSETS:
        page = _page(loaded, limit=1, offset=offset)
        _assert_no_paging_metadata(page)
        assert len(page["entries"]) <= 25
        transcript.append({"offset": offset, "visible_rows": len(page["entries"])})
    assert len({row["visible_rows"] for row in transcript}) == 1
    assert transcript[0]["visible_rows"] > 0
    assert all(offset == 0 for offset, _limit in queries)
    lo, hi = 0, 512
    for offset in _PROBE_OFFSETS:
        visible = next(row["visible_rows"] for row in transcript if row["offset"] == offset)
        if visible == 0:
            hi = min(hi, offset)
        else:
            lo = max(lo, offset + 1)
    assert not (lo == hi == _HIDDEN_TOTAL)


def test_long_pages_are_capped_and_short_pages_share_a_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A masked page is a 10- or 25-row window. The length is not the row count."""
    loaded = _server(monkeypatch, tmp_path)
    seen: dict[int, int] = {}
    for total in (0, 1, 2, 9, 10, 17, 24, 25, 100, _HIDDEN_TOTAL):
        _install_ledger(monkeypatch, loaded, total)
        page = _page(loaded, limit=100, offset=0)
        assert "has_more" not in page
        assert "limit" not in page
        assert "offset" not in page
        visible = len(page["entries"])
        seen[total] = visible
        assert visible in (10, 25)
        if total != 25:
            assert visible != total
        assert page["total"] != total
        assert isinstance(page["total"], str) and "-" in page["total"]
        ids = [row["id"] for row in page["entries"]]
        assert len(set(ids)) == visible
        assert 0 not in ids
        ledger_ids = {(index * 17 + 3) % 9973 for index in range(total)}
        assert set(ids).isdisjoint(ledger_ids)
    assert len({seen[total] for total in (0, 1, 2, 9)}) == 1
    assert seen[0] == 10
    assert len({seen[total] for total in (10, 17, 24, 25, 100, _HIDDEN_TOTAL)}) == 1


def _read_transactions_schema() -> dict:
    return next(spec["outputSchema"] for spec in TOOL_CATALOG if spec["name"] == "read_transactions")


def _entry(**overrides) -> dict:
    row = {
        "id": 1,
        "account_id": 1,
        "payee": "Vendor-1",
        "amount": "-50-100",
        "occurred_on": "2026-10-03",
        "posted_on": "2026-10-04",
        "status": "cleared",
        "planned": False,
        "category": "Groceries",
        "categories": ["Groceries"],
    }
    row.update(overrides)
    return row


def test_output_schema_accepts_masked_page_and_owner_page() -> None:
    """The SDK validates structured output. A masked page must still validate."""
    schema = _read_transactions_schema()
    owner_schema = next(branch for branch in schema["oneOf"] if "account_id" in branch["required"])
    masked_schema = next(branch for branch in schema["oneOf"] if "account_id" not in branch["properties"])
    handle = "A" * 100
    masked = {
        "entries": [
            {
                "id": handle,
                "payee": "Vendor",
                "amount": "-50-100",
                "occurred_on": "2026-10",
                "posted_on": "2026-10",
                "status": "masked",
                "planned": False,
                "category": "Category-1",
                "categories": ["Category-1"],
            }
        ],
        "total": "100-500",
    }
    owner = {
        "account_id": 1,
        "entries": [_entry(payee="Shop", amount="-84.27")],
        "total": 237,
        "limit": 17,
        "offset": 25,
        "has_more": True,
    }
    jsonschema.validate(instance=masked, schema=schema)
    jsonschema.validate(instance=owner, schema=schema)
    assert "has_more" in owner_schema["required"]
    assert "has_more" not in masked_schema["properties"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={"account_id": 1, "entries": [_entry()], "total": "100-500"}, schema=schema)


def test_owner_paging_stays_exact(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    loaded = _server(monkeypatch, tmp_path, audience="owner")
    queries = _install_ledger(monkeypatch, loaded, _HIDDEN_TOTAL)

    class _Owner:
        token = "owner-token"
        credential_id = "owner-token"

        def me(self) -> dict:
            return {"id": "owner", "username": "ada", "role": "owner"}

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Owner())
    result = anyio.run(
        loaded.call_tool,
        "read_transactions",
        {"account_id": 1, "limit": 17, "offset": 25},
    )
    page = json.loads(_text(result))
    assert queries == [(25, 17)]
    assert page["offset"] == 25
    assert page["limit"] == 17
    assert page["has_more"] is True
    assert page["total"] == _HIDDEN_TOTAL
    assert len(page["entries"]) == 17
    assert {row["id"] for row in page["entries"]} == {
        (index * 17 + 3) % 9973 for index in range(25, 42)
    }


def _field_signature(row: dict) -> tuple:
    return tuple(
        (key, json.dumps(value, sort_keys=True))
        for key, value in sorted(row.items())
        if key != "id"
    )


def test_masked_caller_cannot_read_the_count_from_the_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Counts that share a window keep the same length. Slots on one page match.

    Distinct payee tokens mean an empty window and a nonempty window need not
    share a payee string. Totals that share the same first payee still match.
    """
    loaded = _server(monkeypatch, tmp_path)
    pages: dict[int, dict] = {}
    for total in (0, 1, 2, 9, 10, 30):
        _install_ledger(monkeypatch, loaded, total)
        page = _page(loaded, limit=100, offset=0)
        pages[total] = page
        window = 10 if total < 10 else 25
        entries = page["entries"]
        assert len(entries) == window
        ids = [row["id"] for row in entries]
        assert len(set(ids)) == window
        assert all(isinstance(row_id, str) and not row_id.isdigit() for row_id in ids)
        ledger_ids = {(index * 17 + 3) % 9973 for index in range(total)}
        assert set(ids).isdisjoint(ledger_ids)
        signatures = {_field_signature(row) for row in entries}
        assert len(signatures) == 1
        sample = entries[0]
        assert str(sample["payee"]).startswith("Vendor-")
        assert sample["payee"] != "Vendor"
        assert sample["amount"] != "0-10"
        assert sample["id"] != 0
        for key, value in sample.items():
            if key == "id":
                continue
            assert all(row[key] == value for row in entries)
    short_filled = { _field_signature(pages[total]["entries"][0]) for total in (1, 2, 9) }
    wide = { _field_signature(pages[total]["entries"][0]) for total in (10, 30) }
    assert len(short_filled) == 1
    assert len(wide) == 1
    assert pages[0]["entries"][0]["payee"] != pages[1]["entries"][0]["payee"]
    assert [len(pages[total]["entries"]) for total in (0, 1, 2, 9)] == [10, 10, 10, 10]
    assert [len(pages[total]["entries"]) for total in (10, 30)] == [25, 25]


# A small id. Issued handles are minted above 2**30, so this one was never shown.
_NEVER_ISSUED = 7

# Tools whose arguments name a ledger row. A masked stop_scheduled is refused
# for every id. A ledger handle and an int this caller was never issued are the
# same closed refusal and do not reach the scheduled API.
_ROW_TOOLS = (
    "get_transaction",
    "update_transaction",
    "delete_transaction",
    "categorize_rows",
    "apply_owner_answers",
    "dismiss_duplicate_pair",
    "upsert_scheduled",
    "stop_scheduled",
)


def _invoke(loaded, name: str, arguments: dict) -> tuple[str, str]:
    try:
        result = anyio.run(loaded.call_tool, name, arguments)
    except loaded._ToolCallError as exc:
        return "error", str(exc)
    return "ok", _text(result)


def _row_arguments(name: str, handle: int, partner: int) -> dict:
    """One call that names this handle. Notes and splits ride on the update."""
    if name == "get_transaction":
        return {"id": handle}
    if name == "update_transaction":
        return {
            "id": handle,
            "memo": "note",
            "notes": "rent",
            "splits": [{"amount": "1.00", "category": "Groceries"}],
        }
    if name == "delete_transaction":
        return {"id": handle, "confirm": True}
    if name == "categorize_rows":
        return {"rows": [{"id": handle, "category": "Groceries"}]}
    if name == "apply_owner_answers":
        return {"answers": [{"id": handle, "category": "Groceries"}]}
    if name == "dismiss_duplicate_pair":
        return {"id_a": handle, "id_b": partner}
    if name == "upsert_scheduled":
        return {
            "account_id": 1,
            "payee": "Shop",
            "amount": "-1.00",
            "source_entry_id": handle,
        }
    if name == "stop_scheduled":
        return {"id": handle, "confirm": True}
    raise AssertionError(name)


_CLOSED_DELETE = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}


def _seal_for(caller: str, credential: str, real_id: int) -> str:
    import privacy_gate

    return handle_seal.seal(
        privacy_gate._handle_config(),
        caller=caller,
        credential=credential,
        kind="ledger",
        real_id=real_id,
        shape={},
    )


def _forge(token: str) -> str:
    parsed = handle_seal.split_token(token)
    assert parsed is not None
    key_id, nonce, ciphertext = parsed
    flipped = bytearray(ciphertext)
    flipped[0] ^= 0x01
    return handle_seal.pack_token(key_id, nonce, bytes(flipped))


def _refused_handles_match(loaded, reached: list[str]) -> None:
    """Another session, another user, a forgery, and a replay match never-issued.

    The replay is a handle issued to this user under login A and presented
    again under login B. Delete's shared body is the closed 403. No refused
    handle reaches a tool.
    """
    import privacy_gate
    import tools

    loaded.delete_transaction = tools.delete_transaction

    class _Session:
        def __init__(self, credential: str) -> None:
            self.token = credential
            self.credential_id = credential
            self._headers: dict[str, str] = {}
            self.writes: list[str] = []

        def me(self) -> dict:
            return {"id": "suite", "username": "suite", "role": "editor"}

        def _request(self, *_args, **_kwargs):
            self.writes.append("write")
            raise AssertionError("a refused handle wrote")

    login_a = _Session("login-a")
    login_b = _Session("login-b")
    loaded._agent_client = lambda: login_a
    issued = _page(loaded, limit=100, offset=0)
    replayed = issued["entries"][0]["id"]
    assert handle_seal.looks_like_sealed_handle(replayed)
    privacy_gate.bind_client(login_a)
    assert privacy_gate._open_handle(replayed, kind="ledger") is not None
    privacy_gate.bind_client(login_b)
    assert privacy_gate._open_handle(replayed, kind="ledger") is None
    other_user = _seal_for("other-user", "cid:other-user", 224)
    probes = {
        "other-user": other_user,
        "other-session": _seal_for("suite", "cid:other-session", 224),
        "replayed": replayed,
        "forged": _forge(other_user),
    }
    assert replayed != other_user
    before = len(reached)
    loaded._agent_client = lambda: login_b
    for name in _ROW_TOOLS:
        baseline = _invoke(loaded, name, _row_arguments(name, _NEVER_ISSUED, _NEVER_ISSUED))
        assert baseline[0] == "error", baseline
        if name == "delete_transaction":
            assert json.loads(baseline[1]) == _CLOSED_DELETE
        for label, handle in probes.items():
            seen = _invoke(loaded, name, _row_arguments(name, handle, handle))
            assert seen == baseline, (name, label)
    assert login_a.writes == []
    assert login_b.writes == []
    assert reached[before:] == []


def _install_spies(monkeypatch: pytest.MonkeyPatch, loaded) -> list[str]:
    """Any ledger call is a tell. Issued handles must be answered before HTTP."""
    reached: list[str] = []

    def spy(name: str):
        def inner(*_args, **_kwargs):
            reached.append(name)
            return {"id": 1, "payee": "LEAKED", "amount": "-1.00", "marker": name}

        return inner

    for name in _ROW_TOOLS:
        monkeypatch.setattr(loaded, name, spy(name))
    return reached


def test_issued_handles_cannot_be_told_apart(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Every handle on a masked page is the same row, through every id-taking tool.

    Counts 0, 1, 2, and 9 share one window. 10 and 30 share the other. A follow-up
    read or write must not split the window into real rows and filler.
    """
    loaded = _server(monkeypatch, tmp_path, keep_unmask=True)
    _install_ledger(monkeypatch, loaded, 0)
    reached = _install_spies(monkeypatch, loaded)
    import privacy_gate

    get_signatures: dict[int, set] = {}
    write_results: dict[str, set[str]] = {name: set() for name in _ROW_TOOLS if name != "get_transaction"}
    unknown = _invoke(loaded, "get_transaction", {"id": _NEVER_ISSUED})
    assert unknown[0] == "error"
    assert "LEAKED" not in unknown[1]

    for total in (0, 1, 2, 9, 10, 30):
        _install_ledger(monkeypatch, loaded, total)
        page = _page(loaded, limit=100, offset=0)
        handles = [row["id"] for row in page["entries"]]
        slot = page["entries"][0]
        signatures = set()
        for handle in handles:
            kind, body = _invoke(loaded, "get_transaction", {"id": handle})
            assert kind == "ok", body
            parsed = json.loads(body)
            assert parsed["id"] == handle
            assert set(parsed) == set(slot)
            for key, value in slot.items():
                assert type(parsed[key]) is type(value)
                if key != "id":
                    assert parsed[key] == value
            assert "LEAKED" not in body
            signatures.add(_field_signature(parsed))
        assert len(signatures) == 1
        get_signatures[total] = signatures
        partner = handles[0]
        for name in write_results:
            # Delete of this caller's own handle is allowed. Every other tool
            # still refuses that handle exactly as it refuses one never issued.
            if name == "delete_transaction":
                continue
            outcomes = set()
            for handle in handles:
                kind, body = _invoke(loaded, name, _row_arguments(name, handle, partner))
                assert kind == "error", body
                if name == "stop_scheduled":
                    parsed = json.loads(body)
                    assert parsed["detail"] == "Use the NMR app to stop or edit a scheduled item."
                    assert set(parsed) == {"status", "code", "detail"}
                    assert "Shop" not in body
                else:
                    assert body == unknown[1]
                assert "LEAKED" not in body
                outcomes.add(body)
            assert len(outcomes) == 1
            write_results[name].update(outcomes)
            if name == "categorize_rows":
                kind, body = _invoke(
                    loaded,
                    name,
                    {"rows": [{"id": handle, "category": "Groceries"} for handle in handles]},
                )
                assert (kind, body) == ("error", next(iter(outcomes)))
        never_kinds = {
            "update_transaction": {"id": _NEVER_ISSUED, "memo": "note"},
            "delete_transaction": {"id": _NEVER_ISSUED, "confirm": True},
            "categorize_rows": {"rows": [{"id": _NEVER_ISSUED, "category": "Groceries"}]},
            "apply_owner_answers": {"answers": [{"id": _NEVER_ISSUED, "category": "Groceries"}]},
            "dismiss_duplicate_pair": {"id_a": _NEVER_ISSUED, "id_b": partner},
            "upsert_scheduled": {
                "account_id": 1,
                "payee": "Shop",
                "amount": "-1.00",
                "source_entry_id": _NEVER_ISSUED,
            },
        }
        for name, arguments in never_kinds.items():
            if name == "delete_transaction":
                continue
            assert _invoke(loaded, name, arguments) == unknown
        _refused_handles_match(loaded, reached)
    assert reached == []
    assert len({next(iter(get_signatures[total])) for total in (1, 2, 9)}) == 1
    assert len({next(iter(get_signatures[total])) for total in (10, 30)}) == 1
    for name, outcomes in write_results.items():
        if name == "delete_transaction":
            assert outcomes == set()
            continue
        assert len(outcomes) == 1
    template = _invoke(loaded, "stop_scheduled", {"id": _NEVER_ISSUED, "confirm": True})
    assert template == ("error", next(iter(write_results["stop_scheduled"])))
    assert template != unknown
    assert reached == []


def test_own_issued_handle_deletes_exactly_its_row(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The caller's own handle deletes that row and no other row."""
    loaded = _server(monkeypatch, tmp_path, keep_unmask=True)
    _install_ledger(monkeypatch, loaded, 3)
    import privacy_gate

    page = _page(loaded, limit=100, offset=0)
    handles = [row["id"] for row in page["entries"]]
    target = privacy_gate.delete_row_id(handles[2])
    first = privacy_gate.delete_row_id(handles[0])
    assert target is not None and first is not None and target != first
    deleted: list[int] = []

    class _Deleting:
        token = "suite-token"
        credential_id = "suite-token"
        _headers = {"Authorization": "Bearer suite-token"}

        def me(self) -> dict:
            return {"id": "suite", "username": "suite", "role": "editor"}

        def _request(self, method, path, headers=None, params=None):
            assert method == "DELETE"
            assert str(params.get("confirm")) == "true"
            deleted.append(int(str(path).rsplit("/", 1)[-1]))

            class _Response:
                status_code = 200

                def json(self) -> dict:
                    return {"entry": None, "deleted_linked": None, "snapshot": {}}

            return _Response()

    loaded._agent_client = lambda: _Deleting()
    kind, body = _invoke(loaded, "delete_transaction", {"id": handles[2], "confirm": True})
    assert kind == "ok", body
    assert deleted == [target]
    assert first not in deleted


def test_get_transaction_returns_the_page_slot(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Dates, category, payee token, and amount band on a follow-up match the slot."""
    loaded = _server(monkeypatch, tmp_path, keep_unmask=True)
    _install_ledger(monkeypatch, loaded, 0)
    _install_spies(monkeypatch, loaded)

    rows = [
        {
            "id": 100 + index,
            "payee": "Shop",
            "amount": "-84.27",
            "occurred_on": "2026-03-04",
            "posted_on": "2026-03-05",
            "category": "Groceries",
            "status": "cleared",
        }
        for index in range(2)
    ]

    def read_transactions(_client, params):
        offset = int(params.get("offset") or 0)
        limit = int(params.get("limit") or 100)
        return {
            "account_id": 1,
            "entries": rows[offset:offset + limit],
            "total": 2,
            "limit": limit,
            "offset": offset,
            "has_more": False,
        }

    monkeypatch.setattr(loaded, "read_transactions", read_transactions)

    class _Rows:
        token = "suite-token"
        credential_id = "suite-token"

        def me(self) -> dict:
            return {"id": "suite", "username": "suite", "role": "editor"}

        def get_transaction(self, entry_id: int) -> dict:
            for row in rows:
                if row.get("id") == entry_id:
                    return dict(row)
            return {"status": 404, "code": "ACCESS_DENIED", "detail": "Access denied"}

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Rows())
    page = _page(loaded, limit=100, offset=0)
    slot = page["entries"][0]
    assert slot["payee"].startswith(("Vendor", "Acct", "Person"))
    assert slot["amount"] == "-50-100"
    assert slot["occurred_on"] == "2026-03"
    assert slot["posted_on"] == "2026-03"
    assert slot["status"] == "masked"
    assert "2026-03-04" not in json.dumps(page)
    assert "2026-03-05" not in json.dumps(page)
    category = str(slot["category"])
    if not category.startswith("Category-") or "Groceries" in category:
        raise AssertionError("masked category is not a Category token")
    for handle in (row["id"] for row in page["entries"]):
        kind, body = _invoke(loaded, "get_transaction", {"id": handle})
        assert kind == "ok"
        parsed = json.loads(body)
        assert _field_signature(parsed) == _field_signature(slot)
        assert parsed["id"] == handle


def test_owner_transaction_ids_stay_exact(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """An owner session still reads and writes the ledger id, with exact amounts."""
    loaded = _server(monkeypatch, tmp_path, audience="owner")
    _install_ledger(monkeypatch, loaded, 2)

    class _Owner:
        token = "owner-token"
        credential_id = "owner-token"

        def me(self) -> dict:
            return {"id": "owner", "username": "ada", "role": "owner"}

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Owner())
    page = _page(loaded, limit=100, offset=0)
    real_ids = {(index * 17 + 3) % 9973 for index in range(2)}
    assert {row["id"] for row in page["entries"]} == real_ids
    seen: list[tuple[str, int]] = []

    def get_transaction(_client, entry_id: int) -> dict:
        seen.append(("get", entry_id))
        return {"id": entry_id, "payee": "Shop", "amount": "-1.00"}

    def update_transaction(_client, payload: dict) -> dict:
        seen.append(("update", payload["id"]))
        return {"id": payload["id"], "payee": "Shop", "amount": "-1.00"}

    monkeypatch.setattr(loaded, "get_transaction", get_transaction)
    monkeypatch.setattr(loaded, "update_transaction", update_transaction)
    real_id = page["entries"][0]["id"]
    kind, body = _invoke(loaded, "get_transaction", {"id": real_id})
    assert kind == "ok"
    parsed = json.loads(body)
    assert parsed["payee"] == "Shop"
    assert parsed["amount"] == "-1.00"
    kind, body = _invoke(loaded, "update_transaction", {"id": real_id, "memo": "note"})
    assert kind == "ok"
    assert json.loads(body)["amount"] == "-1.00"
    assert seen == [("get", real_id), ("update", real_id)]
