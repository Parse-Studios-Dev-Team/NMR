"""Stateless privacy-gate handles. Fake callers and merchants only.

Handles are AES-GCM seals. Nothing in this file is a real credential.
"""

from __future__ import annotations

import base64
import json
import logging
import statistics
import time
from typing import Any

import pytest

import handle_seal
import privacy_gate
import tracing

_GENERIC = {"status": 404, "code": "ACCESS_DENIED", "detail": "Access denied"}
_WRITE_REFUSAL = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}


def _key(byte: int) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode("ascii")


def _install_keys(monkeypatch: pytest.MonkeyPatch, *, ttl: str = "300") -> None:
    monkeypatch.setenv("NMR_HANDLE_KEYS", f"k1:{_key(11)},k2:{_key(22)}")
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k1")
    monkeypatch.delenv("NMR_HANDLE_PREVIOUS_KEY_ID", raising=False)
    monkeypatch.delenv("NMR_HANDLE_ROTATED_AT", raising=False)
    monkeypatch.delenv("NMR_HANDLE_REVOKED_KEY_IDS", raising=False)
    monkeypatch.setenv("NMR_HANDLE_TTL_SECONDS", ttl)
    monkeypatch.delenv("NMR_HANDLE_KEY_FILE", raising=False)


class _Caller:
    def __init__(self, secret: str, user: str, *, allow: bool = True) -> None:
        self.secret_id = secret
        self.credential_id = secret
        self.token = f"{secret}-not-jwt"
        self.user = user
        self.allow = allow
        self.fetches: list[int] = []

    def me(self) -> dict[str, str]:
        return {"id": self.user, "username": self.user, "role": "editor"}

    def get_transaction(self, entry_id: int) -> dict[str, Any]:
        self.fetches.append(entry_id)
        if not self.allow:
            return {"status": 404, "code": "ACCESS_DENIED", "detail": "Access denied"}
        return {"id": entry_id, "payee": "Shop", "amount": "-4.00"}


def _bind(caller: _Caller) -> None:
    privacy_gate.bind_client(caller)


def _mint(caller: _Caller, *, kind: str = "ledger", real_id: int | None = 42) -> str:
    _bind(caller)
    return privacy_gate._mint_handle(
        {"payee": "Vendor", "amount": "-0-10"},
        kind=kind,
        real_id=real_id,
    )


def _read(handle: str) -> dict[str, Any] | None:
    return privacy_gate.masked_row_result("get_transaction", {"id": handle})


def _shop_token(caller: _Caller) -> str:
    """Caller-bound HMAC of the payee `_Caller.get_transaction` returns."""
    return privacy_gate.payee_token(
        "Shop",
        caller=caller.user,
        credential="cid:" + caller.credential_id,
    )


@pytest.fixture(autouse=True)
def _keys(monkeypatch: pytest.MonkeyPatch):
    _install_keys(monkeypatch)
    privacy_gate.bind_client(None)
    privacy_gate._memories.clear()
    yield
    privacy_gate.bind_client(None)
    privacy_gate.drop_process_caches()


def test_valid_round_trip_refetches_with_the_caller_credential() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    assert privacy_gate.looks_like_sealed_handle(handle)
    assert isinstance(handle, str) and not handle.isdigit()
    opened = _read(handle)
    assert opened is not None
    assert opened["id"] == handle
    assert opened["payee"] == _shop_token(caller)
    assert opened["payee"].startswith("Vendor-")
    assert "Shop" not in json.dumps(opened)
    assert opened["amount"] == "-0-10"
    assert caller.fetches == [42]
    assert "Shop" not in json.dumps(opened)


def test_forged_and_tampered_handles_share_one_error() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    key_id, nonce, ciphertext = handle_seal.split_token(handle)
    flipped = bytearray(ciphertext)
    flipped[0] ^= 0x01
    tampered = handle_seal.pack_token(key_id, nonce, bytes(flipped))
    other_id = b"k2".ljust(handle_seal.KEY_ID_LEN, b"\x00")
    swapped = handle_seal.pack_token(other_id, nonce, ciphertext)
    forged = _read(2**30 + 17)
    bit = _read(tampered)
    wrong_key = _read(swapped)
    assert forged == bit == wrong_key == _GENERIC
    assert caller.fetches == []


def test_expired_handle_and_ttl_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1_700_000_000}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    clock["now"] = 1_700_000_000 + 300 - 1
    assert _read(handle)["id"] == handle
    first_fetches = list(caller.fetches)
    clock["now"] = 1_700_000_000 + 300
    assert _read(handle) == _GENERIC
    clock["now"] = 1_700_000_000 + 299
    again = _read(handle)
    assert again is not None and again["id"] == handle
    assert caller.fetches == first_fetches + [42]


def test_using_a_handle_does_not_extend_its_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1_700_000_000}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    clock["now"] = 1_700_000_000 + 299
    assert _read(handle)["id"] == handle
    clock["now"] = 1_700_000_000 + 300
    assert _read(handle) == _GENERIC


def test_ttl_above_ten_minutes_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_HANDLE_TTL_SECONDS", "601")
    with pytest.raises(privacy_gate.GateError):
        privacy_gate.configured_handle_ttl()
    monkeypatch.setenv("NMR_HANDLE_TTL_SECONDS", "600")
    assert privacy_gate.configured_handle_ttl() == 600
    monkeypatch.delenv("NMR_HANDLE_TTL_SECONDS", raising=False)
    assert privacy_gate.configured_handle_ttl() == 300


def test_cross_caller_and_cross_credential_are_rejected() -> None:
    owner = _Caller("agent-a", "user-a")
    handle = _mint(owner, real_id=42)
    other_user = _Caller("agent-a", "user-b")
    _bind(other_user)
    cross_caller = _read(handle)
    other_secret = _Caller("agent-b", "user-a")
    _bind(other_secret)
    cross_credential = _read(handle)
    _bind(owner)
    assert cross_caller == cross_credential == _GENERIC
    assert other_user.fetches == []
    assert other_secret.fetches == []
    assert _read(handle)["id"] == handle


def test_revoked_credential_is_the_generic_error() -> None:
    caller = _Caller("agent-a", "user-a", allow=False)
    handle = _mint(caller, real_id=42)
    assert _read(handle) == _GENERIC
    assert caller.fetches == [42]


def test_handle_survives_a_simulated_restart() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    privacy_gate.drop_process_caches()
    privacy_gate._memories.clear()
    _bind(caller)
    opened = _read(handle)
    assert opened is not None and opened["id"] == handle
    assert caller.fetches == [42]


def test_handle_survives_restart_when_only_the_key_file_remains(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    key_file = tmp_path / "handle-keys.json"
    key_file.write_text(
        json.dumps({"active": "k1", "keys": {"k1": _key(11)}}),
        encoding="utf-8",
    )
    key_file.chmod(0o600)
    monkeypatch.delenv("NMR_HANDLE_KEYS", raising=False)
    monkeypatch.delenv("NMR_HANDLE_ACTIVE_KEY_ID", raising=False)
    monkeypatch.setenv("NMR_HANDLE_KEY_FILE", str(key_file))
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    privacy_gate.drop_process_caches()
    _bind(caller)
    assert _read(handle)["id"] == handle
    assert key_file.stat().st_mode & 0o077 == 0
    if str(handle) in key_file.read_text(encoding="utf-8"):
        raise AssertionError("sealed handle was written next to the key")


def test_previous_key_works_inside_grace_and_fails_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Grace is one TTL from rotation. The handle's own expiry is later."""
    clock = {"now": 1_700_000_500}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    monkeypatch.setenv("NMR_HANDLE_TTL_SECONDS", "600")
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k2")
    monkeypatch.setenv("NMR_HANDLE_PREVIOUS_KEY_ID", "k1")
    monkeypatch.setenv("NMR_HANDLE_ROTATED_AT", "1700000000")
    clock["now"] = 1_700_000_000 + 600 - 1
    assert _read(handle)["id"] == handle
    clock["now"] = 1_700_000_000 + 600
    assert _read(handle) == _GENERIC


def test_emergency_revoke_drops_a_key_inside_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1_700_000_000}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    monkeypatch.setenv("NMR_HANDLE_TTL_SECONDS", "600")
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k2")
    monkeypatch.setenv("NMR_HANDLE_PREVIOUS_KEY_ID", "k1")
    monkeypatch.setenv("NMR_HANDLE_ROTATED_AT", "1700000000")
    clock["now"] = 1_700_000_000 + 10
    assert _read(handle)["id"] == handle
    monkeypatch.setenv("NMR_HANDLE_REVOKED_KEY_IDS", "k1")
    assert _read(handle) == _GENERIC


def test_nonces_are_unique_across_many_handles() -> None:
    caller = _Caller("agent-a", "user-a")
    nonces = set()
    for index in range(64):
        handle = _mint(caller, real_id=1000 + index)
        _key_id, nonce, _ciphertext = handle_seal.split_token(handle)
        assert len(nonce) == 12
        nonces.add(nonce)
    assert len(nonces) == 64


def test_payee_tokens_are_caller_bound_and_only_nfkc_casefold() -> None:
    cafe_composed = "caf\u00e9"
    cafe_decomposed = "cafe\u0301"
    ligature = "\ufb01"
    assert privacy_gate.payee_token("Acme", caller="user-a") == privacy_gate.payee_token(
        "acme", caller="user-a"
    )
    assert privacy_gate.payee_token("ACME", caller="user-a") == privacy_gate.payee_token(
        "acme", caller="user-a"
    )
    assert privacy_gate.payee_token(cafe_composed, caller="user-a") == privacy_gate.payee_token(
        cafe_decomposed, caller="user-a"
    )
    assert privacy_gate.payee_token(ligature, caller="user-a") == privacy_gate.payee_token(
        "FI", caller="user-a"
    )
    assert privacy_gate.payee_token("Stra\u00dfe", caller="user-a") == privacy_gate.payee_token(
        "STRASSE", caller="user-a"
    )
    base = privacy_gate.payee_token("Acme", caller="user-a")
    assert base != privacy_gate.payee_token("Acme.", caller="user-a")
    assert base != privacy_gate.payee_token("Acme ", caller="user-a")
    assert base != privacy_gate.payee_token(" Acme", caller="user-a")
    assert base != privacy_gate.payee_token("Acme Store", caller="user-a")
    assert base != privacy_gate.payee_token("AcmeX", caller="user-a")
    assert base != privacy_gate.payee_token("Acme", caller="user-b")
    assert not hasattr(privacy_gate, "_caller_vault_payees")
    assert not hasattr(privacy_gate, "_row_handles")


def test_failure_bodies_match_and_local_open_timing_is_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = {"now": 1_700_000_000}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    caller = _Caller("agent-a", "user-a")
    real = _mint(caller, real_id=42)
    filler = _mint(caller, real_id=None)
    key_id, nonce, ciphertext = handle_seal.split_token(real)
    tampered = handle_seal.pack_token(key_id, nonce, bytes([ciphertext[0] ^ 0x01]) + ciphertext[1:])
    clock["now"] = 1_700_000_000 + 300
    expired_real = _read(real)
    expired_filler = _read(filler)
    clock["now"] = 1_700_000_000
    _bind(_Caller("agent-b", "user-b"))
    cross_real = _read(real)
    cross_filler = _read(filler)
    _bind(caller)
    forged = _read(2**30 + 19)
    tampered_body = _read(tampered)
    assert (
        expired_real
        == expired_filler
        == cross_real
        == cross_filler
        == forged
        == tampered_body
        == _GENERIC
    )

    def _elapsed(token: int, who: _Caller) -> float:
        _bind(who)
        started = time.perf_counter()
        for _ in range(8):
            handle_seal.open_token(
                token,
                handle_seal.load_config(None),
                caller=who.user,
                credential="cid:" + who.credential_id,
                kind="ledger",
            )
        return time.perf_counter() - started

    stranger = _Caller("agent-z", "user-z")
    real_times = [_elapsed(real, stranger) for _ in range(7)]
    filler_times = [_elapsed(filler, stranger) for _ in range(7)]
    ratio = statistics.median(real_times) / statistics.median(filler_times)
    assert 0.25 <= ratio <= 4


def test_handles_stay_out_of_logs_audit_and_traces(
    monkeypatch: pytest.MonkeyPatch, tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    caplog.set_level(logging.DEBUG)
    denied = _read(2**30 + 23)
    assert denied == _GENERIC
    blob = caplog.text + json.dumps(denied)
    assert str(handle) not in blob
    assert _key(11) not in blob
    seen: list[dict[str, Any]] = []
    token = tracing._record_hook.set(seen.append)
    try:
        with tracing.tool_span("get_transaction"):
            tracing.finish_ok({"id": handle, "entries": [{"id": handle, "payee": "Vendor"}]})
    finally:
        tracing._record_hook.reset(token)
    exported = json.dumps(seen)
    assert str(handle) not in exported
    audit = tmp_path / "privacy" / "audit.log"
    audit.write_text("purpose=mcp:get_transaction raw_hits=0\n", encoding="utf-8")
    assert str(handle) not in audit.read_text(encoding="utf-8")
    for path in (tmp_path / "privacy").rglob("*"):
        if not path.is_file() or path.name == "handle-keys.json":
            continue
        assert str(handle) not in path.read_text(encoding="utf-8")


def test_writes_refuse_handle_resolution() -> None:
    caller = _Caller("agent-a", "user-a")
    ledger = _mint(caller, kind="ledger", real_id=42)
    proposal = _mint(caller, kind="proposal", real_id=77)
    debt = _mint(caller, kind="debt", real_id=3)
    account = _mint(caller, kind="account", real_id=6)
    category = _mint(caller, kind="category", real_id=9)
    _bind(caller)
    writes = {
        "update_transaction": {"id": ledger, "memo": "note"},
        "delete_transaction": {"id": ledger, "confirm": True},
        "categorize_rows": {"rows": [{"id": ledger, "category": "Groceries"}]},
        "apply_owner_answers": {"answers": [{"id": ledger, "category": "Groceries"}]},
        "dismiss_duplicate_pair": {"id_a": ledger, "id_b": ledger},
        "budget_guard_rebalance": {"proposal_id": proposal},
        "upsert_scheduled": {"account_id": 6, "debt_id": debt, "amount": "-1.00"},
    }
    for name, arguments in writes.items():
        snapshot = json.dumps(arguments)
        result = privacy_gate.masked_row_result(name, arguments)
        assert json.dumps(arguments) == snapshot
        if name == "delete_transaction":
            # The gate does not swap the handle for the row id. The tool calls DELETE.
            assert result is None, name
            continue
        assert result == _GENERIC, name
        assert "42" not in json.dumps(result)
        assert "77" not in json.dumps(result)
    scheduled_fk = {
        "transfer_account_id": account,
        "category_id": category,
        "debt_id": debt,
    }
    for key, value in scheduled_fk.items():
        arguments = {"account_id": 6, "amount": "-1.00", key: value}
        result = privacy_gate.masked_row_result("upsert_scheduled", arguments)
        assert result == _GENERIC
        assert arguments[key] == value
    assert caller.fetches == []


def test_public_length_does_not_vary_with_real_id_or_kind() -> None:
    caller = _Caller("agent-a", "user-a")
    lengths: set[int] = set()
    ciphertext_lengths: set[int] = set()
    for real_id in (1, 42, 2**31 - 1, 2**40 + 9):
        for kind in ("ledger", "proposal", "debt", "category", "scheduled", "account", "line"):
            handle = _mint(caller, kind=kind, real_id=real_id)
            lengths.add(len(str(handle)))
            key_id, nonce, ciphertext = handle_seal.split_token(handle)
            assert len(nonce) == 12
            assert len(key_id) == handle_seal.KEY_ID_LEN
            ciphertext_lengths.add(len(ciphertext))
    assert lengths == {handle_seal.PUBLIC_LEN}
    assert len(ciphertext_lengths) == 1


def test_malformed_handles_return_the_uniform_error() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    _bind(caller)
    truncated = handle[: len(handle) // 2]
    oversize = 1 << 20000
    for value in (truncated, "", 0, oversize, "!!!!", "not base64", None):
        assert privacy_gate.masked_row_result("get_transaction", {"id": value}) == _GENERIC
    config = handle_seal.load_config(None)
    for value in ("", "!!!!", "not base64", "A" * 9000, truncated, oversize, None):
        assert (
            handle_seal.open_token(
                value,
                config,
                caller="user-a",
                credential="cid:agent-a",
                kind="ledger",
            )
            is None
        )


def test_spliced_nonce_or_tag_is_rejected() -> None:
    caller = _Caller("agent-a", "user-a")
    first = _mint(caller, real_id=41)
    second = _mint(caller, real_id=42)
    first_id, first_nonce, first_ct = handle_seal.split_token(first)
    _second_id, second_nonce, second_ct = handle_seal.split_token(second)
    swapped_nonce = handle_seal.pack_token(first_id, second_nonce, first_ct)
    swapped_tag = handle_seal.pack_token(first_id, first_nonce, first_ct[:-16] + second_ct[-16:])
    assert _read(swapped_nonce) == _read(swapped_tag) == _GENERIC
    assert caller.fetches == []


def test_kind_mismatch_is_rejected() -> None:
    caller = _Caller("agent-a", "user-a")
    ledger = _mint(caller, kind="ledger", real_id=42)
    _bind(caller)
    config = handle_seal.load_config(None)
    assert (
        handle_seal.open_token(
            ledger,
            config,
            caller="user-a",
            credential="cid:agent-a",
            kind="proposal",
        )
        is None
    )
    assert (
        privacy_gate.masked_row_result("budget_guard_rebalance", {"proposal_id": ledger})
        == _GENERIC
    )
    assert caller.fetches == []


def test_relabeling_to_an_older_key_id_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1_700_000_000}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k2")
    monkeypatch.setenv("NMR_HANDLE_PREVIOUS_KEY_ID", "k1")
    monkeypatch.setenv("NMR_HANDLE_ROTATED_AT", "1700000000")
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    key_id, nonce, ciphertext = handle_seal.split_token(handle)
    older = handle_seal.pack_token(b"k1".ljust(handle_seal.KEY_ID_LEN, b"\x00"), nonce, ciphertext)
    assert key_id.startswith(b"k2")
    assert _read(older) == _GENERIC
    assert _read(handle)["id"] == handle


def test_far_future_expiry_is_rejected_and_skew_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = {"now": 1_700_000_000}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    caller = _Caller("agent-a", "user-a")
    _bind(caller)
    config = handle_seal.load_config(None)

    def sealed(*, issued_at: int, expires_at: int) -> str:
        return handle_seal.seal(
            config,
            caller="user-a",
            credential="cid:agent-a",
            kind="ledger",
            real_id=42,
            shape={"payee": "Vendor"},
            issued_at=issued_at,
            expires_at=expires_at,
        )

    far = sealed(issued_at=clock["now"], expires_at=clock["now"] + 10 * 365 * 24 * 3600)
    assert _read(far) == _GENERIC
    too_skewed = sealed(
        issued_at=clock["now"] + handle_seal.MAX_CLOCK_SKEW + 1,
        expires_at=clock["now"] + handle_seal.MAX_CLOCK_SKEW + 61,
    )
    assert _read(too_skewed) == _GENERIC
    within_skew = sealed(
        issued_at=clock["now"] + handle_seal.MAX_CLOCK_SKEW,
        expires_at=clock["now"] + handle_seal.MAX_CLOCK_SKEW + 60,
    )
    opened = _read(within_skew)
    assert opened is not None
    assert opened["payee"] == _shop_token(caller)
    assert opened["payee"].startswith("Vendor-")
    assert "Shop" not in json.dumps(opened)
    fresh = _mint(caller, real_id=42)
    clock["now"] = 1_700_000_000 + 300
    assert _read(fresh) == _GENERIC


def test_missing_or_short_key_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import server

    monkeypatch.delenv("NMR_HANDLE_KEYS", raising=False)
    monkeypatch.delenv("NMR_HANDLE_KEY_FILE", raising=False)
    monkeypatch.delenv("NMR_HANDLE_ACTIVE_KEY_ID", raising=False)
    with pytest.raises(privacy_gate.GateError):
        privacy_gate.require_handle_key()
    monkeypatch.setenv(
        "NMR_HANDLE_KEYS",
        "k1:" + base64.b64encode(b"\x11" * 16).decode("ascii"),
    )
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k1")
    with pytest.raises(privacy_gate.GateError):
        privacy_gate.require_handle_key()
    monkeypatch.setenv("NMR_HANDLE_KEYS", "k1:!!!!")
    with pytest.raises(privacy_gate.GateError):
        privacy_gate.require_handle_key()
    monkeypatch.delenv("NMR_HANDLE_KEYS", raising=False)
    monkeypatch.delenv("NMR_HANDLE_ACTIVE_KEY_ID", raising=False)
    with pytest.raises(SystemExit) as caught:
        asyncio.run(server.main())
    assert caught.value.code == 2


def test_refetch_denies_after_access_is_lost() -> None:
    caller = _Caller("agent-a", "user-a", allow=True)
    handle = _mint(caller, real_id=42)
    assert _read(handle)["id"] == handle
    caller.allow = False
    assert _read(handle) == _GENERIC
    assert caller.fetches == [42, 42]


def test_concurrent_callers_do_not_cross() -> None:
    import threading

    ready = threading.Barrier(2)
    minted = threading.Barrier(2)
    box: dict[str, tuple] = {}
    failures: list[str] = []

    def work(secret: str, user: str, real_id: int) -> None:
        try:
            caller = _Caller(secret, user)
            privacy_gate.bind_client(caller)
            ready.wait()
            handle = privacy_gate._mint_handle(
                {"payee": user, "amount": "-0-10"},
                kind="ledger",
                real_id=real_id,
            )
            box[user] = (caller, handle)
            minted.wait()
            other = "user-b" if user == "user-a" else "user-a"
            own = privacy_gate.masked_row_result("get_transaction", {"id": handle})
            foreign = privacy_gate.masked_row_result(
                "get_transaction", {"id": box[other][1]}
            )
            box[user] = (caller, handle, own, foreign)
        except Exception as exc:
            failures.append(type(exc).__name__)
            for barrier in (ready, minted):
                try:
                    barrier.abort()
                except Exception:
                    pass

    threads = [
        threading.Thread(target=work, args=("agent-a", "user-a", 42)),
        threading.Thread(target=work, args=("agent-b", "user-b", 99)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == []
    caller_a, handle_a, own_a, foreign_a = box["user-a"]
    caller_b, handle_b, own_b, foreign_b = box["user-b"]
    assert own_a["id"] == handle_a and own_b["id"] == handle_b
    assert own_a["payee"] == _shop_token(caller_a)
    assert own_b["payee"] == _shop_token(caller_b)
    assert own_a["payee"] != own_b["payee"]
    assert "Shop" not in json.dumps(own_a)
    assert "Shop" not in json.dumps(own_b)
    assert foreign_a == foreign_b == _GENERIC
    assert caller_a.fetches == [42]
    assert caller_b.fetches == [99]


def test_count_bands_stay_at_zero_through_five() -> None:
    seen: list[dict[str, Any]] = []
    assert tracing.count_bucket(0) == "0-5"
    assert tracing.count_bucket(1) == "0-5"
    assert tracing.count_bucket(5) == "0-5"
    assert tracing.count_bucket(6) == "6-10"
    token = tracing._record_hook.set(seen.append)
    try:
        with tracing.tool_span("list_transactions"):
            tracing.finish_ok({"count": 3, "total": 4, "entries": [{}, {}, {}]})
    finally:
        tracing._record_hook.reset(token)
    record = seen[-1]
    assert record["count"] == "0-5"
    assert record["total"] == "0-5"
    assert record["entries_count"] == "0-5"
    blob = json.dumps(record)
    assert '"3"' not in blob
    assert '"4"' not in blob


def test_seal_module_has_no_handle_cache() -> None:
    caches = [
        name
        for name, value in vars(handle_seal).items()
        if not name.startswith("__")
        and name not in {"_KIND_CODES", "_KIND_NAMES"}
        and isinstance(value, (dict, list, set))
    ]
    assert caches == []
    assert not hasattr(handle_seal, "_ephemeral")
    assert not hasattr(privacy_gate, "_row_handles")
    assert not hasattr(privacy_gate, "_caller_vault_payees")


def test_handle_json_round_trip_stays_a_string() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    assert isinstance(handle, str)
    assert len(handle) == handle_seal.PUBLIC_LEN
    assert len(handle) <= 120
    again = json.loads(json.dumps({"entries": [{"id": handle}]}))["entries"][0]["id"]
    assert again == handle
    assert isinstance(again, str)
    assert not again.isdigit()


def test_agents_see_hmac_payee_tokens_and_restore_is_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    payees = ["Acme"]

    class _Tok:
        def __init__(self) -> None:
            self.forward = [("Vendor", name) for name in payees]

        def learn_rows(self, rows) -> None:
            del rows

    class _Vault:
        @staticmethod
        def load(_root, _partition):
            return _Tok()

        @staticmethod
        def save(_root, _tok) -> None:
            return None

    class _Egress:
        EgressBlocked = type("Blocked", (Exception,), {})
        vault = _Vault()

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

        @staticmethod
        def restore_inbound(scope, arguments, runs_root=None):
            del scope, runs_root
            return arguments

    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress())
    caller = _Caller("agent-a", "user-a")
    _bind(caller)
    masked = privacy_gate.mask_result({"payee": "Acme", "amount": "-4.00"}, "out")
    token = masked["payee"]
    assert token == privacy_gate.payee_token("Acme", caller="user-a", credential="cid:agent-a")
    assert "Acme" not in token
    restored = privacy_gate.unmask_arguments({"from": token})
    assert restored["from"] == "Acme"
    payees.clear()
    with pytest.raises(privacy_gate.GateError) as missing:
        privacy_gate.unmask_arguments({"from": token})
    assert missing.value.body == _GENERIC
    payees.append("Acme")
    assert privacy_gate.unmask_arguments({"from": token})["from"] == "Acme"
    _bind(_Caller("agent-b", "user-b"))
    with pytest.raises(privacy_gate.GateError) as foreign:
        privacy_gate.unmask_arguments({"from": token})
    assert foreign.value.body == _GENERIC
    _bind(_Caller("agent-c", "user-a"))
    with pytest.raises(privacy_gate.GateError) as other_credential:
        privacy_gate.unmask_arguments({"from": token})
    assert other_credential.value.body == _GENERIC


def test_failed_identity_does_not_issue_a_handle() -> None:
    class _Down:
        token = "down-token"

        def me(self) -> dict:
            raise RuntimeError("lookup failed")

    privacy_gate.bind_client(_Down())
    with pytest.raises(privacy_gate.GateError):
        privacy_gate._mint_handle({"payee": "Vendor"}, real_id=4)


def _unsigned_jwt(claims: dict[str, object]) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return "hdr." + body + ".sig"


def _logged_in(credential_id: str, token: str) -> _Caller:
    """A client after login. The credential id is the login field, not the token."""
    caller = _Caller(credential_id, "user-a")
    caller.token = token
    caller.credential_id = credential_id
    return caller


def test_same_second_tokens_share_handles_only_for_the_same_credential() -> None:
    """Two logins in one second share a handle only when the credential id matches."""
    issued_at = 1_700_000_000
    first = _logged_in("42", _unsigned_jwt({"sub": "9", "exp": issued_at, "agt": True, "cid": "forged"}))
    second = _logged_in("42", _unsigned_jwt({"sub": "9", "exp": issued_at, "agt": True, "cid": "other"}))
    other = _logged_in("43", _unsigned_jwt({"sub": "9", "exp": issued_at, "agt": True, "cid": "42"}))
    assert first.token != second.token
    privacy_gate.bind_client(first)
    handle = privacy_gate._mint_handle({}, real_id=5)
    assert privacy_gate.masked_row_result("get_transaction", {"id": handle})["id"] == handle
    privacy_gate.bind_client(second)
    assert privacy_gate.masked_row_result("get_transaction", {"id": handle})["id"] == handle
    assert second.fetches == [5]
    privacy_gate.bind_client(other)
    assert privacy_gate.masked_row_result("get_transaction", {"id": handle}) == _GENERIC
    assert other.fetches == []
    scope = privacy_gate.vault_scope()
    assert "cid:43" in scope
    assert "forged" not in scope
    assert "jwt:" not in scope


def test_future_rotation_stamp_does_not_extend_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1_700_000_000}
    monkeypatch.setattr(handle_seal, "now", lambda: clock["now"])
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k2")
    monkeypatch.setenv("NMR_HANDLE_PREVIOUS_KEY_ID", "k1")
    monkeypatch.setenv("NMR_HANDLE_ROTATED_AT", str(clock["now"] + 100_000))
    assert _read(handle) == _GENERIC
    monkeypatch.setenv("NMR_HANDLE_ROTATED_AT", str(clock["now"]))
    clock["now"] = 1_700_000_000 + 10
    assert _read(handle)["id"] == handle


def test_revoked_ids_are_a_union_with_the_key_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    key_file = tmp_path / "handle-keys.json"
    key_file.write_text(
        json.dumps(
            {
                "active": "k2",
                "keys": {"k1": _key(11), "k2": _key(22)},
                "revoked": ["k1"],
            }
        ),
        encoding="utf-8",
    )
    key_file.chmod(0o600)
    monkeypatch.setenv("NMR_HANDLE_REVOKED_KEY_IDS", "k9")
    config = handle_seal.load_config(tmp_path)
    assert "k1" in config.revoked
    assert "k9" in config.revoked


def test_write_tools_refuse_handle_shaped_ids() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    _bind(caller)
    probes = {
        "add_transactions": {"account_id": 1, "import_key": "batch", "entries": [{"id": handle, "amount": "-1.00"}]},
        "assign_envelope": {"account_id": 1, "month": "2026-03", "category": handle},
        "close_month": {"account_id": 1, "month": "2026-03", "id": handle},
        "merge_categories": {"from_id": handle, "to": "Rent"},
    }
    for name, arguments in probes.items():
        assert privacy_gate.masked_row_result(name, arguments) == _GENERIC
        assert caller.fetches == []


def test_writes_use_one_error_whether_or_not_the_handle_opens() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    _bind(caller)
    opened = privacy_gate.masked_row_result("update_transaction", {"id": handle, "memo": "n"})
    closed = privacy_gate.masked_row_result("update_transaction", {"id": "1234", "memo": "n"})
    raw_int = privacy_gate.masked_row_result("update_transaction", {"id": 1234, "memo": "n"})
    assert opened == closed == raw_int == _GENERIC


def test_missing_get_transaction_fails_closed() -> None:
    class _NoFetch:
        secret_id = "agent-a"
        credential_id = "agent-a"
        token = "agent-a-token"

        def me(self) -> dict:
            return {"id": "user-a", "username": "user-a", "role": "editor"}

    privacy_gate.bind_client(_NoFetch())
    handle = privacy_gate._mint_handle({}, kind="ledger", real_id=42)
    assert privacy_gate.masked_row_result("get_transaction", {"id": handle}) == _GENERIC


def test_raw_ids_do_not_resolve_for_a_non_owner() -> None:
    caller = _Caller("agent-a", "user-a")
    _bind(caller)
    assert privacy_gate.masked_row_result("get_transaction", {"id": "1234"}) == _GENERIC
    assert privacy_gate.masked_row_result("get_transaction", {"id": 1234}) == _GENERIC
    assert caller.fetches == []


def test_relogin_keeps_the_handle_and_payee_restore(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A second login with the same credential id still opens the first handle."""
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    payees = ["Acme"]

    class _Tok:
        def __init__(self) -> None:
            self.forward = [("Vendor", name) for name in payees]

        def learn_rows(self, rows) -> None:
            del rows

    class _Vault:
        @staticmethod
        def load(_root, _partition):
            return _Tok()

        @staticmethod
        def save(_root, _tok) -> None:
            return None

    class _Egress:
        EgressBlocked = type("Blocked", (Exception,), {})
        vault = _Vault()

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

        @staticmethod
        def restore_inbound(scope, arguments, runs_root=None):
            del scope, runs_root
            return arguments

    monkeypatch.setattr(privacy_gate, "egress", lambda: _Egress())
    first = _logged_in("42", _unsigned_jwt({"sub": "9", "exp": 1_700_000_000, "agt": True}))
    privacy_gate.bind_client(first)
    handle = privacy_gate._mint_handle({}, real_id=5)
    masked = privacy_gate.mask_result({"payee": "Acme", "amount": "-4.00"}, "out")
    token = masked["payee"]
    assert privacy_gate.unmask_arguments({"from": token})["from"] == "Acme"
    second = _logged_in("42", _unsigned_jwt({"sub": "9", "exp": 1_700_000_100, "agt": True}))
    assert second.token != first.token
    privacy_gate.bind_client(second)
    assert privacy_gate.masked_row_result("get_transaction", {"id": handle})["id"] == handle
    assert second.fetches == [5]
    assert privacy_gate.unmask_arguments({"from": token})["from"] == "Acme"
    scope = privacy_gate.vault_scope()
    import hashlib

    assert hashlib.sha256(second.token.encode()).hexdigest() not in scope


def test_memory_stays_flat_over_fifty_logins() -> None:
    privacy_gate._memories.clear()
    for index in range(50):
        caller = _logged_in("42", _unsigned_jwt({"sub": "9", "exp": 1_700_000_000 + index, "agt": True}))
        privacy_gate.bind_client(caller)
        privacy_gate.note_payees(["Shop"], "1")
    assert len(privacy_gate._memories) == 1
    for index in range(80):
        caller = _logged_in(str(1000 + index), f"token-{index}")
        privacy_gate.bind_client(caller)
        privacy_gate.note_payees(["Shop"], "1")
    assert len(privacy_gate._memories) <= privacy_gate._MEMORY_CAP


def test_corrupt_key_file_refuses_startup(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    garbage = tmp_path / "handle-keys.json"
    garbage.write_text("{not-json", encoding="utf-8")
    garbage.chmod(0o600)
    with pytest.raises(handle_seal.HandleConfigError):
        handle_seal.load_config(tmp_path)
    broken = tmp_path / "revoked.json"
    broken.write_text(
        json.dumps({"active": "k1", "keys": {"k1": _key(11)}, "revoked": "k1"}),
        encoding="utf-8",
    )
    broken.chmod(0o600)
    monkeypatch.setenv("NMR_HANDLE_KEY_FILE", str(broken))
    monkeypatch.delenv("NMR_HANDLE_KEYS", raising=False)
    with pytest.raises(handle_seal.HandleConfigError):
        handle_seal.load_config(None)


def test_suggest_tools_refuse_handle_text() -> None:
    caller = _Caller("agent-a", "user-a")
    handle = _mint(caller, real_id=42)
    _bind(caller)
    for name in ("explain_category", "suggest_category", "suggest_month_plan"):
        assert privacy_gate.masked_row_result(name, {"payee": handle, "amount": "-1.00"}) == _GENERIC
        assert privacy_gate.masked_row_result(name, {"payee": "Shop", "amount": "-1.00"}) is None


def test_owner_apply_answers_ignores_a_cleared_status() -> None:
    from tools import apply_owner_answers

    class _Owner:
        def categorize_rows(self, payload: dict) -> dict:
            assert payload["rows"][0]["id"] == 4
            return {"changed": 1, "status": "cleared", "results": [{"id": 4, "ok": True}]}

    result = apply_owner_answers(_Owner(), {"answers": [{"id": 4, "category": "Fuel"}]})
    assert result["ok"] is True
    assert result["changed"] == 1


def test_agent_login_stores_the_issued_credential_id(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    import server

    monkeypatch.setenv("NMR_AGENT_USER_SECRET", "fake-secret")
    forged = _unsigned_jwt({"sub": "9", "exp": 1_700_000_000, "agt": True, "cid": "unsigned"})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/agent/auth":
            return httpx.Response(
                200,
                json={"access_token": forged, "token_type": "bearer", "credential_id": "42"},
            )
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json={"id": "user-a", "username": "user-a", "role": "editor"})
        return httpx.Response(404, json={"detail": "missing"})

    real = httpx.Client
    monkeypatch.setattr(
        server.httpx,
        "Client",
        lambda **kwargs: real(**kwargs, transport=httpx.MockTransport(handler)),
    )
    client = server._agent_client()
    assert client.credential_id == "42"
    privacy_gate.bind_client(client)
    scope = privacy_gate.vault_scope()
    assert "cid:42" in scope
    assert "unsigned" not in scope
