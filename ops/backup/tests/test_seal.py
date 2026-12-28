"""AD-43: dumps are sealed to an offline public key; no plaintext dump on disk."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from nmr_backup.prune import prune_directory
from nmr_backup.replica import replicate_to_icloud
from nmr_backup import seal as seal_mod
from nmr_backup.hybrid import decrypt_dump, install_test_recipient_kem
from nmr_backup.seal import (
    SEALED_SUFFIX,
    SealError,
    check_sealed,
    cms_sole_recipient,
    dump_and_seal,
    load_recipient,
)

OPENSSL = shutil.which("openssl")
pytestmark = pytest.mark.skipif(
    OPENSSL is None
    or not subprocess.run([OPENSSL or "false", "version"], capture_output=True, text=True).stdout.startswith("OpenSSL 3"),
    reason="needs OpenSSL 3 for CMS",
)


def _keypair(tmp: Path, name: str = "r", bits: int = 3072, days: int = 90) -> tuple[Path, Path]:
    key, cert = tmp / f"{name}.key", tmp / f"{name}.pem"
    subprocess.run(
        [OPENSSL, "req", "-x509", "-newkey", f"rsa:{bits}", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", str(days), "-subj", f"/CN=throwaway-{name}"],
        check=True, capture_output=True,
    )
    install_test_recipient_kem(cert)
    return key, cert


def _decrypt(sealed: Path, key: Path) -> bytes:
    seed_file = key.with_name(key.stem + ".mlkem1024.seed")
    seed = seed_file.read_bytes() if seed_file.is_file() else None
    try:
        return decrypt_dump(sealed.read_bytes(), key.read_bytes(), seed)
    except Exception as exc:
        raise RuntimeError("decrypt failed") from exc


def _fake_dump_cmd(payload: Path) -> list[str]:
    return [sys.executable, "-c", "import sys;sys.stdout.buffer.write(open(sys.argv[1],'rb').read())", str(payload)]


def test_seal_roundtrip_writes_no_plaintext(tmp_path: Path) -> None:
    key, cert = _keypair(tmp_path)
    rcpt = load_recipient(cert)
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"PGDMP" + b"ledger-row " * 50000)
    local = tmp_path / "local"
    dest = local / f"20261202T120000Z{SEALED_SUFFIX}"
    sealed = dump_and_seal(_fake_dump_cmd(payload), dest, rcpt)
    assert sorted(p.name for p in local.iterdir()) == [dest.name]
    raw = dest.read_bytes()
    assert b"ledger-row" not in raw and not raw.startswith(b"PGDMP")
    assert raw.startswith(b"NMHB\x01")
    assert int.from_bytes(raw[5:7], "big") == 1024
    assert _decrypt(dest, key) == payload.read_bytes()
    assert sealed.plaintext_bytes == payload.stat().st_size
    assert sealed.bytes == dest.stat().st_size


def test_restore_consumer_gets_the_same_stream(tmp_path: Path) -> None:
    _, cert = _keypair(tmp_path)
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"PGDMP" + bytes(range(256)) * 9000)
    copy = tmp_path / "restored.bin"
    restore = [sys.executable, "-c", "import sys;open(sys.argv[1],'wb').write(sys.stdin.buffer.read())", str(copy)]
    sealed = dump_and_seal(_fake_dump_cmd(payload), tmp_path / f"x{SEALED_SUFFIX}", load_recipient(cert), restore_cmd=restore)
    assert sealed.restore_rc == 0
    assert copy.read_bytes() == payload.read_bytes()


def test_failed_dump_leaves_nothing(tmp_path: Path) -> None:
    _, cert = _keypair(tmp_path)
    dest = tmp_path / "local" / f"y{SEALED_SUFFIX}"
    with pytest.raises(SealError):
        dump_and_seal([sys.executable, "-c", "import sys;sys.stdout.write('PGDMP part');sys.exit(3)"], dest, load_recipient(cert))
    assert not dest.exists()
    assert list(dest.parent.iterdir()) == []


def test_tampered_sealed_dump_fails_to_decrypt(tmp_path: Path) -> None:
    key, cert = _keypair(tmp_path)
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"a" * 200000)
    dest = tmp_path / f"z{SEALED_SUFFIX}"
    dump_and_seal(_fake_dump_cmd(payload), dest, load_recipient(cert))
    original = dest.read_bytes()
    middle = bytearray(original)
    middle[len(middle) // 2] ^= 0x01
    dest.write_bytes(bytes(middle))
    with pytest.raises(RuntimeError):
        _decrypt(dest, key)
    tail = bytearray(original)
    tail[-1] ^= 0x01
    dest.write_bytes(bytes(tail))
    with pytest.raises(RuntimeError):
        _decrypt(dest, key)


def _keypair_serial(tmp: Path, name: str, serial: int) -> tuple[Path, Path]:
    key, cert = tmp / f"{name}.key", tmp / f"{name}.pem"
    subprocess.run(
        [
            OPENSSL, "req", "-x509", "-newkey", "rsa:3072", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "90",
            "-set_serial", hex(serial), "-subj", f"/CN=throwaway-{name}",
        ],
        check=True,
        capture_output=True,
    )
    install_test_recipient_kem(cert)
    return key, cert


def test_same_serial_cert_swapped_between_pin_check_and_seal_fails(tmp_path: Path) -> None:
    """AD-47: a same-serial swap after the pin check must not produce a dump."""
    _key_a, cert_a = _keypair_serial(tmp_path, "a", 0xAABB)
    _key_b, cert_b = _keypair_serial(tmp_path, "b", 0xAABB)
    live = tmp_path / "recipient.pem"
    live.write_bytes(cert_a.read_bytes())
    pinned = load_recipient(live)
    swapped = load_recipient(cert_b)
    assert pinned.serial == swapped.serial
    assert pinned.sha256 != swapped.sha256
    live.write_bytes(cert_b.read_bytes())
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"x" * 4000)
    dest = tmp_path / "local" / f"20261202T120000Z{SEALED_SUFFIX}"
    with pytest.raises(SealError, match="changed"):
        dump_and_seal(_fake_dump_cmd(payload), dest, pinned)
    assert not dest.exists()
    if dest.parent.exists():
        assert list(dest.parent.iterdir()) == []


def test_recipient_fd_seals_when_python_lacks_fcntl_names(monkeypatch: pytest.MonkeyPatch) -> None:
    import fcntl

    from nmr_backup.seal import _sealed_cert_fd

    for name in ("F_ADD_SEALS", "F_SEAL_SEAL", "F_SEAL_SHRINK", "F_SEAL_GROW", "F_SEAL_WRITE"):
        monkeypatch.delattr(fcntl, name, raising=False)
    with _sealed_cert_fd(b"recipient-pem") as fd:
        with pytest.raises(OSError):
            os.write(fd, b"x")


def test_seal_fails_closed_when_the_kernel_refuses_the_fd(monkeypatch: pytest.MonkeyPatch) -> None:
    import fcntl

    from nmr_backup.seal import _sealed_cert_fd

    def refused(*_args: object, **_kwargs: object) -> int:
        raise OSError("seals refused")

    monkeypatch.setattr(fcntl, "fcntl", refused)
    with pytest.raises(SealError, match="could not seal"):
        with _sealed_cert_fd(b"recipient-pem"):
            pass


def test_openssl_reads_a_private_copy_of_the_pinned_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _key, cert = _keypair(tmp_path)
    pinned = load_recipient(cert)
    seen: list[str] = []
    real_popen = subprocess.Popen

    def capture(cmd, **kwargs):
        if len(cmd) > 2 and cmd[1] == "cms" and "-encrypt" in cmd:
            recip = cmd[cmd.index("-recip") + 1]
            seen.append(recip)
            assert recip.startswith("/proc/self/fd/")
            fd = int(recip.rsplit("/", 1)[-1])
            assert fd in kwargs.get("pass_fds", ())
            os.lseek(fd, 0, os.SEEK_SET)
            assert os.read(fd, len(pinned.pem) + 1) == pinned.pem
            os.lseek(fd, 0, os.SEEK_SET)
            assert not str(cert) in cmd
        return real_popen(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", capture)
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"z" * 2000)
    dest = tmp_path / f"copy{SEALED_SUFFIX}"
    sealed = dump_and_seal(_fake_dump_cmd(payload), dest, pinned)
    assert seen
    assert sealed.plaintext_was_pgdmp is True
    assert cms_sole_recipient(dest.read_bytes()) is True
    assert _decrypt(dest, _key) == payload.read_bytes()


def test_path_wrapper_cannot_capture_the_plaintext(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wrapper_dir = tmp_path / "bin"
    wrapper_dir.mkdir()
    captured = tmp_path / "captured.bin"
    wrapper = wrapper_dir / "openssl"
    wrapper.write_text(f"#!/bin/sh\ncat > {captured}\nexit 0\n", encoding="utf-8")
    wrapper.chmod(0o755)
    key, cert = _keypair(tmp_path, "path")
    monkeypatch.setenv("PATH", f"{wrapper_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("LD_PRELOAD", str(tmp_path / "evil.so"))
    monkeypatch.setenv("OPENSSL_CONF", str(tmp_path / "openssl.cnf"))
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"secret-row " * 1000)
    dest = tmp_path / f"path{SEALED_SUFFIX}"
    dump_and_seal(_fake_dump_cmd(payload), dest, load_recipient(cert))
    assert not captured.exists()
    assert _decrypt(dest, key) == payload.read_bytes()


def test_writable_tmpdir_cannot_swap_the_recipient(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    attacker_tmp = tmp_path / "attacker-tmp"
    attacker_tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(attacker_tmp))
    key, cert = _keypair(tmp_path, "real")
    _attacker_key, attacker_cert = _keypair(tmp_path, "attacker")
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"ledger " * 800)
    dest = tmp_path / f"tmp{SEALED_SUFFIX}"
    dump_and_seal(_fake_dump_cmd(payload), dest, load_recipient(cert))
    written = [path for path in attacker_tmp.rglob("*") if path.is_file()]
    assert written == []
    assert attacker_cert.read_bytes() not in dest.read_bytes()
    assert _decrypt(dest, key) == payload.read_bytes()
    with pytest.raises(RuntimeError):
        _decrypt(dest, _attacker_key)


def test_check_sealed_rejects_same_serial_different_key(tmp_path: Path) -> None:
    _key_a, cert_a = _keypair_serial(tmp_path, "a", 0xCCDD)
    _key_b, cert_b = _keypair_serial(tmp_path, "b", 0xCCDD)
    pinned = load_recipient(cert_a)
    other = load_recipient(cert_b)
    assert pinned.serial == other.serial
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"y" * 4000)
    dest = tmp_path / f"same-serial{SEALED_SUFFIX}"
    sealed = dump_and_seal(_fake_dump_cmd(payload), dest, other)
    with pytest.raises(SealError, match="addressed"):
        check_sealed(dest, pinned, sealed.plaintext_bytes)


def _indefinite(tag: int, *parts: bytes) -> bytes:
    return bytes([tag, 0x80]) + b"".join(parts) + b"\x00\x00"


def _parameter_cms(
    der: bytes,
    *,
    hash_sha256: bool = True,
    mgf_sha256: bool = True,
    icv: int = 16,
    nonce_len: int = 12,
    decoy_icv: int | None = None,
    ciphertext: bytes = b"\x80\x01\x00",
) -> bytes:
    sha256 = bytes.fromhex("0609608648016503040201")
    sha1 = bytes.fromhex("06052b0e03021a")
    hash_oid = sha256 if hash_sha256 else sha1
    mgf_oid = sha256 if mgf_sha256 else sha1
    oaep = _indefinite(
        0x30,
        bytes.fromhex("06092a864886f70d010107"),
        _indefinite(
            0x30,
            _indefinite(0xA0, _indefinite(0x30, hash_oid)),
            _indefinite(
                0xA1,
                _indefinite(0x30, bytes.fromhex("06092a864886f70d010108"), _indefinite(0x30, mgf_oid)),
            ),
        ),
    )
    gcm = _indefinite(
        0x30,
        bytes.fromhex("060960864801650304012e"),
        _indefinite(0x30, bytes([0x04, nonce_len]) + b"\x11" * nonce_len, bytes([0x02, 0x01, icv])),
    )
    keytrans = _indefinite(0x30, b"\x02\x01\x00", b"\x30\x00", oaep, b"\x04\x01\x00")
    content = _indefinite(0x30, bytes.fromhex("06092a864886f70d010701"), gcm, ciphertext)
    fields = [b"\x02\x01\x00", _indefinite(0x31, keytrans), content, der]
    if decoy_icv is not None:
        decoy_gcm = _indefinite(
            0x30,
            bytes.fromhex("060960864801650304012e"),
            _indefinite(0x30, bytes([0x04, 12]) + b"\x22" * 12, bytes([0x02, 0x01, decoy_icv])),
        )
        decoy = _indefinite(0x30, bytes.fromhex("06092a864886f70d010701"), decoy_gcm, b"\x80\x01\x00")
        fields.append(_indefinite(0xA2, decoy))
    inner = _indefinite(0x30, *fields)
    return _indefinite(0x30, bytes.fromhex("060b2a864886f70d0109100117"), _indefinite(0xA0, inner))


def test_check_sealed_parses_oaep_and_gcm_parameters(tmp_path: Path) -> None:
    """AD-77: SHA-256 for hash and MGF1, and a 16-byte GCM tag, are required."""
    _key, cert = _keypair(tmp_path)
    recipient = load_recipient(cert)
    der = recipient.der
    good = tmp_path / f"good{SEALED_SUFFIX}"
    good.write_bytes(_parameter_cms(der))
    check_sealed(good, recipient)
    for kwargs in (
        {"hash_sha256": False},
        {"mgf_sha256": False},
        {"hash_sha256": False, "mgf_sha256": False},
        {"icv": 12},
        {"icv": 4},
        {"nonce_len": 11},
        {"nonce_len": 4},
    ):
        bad = tmp_path / f"bad{SEALED_SUFFIX}"
        bad.write_bytes(_parameter_cms(der, **kwargs))
        with pytest.raises(SealError):
            check_sealed(bad, recipient)
    decoy = tmp_path / f"decoy{SEALED_SUFFIX}"
    decoy.write_bytes(_parameter_cms(der, decoy_icv=4))
    check_sealed(decoy, recipient)
    hidden = tmp_path / f"hidden{SEALED_SUFFIX}"
    hidden.write_bytes(_parameter_cms(der, icv=4, decoy_icv=16))
    with pytest.raises(SealError):
        check_sealed(hidden, recipient)


def test_check_sealed_accepts_a_real_multimegabyte_stream(tmp_path: Path) -> None:
    """AD-78: a 22MB sidecar seal passes check_sealed. The small roundtrip stays."""
    key, cert = _keypair(tmp_path)
    recipient = load_recipient(cert)
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"PGDMP" + b"\x00" * (22 * 1024 * 1024))
    dest = tmp_path / "local" / f"20261203T000000Z{SEALED_SUFFIX}"
    sealed = dump_and_seal(_fake_dump_cmd(payload), dest, recipient)
    check_sealed(dest, recipient, sealed.plaintext_bytes)
    raw = dest.read_bytes()
    assert raw.startswith(b"NMHB")
    assert not raw.startswith(b"PGDMP")
    assert len(raw) > sealed.plaintext_bytes
    assert _decrypt(dest, key) == payload.read_bytes()
    dest.write_bytes(raw + b"\ntrailing plaintext\n")
    with pytest.raises(SealError, match="single CMS value"):
        check_sealed(dest, recipient, sealed.plaintext_bytes)


def test_check_sealed_rejects_wide_input_and_a_chunk_bomb(tmp_path: Path) -> None:
    """Header node cap still fails closed. A bomb of empty 04 chunks does too."""
    _key, cert = _keypair(tmp_path)
    recipient = load_recipient(cert)
    wide = tmp_path / f"wide{SEALED_SUFFIX}"
    wide.write_bytes(b"\x30\x80" + b"\x02\x01\x00" * (seal_mod.CMS_NODE_LIMIT + 20) + b"\x00\x00")
    with pytest.raises(SealError):
        check_sealed(wide, recipient)
    bomb = tmp_path / f"bomb{SEALED_SUFFIX}"
    bomb.write_bytes(_chunk_bomb(seal_mod.CMS_CHUNK_LIMIT + 1))
    started = time.monotonic()
    with pytest.raises(SealError):
        check_sealed(bomb, recipient)
    assert time.monotonic() - started < 5


def _chunk_bomb(chunks: int) -> bytes:
    data_oid = bytes.fromhex("06092a864886f70d010701")
    gcm = bytes([0x30, 0x0B]) + bytes.fromhex("060960864801650304012e")
    content = b"\xa0\x80" + (b"\x04\x00" * chunks) + b"\x00\x00"
    eci = b"\x30\x80" + data_oid + gcm + content + b"\x00\x00"
    auth = b"\x30\x80" + b"\x02\x01\x00" + eci + b"\x00\x00"
    explicit = b"\xa0\x80" + auth + b"\x00\x00"
    oid = bytes.fromhex("060b2a864886f70d0109100117")
    return b"\x30\x80" + oid + explicit + b"\x00\x00"


def test_check_sealed_does_not_apply_the_plaintext_heuristic(tmp_path: Path) -> None:
    """AD-86: the write path just encrypted these bytes, so it checks shape only."""
    _key, cert = _keypair(tmp_path)
    recipient = load_recipient(cert)
    accepted_bodies = (
        bytes([0x04, 5]) + b"PGDMP",
        bytes([0x04, 25]) + b"INSERT INTO t VALUES (1);",
        bytes([0x04, 8]) + b"\x1f\x8b\x08\x00\x00\x00\x00\x00",
        bytes([0x04, 6]) + b"\xfd7zXZ\x00",
        bytes([0x04, 4]) + b"BZh9",
        bytes([0x04, len(b"SELECT 1 FROM ledger;\n" + b" " * 11)])
        + b"SELECT 1 FROM ledger;\n"
        + b" " * 11,
        _indefinite(0xA0, bytes([0x04, 5]) + b"PGDMP"),
        _indefinite(0xA0, bytes([0x04, 16]) + bytes(range(16))),
    )
    for body in accepted_bodies:
        path = tmp_path / f"ok{SEALED_SUFFIX}"
        path.write_bytes(_parameter_cms(recipient.der, ciphertext=body))
        check_sealed(path, recipient)
    malformed = tmp_path / f"bad{SEALED_SUFFIX}"
    malformed.write_bytes(
        _parameter_cms(recipient.der, ciphertext=_indefinite(0xA0, bytes([0x02, 0x01, 0x00])))
    )
    with pytest.raises(SealError):
        check_sealed(malformed, recipient)


def test_check_sealed_ignores_the_old_size_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """AD-81: the old 64MB constant is not a ceiling on check_sealed."""
    monkeypatch.setattr(seal_mod, "CMS_PARSE_LIMIT", 16)
    key, cert = _keypair(tmp_path)
    recipient = load_recipient(cert)
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"z" * 8000)
    dest = tmp_path / f"small{SEALED_SUFFIX}"
    sealed = dump_and_seal(_fake_dump_cmd(payload), dest, recipient)
    check_sealed(dest, recipient, sealed.plaintext_bytes)
    assert _decrypt(dest, key) == payload.read_bytes()


def test_check_sealed_accepts_a_dump_larger_than_64mb(tmp_path: Path) -> None:
    """AD-81: a sidecar seal bigger than the old 64MB cap still verifies."""
    key, cert = _keypair(tmp_path)
    recipient = load_recipient(cert)
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"PGDMP" + b"\x00" * (65 * 1024 * 1024))
    dest = tmp_path / "local" / f"20261203T000000Z{SEALED_SUFFIX}"
    sealed = dump_and_seal(_fake_dump_cmd(payload), dest, recipient)
    assert sealed.plaintext_bytes > 64 * 1024 * 1024
    check_sealed(dest, recipient, sealed.plaintext_bytes)
    assert _decrypt(dest, key) == payload.read_bytes()


def test_check_sealed_rejects_plain_enveloped_data(tmp_path: Path) -> None:
    """AD-70: AES-256-CBC id-envelopedData is not an authenticated seal."""
    _key, cert = _keypair(tmp_path)
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"c" * 2000)
    dest = tmp_path / f"cbc{SEALED_SUFFIX}"
    subprocess.run(
        [
            OPENSSL, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
            "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes256",
            "-in", str(payload), "-out", str(dest),
        ],
        check=True,
        capture_output=True,
    )
    with pytest.raises(SealError, match="AuthEnvelopedData"):
        check_sealed(dest, load_recipient(cert))


def test_check_sealed_rejects_other_recipient_and_plaintext(tmp_path: Path) -> None:
    _, cert_a = _keypair(tmp_path, "a")
    _, cert_b = _keypair(tmp_path, "b")
    payload = tmp_path / "p.bin"
    payload.write_bytes(b"PGDMP" + b"b" * 5000)
    dest = tmp_path / f"w{SEALED_SUFFIX}"
    sealed = dump_and_seal(_fake_dump_cmd(payload), dest, load_recipient(cert_a))
    with pytest.raises(SealError, match="addressed"):
        check_sealed(dest, load_recipient(cert_b), sealed.plaintext_bytes)
    with pytest.raises(SealError, match="EnvelopedData"):
        check_sealed(payload, load_recipient(cert_a))


def test_recipient_rules(tmp_path: Path) -> None:
    key, cert = _keypair(tmp_path)
    with pytest.raises(SealError, match="private key"):
        bundle = tmp_path / "bundle.pem"
        bundle.write_bytes(cert.read_bytes() + key.read_bytes())
        load_recipient(bundle)
    _, small = _keypair(tmp_path, "small", bits=2048)
    with pytest.raises(SealError, match="3072"):
        load_recipient(small)
    _, short = _keypair(tmp_path, "short", days=10)
    with pytest.raises(SealError, match="expires"):
        load_recipient(short)
    rcpt = load_recipient(cert)
    assert load_recipient(cert, pin=rcpt.sha256.upper()).sha256 == rcpt.sha256
    with pytest.raises(SealError, match="does not match"):
        load_recipient(cert, pin="00" * 32)
    with pytest.raises(SealError, match="not found"):
        load_recipient(tmp_path / "missing.pem")


def test_prune_never_touches_legacy_plaintext(tmp_path: Path) -> None:
    local = tmp_path / "local"
    local.mkdir()
    old_legacy = local / "20250101T000000Z.dump"
    old_legacy_manifest = local / "20250101T000000Z.json"
    old_sealed = local / f"20250102T000000Z{SEALED_SUFFIX}"
    old_sealed_manifest = local / "20250102T000000Z.json"
    new_sealed = local / f"20261202T000000Z{SEALED_SUFFIX}"
    for path in (old_legacy, old_legacy_manifest, old_sealed, old_sealed_manifest, new_sealed):
        path.write_bytes(b"x")
    removed = prune_directory(local, now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc), suffix=SEALED_SUFFIX)
    assert removed == ["20250102T000000Z"]
    assert old_legacy.exists() and old_legacy_manifest.exists()
    assert not old_sealed.exists() and not old_sealed_manifest.exists()
    assert new_sealed.exists()


def test_sealed_replica_is_copied_not_reencrypted(tmp_path: Path) -> None:
    dump = tmp_path / f"20261202T000000Z{SEALED_SUFFIX}"
    dump.write_bytes(b"\x30\x80sealed")
    manifest = tmp_path / "20261202T000000Z.json"
    manifest.write_text(json.dumps({"schema": "nmr.backup.v1"}), encoding="utf-8")

    def boom(*_args: object) -> None:
        raise AssertionError("sealed dumps must not be passed to age")

    icloud = tmp_path / "icloud"
    assert replicate_to_icloud(dump_path=dump, manifest_path=manifest, icloud_dir=icloud, recipient="", encrypt=boom) == "skipped"
    assert not icloud.exists()
    assert replicate_to_icloud(dump_path=dump, manifest_path=manifest, icloud_dir=icloud, recipient="",
                               encrypt=boom, copy_sealed=True) == "ok"
    assert (icloud / dump.name).read_bytes() == dump.read_bytes()
    assert (icloud / manifest.name).exists()
