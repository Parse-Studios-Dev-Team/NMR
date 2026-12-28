"""Default privacy gate: staff and outside agents are masked without NMR_PRIVACY_GATE=on.

Unset or unknown audience is masked. NMR_SESSION_AUDIENCE=owner unmasks only
when client.me() is an owner role. Fake payees only; no pipeline checkout required.
"""

from __future__ import annotations

import importlib
import json
import re

import pytest

FAKE_PAYEE = "Harbor Lane Bakery"
FAKE_RESULT = {
    "entries": [
        {"payee": FAKE_PAYEE, "amount": "-84.27", "category": "Groceries"},
    ]
}


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _FakeEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells

        def walk(obj):
            if isinstance(obj, dict):
                return {
                    key: ("Vendor-1" if key == "payee" and isinstance(value, str) else walk(value))
                    for key, value in obj.items()
                }
            if isinstance(obj, list):
                return [walk(item) for item in obj]
            return obj

        return walk(payload)




def _text(content) -> str:
    block = content[0] if isinstance(content, list) else content[0][0]
    return block.text


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path, *, audience: str | None, gate: str | None):
    if gate is None:
        monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    else:
        monkeypatch.setenv("NMR_PRIVACY_GATE", gate)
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

    class _Suite:
        token = "suite-token"
        credential_id = "suite-token"

        def me(self) -> dict:
            return {"id": "suite", "username": "suite", "role": "editor"}

    privacy_gate.bind_client(_Suite())
    return importlib.reload(server)


@pytest.fixture(autouse=True)
def _restore_server(monkeypatch: pytest.MonkeyPatch):
    yield
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    import privacy_gate
    import server

    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    importlib.reload(server)


def test_default_config_staff_session_gets_masked_results(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """No NMR_PRIVACY_GATE. A staff session still receives tokens, not the payee."""
    loaded = _server(monkeypatch, tmp_path, audience="staff", gate=None)
    assert "Privacy gate (on)" in (loaded.server.instructions or "")
    text = _text(loaded._tool_call_result("list_transactions", FAKE_RESULT))
    assert FAKE_PAYEE not in text
    assert _shown_payee(FAKE_PAYEE) in text
    assert "Groceries" not in text
    assert "Category-" in text
    assert "-84.27" not in text
    assert "-50-100" in text


def test_default_config_outside_agent_gets_masked_results(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience="outside", gate=None)
    text = _text(loaded._tool_call_result("list_transactions", FAKE_RESULT))
    assert FAKE_PAYEE not in text
    assert _shown_payee(FAKE_PAYEE) in text


def test_staff_unmask_opt_in_is_ignored(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """NMR_PRIVACY_GATE=off is owner-only. Staff and outside agents stay masked."""
    for audience in ("staff", "outside", "contractor"):
        loaded = _server(monkeypatch, tmp_path, audience=audience, gate="off")
        text = _text(loaded._tool_call_result("list_transactions", FAKE_RESULT))
        assert FAKE_PAYEE not in text
        assert _shown_payee(FAKE_PAYEE) in text


def test_staff_read_and_get_hide_exact_cents_and_raw_scores(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """NMR_PRIVACY_GATE unset. Staff see ranges, not cents or raw scores."""
    loaded = _server(monkeypatch, tmp_path, audience="staff", gate=None)
    read_tx = {
        "account_id": 1,
        "total": 6,
        "limit": 50,
        "offset": 0,
        "has_more": False,
        "entries": [
            {
                "id": 501,
                "account_id": 1,
                "payee": "Harbor Lane Bakery",
                "amount": "-84.27",
                "occurred_on": "2026-10-03",
                "posted_on": "2026-10-04",
                "category": "Groceries",
                "score": 0.91,
                "confidence": 0.42,
                "memo": "cake 12.50",
            }
        ],
    }
    got = {
        "id": 501,
        "payee": "Harbor Lane Bakery",
        "amount": "-84.27",
        "score": 0.91,
        "confidence": 0.42,
        "memo": "cake 12.50",
    }
    read_text = _text(loaded._tool_call_result("read_transactions", read_tx))
    get_text = _text(loaded._tool_call_result("get_transaction", got))
    for text in (read_text, get_text):
        assert "-84.27" not in text
        assert "12.50" not in text
        assert "0.91" not in text
        assert "0.42" not in text
        assert "-50-100" in text
        assert "high" in text
        assert "med" in text
    assert '"total": 6' not in read_text
    assert "0-10" in read_text


class _Profile:
    def __init__(self, role: str) -> None:
        self._role = role
        self.token = "profile-" + (role or "none")
        self.credential_id = self.token

    def me(self) -> dict:
        return {"role": self._role, "username": "ada"}


def _shown_payee(
    payee: str, caller: str = "suite", credential: str = "cid:suite-token"
) -> str:
    import privacy_gate

    return privacy_gate.payee_token(payee, caller=caller, credential=credential)


def _as_role(role: str | None):
    import privacy_gate

    privacy_gate.bind_client(None if role is None else _Profile(role))
    return privacy_gate


def test_unset_audience_is_masked_even_for_an_owner_login(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    _as_role("owner")
    assert "Privacy gate (on)" in (loaded.server.instructions or "")
    text = _text(loaded._tool_call_result("list_transactions", FAKE_RESULT))
    assert FAKE_PAYEE not in text
    assert _shown_payee(FAKE_PAYEE, caller="ada", credential="cid:profile-owner") in text
    assert "-84.27" not in text


def test_unset_audience_does_not_return_the_raw_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    parsed = json.loads(
        _text(
            loaded._tool_call_result(
                "list_categories",
                {
                    "categories": [
                        {"id": 1, "name": "Dining Out"},
                        {"id": 2, "name": "Jane Quill"},
                    ],
                    "envelopes": [{"id": 3, "name": "Emergency Fund"}],
                    "question": "Was Jane Quill paid?",
                },
            )
        )
    )
    assert parsed["categories"][0]["name"].startswith("Category-")
    assert parsed["categories"][1]["name"].startswith("Category-")
    assert parsed["categories"][0]["name"] != parsed["categories"][1]["name"]
    assert parsed["envelopes"][0]["name"].startswith("Envelope-")
    blob = json.dumps(parsed)
    assert "Dining Out" not in blob
    assert "Jane Quill" not in blob
    assert "Emergency Fund" not in blob
    assert "Jane Quill" not in parsed["question"]


def test_arch_stays_masked(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    loaded = _server(monkeypatch, tmp_path, audience="owner", gate=None)
    _as_role("arch")
    text = _text(loaded._tool_call_result("get_transaction", FAKE_RESULT))
    assert FAKE_PAYEE not in text
    assert "-84.27" not in text


def test_automation_owner_role_stays_masked(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    loaded = _server(monkeypatch, tmp_path, audience="owner", gate=None)

    class _Automation:
        token = "automation-token"
        credential_id = "automation-token"

        def me(self) -> dict:
            return {"role": "owner", "is_automation": True, "username": "automation"}

    import privacy_gate

    privacy_gate.bind_client(_Automation())
    text = _text(loaded._tool_call_result("get_transaction", FAKE_RESULT))
    assert FAKE_PAYEE not in text
    assert "-84.27" not in text


def test_known_payee_and_bare_dollars_leave_prose(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    body = {
        "entries": [
            {"payee": "Costco", "amount": "10.00"},
            {"payee": "Zelle", "amount": "20.00"},
            {"payee": "Uber", "amount": "15.00"},
        ],
        "question": "Was Costco or Uber or Zelle paid?",
        "spoken_answer": "Available is 2600.",
    }
    text = _text(loaded._tool_call_result("ask_owner", body))
    assert "Costco" not in text
    assert "Zelle" not in text
    assert "2600" not in text
    parsed = json.loads(text)
    assert parsed["question"] == "masked"
    assert parsed["spoken_answer"] == "masked"
    assert parsed["entries"][0]["amount"] == "10-50"


def test_self_asserted_owner_stays_masked(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    loaded = _server(monkeypatch, tmp_path, audience="owner", gate=None)
    _as_role("editor")
    text = _text(loaded._tool_call_result("get_transaction", FAKE_RESULT))
    assert FAKE_PAYEE not in text
    assert "-84.27" not in text


def test_verified_owner_keeps_exact_cents_and_raw_scores(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience="owner", gate=None)
    _as_role("owner")
    body = {
        "id": 501,
        "payee": "Harbor Lane Bakery",
        "amount": "-84.27",
        "score": 0.91,
        "total": 6,
    }
    text = _text(loaded._tool_call_result("get_transaction", body))
    assert FAKE_PAYEE in text
    assert "-84.27" in text
    assert "0.91" in text
    assert '"total": 6' in text
    assert "-50-100" not in text


def test_masked_money_shapes_scores_counts_and_free_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    snapshot = {
        "accounts": [
            {
                "name": "Maple Ridge Checking",
                "available": 1906.28,
                "projected": "2000",
                "statement_ending_balance": "1906.28",
            }
        ],
        "ready_to_assign": "84.2",
    }
    voice = {
        "spoken_answer": "With Dr. Hire the balance is $1,906.28 and there are 6 transactions.",
        "forecast": {"baseline_projected": "10000.00", "what_if_projected": 6000.5},
    }
    package = {
        "gap": "12.50",
        "books": 2600,
        "net": "$600",
        "candidates_1099": {"vendors": [{"payee": "Northwind Card", "paid": "2600.00"}]},
        "question": "Was Harbor Lane Bakery paid $2,600?",
        "probability": 0.2,
        "certainty": "91%",
        "detail": "payee Harbor Lane Bakery owes $1,906.28 (60%)",
        "writes": 4,
        "changed": 7,
        "matched_existing_ids": [1, 2, 3, 4, 5, 6, 7],
        "entries": [{"payee": f"Shop {i}", "amount": "-1.00"} for i in range(6)],
        "has_more": False,
        "total": 6,
        "limit": 50,
        "offset": 0,
    }
    snap_text = _text(loaded._tool_call_result("get_snapshot", snapshot))
    voice_text = _text(loaded._tool_call_result("voice_query", voice))
    pack_text = _text(loaded._tool_call_result("export_month_package", package))
    for text in (snap_text, voice_text, pack_text):
        assert "1906.28" not in text
        assert "1,906" not in text
        assert "$1," not in text
        assert "906.28" not in text
    assert "Maple Ridge" not in snap_text
    assert "2000" not in snap_text or "1000-5000" in snap_text
    assert "Dr. Hire" not in voice_text
    assert "6 transactions" not in voice_text
    assert "10000.00" not in voice_text
    assert "6000.5" not in voice_text
    assert "Harbor Lane" not in pack_text
    assert "Northwind" not in pack_text
    assert "$2,600" not in pack_text
    assert "$600" not in pack_text
    assert "12.50" not in pack_text
    assert "60%" not in pack_text
    assert "91%" not in pack_text
    parsed = json.loads(pack_text)
    assert len(parsed["entries"]) == 10
    assert len({row["payee"] for row in parsed["entries"]}) <= 6
    assert "has_more" not in parsed
    assert "limit" not in parsed
    assert "offset" not in parsed
    assert parsed["total"] == "0-10"
    assert parsed["matched_existing_ids"] == "0-10"


def _reach_tool_body(monkeypatch: pytest.MonkeyPatch, loaded) -> None:
    """Skip vault unmask and prime so the tool body is what the test raises."""
    import privacy_gate

    monkeypatch.setattr(privacy_gate, "unmask_arguments", lambda arguments: arguments)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)


def test_tool_exception_is_masked(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    _reach_tool_body(monkeypatch, loaded)

    class _Client:
        def me(self) -> dict:
            return {"role": "editor", "username": "sam"}

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Client())

    def boom(*_args, **_kwargs):
        raise RuntimeError("payee Harbor Lane Bakery owes $1,906.28")

    monkeypatch.setattr(loaded, "get_snapshot", boom)
    import anyio

    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "get_snapshot", {})
    text = str(caught.value)
    assert "Harbor Lane" not in text
    assert "1,906" not in text
    assert "906.28" not in text


def test_bare_numbers_in_prose_are_ranged_without_cue_words(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    sentences = [
        "Available is 50.",
        "Projected is 2600.",
        "Available is 1906.",
        "Count is 6.",
        "The score is 91.",
    ]
    for sentence in sentences:
        text = _text(loaded._tool_call_result("voice_query", {"detail": sentence}))
        assert sentence not in text
        for leaked in ("50.", "2600", "1906", "is 6.", "91"):
            if leaked in sentence:
                assert leaked not in text
    kept = _text(
        loaded._tool_call_result(
            "voice_query",
            {"detail": "Posted on 2026-10-03 in 2026 for ID: 501. Available is 50."},
        )
    )
    assert json.loads(kept)["detail"] == "masked"
    assert "is 50." not in kept


def test_http_400_and_exception_text_range_bare_numbers(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    import httpx

    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    _reach_tool_body(monkeypatch, loaded)

    class _Client:
        def me(self) -> dict:
            return {"role": "editor", "username": "sam"}

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Client())

    def http_400(*_args, **_kwargs):
        request = httpx.Request("GET", "http://nmr.invalid/snapshot")
        response = httpx.Response(400, text="Available is 50.", request=request)
        raise httpx.HTTPStatusError("Available is 50.", request=request, response=response)

    def boom(*_args, **_kwargs):
        raise RuntimeError("Count is 6. The score is 91.")

    import anyio

    monkeypatch.setattr(loaded, "get_snapshot", http_400)
    with pytest.raises(loaded._ToolCallError) as http_caught:
        anyio.run(loaded.call_tool, "get_snapshot", {})
    http_text = str(http_caught.value)
    assert "Available is 50." not in http_text
    assert "is 50." not in http_text

    monkeypatch.setattr(loaded, "get_snapshot", boom)
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "get_snapshot", {})
    text = str(caught.value)
    assert "Count is 6." not in text
    assert "The score is 91." not in text
    assert "is 6." not in text
    assert "91" not in text




def test_payee_only_in_prose_uses_household_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    with pytest.raises(privacy_gate.GateError):
        privacy_gate.learn([{"entries": [{"payee": "Costco", "amount": "-10.00"}]}])
    text = _text(
        loaded._tool_call_result(
            "ask_owner",
            {"question": "Was the payment to Costco authorized?"},
        )
    )
    assert "Costco" not in text
    assert json.loads(text)["question"] == "masked"


def test_category_rent_stays_and_unknown_numeric_is_ranged(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    privacy_gate.note_payees(["Rent"])
    parsed = json.loads(
        _text(
            loaded._tool_call_result(
                "get_transaction",
                {
                    "id": 501,
                    "occurred_on": "2026-10-03",
                    "payee": "Rent",
                    "category": "Rent",
                    "cash_delta": 84.27,
                },
            )
        )
    )
    assert parsed["category"].startswith("Category-")
    assert "Rent" not in parsed["category"]
    blob = json.dumps(parsed)
    assert "501" not in re.sub(r"[A-Za-z0-9_-]{100}", "", blob)
    assert parsed.get("id") != 501
    assert parsed["occurred_on"] == "2026-10"
    assert "2026-10-03" not in blob
    assert parsed["payee"] != "Rent"
    assert parsed["cash_delta"] != 84.27
    assert "84.27" not in blob
    assert "Rent" not in blob


def _readable_rows(count: int) -> list[dict]:
    return [{"id": 1000 + i, "marker": f"MARK{i:02d}"} for i in range(count)]


def _masked_page(loaded, name: str, body: dict, offset: int) -> dict:
    return json.loads(_text(loaded._tool_call_result(name, body, {"offset": offset})))




def test_broken_ranges_invalid_dates_and_digit_separators(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    text = _text(
        loaded._tool_call_result(
            "voice_query",
            {"detail": "Paid $2_600 and $2 600. Bands 2600-2600 and 2600- and 2600-84-27. Filed on 2026-10-03."},
        )
    )
    assert "$2_600" not in text
    assert "2_600" not in text
    assert "$2 600" not in text
    assert "0-10 500-1000" not in text
    assert "2600-2600" not in text
    assert "2600-" not in text
    assert "2600-84-27" not in text
    assert json.loads(text)["detail"] == "masked"


def test_money_words_range_nearby_ids_years_and_dates(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    kept = _text(
        loaded._tool_call_result(
            "voice_query",
            {"detail": "See ID: 501. Closed in 2026. Filed on 2026-11-10."},
        )
    )
    ranged = _text(
        loaded._tool_call_result(
            "voice_query",
            {"detail": "The amount is ID: 501. Available in 2026. Balance on 2026-11-10."},
        )
    )
    assert json.loads(kept)["detail"] == "masked"
    assert "ID: 501" not in kept
    assert json.loads(ranged)["detail"] == "masked"
    assert "2026-11-10" not in ranged


def test_prime_learns_payees_past_the_first_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    privacy_gate._memories.clear()

    class _Client:
        def list_accounts(self) -> list[dict]:
            return [{"id": 1}]

        def list_categories(self) -> list[dict]:
            return []

        def read_transactions(self, params: dict) -> dict:
            offset = params.get("offset") or 0
            if offset == 0:
                return {
                    "entries": [{"id": index, "payee": "Early Shop"} for index in range(100)],
                    "total": 101,
                    "has_more": True,
                }
            assert offset == 100
            return {
                "entries": [{"id": 100, "payee": "Later Costco"}],
                "total": 101,
                "has_more": False,
            }

    with pytest.raises(privacy_gate.GateError):
        privacy_gate.prime(_Client())
    learned = privacy_gate.known_payees("1")
    assert "Early Shop" in learned
    assert "Later Costco" in learned


def test_prose_only_proper_noun_is_scrubbed_and_label_names_stay(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    privacy_gate.note_payees(["Rent"])
    parsed = json.loads(
        _text(
            loaded._tool_call_result(
                "ask_owner",
                {
                    "question": "Was the payment to Costco authorized?",
                    "detail": "Payee Costco was rejected.",
                    "category": {"name": "Rent"},
                    "envelope": {"name": "Rent"},
                    "envelopes": [{"name": "Rent"}],
                    "categories": [{"name": "Rent"}, "Rent"],
                },
            )
        )
    )
    assert parsed["question"] == "masked"
    assert parsed["detail"] == "masked"
    assert "Costco" not in parsed["question"]
    assert "Costco" not in parsed["detail"]
    assert parsed["category"]["name"].startswith("Category-")
    assert parsed["envelope"]["name"].startswith("Envelope-")
    assert parsed["envelopes"][0]["name"] == parsed["envelope"]["name"]
    assert parsed["categories"][0]["name"].startswith("Category-")
    assert parsed["categories"][1] == parsed["categories"][0]["name"]
    assert "Rent" not in json.dumps(parsed)


def test_apply_owner_answers_checks_each_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    import tools

    calls: list[str] = []

    class _Who:
        def __init__(self, username: str) -> None:
            self.username = username

        def me(self) -> dict:
            return {"id": self.username, "username": self.username, "role": "editor"}

    def _file(client, _payload):
        who = client.me()["username"]
        calls.append(who)
        if who == "ada":
            return {
                "changed": 1,
                "results": [{"id": 1, "category_id": 42, "category": "AOnlyPrivateLabel", "ok": True}],
            }
        return {"status": 403, "detail": "Access denied"}

    monkeypatch.setattr(tools, "categorize_rows", _file)
    answers = {"answers": [{"id": 1, "category_id": 42}]}
    first = tools.apply_owner_answers(_Who("ada"), answers)
    second = tools.apply_owner_answers(_Who("sam"), answers)
    assert calls == ["ada", "sam"]
    assert first["results"][0]["category"] == "AOnlyPrivateLabel"
    assert "AOnlyPrivateLabel" not in json.dumps(second)
    assert second["status"] == 403








def test_one_character_payee_and_voice_slots(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    privacy_gate.note_payees(["X"])
    text = _text(
        loaded._tool_call_result(
            "ask_owner",
            {
                "payee": "X",
                "question": "Was the payment to X authorized?",
                "detail": "Please retry the request. HTTP API unavailable.",
                "spoken_answer": "Was the payment to May authorized? Rent is 2050. cash is ID: 2600.",
            },
        )
    )
    assert "to X" not in text
    parsed = json.loads(text)
    assert parsed["payee"] == privacy_gate.payee_token(
        "X", caller="suite", credential="cid:suite-token"
    )
    assert parsed["question"] == "masked"
    assert parsed["detail"] == "masked"
    assert parsed["spoken_answer"] == "masked"
    assert "2050" not in text
    assert "ID: 2600" not in text


def test_prime_learns_a_payee_past_ten_thousand_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    privacy_gate._memories.clear()

    class _Client:
        def list_accounts(self) -> list[dict]:
            return [{"id": 1}]

        def list_categories(self) -> list[dict]:
            return []

        def read_transactions(self, params: dict) -> dict:
            offset = int(params["offset"])
            total = 10001
            count = min(100, total - offset)
            entries = [
                {
                    "id": offset + index,
                    "payee": "tailprivate" if offset + index == total - 1 else "Shop",
                }
                for index in range(count)
            ]
            return {
                "entries": entries,
                "total": total,
                "has_more": offset + count < total,
            }

    with pytest.raises(privacy_gate.GateError):
        privacy_gate.prime(_Client())
    assert "tailprivate" in privacy_gate.known_payees("1")








def test_scrub_state_is_scoped_and_prose_keeps_ordinary_words(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    class _Books:
        def __init__(self) -> None:
            self.reads: list[int] = []

        def list_accounts(self) -> list[dict]:
            return [{"id": 1}, {"id": 2}]

        def list_categories(self) -> list[dict]:
            return [{"name": "AOnlyPrivateLabel"}]

        def read_transactions(self, params: dict) -> dict:
            account_id = int(params["account_id"])
            self.reads.append(account_id)
            payee = "privatea" if account_id == 1 else "privateb"
            return {
                "entries": [{"id": 1, "payee": payee}],
                "total": 1,
                "has_more": False,
            }

    privacy_gate._memories.clear()
    with pytest.raises(privacy_gate.GateError):
        privacy_gate.prime(_Books())
    kept = {}

    def _outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        kept["labels"] = set(keep or [])
        return payload

    monkeypatch.setattr(privacy_gate, "egress", lambda: type("E", (), {"mask_outbound": staticmethod(_outbound), "EgressBlocked": Exception}))
    monkeypatch.setenv("NMR_PRIVACY_SCOPE", "louis")
    _text(
        loaded._tool_call_result(
            "voice_query",
            {"description": "privatea recorded. privateb recorded."},
            {"account_id": 2},
        )
    )
    text = _text(
        loaded._tool_call_result(
            "voice_query",
            {"description": "privatea recorded. privateb recorded."},
            {"account_id": 2},
        )
    )
    assert json.loads(text)["description"] == "masked"
    assert "privatea" not in text
    assert "privateb" not in text
    monkeypatch.setenv("NMR_PRIVACY_SCOPE", "staff")
    _text(loaded._tool_call_result("list_categories", {"category": "Elsewhere"}, {"account_id": 2}))
    assert "AOnlyPrivateLabel" not in kept["labels"]
    spoken = _text(
        loaded._tool_call_result(
            "voice_query",
            {
                "spoken_answer": (
                    "acme was charged. may was paid. May was charged. "
                    "Was acme charged? acme is charged. acme was refunded. "
                    "acme has been paid. Monday was paid. "
                    "Please retry to continue. The report is from May to June. "
                    "Ready to assign is $50. It’s ready. "
                    "Was the payment from continue completed? the invoice was paid. "
                    "the receipt was paid. the statement was paid. "
                    "the subscription was paid. "
                    "to save. to proceed. to cancel. to review. to read. "
                    "from today to tomorrow."
                )
            },
        )
    )
    assert "acme was charged" not in spoken
    assert "may was paid" not in spoken
    assert "May was charged" not in spoken
    assert "Was acme charged?" not in spoken
    assert "acme is charged" not in spoken
    assert "acme was refunded" not in spoken
    assert "acme has been paid" not in spoken
    assert "Monday was paid" not in spoken
    assert "from continue" not in spoken
    assert json.loads(spoken)["spoken_answer"] == "masked"






def test_shared_vault_does_not_change_another_caller(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A caller's own vault payee is scrubbed. Another caller's vault is not."""
    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    partitions: dict[str, list[tuple[str, str]]] = {}

    class _Vault:
        def __init__(self, partition: str) -> None:
            self.partition = partition
            self.forward = list(partitions.get(partition, []))

        def learn_rows(self, _rows) -> None:
            return None

    class _Egress:
        EgressBlocked = Exception

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            return payload

        class vault:
            @staticmethod
            def load(_root, partition):
                return _Vault(partition)

            @staticmethod
            def save(_root, tok) -> None:
                partitions[tok.partition] = list(tok.forward)

    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress)

    class _Caller:
        def __init__(self, token: str) -> None:
            self.token = token
            self.credential_id = token

        def me(self) -> dict:
            return {"id": self.token, "username": self.token, "role": "editor"}

    privacy_gate._memories.clear()
    privacy_gate.bind_client(_Caller("ada"))
    partitions[privacy_gate.vault_scope()] = [("Vendor", "acme")]
    privacy_gate.learn([])
    own = _text(
        loaded._tool_call_result(
            "voice_query",
            {"description": "acme recorded"},
            {"account_id": 1},
        )
    )
    assert "acme" not in own
    assert json.loads(own)["description"] == "masked"

    privacy_gate.bind_client(_Caller("bee"))
    privacy_gate.learn([])
    other = _text(
        loaded._tool_call_result(
            "voice_query",
            {"description": "acme recorded"},
            {"account_id": 1},
        )
    )
    assert "acme" not in other
    assert json.loads(other)["description"] == "masked"


def test_error_text_keeps_the_account_after_token_rotation(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    import anyio
    import httpx

    loaded = _server(monkeypatch, tmp_path, audience=None, gate=None)
    import privacy_gate

    real_prime = privacy_gate.prime
    _reach_tool_body(monkeypatch, loaded)

    privacy_gate.note_payees(["acme"], "1")

    class _Boom:
        token = "suite-token"
        credential_id = "suite-token"

        def me(self) -> dict:
            return {"id": "suite", "username": "suite", "role": "editor"}

        def read_transactions(self, _params: dict) -> None:
            request = httpx.Request("GET", "http://nmr.invalid/transactions")
            response = httpx.Response(400, text="acme payment failed", request=request)
            raise httpx.HTTPStatusError("acme payment failed", request=request, response=response)

    monkeypatch.setattr(loaded, "_agent_client", lambda: _Boom())
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    assert "acme" not in str(caught.value)
    assert "masked" in str(caught.value)

    partitions: dict[str, list[tuple[str, str]]] = {}

    class _Vault:
        def __init__(self, partition: str) -> None:
            self.partition = partition
            self.forward = list(partitions.get(partition, []))

        def learn_rows(self, rows) -> None:
            for row in rows:
                payee = row.get("payee") if isinstance(row, dict) else None
                if payee:
                    self.forward.append(("Vendor", payee))

    class _Egress:
        EgressBlocked = Exception

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            return payload

        class vault:
            @staticmethod
            def load(_root, partition):
                return _Vault(partition)

            @staticmethod
            def save(_root, tok) -> None:
                partitions[tok.partition] = list(tok.forward)

    class _Jwt:
        def __init__(self, token: str, *, fail: bool) -> None:
            self.token = token
            self.secret_id = "same-secret"
            self.credential_id = "same-secret"
            self.fail = fail

        def me(self) -> dict:
            return {"id": "user-1", "username": "ada", "role": "editor"}

        def list_accounts(self) -> list[dict]:
            return [{"id": 1}]

        def list_categories(self) -> list[dict]:
            return []

        def read_transactions(self, _params: dict) -> dict:
            if self.fail:
                raise RuntimeError("ledger down")
            return {
                "entries": [{"id": 1, "payee": "acme"}],
                "total": 1,
                "has_more": False,
            }

    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress)
    monkeypatch.setattr(privacy_gate, "prime", real_prime)
    privacy_gate._memories.clear()
    first = _Jwt("aaa.bbb.ccc", fail=False)
    privacy_gate.bind_client(first)
    privacy_gate.prime(first)
    rotated = _Jwt("ddd.eee.fff", fail=True)
    privacy_gate.bind_client(rotated)
    privacy_gate.prime(rotated)
    monkeypatch.setattr(loaded, "_agent_client", lambda: rotated)

    def http_400(*_args, **_kwargs):
        request = httpx.Request("GET", "http://nmr.invalid/transactions")
        response = httpx.Response(400, text="acme payment failed", request=request)
        raise httpx.HTTPStatusError("acme payment failed", request=request, response=response)

    monkeypatch.setattr(loaded, "read_transactions", http_400)
    with pytest.raises(loaded._ToolCallError) as rotated_caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    assert "acme" not in str(rotated_caught.value)
    assert "masked" in str(rotated_caught.value)


def test_run_stdio_does_not_force_owner_audience() -> None:
    from pathlib import Path

    text = Path(__file__).resolve().parents[1].joinpath("bin", "run-stdio").read_text()
    assert "NMR_SESSION_AUDIENCE=" not in text
