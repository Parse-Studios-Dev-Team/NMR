"""Backup manifest schema nmr.backup.v1."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nmr_backup.atomic import write_json_atomic
from nmr_backup.checksum import sha256_file

MANIFEST_SCHEMA = "nmr.backup.v1"


def new_backup_id(now: datetime) -> str:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_manifest(
    *,
    backup_id: str,
    created_at: datetime,
    pg_version: str,
    dump_path: Path,
    table_counts: dict[str, int],
    restored_ok: bool,
    replicas: dict[str, str],
    encryption: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "id": backup_id,
        "created_at": created_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pg_version": pg_version,
        "dump_format": "custom",
        "sha256": sha256_file(dump_path),
        "bytes": dump_path.stat().st_size,
        "table_counts": dict(table_counts),
        "restored_ok": restored_ok,
        "replicas": dict(replicas),
    }
    if encryption is not None:
        # sha256/bytes above describe the sealed file on disk; the plaintext
        # digest lets a restore confirm what came out of the decrypt.
        manifest["encryption"] = dict(encryption)
    return manifest


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    write_json_atomic(path, manifest)


def parse_manifest(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    schema = raw.get("schema")
    if schema != MANIFEST_SCHEMA:
        raise ValueError(f"manifest schema must be {MANIFEST_SCHEMA}, got {schema!r}")
    return raw
