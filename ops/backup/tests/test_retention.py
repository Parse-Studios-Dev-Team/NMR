"""NMR-348: generational retention — 48h / 30 daily / 12 weekly."""

from datetime import datetime, timedelta, timezone

from nmr_backup.manifest import new_backup_id
from nmr_backup.retention import BackupRef, ids_to_keep


def _ref(when: datetime) -> BackupRef:
    return BackupRef(backup_id=new_backup_id(when), created_at=when)


def test_keeps_every_success_inside_48_hours() -> None:
    now = datetime(2026, 9, 6, 16, 0, tzinfo=timezone.utc)
    recent = [_ref(now - timedelta(hours=h)) for h in (1, 6, 12, 24, 47)]
    outside_all_windows = _ref(now - timedelta(weeks=15))
    kept = ids_to_keep([*recent, outside_all_windows], now=now)
    assert {item.backup_id for item in recent} <= kept
    assert outside_all_windows.backup_id not in kept


def test_keeps_one_daily_for_30_days() -> None:
    now = datetime(2026, 9, 6, 16, 0, tzinfo=timezone.utc)
    morning = now.replace(hour=8, minute=0, second=0)
    evening = now.replace(hour=20, minute=0, second=0)
    day_a_morning = _ref(morning - timedelta(days=3))
    day_a_evening = _ref(evening - timedelta(days=3))
    day_b = _ref(morning - timedelta(days=10))
    too_old_daily = _ref(morning - timedelta(weeks=15))
    kept = ids_to_keep([day_a_morning, day_a_evening, day_b, too_old_daily], now=now)
    assert day_a_evening.backup_id in kept
    assert day_a_morning.backup_id not in kept
    assert day_b.backup_id in kept
    assert too_old_daily.backup_id not in kept


def test_keeps_one_weekly_for_12_weeks() -> None:
    now = datetime(2026, 9, 6, 16, 0, tzinfo=timezone.utc)
    this_monday = datetime(2026, 8, 31, 12, 0, tzinfo=timezone.utc)
    week_5 = _ref(this_monday - timedelta(weeks=5))
    week_5_later = _ref(this_monday - timedelta(weeks=5) + timedelta(days=2))
    week_11 = _ref(this_monday - timedelta(weeks=11))
    week_14 = _ref(this_monday - timedelta(weeks=14))
    kept = ids_to_keep([week_5, week_5_later, week_11, week_14], now=now)
    assert week_5_later.backup_id in kept
    assert week_5.backup_id not in kept
    assert week_11.backup_id in kept
    assert week_14.backup_id not in kept
