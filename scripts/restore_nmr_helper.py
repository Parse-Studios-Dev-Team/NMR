"""Restore helper for scripts/restore-nmr.sh. Runs inside the backup container.

restore-nmr.sh pipes this file to ``python3 -`` in nmr_v2_backup, which has the
same pg_dump/pg_restore major as the dumps it writes (17) and the nmr_backup
package. The database URL comes from that container's DATABASE_URL and is never
printed. Only database names, table names and row counts reach stdout.

    python3 - <cmd> <target> [manifest-json]

cmds: url (prints nothing; exit 0 if the target name is safe), recreate, drop,
reset-schema, check-counts, compare-live.
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

LIVE_DB = "nmr_v2"
SAFE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SCRATCH_PREFIX = "nmr_v2_restore"


def check_target(name: str, *, scratch: bool) -> str:
    if not SAFE.match(name or ""):
        raise SystemExit(f"unsafe database name: {name!r}")
    if scratch and name == LIVE_DB:
        raise SystemExit("a scratch restore can't target the live database nmr_v2")
    if scratch and not name.startswith(SCRATCH_PREFIX):
        raise SystemExit(f"scratch database names start with {SCRATCH_PREFIX}")
    if not scratch and name != LIVE_DB:
        raise SystemExit("only nmr_v2 is restored in place; use a scratch restore for anything else")
    return name


def count_mismatches(expected: dict[str, Any], actual: dict[str, int]) -> list[str]:
    """Tables in the manifest whose restored count differs (or that are missing)."""
    out = []
    for table, count in sorted(expected.items()):
        if table not in actual:
            out.append(f"{table}: missing after restore (manifest {int(count)})")
        elif int(actual[table]) != int(count):
            out.append(f"{table}: restored {actual[table]} != manifest {int(count)}")
    return out


def live_diff(restored: dict[str, int], live: dict[str, int]) -> list[str]:
    """Per-table differences between the restored copy and the live database."""
    rows = []
    for table in sorted(set(restored) | set(live)):
        r, lv = restored.get(table), live.get(table)
        if r != lv:
            rows.append(f"{table}: restored {'-' if r is None else r} live {'-' if lv is None else lv}")
    return rows


def main(argv: list[str]) -> int:  # pragma: no cover - runs in the container
    from nmr_backup.db import drop_database, recreate_database, sibling_url, table_counts

    import psycopg2

    cmd, target = argv[0], argv[1]
    scratch = os.environ.get("NMR_RESTORE_SCRATCH") == "1"
    check_target(target, scratch=scratch)
    base = os.environ["DATABASE_URL"]
    url = sibling_url(base, target)
    if cmd == "url":
        return 0
    if cmd == "recreate":
        recreate_database(base, target)
    elif cmd == "drop":
        drop_database(base, target)
    elif cmd == "reset-schema":
        conn = psycopg2.connect(url)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        conn.close()
    elif cmd == "check-counts":
        expected = json.loads(argv[2]).get("table_counts") or {}
        if not expected:
            raise SystemExit("manifest has no table_counts; can't confirm the restore")
        bad = count_mismatches(expected, table_counts(url))
        if bad:
            print("\n".join(bad), file=sys.stderr)
            return 1
        print(f"Table counts match the manifest ({len(expected)} tables).")
    elif cmd == "compare-live":
        restored, live = table_counts(url), table_counts(sibling_url(base, LIVE_DB))
        diff = live_diff(restored, live)
        print(f"Restored vs live: {len(restored)} tables restored, {len(live)} live, {len(diff)} differ.")
        for row in diff:
            print("  " + row)
    else:
        raise SystemExit(f"unknown command {cmd}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
