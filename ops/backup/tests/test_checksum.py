"""NMR-348: SHA-256 mismatch rejects a dump."""

from pathlib import Path

import pytest

from nmr_backup.checksum import sha256_file, verify_sha256


def test_sha256_file_is_stable(tmp_path: Path) -> None:
    path = tmp_path / "dump"
    path.write_bytes(b"nmr-backup")
    first = sha256_file(path)
    second = sha256_file(path)
    assert first == second
    assert len(first) == 64


def test_verify_sha256_rejects_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "dump"
    path.write_bytes(b"nmr-backup")
    expected = sha256_file(path)
    path.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksum"):
        verify_sha256(path, expected)


def test_verify_sha256_accepts_match(tmp_path: Path) -> None:
    path = tmp_path / "dump"
    path.write_bytes(b"nmr-backup")
    verify_sha256(path, sha256_file(path))
