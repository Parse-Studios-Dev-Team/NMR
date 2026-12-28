"""The backend suite must not open a privacy vault left by an earlier run.

A reused PARSE_PRIVACY_ROOT sealed under a previous PARSE_VAULT_KEY makes the
masked MCP call path fail closed with SwappedRecord. HTTP tool wrappers never
load that vault, so the failure shows up only on the first server call.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from tests.conftest import isolate_session_privacy_root


def test_isolate_session_privacy_root_replaces_a_vault_from_another_run(
    tmp_path: Path, monkeypatch
) -> None:
    leftover = tmp_path / "leftover-privacy"
    leftover.mkdir()
    (leftover / "scope-from-another-key").mkdir()
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(leftover))
    monkeypatch.setenv("PARSE_SQLITE", str(leftover / "checkpoints.sqlite"))

    fresh = isolate_session_privacy_root()

    assert fresh != leftover
    assert fresh.is_dir()
    assert stat.S_IMODE(fresh.stat().st_mode) == 0o700
    assert list(fresh.glob("scope-*")) == []
    assert os.environ["PARSE_PRIVACY_ROOT"] == str(fresh)
    assert os.environ["PARSE_SQLITE"] == str(fresh / "checkpoints.sqlite")
    assert (leftover / "scope-from-another-key").is_dir()
