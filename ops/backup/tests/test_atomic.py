"""NMR-348: partial files never become CURRENT."""

from pathlib import Path

from nmr_backup.atomic import promote_partial, write_bytes_atomic, write_json_atomic
from nmr_backup.status import CURRENT_NAME, point_current, read_current


def test_promote_partial_renames_and_removes_staging(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    local = tmp_path / "local"
    staging.mkdir()
    local.mkdir()
    partial = staging / "20260906T153001Z.dump.partial"
    partial.write_bytes(b"complete-dump")
    dest = local / "20260906T153001Z.dump"

    promote_partial(partial, dest)

    assert dest.read_bytes() == b"complete-dump"
    assert not partial.exists()


def test_failed_promote_leaves_current_untouched(tmp_path: Path) -> None:
    local = tmp_path / "local"
    local.mkdir()
    good = local / "20260906T120000Z.dump"
    good.write_bytes(b"good")
    point_current(tmp_path, "20260906T120000Z")
    missing = tmp_path / "staging" / "nope.dump.partial"

    try:
        promote_partial(missing, local / "20260906T153001Z.dump")
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("promote of missing partial must fail")

    assert read_current(tmp_path) == "20260906T120000Z"
    assert not (local / "20260906T153001Z.dump").exists()


def test_write_bytes_atomic_replaces_without_partial_suffix(tmp_path: Path) -> None:
    dest = tmp_path / "status.json"
    write_bytes_atomic(dest, b'{"ok":true}')
    assert dest.read_bytes() == b'{"ok":true}'
    assert list(tmp_path.glob("*.partial")) == []


def test_write_json_atomic_round_trip(tmp_path: Path) -> None:
    dest = tmp_path / CURRENT_NAME
    write_json_atomic(dest, {"id": "20260906T153001Z"})
    assert dest.read_text(encoding="utf-8")
    assert "20260906T153001Z" in dest.read_text(encoding="utf-8")
