"""forecast_what_if and voice_query what-if are owner-only.

A masked caller can vary the hypothetical amount and still receives one closed
body, so the amount cannot be used to recover a balance.

Personal mode lets an owner agent through. Customer mode and every non-owner
stay on the closed refusal.
"""

import base64
import json

import privacy_gate
from tools import forecast_what_if, voice_query

PLANTED = "2310.55"
CLOSED = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to run what-if scenarios.",
}
OFFSETS = ("-2310.55", "-1310.55", "0.01", "2689.45", "100000.00")


class _RecordingClient:
    def __init__(self, body: object) -> None:
        self.body = body
        self.payloads: list[object] = []
        self.balance_reads = 0
        self.token = "not-a-jwt"

    def forecast_what_if(self, payload: dict) -> object:
        self.payloads.append(payload)
        return self.body

    def read_balances(self, params: dict) -> dict:
        del params
        self.balance_reads += 1
        return {
            "accounts": [{"id": 12, "available": PLANTED}],
        }


def test_varying_offsets_collapse_to_one_closed_body(monkeypatch) -> None:
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    bands = ("1000-5000", "500-1000", "5000-10000", "10000-50000")
    seen = []
    calls = 0
    for amount in OFFSETS:
        band = bands[calls % len(bands)]
        calls += 1
        leaky = {
            "status": 403,
            "code": "ACCESS_DENIED",
            "detail": f"baseline {PLANTED} band {band}",
            "baseline_projected": PLANTED,
            "what_if_projected": band,
            "answer": f"The balance is {PLANTED}.",
        }
        client = _RecordingClient(leaky)
        privacy_gate.bind_client(client)
        try:
            seen.append(
                forecast_what_if(
                    client,
                    {
                        "account_id": 12,
                        "horizon_date": "2026-12-31",
                        "items": [{"amount": amount, "start": "2026-12-01", "cadence": "once"}],
                    },
                )
            )
            seen.append(
                voice_query(
                    client,
                    {
                        "question": f"what if I spend {amount}",
                        "account_id": 12,
                        "what_if": [{"amount": amount, "start": "2026-12-01"}],
                    },
                )
            )
            seen.append(
                voice_query(
                    client,
                    {
                        "question": f"hypothetical purchase of {amount}",
                        "account_id": 12,
                    },
                )
            )
        finally:
            privacy_gate.bind_client(None)
        assert client.payloads == []
        assert client.balance_reads == 0
    assert seen == [CLOSED] * len(seen)
    blob = json.dumps(seen)
    assert PLANTED not in blob
    assert "1000-5000" not in blob
    assert "5000-10000" not in blob


def test_closed_refusal_survives_the_second_mask() -> None:
    privacy_gate.bind_client(type("Me", (), {"me": lambda self: {"id": 2, "username": "louis", "role": "editor"}})())
    try:
        seen = privacy_gate.range_agent_payload(dict(CLOSED))
    finally:
        privacy_gate.bind_client(None)
    assert seen == CLOSED


def test_owner_forecast_is_returned_without_a_band(monkeypatch) -> None:
    exact = {
        "account_id": 12,
        "horizon_date": "2026-12-31",
        "baseline_projected": PLANTED,
        "what_if_projected": "2210.55",
        "low_point": {"date": "2026-12-01", "projected": "2210.55"},
        "answer": "On 2026-12-31 the projected balance is in the 1000-5000 range.",
    }

    class _Owner:
        token = "owner-password"
        calls = 0

        def forecast_what_if(self, payload: dict) -> dict:
            del payload
            self.calls += 1
            return exact

        def me(self) -> dict:
            return {"id": 1, "username": "owner", "role": "owner", "is_automation": False}

    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    client = _Owner()
    privacy_gate.bind_client(client)
    try:
        assert forecast_what_if(client, {"account_id": 12, "items": [{"amount": "-100.00"}]}) == exact
        spoken = voice_query(
            client,
            {
                "question": "What if we hire?",
                "account_id": 12,
                "horizon": "2026-12-31",
                "what_if": [{"amount": "-100.00", "start": "2026-12-01"}],
            },
        )
    finally:
        privacy_gate.bind_client(None)
    assert client.calls == 2
    assert spoken["ok"] is True
    assert spoken["forecast"]["baseline_projected"] == PLANTED


def _agent_jwt() -> str:
    payload = json.dumps({"agt": True, "sub": "1"}).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return f"header.{body}.sig"


def _personal(monkeypatch) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")


class _AgentCaller:
    def __init__(self, role: str, body: object) -> None:
        self.role = role
        self.token = _agent_jwt()
        self.credential_id = "owner-credential"
        self.body = body
        self.calls = 0

    def forecast_what_if(self, payload: dict) -> object:
        del payload
        self.calls += 1
        return self.body

    def me(self) -> dict:
        return {"id": 1, "username": "admin", "role": self.role, "is_automation": False}


def test_personal_owner_agent_what_if_returns_the_forecast(monkeypatch) -> None:
    _personal(monkeypatch)
    exact = {
        "account_id": 12,
        "horizon_date": "2026-12-31",
        "baseline_projected": PLANTED,
        "what_if_projected": "2210.55",
        "low_point": {"date": "2026-12-01", "projected": "2210.55"},
        "answer": "On 2026-12-31 the projected balance is 2210.55.",
    }
    client = _AgentCaller("owner", exact)
    privacy_gate.bind_client(client)
    try:
        assert forecast_what_if(client, {"account_id": 12, "items": [{"amount": "-100.00"}]}) == exact
    finally:
        privacy_gate.bind_client(None)
    assert client.calls == 1


def test_personal_bootstrap_admin_agent_what_if_returns_the_forecast(monkeypatch) -> None:
    """The bootstrap admin is a normal owner in personal mode."""
    _personal(monkeypatch)
    exact = {"baseline_projected": PLANTED, "what_if_projected": "2210.55", "answer": "2210.55"}
    client = _AgentCaller("super_admin", exact)
    privacy_gate.bind_client(client)
    try:
        assert forecast_what_if(client, {"account_id": 12, "items": [{"amount": "-100.00"}]}) == exact
    finally:
        privacy_gate.bind_client(None)
    assert client.calls == 1


def test_personal_editor_agent_what_if_stays_closed(monkeypatch) -> None:
    _personal(monkeypatch)
    client = _AgentCaller("editor", {"baseline_projected": PLANTED, "answer": PLANTED})
    privacy_gate.bind_client(client)
    try:
        seen = forecast_what_if(client, {"account_id": 12, "items": [{"amount": "-100.00"}]})
    finally:
        privacy_gate.bind_client(None)
    assert seen == CLOSED
    assert client.calls == 0
    assert PLANTED not in json.dumps(seen)


def test_customer_owner_agent_what_if_stays_closed(monkeypatch) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    client = _AgentCaller("owner", {"baseline_projected": PLANTED, "answer": PLANTED})
    privacy_gate.bind_client(client)
    try:
        seen = forecast_what_if(client, {"account_id": 12, "items": [{"amount": "-100.00"}]})
    finally:
        privacy_gate.bind_client(None)
    assert seen == CLOSED
    assert client.calls == 0
