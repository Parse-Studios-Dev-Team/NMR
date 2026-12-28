"""NMR-540: payees that appear only in prose are scrubbed, ordinary words are not.

Vic's post-merge probes (F4, F5) at cb3e4d0. Fake payees only.
"""

from __future__ import annotations

import importlib
import json
import re

import privacy_gate

import pytest

_PROSE_LEAKS = (
    "Was acme paid?",
    "Was acme refunded?",
    "acme had been paid",
    "acme has been refunded",
    "acme was debited",
)
_PROSE_FIELDS = ("question", "detail", "spoken_answer")
_ORDINARY = (
    "the refund was paid",
    "the salary was paid",
    "the transfer was authorized",
    "from here to there",
    "the invoice was paid.",
    "invoice was paid",
    "payment was paid",
)


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _FakeEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload


def _text(content) -> str:
    block = content[0] if isinstance(content, list) else content[0][0]
    return block.text


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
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
def _restore(monkeypatch: pytest.MonkeyPatch):
    yield
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    import privacy_gate
    import server

    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    importlib.reload(server)


def _masked(loaded, field: str, sentence: str) -> str:
    return _text(loaded._tool_call_result("voice_query", {field: sentence}))


def test_payee_only_in_prose_is_scrubbed_in_question_detail_and_speech(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """F4: an unknown payee in passive or question prose does not survive."""
    loaded = _server(monkeypatch, tmp_path)
    for field in _PROSE_FIELDS:
        for sentence in _PROSE_LEAKS:
            text = _masked(loaded, field, sentence)
            assert "acme" not in text, f"{field}: {sentence!r} -> {text}"
            assert json.loads(text)[field] == "masked"


def test_ordinary_prose_is_not_rewritten_as_a_payee(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """F5: common nouns and place words stay written."""
    loaded = _server(monkeypatch, tmp_path)
    for sentence in _ORDINARY:
        text = _masked(loaded, "spoken_answer", sentence)
        parsed = json.loads(text)
        assert parsed["spoken_answer"] == "masked"
        assert sentence not in text


def test_known_payee_that_is_also_a_common_noun_is_still_scrubbed(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A ledger payee named refund is not left in place by the ordinary-word list."""
    loaded = _server(monkeypatch, tmp_path)
    import privacy_gate

    privacy_gate.note_payees(["refund"])
    text = _masked(loaded, "spoken_answer", "the refund was paid")
    assert "refund" not in text.lower()
    assert json.loads(text)["spoken_answer"] == "masked"


# Vic's re-test matrix. 12 controls already scrub on this branch (casing, NBSP,
# newline, the covered passive verbs, Unicode names). 23 variants still keep a
# fake payee: questions, objects, quotes, zero-width breaks, and multi-word
# names. 35 sentences x question/detail/spoken_answer = 105 field checks.
# The 23 ordinary sentences include the 7 that this branch rewrites.
_VIC_PAYEE_CASES = (
    ("Was acme paid?", "acme"),
    ("acme was debited", "acme"),
    ("acme had been paid", "acme"),
    ("acme has been refunded", "acme"),
    ("acme was charged", "acme"),
    ("acme is charged", "acme"),
    ("ACME was paid", "acme"),
    ("acme\u00a0was paid", "acme"),
    ("acme\nwas paid", "acme"),
    ("Jos\u00e9 was paid", "jos\u00e9"),
    ("Were acme authorized?", "acme"),
    ("M\u00fcller was paid", "m\u00fcller"),
    ("Has acme been paid?", "acme"),
    ("acme is paid", "acme"),
    ('Was "acme" paid?', "acme"),
    ("acme north was paid", "acme"),
    ("acme\u200b was paid", "acme"),
    ("we paid acme", "acme"),
    ("Was 'acme' paid?", "acme"),
    ("Was (acme) paid?", "acme"),
    ('"acme" was paid', "acme"),
    ("acme, was paid", "acme"),
    ("(acme) was paid", "acme"),
    ("we have paid acme", "acme"),
    ("acme got paid", "acme"),
    ("has acme been charged?", "acme"),
    ("acme will be paid", "acme"),
    ("did we pay acme?", "acme"),
    ("acme's invoice was paid", "acme"),
    ("please pay acme", "acme"),
    ("acme/north was paid", "acme"),
    ("Was acme, paid?", "acme"),
    ("paid acme yesterday", "acme"),
    ("acme\u200bwas paid", "acme"),
    ("acme and co was paid", "acme"),
)
_VIC_ORDINARY = (
    "the expense was paid",
    "the rent was paid",
    "the deposit was refunded",
    "the reimbursement was paid",
    "from now to later",
    "please proceed to checkout",
    "the refund was not paid",
    "the refund was paid",
    "the salary was paid",
    "the transfer was authorized",
    "from here to there",
    "the invoice was paid.",
    "invoice was paid",
    "payment was paid",
    "the receipt was paid",
    "the statement was paid",
    "the subscription was paid",
    "Please retry to continue.",
    "from today to tomorrow.",
    "Ready to assign.",
    "the bill was paid",
    "the fee was charged",
    "you may proceed",
)


def _field_value(loaded, field: str, sentence: str) -> str:
    parsed = json.loads(_masked(loaded, field, sentence))
    return str(parsed[field])


def test_vic_unknown_payee_matrix_hides_the_name_in_every_prose_field(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """105 field checks: an unknown fake payee does not survive a new phrasing."""
    assert len(_VIC_PAYEE_CASES) == 35
    assert len(_PROSE_FIELDS) == 3
    loaded = _server(monkeypatch, tmp_path)
    leaks: list[str] = []
    for field in _PROSE_FIELDS:
        for sentence, needle in _VIC_PAYEE_CASES:
            value = _field_value(loaded, field, sentence)
            if needle in value.lower():
                leaks.append(f"{field}: {sentence!r} -> {value!r}")
    assert leaks == []


def test_vic_ordinary_sentences_are_not_rewritten(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """23 ordinary sentences stay written in question, detail, and speech."""
    assert len(_VIC_ORDINARY) == 23
    loaded = _server(monkeypatch, tmp_path)
    changed: list[str] = []
    for field in _PROSE_FIELDS:
        for sentence in _VIC_ORDINARY:
            value = _field_value(loaded, field, sentence)
            if value != "masked":
                changed.append(f"{field}: {sentence!r} -> {value!r}")
    assert changed == []


# Vic r2. Five prose fields. Calendar objects, glued tokens, and rare ordinary words.
_R2_FIELDS = ("question", "detail", "reason", "spoken_answer", "answer")
_R2_CALENDAR_OBJECTS = (
    "we paid May",
    "we refunded Monday",
    "June refund",
    "June received payment",
    "we reimbursed Friday",
    "please credit Tuesday",
    "April has received payment",
)
_R2_CALENDAR_STILL_HIDDEN = (
    "Has May been paid?",
    "Has Monday been refunded?",
    "May was paid",
    "to May",
)
_R2_CALENDAR_KEPT = (
    "from May to June",
    "from Monday to Friday",
    "you may proceed",
)
_R2_COMPOUNDS = (
    ("we paid north2star", ("north2star",)),
    ("we paid cash.app", ("cash.app", "cash")),
    ("we paid ac_me", ("ac_me",)),
    ("we paid ac.me", ("ac.me",)),
    ("we paid acme42", ("acme42", "vendor42")),
    ("acme and co was paid", ("acme", "co")),
    ("acme & co was paid", ("acme", "co")),
    ("we paid acme and north star", ("acme", "north", "star")),
    ("we paid acme & north star", ("acme", "north", "star")),
    ("acme+co was paid", ("acme", "co")),
    ("acme@north was paid", ("acme", "north")),
    ("acme and the north was paid", ("acme", "north")),
    ("we paid acme and the north", ("acme", "north")),
    ("we paid acme, north", ("acme", "north")),
    ("we paid acme of north", ("acme", "north")),
    ("we paid acme the north", ("acme", "north")),
    ('we paid "acme" north', ("acme", "north")),
    ("we paid acme (north)", ("acme", "north")),
    ("we paid acme,co", ("acme", "co")),
    ("we paid cash.\u0430pp", ("cash",)),
    ("we paid acme\u200band\u200bnorth", ("acme", "north")),
)
_R2_ORDINARY_KEPT = (
    "the invoice was paid",
    "we paid the invoice",
    "the refund and the payment was paid",
    "Please retry to continue.",
)
_R2_RARE_ORDINARY = (
    "the honorarium was paid",
    "the disbursement was remitted",
    "the stipend was paid",
    "the remuneration was paid",
    "the refund was prorated",
    "the payment was amortized",
    "the emolument was paid",
    "the arrears were paid",
    "the usufruct was paid",
    "the indemnity was paid",
    "the payment was reversed",
    "the fee was waived",
    "the dividend was reinvested",
    "the payment was reconciled",
    "the invoice was overdue",
    "the transaction was backdated",
    "the subscription auto-renewed",
)


def _word_present(text: str, word: str) -> bool:
    return re.search(rf"(?i)(?<!\w){re.escape(word)}(?!\w)", text) is not None


def test_calendar_names_after_payment_verbs_are_masked(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A month or weekday in the object seat is a payee. Ranges and 'you may' stay."""
    loaded = _server(monkeypatch, tmp_path)
    leaks: list[str] = []
    for field in _R2_FIELDS:
        for sentence in _R2_CALENDAR_OBJECTS + _R2_CALENDAR_STILL_HIDDEN:
            value = _field_value(loaded, field, sentence)
            if value != "masked":
                leaks.append(f"{field}: {sentence!r} -> {value!r}")
        for sentence in _R2_CALENDAR_KEPT:
            value = _field_value(loaded, field, sentence)
            if value != "masked":
                leaks.append(f"{field}: {sentence!r} -> {value!r}")
    assert leaks == []


def test_glued_and_joined_payee_tokens_are_masked(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Digits, dots, underscores, and conjunctions do not leave part of a fake name."""
    loaded = _server(monkeypatch, tmp_path)
    leaks: list[str] = []
    for field in _R2_FIELDS:
        for sentence, parts in _R2_COMPOUNDS:
            value = _field_value(loaded, field, sentence)
            for part in parts:
                if _word_present(value, part):
                    leaks.append(f"{field}: {sentence!r} still has {part!r} -> {value!r}")
        for sentence in _R2_ORDINARY_KEPT:
            value = _field_value(loaded, field, sentence)
            if value != "masked":
                leaks.append(f"{field}: {sentence!r} -> {value!r}")
    assert leaks == []


def test_rare_ordinary_financial_words_stay_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Rare bookkeeping English is not rewritten as a payee."""
    loaded = _server(monkeypatch, tmp_path)
    changed: list[str] = []
    for field in _R2_FIELDS:
        for sentence in _R2_RARE_ORDINARY:
            value = _field_value(loaded, field, sentence)
            if value != "masked":
                changed.append(f"{field}: {sentence!r} -> {value!r}")
    assert changed == []


_GIVEN_NAME_PAYEES = (
    "target was paid",
    "we paid apple",
    "please refund shell",
    "john was paid",
    "we paid mary",
    "Has james been refunded?",
    "we paid north star",
    "invoice was paid",
    "payment was paid",
)


def test_ordinary_words_and_given_names_are_masked_in_free_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """the owner: do not guess. A payee that is also an English word is still masked."""
    loaded = _server(monkeypatch, tmp_path)
    for field in _R2_FIELDS:
        for sentence in _GIVEN_NAME_PAYEES:
            value = _field_value(loaded, field, sentence)
            assert value == "masked", f"{field}: {sentence!r} -> {value!r}"


def test_owner_session_keeps_free_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    loaded = _server(monkeypatch, tmp_path)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")

    class _Owner:
        token = "owner-token"
        credential_id = "owner-token"

        def me(self) -> dict:
            return {"id": "ada", "username": "ada", "role": "owner"}

    privacy_gate.bind_client(_Owner())
    for sentence in ("we paid target", "the invoice was paid", "Has acme been paid?"):
        value = _field_value(loaded, "spoken_answer", sentence)
        assert value == sentence
