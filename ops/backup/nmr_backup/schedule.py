"""Interval schedule plus catch-up when the last success is stale."""

from datetime import datetime, timedelta, timezone


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def is_stale(
    *,
    last_success: datetime | None,
    now: datetime,
    stale_hours: int = 14,
) -> bool:
    if last_success is None:
        return True
    return _aware(now) - _aware(last_success) >= timedelta(hours=stale_hours)


def should_run(
    *,
    last_success: datetime | None,
    now: datetime,
    interval_hours: int = 12,
    stale_hours: int = 14,
    starting: bool = False,
    force: bool = False,
) -> bool:
    if force:
        return True
    if last_success is None:
        return True
    age = _aware(now) - _aware(last_success)
    if age >= timedelta(hours=interval_hours):
        return True
    if starting and age >= timedelta(hours=stale_hours):
        return True
    return False
