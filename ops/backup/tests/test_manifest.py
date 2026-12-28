"""NMR-348: backup manifest schema nmr.backup.v1."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from nmr_backup.checksum import sha256_file
from nmr_backup.manifest import (
    MANIFEST_SCHEMA,
    build_manifest,
    new_backup_id,
    parse_manifest,
    write_manifest,
)


def test_new_backup_id_is_utc_compact() -> None:
    now = datetime(2026, 9, 6, 15, 30, 1, tzinfo=timezone.utc)
    assert new_backup_id(now) == "20260906T153001Z"


def test_build_manifest_round_trip(tmp_path: Path) -> None:
    dump = tmp_path / "20260906T153001Z.dump"
    dump.write_bytes(b"pgdump-fixture")
    table_counts = {"ledger_entries": 3, "accounts": 1}
    built = build_manifest(
        backup_id="20260906T153001Z",
        created_at=datetime(2026, 9, 6, 15, 30, 1, tzinfo=timezone.utc),
        pg_version="15.8",
        dump_path=dump,
        table_counts=table_counts,
        restored_ok=True,
        replicas={"icloud": "ok"},
    )
    assert built["schema"] == MANIFEST_SCHEMA
    assert built["schema"] == "nmr.backup.v1"
    assert built["id"] == "20260906T153001Z"
    assert built["dump_format"] == "custom"
    assert built["sha256"] == sha256_file(dump)
    assert built["bytes"] == dump.stat().st_size
    assert built["table_counts"] == table_counts
    assert built["restored_ok"] is True
    assert built["replicas"]["icloud"] == "ok"

    dest = tmp_path / "20260906T153001Z.json"
    write_manifest(dest, built)
    loaded = parse_manifest(dest)
    assert loaded == built


def test_parse_manifest_rejects_wrong_schema(tmp_path: Path) -> None:
    dest = tmp_path / "bad.json"
    dest.write_text('{"schema": "nmr.backup.v0", "id": "x"}', encoding="utf-8")
    with pytest.raises(ValueError, match="nmr.backup.v1"):
        parse_manifest(dest)
