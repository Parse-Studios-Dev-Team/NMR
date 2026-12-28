"""NMR-348: interval run plus catch-up when the last success is stale."""

from datetime import datetime, timedelta, timezone

from nmr_backup.schedule import is_stale, should_run


NOW = datetime(2026, 9, 6, 16, 0, tzinfo=timezone.utc)


def test_should_run_when_never_succeeded() -> None:
    assert should_run(last_success=None, now=NOW) is True


def test_should_run_when_interval_elapsed() -> None:
    last = NOW - timedelta(hours=13)
    assert should_run(last_success=last, now=NOW, interval_hours=12) is True


def test_skips_when_inside_interval() -> None:
    last = NOW - timedelta(hours=6)
    assert should_run(last_success=last, now=NOW, interval_hours=12) is False


def test_catch_up_on_start_when_stale() -> None:
    last = NOW - timedelta(hours=15)
    assert (
        should_run(
            last_success=last,
            now=NOW,
            interval_hours=24,
            stale_hours=14,
            starting=True,
        )
        is True
    )


def test_run_now_forces_even_when_fresh() -> None:
    last = NOW - timedelta(hours=1)
    assert should_run(last_success=last, now=NOW, force=True) is True


def test_is_stale_after_threshold() -> None:
    last = NOW - timedelta(hours=15)
    assert is_stale(last_success=last, now=NOW, stale_hours=14) is True
    assert is_stale(last_success=NOW - timedelta(hours=2), now=NOW, stale_hours=14) is False
    assert is_stale(last_success=None, now=NOW, stale_hours=14) is True
