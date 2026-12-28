"""scripts/restore_nmr_helper.py pure checks (the container commands are exercised on the lab)."""

import importlib.util
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[3] / "scripts" / "restore_nmr_helper.py"
spec = importlib.util.spec_from_file_location("restore_nmr_helper", HELPER)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


def test_check_target_rules() -> None:
    assert helper.check_target("nmr_v2", scratch=False) == "nmr_v2"
    assert helper.check_target("nmr_v2_restoretest", scratch=True) == "nmr_v2_restoretest"
    for name, scratch in [("nmr_v2", True), ("postgres", True), ("nmr_v2_verify", True), ("other", False), ("x;drop", True)]:
        with pytest.raises(SystemExit):
            helper.check_target(name, scratch=scratch)


def test_count_mismatches() -> None:
    assert helper.count_mismatches({"a": 2, "b": 0}, {"a": 2, "b": 0, "c": 9}) == []
    assert helper.count_mismatches({"a": 2, "b": 1}, {"a": 3}) == [
        "a: restored 3 != manifest 2",
        "b: missing after restore (manifest 1)",
    ]


def test_live_diff() -> None:
    assert helper.live_diff({"a": 1}, {"a": 1}) == []
    assert helper.live_diff({"a": 1, "b": 2}, {"a": 1, "b": 3, "new": 0}) == ["b: restored 2 live 3", "new: restored - live 0"]
