"""One bounded nudge when a local model narrates a check and skips the tool."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.domain.generate import DEFAULT_MODEL
from test_accountant_chat import _install_ollama, _seed, _user

FAKE_OUT = (
    "I can check your runway to see if you make it to payday balances and projected cash flow."
)


def _nudge_script(own: int) -> list[Any]:
    def first(_body: dict[str, Any]) -> dict[str, Any]:
        return {
            "model": DEFAULT_MODEL,
            "message": {"role": "assistant", "content": FAKE_OUT},
        }

    def second(body: dict[str, Any]) -> dict[str, Any]:
        blob = json.dumps(body.get("messages") or [])
        assert "invoke" in blob.lower() or "tool" in blob.lower()
        assert FAKE_OUT in blob
        return {
            "model": DEFAULT_MODEL,
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "runway", "arguments": {"account_id": own}}}
                ],
            },
        }

    def third(body: dict[str, Any]) -> dict[str, Any]:
        floor = None
        for message in body.get("messages") or []:
            if message.get("role") != "tool" or message.get("name") != "runway":
                continue
            payload = json.loads(message["content"])
            floor = payload.get("starting_balance") or payload.get("cash_floor")
        assert floor, body
        return {
            "model": DEFAULT_MODEL,
            "message": {
                "role": "assistant",
                "content": f"Starting balance is {floor}.",
            },
        }

    return [first, second, third]


def test_payday_fake_out_is_nudged_once_into_a_real_tool_call(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    own, _other = _seed(db)
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(own))
    headers = _user(client, "household", "owner", [own])
    calls = _install_ollama(monkeypatch, _nudge_script(own))

    response = client.post(
        "/api/accountant/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Will I make it to payday?"}]},
    )

    assert response.status_code == 200, response.text
    assert FAKE_OUT not in response.json()["reply"]
    assert "Starting balance is" in response.json()["reply"]
    assert len(calls) == 3
    nudge = json.dumps(calls[1]["json"]["messages"])
    assert "runway" in nudge.lower() or "tool" in nudge.lower()


def test_a_second_fake_out_is_not_nudged_again(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    own, _other = _seed(db)
    headers = _user(client, "household", "owner", [own])
    calls = _install_ollama(
        monkeypatch,
        [
            {"model": DEFAULT_MODEL, "message": {"role": "assistant", "content": FAKE_OUT}},
            {
                "model": DEFAULT_MODEL,
                "message": {
                    "role": "assistant",
                    "content": "Let me check your runway again.",
                },
            },
        ],
    )

    response = client.post(
        "/api/accountant/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Will I make it to payday?"}]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "Let me check your runway again."
    assert len(calls) == 2


def test_greeting_without_a_tool_call_is_not_nudged(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    own, _other = _seed(db)
    headers = _user(client, "household", "owner", [own])
    calls = _install_ollama(
        monkeypatch,
        [{"model": DEFAULT_MODEL, "message": {"role": "assistant", "content": "Hello. How can I help?"}}],
    )

    response = client.post(
        "/api/accountant/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Hello"}]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "Hello. How can I help?"
    assert len(calls) == 1


def test_stream_also_nudges_a_payday_fake_out(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    own, _other = _seed(db)
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(own))
    headers = _user(client, "household", "owner", [own])
    _install_ollama(monkeypatch, _nudge_script(own))

    with client.stream(
        "POST",
        "/api/accountant/chat/stream",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Will I make it to payday?"}]},
    ) as response:
        assert response.status_code == 200, response.read()
        payloads = []
        for raw in response.iter_lines():
            line = raw.decode() if isinstance(raw, bytes) else raw
            if line.startswith("data:"):
                payloads.append(json.loads(line[5:].strip()))

    assert payloads[-1]["type"] == "done"
    assert "Starting balance is" in payloads[-1]["reply"]
    assert any(event.get("tool") == "runway" for event in payloads)
