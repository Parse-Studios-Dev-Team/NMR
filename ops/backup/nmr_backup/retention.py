"""Generational keep: 48 hours, 30 dailies, 12 weeklies."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable


@dataclass(frozen=True)
class BackupRef:
    backup_id: str
    created_at: datetime


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def ids_to_keep(
    backups: Iterable[BackupRef],
    *,
    now: datetime,
    recent_hours: int = 48,
    daily_days: int = 30,
    weekly_weeks: int = 12,
) -> set[str]:
    items = list(backups)
    now = _aware(now)
    kept: set[str] = set()

    recent_after = now - timedelta(hours=recent_hours)
    for item in items:
        if _aware(item.created_at) >= recent_after:
            kept.add(item.backup_id)

    daily_start = now.date() - timedelta(days=daily_days)
    best_daily: dict[object, BackupRef] = {}
    for item in items:
        created = _aware(item.created_at)
        day = created.date()
        if day < daily_start:
            continue
        current = best_daily.get(day)
        if current is None or created > _aware(current.created_at):
            best_daily[day] = item
    kept.update(ref.backup_id for ref in best_daily.values())

    iso_now = now.isocalendar()
    best_weekly: dict[tuple[int, int], BackupRef] = {}
    for item in items:
        created = _aware(item.created_at)
        iso = created.isocalendar()
        weeks_ago = (iso_now.year - iso.year) * 52 + (iso_now.week - iso.week)
        if weeks_ago < 0 or weeks_ago >= weekly_weeks:
            continue
        key = (iso.year, iso.week)
        current = best_weekly.get(key)
        if current is None or created > _aware(current.created_at):
            best_weekly[key] = item
    kept.update(ref.backup_id for ref in best_weekly.values())

    return kept
