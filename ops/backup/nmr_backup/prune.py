"""Apply generational retention to local dumps and iCloud replicas."""

import re
from datetime import datetime, timezone
from pathlib import Path

from nmr_backup.retention import BackupRef, ids_to_keep

ID_RE = re.compile(r"^(\d{8}T\d{6}Z)")


def _ref_from_name(name: str) -> BackupRef | None:
    match = ID_RE.match(name)
    if match is None:
        return None
    backup_id = match.group(1)
    created = datetime.strptime(backup_id, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return BackupRef(backup_id=backup_id, created_at=created)


def prune_directory(directory: Path, *, now: datetime, suffix: str) -> list[str]:
    """Apply retention to backup ids that have a ``<id><suffix>`` file.

    A manifest (``<id>.json``) is removed together with its dump. Files of
    other kinds (for example legacy plaintext ``.dump`` files next to sealed
    ``.dump.cms`` files) are not considered and never removed here.
    """
    if not directory.exists():
        return []
    refs: dict[str, BackupRef] = {}
    files_by_id: dict[str, list[Path]] = {}
    manifests: dict[str, Path] = {}
    for path in directory.iterdir():
        ref = _ref_from_name(path.name)
        if ref is None:
            continue
        if path.name == f"{ref.backup_id}{suffix}":
            refs[ref.backup_id] = ref
            files_by_id.setdefault(ref.backup_id, []).append(path)
        elif path.name == f"{ref.backup_id}.json":
            manifests[ref.backup_id] = path
    keep = ids_to_keep(refs.values(), now=now)
    removed: list[str] = []
    for backup_id, paths in files_by_id.items():
        if backup_id in keep:
            continue
        for path in paths:
            path.unlink(missing_ok=True)
        manifest = manifests.get(backup_id)
        if manifest is not None:
            manifest.unlink(missing_ok=True)
        removed.append(backup_id)
    return removed
