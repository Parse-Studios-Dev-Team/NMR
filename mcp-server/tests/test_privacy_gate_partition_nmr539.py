"""NMR-539: every scrub path uses the caller's vault, and a failed me() masks.

Vic's post-merge probes (F2, F3) at cb3e4d0. Fake payees only.
"""

from __future__ import annotations

import importlib
import json

import httpx
import pytest


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _Caller:
    def __init__(self, secret: str, user: str, *, me_fails: bool = False) -> None:
        self.secret_id = secret
        self.credential_id = secret
        self.token = f"{secret}.not.jwt"
        self.user = user
        self.me_fails = me_fails
        self.ledger_reads = 0

    def me(self) -> dict:
        if self.me_fails:
            raise RuntimeError("503")
        return {"id": self.user, "username": self.user, "role": "editor"}

    def list_accounts(self) -> list[dict]:
        return [{"id": 1}]

    def list_categories(self) -> list[dict]:
        return []

    def read_transactions(self, _params: dict) -> dict:
        self.ledger_reads += 1
        if self.me_fails:
            request = httpx.Request("GET", "http://nmr.invalid/transactions")
            response = httpx.Response(400, text="acme payment failed", request=request)
            raise httpx.HTTPStatusError("acme payment failed", request=request, response=response)
        return {
            "entries": [{"id": 1, "payee": "acme", "amount": "-1.00"}],
            "total": 1,
            "has_more": False,
        }


class _PartitionEgress:
    """Token map per scope argument. Another scope cannot restore these tokens."""

    EgressBlocked = _Blocked

    def __init__(self) -> None:
        self.partitions: dict[str, dict[str, str]] = {}
        self.saved: dict[str, list[tuple[str, str]]] = {}
        self.calls: list[tuple[str, str]] = []

    def mask_outbound(self, scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del runs_root, purpose, keep, cells
        self.calls.append(("out", scope))
        mapping = self.partitions.setdefault(scope, {})
        learned = [row.get("payee") for row in (rows or []) if isinstance(row, dict) and row.get("payee")]

        def token_for(payee: str) -> str:
            for token, original in mapping.items():
                if original == payee:
                    return token
            token = f"Vendor-{len(mapping) + 1}"
            mapping[token] = payee
            return token

        def walk(obj):
            if isinstance(obj, dict):
                out = {}
                for key, value in obj.items():
                    if key == "payee" and isinstance(value, str) and value.strip():
                        out[key] = token_for(value)
                    else:
                        out[key] = walk(value)
                return out
            if isinstance(obj, list):
                return [walk(item) for item in obj]
            return obj

        masked = walk(payload)
        for payee in learned:
            token_for(str(payee))
        return masked

    def restore_inbound(self, scope, arguments, runs_root=None):
        del runs_root
        self.calls.append(("in", scope))
        mapping = self.partitions.get(scope, {})

        def walk(obj):
            if isinstance(obj, dict):
                return {key: walk(value) for key, value in obj.items()}
            if isinstance(obj, list):
                return [walk(item) for item in obj]
            if isinstance(obj, str) and obj in mapping:
                return mapping[obj]
            return obj

        return walk(arguments)

    def vault_api(self):
        egress = self

        class _Vault:
            @staticmethod
            def load(_root, partition):
                egress.calls.append(("load", partition))

                class _Tok:
                    def __init__(self) -> None:
                        self.partition = partition
                        self.forward = list(egress.saved.get(partition, []))

                    def learn_rows(self, rows) -> None:
                        for row in rows:
                            payee = row.get("payee") if isinstance(row, dict) else None
                            if payee:
                                self.forward.append(("Vendor", str(payee)))

                return _Tok()

            @staticmethod
            def save(_root, tok) -> None:
                egress.saved[tok.partition] = list(tok.forward)

        return _Vault

    @property
    def vault(self):
        return self.vault_api()


def _text(content) -> str:
    block = content[0] if isinstance(content, list) else content[0][0]
    return block.text


def _server(monkeypatch: pytest.MonkeyPatch, tmp_path, egress: _PartitionEgress):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_PRIVACY_SCOPE", "louis")
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    import privacy_gate
    import server

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: egress)
    privacy_gate.bind_client(None)
    return importlib.reload(server), privacy_gate


@pytest.fixture(autouse=True)
def _restore(monkeypatch: pytest.MonkeyPatch):
    yield
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.delenv("NMR_PRIVACY_SCOPE", raising=False)
    import privacy_gate
    import server

    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    importlib.reload(server)


def test_outbound_and_inbound_use_the_caller_partition(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """F2: mask and restore pass the caller partition, not the shared base scope."""
    egress = _PartitionEgress()
    _loaded, privacy_gate = _server(monkeypatch, tmp_path, egress)
    caller = _Caller("agent-a", "user-a")
    privacy_gate.bind_client(caller)
    privacy_gate.mask_result({"payee": "acme", "amount": "-1.00"}, "outbound")
    privacy_gate.unmask_arguments({"from": "Vendor-1"})
    expected = privacy_gate.vault_scope()
    assert expected != privacy_gate.scope()
    assert "user-a" in expected
    assert ("out", expected) in egress.calls
    assert ("in", expected) in egress.calls
    assert ("out", privacy_gate.scope()) not in egress.calls
    assert ("in", privacy_gate.scope()) not in egress.calls


def test_cross_caller_400_does_not_restore_the_other_callers_payee(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """F2: caller B's inbound restore and 400 detail do not reveal caller A's payee."""
    import anyio

    egress = _PartitionEgress()
    loaded, privacy_gate = _server(monkeypatch, tmp_path, egress)
    monkeypatch.setattr(privacy_gate, "prime", lambda _client: None)
    caller_a = _Caller("agent-a", "user-a")
    privacy_gate.bind_client(caller_a)
    masked = json.loads(
        _text(
            loaded._tool_call_result(
                "list_transactions",
                {"entries": [{"payee": "acme", "amount": "-1.00"}]},
            )
        )
    )
    token = masked["entries"][0]["payee"]
    assert token.startswith("Vendor-")

    received: list[dict] = []

    def read_transactions(_client, params):
        received.append(dict(params))
        detail = f"{params.get('from')} recorded"
        request = httpx.Request("GET", "http://nmr.invalid/transactions")
        response = httpx.Response(400, text=detail, request=request)
        raise httpx.HTTPStatusError(detail, request=request, response=response)

    caller_b = _Caller("agent-b", "user-b")
    monkeypatch.setattr(loaded, "_agent_client", lambda: caller_b)
    monkeypatch.setattr(loaded, "read_transactions", read_transactions)
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1, "from": token})
    assert received == []
    assert "acme" not in str(caught.value)
    assert "ACCESS_DENIED" in str(caught.value)


def test_seed_entrypoint_uses_the_caller_partition(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """F2: seed_vault.main binds the authenticated caller before teaching the vault."""
    egress = _PartitionEgress()
    _loaded, privacy_gate = _server(monkeypatch, tmp_path, egress)
    import seed_vault

    caller = _Caller("agent-a", "user-a")
    monkeypatch.setattr(seed_vault, "_agent_client", lambda: caller)
    monkeypatch.setattr(
        seed_vault,
        "collect",
        lambda _client, months_back=36, today=None: [
            ("ledger", {"entries": [{"payee": "acme", "amount": "-1.00"}]})
        ],
    )
    assert seed_vault.main() == 0
    privacy_gate.bind_client(caller)
    partition = privacy_gate.vault_scope()
    assert ("Vendor", "acme") in egress.saved.get(partition, [])
    masked = privacy_gate.mask_result({"description": "acme recorded"}, "after-seed")
    assert "acme" not in json.dumps(masked)


def test_failed_identity_lookup_masks_the_error_detail(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """F3: me() failing after rotation does not fall back to an empty scrub bucket."""
    import anyio

    egress = _PartitionEgress()
    loaded, privacy_gate = _server(monkeypatch, tmp_path, egress)
    first = _Caller("agent-a", "user-1")
    privacy_gate.bind_client(first)
    privacy_gate.prime(first)
    assert "acme" in privacy_gate.known_payees("1")

    rotated = _Caller("agent-a", "user-1", me_fails=True)
    monkeypatch.setattr(loaded, "_agent_client", lambda: rotated)

    def read_transactions(client, params):
        return client.read_transactions(params)

    monkeypatch.setattr(loaded, "read_transactions", read_transactions)
    with pytest.raises(loaded._ToolCallError) as caught:
        anyio.run(loaded.call_tool, "read_transactions", {"account_id": 1})
    body = str(caught.value)
    assert "acme" not in body
    assert "acme payment failed" not in body
    assert rotated.ledger_reads >= 1
