#!/usr/bin/env python3
"""Issue or revoke a per-user NMR agent credential.

An admin session calls POST or DELETE /api/admin/users/{id}/agent-credential.
The plaintext is printed once. It is not the shared NMR_AGENT_SECRET.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def _request(
    base_url: str,
    path: str,
    *,
    method: str,
    payload: dict | None = None,
    token: str | None = None,
) -> bytes:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"{path} failed: HTTP {exc.code} {detail}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="Issue or revoke one user's agent credential.")
    parser.add_argument("--username", required=True, help="NMR username to credential")
    parser.add_argument("--revoke", action="store_true", help="Revoke the active credential")
    parser.add_argument(
        "--deny-ledger-delete",
        action="store_true",
        help="Refuse ledger deletes for this user when issuing the credential",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    _load_env_file(root / ".env")
    base_url = os.environ.get("NMR_API_BASE_URL", "http://127.0.0.1:8010")
    admin_username = os.environ.get("NMR_ADMIN_USERNAME")
    admin_password = os.environ.get("NMR_ADMIN_PASSWORD")
    if not admin_username or not admin_password:
        print("NMR_ADMIN_USERNAME and NMR_ADMIN_PASSWORD are required", file=sys.stderr)
        return 1

    token = json.loads(
        _request(
            base_url,
            "/api/auth/login",
            method="POST",
            payload={"username": admin_username, "password": admin_password},
        )
    )["access_token"]
    listed = json.loads(_request(base_url, "/api/admin/users", method="GET", token=token))
    match = next((row for row in listed["users"] if row["username"] == args.username), None)
    if match is None:
        print(f"No user named {args.username}", file=sys.stderr)
        return 1
    user_id = match["id"]
    path = f"/api/admin/users/{urllib.parse.quote(str(user_id))}/agent-credential"
    if args.deny_ledger_delete and not args.revoke:
        path = f"{path}?deny_ledger_delete=true"
    if args.revoke:
        body = json.loads(_request(base_url, path, method="DELETE", token=token))
        print(json.dumps({"user_id": body["user_id"], "revoked": body["revoked"]}))
        return 0
    body = json.loads(_request(base_url, path, method="POST", token=token))
    print(body["agent_secret"])
    print("Store this once as NMR_AGENT_USER_SECRET. It will not be shown again.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
