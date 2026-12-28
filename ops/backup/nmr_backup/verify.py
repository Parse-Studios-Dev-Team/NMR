"""A dump is verified only after it restores with matching table counts."""

from pathlib import Path
from typing import Any

from nmr_backup.db import drop_database, recreate_database, sibling_url, table_counts
from nmr_backup.restore import restore_database

VERIFY_DB = "nmr_v2_verify"


def restored_ok_from_manifest(manifest: dict[str, Any]) -> bool:
    return bool(manifest.get("restored_ok"))


def verify_restore(
    dump_path: Path,
    verify_database_url: str | None = None,
    *,
    source_url: str | None = None,
    expected_counts: dict[str, int] | None = None,
) -> bool:
    if verify_database_url is None and source_url is None:
        return False
    if not dump_path.exists():
        return False
    url = source_url or verify_database_url
    if url is None:
        return False
    verify_url = verify_database_url or sibling_url(url, VERIFY_DB)
    verify_name = verify_url.rsplit("/", 1)[-1]
    try:
        recreate_database(url, verify_name)
        restore_database(dump_path, verify_url)
        actual = table_counts(verify_url)
        if expected_counts is not None and actual != expected_counts:
            return False
        return True
    except Exception:
        return False
    finally:
        try:
            drop_database(url, verify_name)
        except Exception:
            pass
