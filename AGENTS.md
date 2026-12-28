# AGENTS.md

Goal: install, verify, and optionally attach NMR locally for your user.

NMR is a personal bookkeeping app. HTTP, the web UI, and MCP all call one balance function.

## Zero-to-running

1. Check prerequisites: `docker compose version`; free local ports `3010`, `8010`, `5433`, and `8091`; about 4 GB RAM and 3–5 GB disk. Python 3.11+ on the host only if attaching stdio MCP (`mcp-server/.venv`, `httpx`). macOS Python 3.9.6 is enough for the web UI and `scripts/setup.sh`.
2. If prerequisites are missing: always ask the user's permission before installing system software.
   Docker / `docker compose` missing or daemon not running: guide or install Docker Desktop.
   macOS: `brew install --cask docker` or https://www.docker.com/products/docker-desktop/, or OrbStack for a lighter Mac option. Colima is also fine: `brew install colima docker docker-compose` then `colima start`. If `docker compose` is unknown, add `cliPluginsExtraDirs` to `~/.docker/config.json`. Windows: `winget install Docker.DockerDesktop` or docker.com. Linux: Docker Engine + compose plugin.
   Wait for the user to launch Docker Desktop and confirm `docker info` succeeds before continuing.
   `git` missing: install it (`xcode-select --install` on macOS, `winget install Git.Git` on Windows) or download and unzip the repository archive directly from GitHub. A zip tree has no `.git` directory.
   `python3` (3.11+) missing: only needed if attaching a local stdio MCP client (e.g. Grok Bot Local Connectors). Install (`brew install python@3.12` / `winget install Python.Python.3.12`) or skip if the user only wants the web UI first.
3. Run `scripts/setup.sh` once. That writes `.env` if missing, starts the stack, and waits for health. Follow [docs/AGENT-SETUP.md](./docs/AGENT-SETUP.md) and [INSTALL.md](./INSTALL.md) only if the bootstrap cannot run. On Windows PowerShell, paste the INSTALL.md snippet so `.env` is UTF-8 with no BOM. On macOS or Linux, `chmod 600 .env`. Never echo, print, or commit secret values.
4. `scripts/setup.sh` already runs `docker compose up -d --build`. Verify `curl -fsS http://localhost:8010/health` returns HTTP 200 and the UI is up at `http://localhost:3010`.
5. If the user wants sample data first, offer `scripts/setup.sh --demo` or `docker compose exec backend python -m app.demo_seed --base-url http://127.0.0.1:8000`. For a tight family household use `--demo-profile paycheck-to-paycheck`. Keep that seed output private.
6. Attach over MCP (Grok Bot Local Connectors, Claude, Cursor, Codex): follow [mcp-server/ATTACH.md](./mcp-server/ATTACH.md), [mcp-server/accountant/INSTRUCTIONS.md](./mcp-server/accountant/INSTRUCTIONS.md), and [GROK_BOT_ACCOUNTANT.md](./GROK_BOT_ACCOUNTANT.md).
7. Default to the masked Privacy Gate (`mcp-server/bin/run-stdio`) unless the user explicitly asks for exact owner figures (`mcp-server/bin/run-stdio-owner`) and configures `NMR_HOUSEHOLD_ACCOUNT_IDS`.
8. Keep bindings on `127.0.0.1` unless the user explicitly asks for home-LAN access ([docs/lan.md](./docs/lan.md)).

Stop and report a failed check instead of guessing. Do not start a second stack on ports that already serve this install.

## Contributing code

Follow [CONTRIBUTING.md](./CONTRIBUTING.md). Write a failing test first, then the smallest change that makes it pass. Keep all balance math on the single balance function. Do not add a parallel balance path.

## Key docs

- [README.md](./README.md)
- [INSTALL.md](./INSTALL.md)
- [docs/AGENT-SETUP.md](./docs/AGENT-SETUP.md)
- [GROK_BOT_ACCOUNTANT.md](./GROK_BOT_ACCOUNTANT.md)
- [mcp-server/ATTACH.md](./mcp-server/ATTACH.md)
- [CONTRIBUTING.md](./CONTRIBUTING.md)
- [SECURITY.md](./SECURITY.md)
