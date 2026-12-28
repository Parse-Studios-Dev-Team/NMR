#!/usr/bin/env python3
"""NMR-514: list Processing rows for one account and the status change proposed for each.

Dry-run unless --apply is passed. --apply records stale flags in the audit log.
It does not clear or delete ledger rows. Protected row ids are never written.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.database import get_engine
from app.domain.processing_reconcile import reconcile_processing


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="List Processing rows and proposed status changes. Dry-run unless --apply."
    )
    parser.add_argument("--account-id", type=int, required=True)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Record stale flags in the audit log. Refused in CI. Never touches protected row ids.",
    )
    parser.add_argument("--as-of", default=None, help="YYYY-MM-DD. Defaults to the business today.")
    return parser.parse_args(argv)


def _ci_locked() -> bool:
    return os.environ.get("CI") == "true" or os.environ.get("GITHUB_ACTIONS") == "true"


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.apply and _ci_locked():
        print("Refusing --apply in CI.", file=sys.stderr)
        return 1
    _load_env_file(ROOT / ".env")
    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    engine = get_engine()
    with engine.begin() as conn:
        report = reconcile_processing(
            conn,
            args.account_id,
            apply=args.apply,
            today=as_of,
        )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
