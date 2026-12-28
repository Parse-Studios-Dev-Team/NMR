"""AD-43: without a recipient certificate the sidecar refuses instead of writing plaintext."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from nmr_backup.pipeline import run_backup


def test_run_backup_refuses_without_recipient_cert(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="refusing to write a plaintext dump"):
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=tmp_path,
            icloud_dir=tmp_path / "icloud",
            recipient="age1ignored",
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
        )
    status = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert "refusing to write a plaintext dump" in status["last_error"]
    assert list((tmp_path / "local").iterdir()) == []
    assert list((tmp_path / "staging").iterdir()) == []


def test_run_backup_refuses_bad_recipient_cert(tmp_path: Path) -> None:
    bad = tmp_path / "recipient.pem"
    bad.write_text("not a certificate\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=tmp_path / "root",
            icloud_dir=tmp_path / "icloud",
            recipient="",
            recipient_cert=bad,
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
        )
    assert list((tmp_path / "root" / "local").iterdir()) == []
