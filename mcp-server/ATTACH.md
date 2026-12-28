# Attach the Accountant

One MCP server, one catalog. Claude, Cursor, Codex, and Grok are clients of the same Accountant. Do not mint a per-IDE user.

## Stranger install

From a clone, with Docker:

Write `.env` with fresh generated secrets before the first boot. Follow [INSTALL.md](../INSTALL.md) for the copy-pasteable snippet and the rest of the install. Do not start the stack on a published example admin password.

```bash
docker compose up -d --build
curl http://localhost:8010/health
```

Sign in at http://localhost:3010 as `admin` with the `DEFAULT_ADMIN_PASSWORD` you wrote into `.env`. Personal mode is the default. The backup sidecar stays off unless you opt in.

`.env` already contains:

| Name | What it does |
| --- | --- |
| `NMR_AGENT_SECRET` | Masked automation reader. Reads work. Writes and what-if stay closed. |
| `secrets/owner-agent-secret` | Bootstrap admin's agent. Generated on first boot. Owner writes and `forecast_what_if`. |
| `NMR_HANDLE_KEYS` | `id:` plus base64 of 32 bytes. The MCP process exits 2 without it. |
| `NMR_API_BASE_URL` | Defaults to `http://localhost:8010` in the launchers. Deployment comes from `GET /health` on this URL. |

Owner session (writes and what-if):

```bash
mcp-server/bin/run-stdio-owner
```

That launcher sets `NMR_SESSION_AUDIENCE=owner` and `NMR_AGENT_USER_SECRET` from the generated owner secret file. It unsets `NMR_DEPLOYMENT` after reading `.env`. Exact cents stay off unless `GET /health` says `personal`. It does not read the Keychain. Owner writes need `NMR_HOUSEHOLD_ACCOUNT_IDS`. Create `mcp-server/.venv` and install `requirements.txt` so `httpx` is available; the launchers refuse to start without that venv.

Masked reads:

```bash
mcp-server/bin/run-stdio
```

`forecast_what_if` is allowed for that owner in personal mode. It stays closed for every other role, and it stays closed in customer mode, including an owner agent.

## Grok Bot or any stdio client

Point the client at the same command. Grok Bot, Claude, Cursor, and Codex differ only in the file that holds this block.

```json
{
  "mcpServers": {
    "nmr-v2": {
      "command": "/ABS/PATH/TO/NMR/mcp-server/bin/run-stdio-owner",
      "cwd": "/ABS/PATH/TO/NMR/mcp-server"
    }
  }
}
```

Use `run-stdio` in that command when the client should stay a masked reader. Do not put secrets in the client config. Both launchers load the repo `.env`.

One MCP server, one automation secret for masked reads, one owner secret for the bootstrap admin. Claude, Cursor, Codex, and Grok are clients of the same Accountant — do not mint a per-IDE user.

Source of truth for persona and rules: [`accountant/INSTRUCTIONS.md`](./accountant/INSTRUCTIONS.md). The server sends that file as MCP `instructions` on initialize.

## Shared settings

| What | Value |
| --- | --- |
| Backend base URL | `NMR_API_BASE_URL` — local V2 is `http://localhost:8010` (Compose in-network: `http://backend:8000`) |
| Agent secret | `NMR_AGENT_SECRET` — exchanged at `POST /api/agent/auth` for the `automation` user |
| Tools | The registered catalog from `get_server_capabilities`. Same list for every client. |
| Balance | `get_snapshot` only. Do not compute. |
| Deletes | `delete_transaction` and `stop_scheduled` require `confirm: true` after you ask. `remove_import_batch` dry-runs without confirm and deletes only with `confirm: true` after backup. Envelope writes are allowed. |

Grant the `automation` user `user_accounts` rows for every account the Accountant should see.

Grants are the delete boundary as well as the read boundary. An agent credential for one checking account cannot remove a transfer into another account, and it will not leave that transfer half-deleted.

```bash
export NMR_API_BASE_URL=http://localhost:8010
export NMR_AGENT_SECRET=...   # same secret in every client
python src/server.py          # from mcp-server/
```

Do not run `mcp-server` as a Compose daemon. It is stdio: with no client on stdin it exits 0, and `restart: unless-stopped` restart-loops. Default `docker compose up` does not start it (`profiles: [mcp]`). Clients spawn `python src/server.py` locally against `http://localhost:8010`. Optional isolated run: `docker compose --profile mcp run --rm mcp-server`.

## Claude

Claude Desktop: `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or `%APPDATA%\Claude\claude_desktop_config.json` (Windows).

Claude Code: `claude mcp add` or project `.mcp.json`.

```json
{
  "mcpServers": {
    "nmr-v2": {
      "command": "python",
      "args": ["src/server.py"],
      "cwd": "/ABS/PATH/TO/NMR/mcp-server",
      "env": {
        "NMR_API_BASE_URL": "http://localhost:8010",
        "NMR_AGENT_SECRET": "${NMR_AGENT_SECRET}"
      }
    }
  }
}
```

Optional: add a Claude project instruction that says “Follow `mcp-server/accountant/INSTRUCTIONS.md`.” The MCP initialize payload already includes it.

## Cursor

Project: `.cursor/mcp.json`. Global: `~/.cursor/mcp.json`. Agent mode only.

Cursor.app does not load the repo `.env`. Use `mcp-server/bin/run-stdio` so the same `NMR_AGENT_SECRET` as Compose reaches the server. Do not put the secret in `mcp.json`. That launcher stays masked. Local unmasked reads are `mcp-server/bin/run-stdio-owner` only, and only for ids in `NMR_HOUSEHOLD_ACCOUNT_IDS`. Do not set `NMR_LOCAL_READ` in `.env`.

```json
{
  "mcpServers": {
    "nmr-v2": {
      "command": "/ABS/PATH/TO/NMR/mcp-server/bin/run-stdio",
      "cwd": "/ABS/PATH/TO/NMR/mcp-server",
      "env": {
        "NMR_API_BASE_URL": "http://localhost:8010"
      }
    }
  }
}
```

Standing household notes live in gitignored `accountant/HOUSEHOLD.local.md` (template: `accountant/HOUSEHOLD.example.md`). Copy the example to `HOUSEHOLD.local.md` and fill in placeholders locally. Do not commit that file.

## Codex

`~/.codex/config.toml` (or project `.codex/config.toml` on a trusted repo). Key is `mcp_servers`, TOML not JSON.

```toml
[mcp_servers.nmr-v2]
command = "python"
args = ["src/server.py"]
cwd = "/ABS/PATH/TO/NMR/mcp-server"

[mcp_servers.nmr-v2.env]
NMR_API_BASE_URL = "http://localhost:8010"
NMR_AGENT_SECRET = "..."
```

Same secret as Claude and Cursor. Do not create a Codex user.

## Any MCP client

If the client can launch a stdio MCP server, give it the same command, `cwd`, `NMR_API_BASE_URL`, and `NMR_AGENT_SECRET`. Load `accountant/INSTRUCTIONS.md` as the system or project instruction if the client ignores MCP `instructions`. Do not fork the tool list.

## Two clients, same figures

You do not need live Claude+Codex in CI. To prove two desks see the same books:

1. Start one backend and one `mcp-server` with one `NMR_AGENT_SECRET`.
2. From client A call `get_snapshot` with an explicit `as_of` (YYYY-MM-DD).
3. From client B call `get_snapshot` with the same `as_of`.
4. `accounts[].available`, `accounts[].projected`, and `ready_to_assign` must match. `get_auth_status` is `automation` on both.

`backend/tests/test_mcp_accountant.py` does this with two HTTP sessions against the same agent secret.
