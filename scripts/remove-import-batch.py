#!/usr/bin/env python3
"""NMR-428: dry-run / confirm-gated remove of one ledger import_key.

Calls POST /api/ledger/import-batch/remove. Does not invent a second delete path.
Never run --confirm from CI. Backup first: docs/ops/database-and-backups.md
and docs/ops/remove-import-batch.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def remove_request_body(
    *,
    account_id: int,
    import_key: str,
    occurred_on_to: str | None,
    confirm: bool,
) -> dict:
    body: dict = {
        "account_id": account_id,
        "import_key": import_key,
        "confirm": confirm,
    }
    if occurred_on_to:
        body["occurred_on_to"] = occurred_on_to
    return body


def _ci_locked() -> bool:
    return os.environ.get("CI") == "true" or os.environ.get("GITHUB_ACTIONS") == "true"


def _request(base_url: str, path: str, *, payload: dict, token: str | None = None) -> bytes:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"{path} failed: HTTP {exc.code} {detail}") from exc


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def main() -> int:
    parser = argparse.ArgumentParser(description="Preview or delete one ledger import_key batch.")
    parser.add_argument("--account-id", type=int, required=True)
    parser.add_argument("--import-key", required=True)
    parser.add_argument("--occurred-on-to", default=None, help="Inclusive YYYY-MM-DD upper bound")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Delete after dry-run. Also requires REMOVE_IMPORT_BATCH_CONFIRM=1.",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    _load_env_file(root / ".env")
    secret = os.environ.get("NMR_AGENT_SECRET")
    if not secret:
        print("NMR_AGENT_SECRET is required", file=sys.stderr)
        return 1

    if args.confirm:
        if _ci_locked():
            print("Refusing confirm in CI. This tool is for a local operator after backup.", file=sys.stderr)
            return 1
        if os.environ.get("REMOVE_IMPORT_BATCH_CONFIRM") != "1":
            print("Refusing confirm. Set REMOVE_IMPORT_BATCH_CONFIRM=1 after a dry-run.", file=sys.stderr)
            return 1

    base_url = os.environ.get("NMR_API_BASE_URL", "http://127.0.0.1:8010")
    print("Backup first: docs/ops/database-and-backups.md", file=sys.stderr)
    token_body = _request(base_url, "/api/agent/auth", payload={"agent_secret": secret})
    token = json.loads(token_body)["access_token"]
    body = remove_request_body(
        account_id=args.account_id,
        import_key=args.import_key,
        occurred_on_to=args.occurred_on_to,
        confirm=args.confirm,
    )
    result = _request(base_url, "/api/ledger/import-batch/remove", payload=body, token=token)
    print(json.dumps(json.loads(result), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
