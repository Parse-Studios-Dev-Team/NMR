"""Sweep leftover Ready to assign into Savings without touching RTA math."""

from app.demo_seed import _sweep_ready_to_assign


class _Resp:
    def __init__(self, body: dict, status: int = 200) -> None:
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self) -> dict:
        return self._body


class _FakeClient:
    def __init__(self, rta: str, envelopes: list[dict]) -> None:
        self.rta = rta
        self.envelopes = envelopes
        self.puts: list[dict] = []

    def get(self, path: str, headers=None, params=None) -> _Resp:
        return _Resp({"ready_to_assign": self.rta, "envelopes": self.envelopes})

    def put(self, path: str, headers=None, json=None) -> _Resp:
        self.puts.append(json)
        return _Resp({"ok": True})


def test_sweep_ready_to_assign_adds_remaining_to_existing_savings() -> None:
    client = _FakeClient("80.00", [{"category": "Savings", "assigned": "20.00"}])
    _sweep_ready_to_assign(client, {}, 1, "2026-09")
    assert client.puts == [
        {
            "account_id": 1,
            "month": "2026-09",
            "category": "Savings",
            "assigned": "100.00",
        }
    ]


def test_sweep_ready_to_assign_creates_savings_when_missing() -> None:
    client = _FakeClient("65.50", [{"category": "Groceries", "assigned": "200.00"}])
    _sweep_ready_to_assign(client, {}, 3, "2026-09")
    assert client.puts == [
        {
            "account_id": 3,
            "month": "2026-09",
            "category": "Savings",
            "assigned": "65.50",
        }
    ]


def test_sweep_ready_to_assign_skips_when_already_zero() -> None:
    client = _FakeClient("0.00", [{"category": "Savings", "assigned": "40.00"}])
    _sweep_ready_to_assign(client, {}, 1, "2026-09")
    assert client.puts == []
