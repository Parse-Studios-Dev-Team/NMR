"""AD-102: a non-owner privacy_status stays schema-valid when backups are unknown.

The pipeline's leaf scan joins short strings in one payload. ``yes`` and ``no``
are short, so they become Text-N whenever that join is not all dictionary words.
Collapsing every Text-N status to ``masked`` fails the fact-status enum, the
schema matches neither branch, and the tool returns Access denied. ``unknown``
is longer than that window, and a name-list pass can still tokenize it. The
server enum is copied back. A ledger status and any other status stay masked.
"""

from __future__ import annotations

import importlib
import json

import anyio
import jsonschema
import pytest
from mcp.shared.memory import create_connected_server_and_client_session


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


def _tokenize_unknown(value):
    """Stand-in for the pipeline: the word unknown becomes Text-N. Nothing else."""
    if isinstance(value, dict):
        return {key: _tokenize_unknown(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_tokenize_unknown(item) for item in value]
    if isinstance(value, str):
        if value == "unknown":
            return "Text-1"
        if "unknown" in value:
            return value.replace("unknown", "Text-1")
        return value
    return value


class _NameWordEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return _tokenize_unknown(payload)

    @staticmethod
    def restore_inbound(scope, arguments, runs_root=None):
        del scope, runs_root
        return arguments


def _privacy() -> dict:
    return {
        "facts": [
            {
                "topic": "backups",
                "status": "unknown",
                "statement": (
                    "Sealed status cannot be verified from this container. "
                    "Backups keep copies for up to about 12 weeks."
                ),
                "source": "docs:docs/ops/database-and-backups.md",
            },
            {
                "topic": "database at rest",
                "status": "no",
                "statement": "Whether the disk itself is encrypted is unknown.",
                "source": "code:docker-compose.yml",
            },
            {
                "topic": "login and auth",
                "status": "yes",
                "statement": "You have to sign in.",
                "source": "code:auth.py",
            },
        ],
        "public_internet": False,
        "public_internet_check": "best-effort",
        "public_internet_basis": "bind host is loopback",
        "status_means": "unknown means this check could not tell.",
        "plain_summary": "No backup dumps yet. The disk encryption is unknown.",
    }


class _Caller:
    def me(self) -> dict:
        return {"id": "editor", "username": "editor", "role": "editor", "is_automation": False}

    def privacy_status(self) -> dict:
        return _privacy()


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _NameWordEgress)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    loaded = importlib.reload(server)
    monkeypatch.setattr(loaded, "_agent_client", lambda: _Caller())
    return loaded


def test_non_owner_unknown_backup_status_matches_masked_schema(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A tokenized unknown fact status is still unknown, and the prose stays masked."""
    loaded = _server(monkeypatch, tmp_path)

    async def call():
        async with create_connected_server_and_client_session(loaded.server) as session:
            listed = await session.list_tools()
            schema = next(tool.outputSchema for tool in listed.tools if tool.name == "privacy_status")
            result = await session.call_tool("privacy_status", {})
            return schema, result

    schema, result = anyio.run(call)
    assert result.isError is False, result.content[0].text
    body = json.loads(result.content[0].text)
    assert body == result.structuredContent
    jsonschema.validate(instance=body, schema=schema)
    statuses = [fact["status"] for fact in body["facts"]]
    assert statuses == ["unknown", "no", "yes"]
    encoded = json.dumps(body)
    assert "Access denied" not in encoded
    assert "PRIVACY_GATE" not in encoded
    assert "Text-1" not in encoded
    assert "container" not in encoded
    assert "encrypted" not in encoded
    assert "sign in" not in encoded.lower()
    assert "loopback" not in encoded
    for fact in body["facts"]:
        assert fact["statement"] == "masked"
        assert fact["topic"] == "masked"
        assert fact["source"] == "masked"
    assert body["plain_summary"] == "masked"
    assert body["status_means"] == "masked"
    assert body["public_internet_check"] == "masked"
    assert body["public_internet_basis"] == "masked"
    assert body["public_internet"] is False


def test_tokenized_ledger_status_stays_masked_and_a_payee_does_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Fact statuses are the only status words copied back. A payee is not one."""
    _server(monkeypatch, tmp_path)
    import privacy_gate

    class _Egress:
        EgressBlocked = _Blocked

        @staticmethod
        def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
            del scope, runs_root, rows, purpose, keep, cells
            if isinstance(payload, dict) and payload.get("status") == "cleared":
                shown = dict(payload)
                shown["status"] = "Text-4"
                return shown
            if isinstance(payload, dict) and payload.get("status") == "Harbor Lane":
                shown = dict(payload)
                shown["status"] = "Text-9"
                return shown
            return payload

    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress)
    privacy_gate.bind_client(_Caller())
    ledger = privacy_gate.mask_result({"status": "cleared", "payee": "Harbor Lane"}, "verify")
    assert ledger["status"] == "masked"
    stuffed = privacy_gate.mask_result({"status": "Harbor Lane"}, "verify")
    assert stuffed["status"] == "masked"
    assert "Harbor" not in json.dumps(stuffed)
