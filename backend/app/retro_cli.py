"""Server-side retro reconciliation CLI (run inside the backend container).

  python -m app.retro_cli plan    --user USER --selector sel.json [--masked]
  python -m app.retro_cli approve --approver USER --plan-hash H          (interactive)
  python -m app.retro_cli apply   --user USER --selector sel.json --plan-hash H --approval-id N --why TEXT
  python -m app.retro_cli approve --approver USER --undo-run N             (interactive)
  python -m app.retro_cli undo    --user USER --run-id N --approval-id N --why TEXT

plan never writes. apply/undo run in one transaction and roll back on any error.
"""

import argparse
import json
import sys

from sqlalchemy import text

from app.database import get_engine
from app.domain.retro_reconcile import (RetroError, Selector, apply_plan, approval_entity, build_plan,
                                        create_approval, mask_plan, undo_apply, undo_entity)


def _user_id(conn, username: str) -> int:
    uid = conn.execute(text("SELECT id FROM users WHERE username = :u"), {"u": username}).scalar()
    if uid is None:
        raise RetroError(f"no user {username!r}")
    return int(uid)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="retro_cli")
    ap.add_argument("command", choices=["plan", "approve", "apply", "undo"])
    ap.add_argument("--user")
    ap.add_argument("--approver")
    ap.add_argument("--selector")
    ap.add_argument("--plan-hash")
    ap.add_argument("--undo-run", type=int)
    ap.add_argument("--run-id", type=int)
    ap.add_argument("--approval-id", type=int)
    ap.add_argument("--why", default="")
    ap.add_argument("--masked", action="store_true")
    args = ap.parse_args(argv)
    engine = get_engine()
    try:
        if args.command == "plan":
            with engine.connect() as conn:
                plan = build_plan(conn, _user_id(conn, args.user), Selector.from_dict(json.load(open(args.selector))))
                conn.rollback()
            print(json.dumps(mask_plan(plan) if args.masked else plan, indent=2, default=str))
        elif args.command == "approve":
            bound = undo_entity(args.undo_run) if args.undo_run else approval_entity(args.plan_hash or "")
            if not sys.stdin.isatty():
                raise RetroError("approve is interactive; run it yourself in a terminal")
            typed = input(f"Type the full value to approve [{bound}]: ").strip()
            if typed != bound:
                raise RetroError("confirmation did not match; nothing approved")
            with engine.begin() as conn:
                print(json.dumps({"approval_id": create_approval(conn, _user_id(conn, args.approver), bound)}))
        elif args.command == "apply":
            with engine.begin() as conn:
                out = apply_plan(conn, _user_id(conn, args.user), Selector.from_dict(json.load(open(args.selector))),
                                 args.plan_hash, args.approval_id, args.why)
            print(json.dumps(out, indent=2, default=str))
        else:
            with engine.begin() as conn:
                out = undo_apply(conn, _user_id(conn, args.user), args.run_id, args.approval_id, args.why)
            print(json.dumps(out, indent=2, default=str))
    except RetroError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
