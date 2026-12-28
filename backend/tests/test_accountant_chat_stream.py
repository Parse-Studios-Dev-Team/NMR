"""Accountant chat SSE. Ollama is mocked. Fixture books only."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.domain.generate import DEFAULT_MODEL
from test_accountant_chat import _install_ollama, _seed, _user


def _sse_events(response: Any) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for raw in response.iter_lines():
        line = raw.decode() if isinstance(raw, bytes) else raw
        if not line.startswith("data:"):
            continue
        events.append(json.loads(line[5:].strip()))
    return events


def _runway_then_answer(own: int):
    def first(body: dict[str, Any]) -> dict[str, Any]:
        return {
            "model": body.get("model"),
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "runway", "arguments": {"account_id": own}}}
                ],
            },
        }

    def second(body: dict[str, Any]) -> dict[str, Any]:
        floor = None
        for message in body.get("messages") or []:
            if message.get("role") != "tool" or message.get("name") != "runway":
                continue
            payload = json.loads(message["content"])
            floor = payload.get("cash_floor") or payload.get("starting_balance")
        assert floor, body
        return {
            "model": body.get("model"),
            "message": {"role": "assistant", "content": f"Cash floor is {floor}."},
        }

    return [first, second]


def test_stream_requires_authentication(client: TestClient) -> None:
    response = client.post(
        "/api/accountant/chat/stream",
        json={"messages": [{"role": "user", "content": "Will I make it to payday?"}]},
    )
    assert response.status_code == 401


def test_json_chat_stays_available_beside_the_stream(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    own, _other = _seed(db)
    headers = _user(client, "household", "owner", [own])
    _install_ollama(
        monkeypatch,
        [{"model": DEFAULT_MODEL, "message": {"role": "assistant", "content": "Hello."}}],
    )

    response = client.post(
        "/api/accountant/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Hello"}]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "Hello."
    assert response.headers["content-type"].startswith("application/json")


def test_stream_emits_thinking_then_calling_tool_then_done(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    own, _other = _seed(db)
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(own))
    headers = _user(client, "household", "owner", [own])
    _install_ollama(monkeypatch, _runway_then_answer(own))

    with client.stream(
        "POST",
        "/api/accountant/chat/stream",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Will I make it to payday?"}]},
    ) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["x-accel-buffering"] == "no"
        events = _sse_events(response)

    types = [event["type"] for event in events]
    assert types[0] == "status"
    assert events[0] == {"type": "status", "phase": "thinking", "label": "Thinking…"}
    calling = [event for event in events if event.get("phase") == "calling_tool"]
    assert calling == [
        {
            "type": "status",
            "phase": "calling_tool",
            "tool": "runway",
            "label": "Checking runway…",
        }
    ]
    assert types.index("status") < types.index("calling_tool") if "calling_tool" in types else True
    assert any(event["type"] in {"delta", "message"} for event in events)
    assert events[-1]["type"] == "done"
    assert events[-1]["model"] == DEFAULT_MODEL
    assert "Cash floor is" in events[-1]["reply"]
    thinking_at = next(i for i, event in enumerate(events) if event.get("phase") == "thinking")
    calling_at = next(i for i, event in enumerate(events) if event.get("phase") == "calling_tool")
    done_at = next(i for i, event in enumerate(events) if event["type"] == "done")
    assert thinking_at < calling_at < done_at


def test_stream_error_event_when_the_local_model_is_down(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    own, _other = _seed(db)
    headers = _user(client, "household", "owner", [own])
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    import app.domain.accountant_chat as chat
    import httpx

    def down(*_args: object, **_kwargs: object) -> None:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(chat.httpx, "post", down)

    with client.stream(
        "POST",
        "/api/accountant/chat/stream",
        headers=headers,
        json={"messages": [{"role": "user", "content": "What is available?"}]},
    ) as response:
        assert response.status_code == 200
        events = _sse_events(response)

    assert events[0]["phase"] == "thinking"
    assert events[-1] == {
        "type": "error",
        "detail": "The accountant isn't available on this computer right now.",
    }
