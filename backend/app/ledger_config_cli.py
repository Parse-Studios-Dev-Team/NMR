"""python -m app.ledger_config_cli show|set --account N [--cstore-default on|off]
   [--fuel-threshold 25] [--history-first on|off] [--require-row-approval on|off]"""
import argparse
import json
from decimal import Decimal

from app.database import get_engine
from app.domain.ledger_config import configs_for, set_config


def _flag(v):
    return None if v is None else v == "on"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ledger_config_cli")
    ap.add_argument("command", choices=["show", "set"])
    ap.add_argument("--account", type=int, action="append", required=True)
    ap.add_argument("--cstore-default", choices=["on", "off"])
    ap.add_argument("--fuel-threshold")
    ap.add_argument("--history-first", choices=["on", "off"])
    ap.add_argument("--require-row-approval", choices=["on", "off"])
    ap.add_argument("--cstore-force", help="comma list of c-store payees forced to Conveniences, '' to clear")
    a = ap.parse_args(argv)
    with get_engine().begin() as conn:
        if a.command == "set":
            for acct in a.account:
                set_config(conn, acct, cstore_default=_flag(a.cstore_default),
                           fuel_threshold=Decimal(a.fuel_threshold) if a.fuel_threshold else None,
                           history_first=_flag(a.history_first), require_row_approval=_flag(a.require_row_approval),
                           cstore_force=None if a.cstore_force is None else
                           tuple(x.strip().lower() for x in a.cstore_force.split(",") if x.strip()))
        print(json.dumps({k: v.__dict__ for k, v in configs_for(conn, a.account).items()}, default=str, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
