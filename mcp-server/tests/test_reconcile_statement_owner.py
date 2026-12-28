"""reconcile_statement is owner-only. Masked calls get one closed refusal."""

import json

import privacy_gate
from tools import reconcile_statement

CLOSED = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to reconcile statements.",
}


class _BodyClient:
    def __init__(self, body: object) -> None:
        self.body = body
        self.payloads: list[object] = []

    def reconcile_statement(self, payload: dict) -> object:
        self.payloads.append(payload)
        return self.body


def test_every_masked_refusal_is_the_same_closed_body() -> None:
    leaky = {
        "status": 403,
        "code": "ACCESS_DENIED",
        "detail": "Demo Pay 500.00",
        "payee": "Demo Pay",
        "lines": [{"date": "2026-10-06", "amount": "500.00"}],
    }
    shapes = (
        {"account_id": 12, "opening_balance": "1e30", "statement": "Demo Pay 500.00"},
        {"account_id": 13, "period_start": "0001-01-01"},
        {},
    )
    seen = []
    for body in (leaky, {"status": 403, "code": "FORBIDDEN", "detail": "nope"}, CLOSED):
        client = _BodyClient(body)
        for payload in shapes:
            seen.append(reconcile_statement(client, payload))
    assert seen == [CLOSED] * len(seen)
    blob = json.dumps(seen)
    assert "Demo Pay" not in blob
    assert "500.00" not in blob
    assert "2026-10-06" not in blob


def test_closed_refusal_survives_the_second_mask() -> None:
    privacy_gate.bind_client(type("Me", (), {"me": lambda self: {"id": 2, "username": "louis", "role": "editor"}})())
    try:
        seen = privacy_gate.range_agent_payload(dict(CLOSED))
    finally:
        privacy_gate.bind_client(None)
    assert seen == CLOSED


def test_owner_run_is_returned_without_a_band_window(monkeypatch) -> None:
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    exact = {
        "run_id": 4,
        "account_id": 12,
        "matched_count": 1,
        "opening": {"statement": "1000.00", "ledger": "1000.00", "ok": True},
        "closing": {"statement": "987.50", "ledger": "987.50", "ok": True},
        "unmatched_statement": [
            {"handle": "Line-1", "date": "2026-10-06", "amount": "500.00", "payee": "Demo Pay"}
        ],
        "unmatched_ledger": [],
    }

    class _Owner(_BodyClient):
        def me(self) -> dict:
            return {"id": 1, "username": "owner", "role": "owner"}

    client = _Owner(exact)
    assert reconcile_statement(client, {"account_id": 12, "statement": "x"}) == exact
