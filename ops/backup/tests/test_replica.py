"""NMR-348: encrypted replica lands in the iCloud dest folder."""

from pathlib import Path

from nmr_backup.replica import replicate_to_icloud


def test_replicate_writes_encrypted_dump_and_manifest(tmp_path: Path) -> None:
    dump = tmp_path / "20260906T153001Z.dump"
    dump.write_bytes(b"secret-ledger")
    manifest = tmp_path / "20260906T153001Z.json"
    manifest.write_text('{"schema":"nmr.backup.v1","id":"20260906T153001Z"}', encoding="utf-8")
    dest = tmp_path / "icloud"

    def fake_encrypt(src: Path, dest_path: Path, recipient: str) -> None:
        dest_path.write_bytes(b"age:" + src.read_bytes() + recipient.encode())

    result = replicate_to_icloud(
        dump_path=dump,
        manifest_path=manifest,
        icloud_dir=dest,
        recipient="age1testrecipient",
        encrypt=fake_encrypt,
    )

    encrypted = dest / "20260906T153001Z.dump.age"
    copied = dest / "20260906T153001Z.json"
    assert result == "ok"
    assert encrypted.read_bytes() == b"age:secret-ledgerage1testrecipient"
    assert copied.read_text(encoding="utf-8") == manifest.read_text(encoding="utf-8")
    assert not (dest / "20260906T153001Z.dump").exists()


def test_replicate_skipped_without_recipient(tmp_path: Path) -> None:
    dump = tmp_path / "20260906T153001Z.dump"
    dump.write_bytes(b"x")
    manifest = tmp_path / "20260906T153001Z.json"
    manifest.write_text("{}", encoding="utf-8")
    dest = tmp_path / "icloud"
    dest.mkdir()
    result = replicate_to_icloud(
        dump_path=dump,
        manifest_path=manifest,
        icloud_dir=dest,
        recipient="",
    )
    assert result == "skipped"
    assert list(dest.iterdir()) == []
