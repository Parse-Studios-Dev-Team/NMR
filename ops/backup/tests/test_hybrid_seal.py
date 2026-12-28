"""New dumps are ML-KEM-1024 combined with RSA-OAEP. Old CMS dumps still open."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))
from app.domain.cms_verify import (  # noqa: E402
    dump_matches_pinned_cert,
    file_is_cms_container,
    file_matches_pinned_cert,
    is_cms_container,
)

from nmr_backup.encrypt import AgeRecipientRefused, encrypt_file
from nmr_backup.hybrid import (
    MAGIC,
    decrypt_dump,
    install_test_recipient_kem,
    load_public_key,
    wrap_cms,
)
from nmr_backup.seal import SealError, dump_and_seal, load_recipient

OPENSSL = shutil.which("openssl")
pytestmark = pytest.mark.skipif(OPENSSL is None, reason="needs openssl")


def _cert(tmp: Path) -> tuple[Path, Path]:
    key, cert = tmp / "recipient.key", tmp / "recipient.pem"
    subprocess.run(
        [
            OPENSSL, "req", "-x509", "-newkey", "rsa:3072", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "90", "-subj", "/CN=hybrid-test",
        ],
        check=True,
        capture_output=True,
    )
    return key, cert


def _cms(cert: Path, payload: bytes, dest: Path) -> None:
    src = dest.with_suffix(".plain")
    src.write_bytes(payload)
    subprocess.run(
        [
            OPENSSL, "cms", "-encrypt", "-binary", "-stream", "-outform", "DER", "-recip", str(cert),
            "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256", "-aes-256-gcm",
            "-in", str(src), "-out", str(dest),
        ],
        check=True,
        capture_output=True,
    )
    src.unlink()


def test_missing_mlkem_public_key_refuses_before_a_dump(tmp_path: Path) -> None:
    _key, cert = _cert(tmp_path)
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"PGDMP secret")
    dest = tmp_path / "local" / "20261205T000000Z.dump.cms"
    with pytest.raises(SealError, match="ML-KEM-1024"):
        dump_and_seal(
            ["python3", "-c", "import pathlib,sys; sys.stdout.buffer.write(pathlib.Path(sys.argv[1]).read_bytes())", str(payload)],
            dest,
            load_recipient(cert),
        )
    assert not dest.exists()


def test_hybrid_roundtrip_needs_both_keys_and_legacy_cms_still_opens(tmp_path: Path) -> None:
    rsa_key, cert = _cert(tmp_path)
    seed = install_test_recipient_kem(cert)
    recipient = load_recipient(cert)
    payload = b"PGDMP hybrid-ledger"
    cms = tmp_path / "inner.cms"
    _cms(cert, payload, cms)
    wrapped = wrap_cms(cms.read_bytes(), recipient.pem, recipient.der, load_public_key(cert))
    assert wrapped.startswith(MAGIC)
    assert decrypt_dump(wrapped, rsa_key.read_bytes(), seed.read_bytes()) == payload
    assert is_cms_container(wrapped)
    assert dump_matches_pinned_cert(wrapped, recipient.der)
    sealed_path = tmp_path / "page.dump.cms"
    sealed_path.write_bytes(wrapped)
    assert file_is_cms_container(sealed_path, [0])
    assert file_matches_pinned_cert(sealed_path, recipient.der, [0])
    assert not is_cms_container(wrapped + b"\ntrailing plaintext\n")
    assert not dump_matches_pinned_cert(wrapped + b"\ntrailing plaintext\n", recipient.der)
    with pytest.raises(SealError):
        decrypt_dump(wrapped, rsa_key.read_bytes(), b"\x01" * 64)
    other = tmp_path / "other.key"
    subprocess.run(
        [OPENSSL, "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072", "-out", str(other)],
        check=True,
        capture_output=True,
    )
    with pytest.raises(SealError):
        decrypt_dump(wrapped, other.read_bytes(), seed.read_bytes())
    legacy = tmp_path / "legacy.cms"
    _cms(cert, b"PGDMP legacy-ledger", legacy)
    assert decrypt_dump(legacy.read_bytes(), rsa_key.read_bytes(), None) == b"PGDMP legacy-ledger"


def test_age_x25519_recipient_is_refused(tmp_path: Path) -> None:
    src = tmp_path / "plain.dump"
    src.write_bytes(b"PGDMP")
    dest = tmp_path / "plain.dump.age"
    with pytest.raises(AgeRecipientRefused):
        encrypt_file(src, dest, "age1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq")
    assert not dest.exists()
