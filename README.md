# NMR — No More Regret

**v0.1.0**

Keep your real books local, and dial in exactly how much any AI gets to see.

NMR is a local-first envelope-budget ledger. The books stay on this computer: FastAPI, PostgreSQL, and a React UI. Money is entered as it happens, or by an accountant agent that you attach over MCP. There is no bank-sync feed and no CSV upload UI. Periodically you record a statement ending balance; the app shows available cash, a projection, and a cash dip as soon as dates are on the ledger.

The MCP server is a thin HTTP client with a stateless AES-GCM Privacy Gate. Masked readers see banded amounts and sealed handles. An owner stdio session can see exact household figures for the accounts you allow. HTTP, the UI, and MCP all call the same balance function.

- Install: [INSTALL.md](./INSTALL.md)
- First-run bootstrap: `scripts/setup.sh`
- Agent setup: [docs/AGENT-SETUP.md](./docs/AGENT-SETUP.md)
- Grok Bot accountant: [GROK_BOT_ACCOUNTANT.md](./GROK_BOT_ACCOUNTANT.md)
- Attach Grok Bot (Local Connectors), Claude, Cursor, Codex, or another MCP client: [mcp-server/ATTACH.md](./mcp-server/ATTACH.md)
- Release notes: [CHANGELOG.md](./CHANGELOG.md)

## Why NMR

**No More Regret** is named for the feeling after the money is already gone: regret over purchases you already made, the *"I thought I had more money than that"* moment, and the Monday-morning *"I spent how much?"* check. NMR is trying to put enough clear information in front of you that the important number actually lands — *"you spent this much money, that's a lot, you're not sticking to your budget"* — the moment the figure hits and you realize you're off plan, while you still have time to adjust before payday. The ledger stays on your machine, balances come from one function, and the point is to stop running the household from memory.

Some features, like deeper proactive spending suggestions, are still on the way as the project grows. This is an independent build, currently paced by capped AI usage, so it ships what works cleanly today and keeps expanding from there.

## Privacy Gate

Getting real value out of AI on personal finances comes down to trust, just like working with a financial institution. Some people will hand over every account and every spending detail on day one to get the sharpest advice. Others hold back at first — maybe they'll share their checking account, redact the merchant names, or give rough ranges like writing "$20 to $30" instead of "$28" — and open up only as they get comfortable. The Privacy Gate is that trust buffer for AI: you keep the controls as tight as you want, accept a little less precision while amounts are masked, and loosen it only when you decide you trust the system more.

## Requirements

| Need | Detail |
| --- | --- |
| Docker | Docker Desktop on macOS or Windows, or Docker Engine with Compose v2 on Linux. |
| Git | Any recent Git. |
| Memory | About 4 GB RAM available to Docker. |
| Disk | About 3–5 GB free, plus space for the MiniLM embedder model downloaded on first run. |
| Ports | Free local ports `3010` (UI), `8010` (API), `5433` (Postgres), and `8091` (embedder). |
| MCP only | Python 3.11+ and bash (WSL on Windows) if you attach an AI client over stdio MCP. Create `mcp-server/.venv` and install `mcp-server/requirements.txt` (`httpx`). Set `NMR_HOUSEHOLD_ACCOUNT_IDS` before owner reads or writes. The Compose stack itself does not need host Python. |

## Quickstart

Clone the public repository, or unzip a source archive, then run the first-run bootstrap. Full secret notes are in [INSTALL.md](./INSTALL.md).

```bash
git clone https://github.com/Parse-Studios-Dev-Team/NMR.git
cd NMR
scripts/setup.sh
```

`scripts/setup.sh` writes `.env` with fresh generated secrets if the file is missing, starts the stack, and waits for health. [INSTALL.md](./INSTALL.md) still has a copy-pasteable snippet that creates the file, prints a status line only, and does not print the secrets. Manual start remains:

```bash
docker compose up -d --build
curl -fsS http://localhost:8010/health
```

Sign in at [http://localhost:3010](http://localhost:3010) as `admin` with the `DEFAULT_ADMIN_PASSWORD` you wrote into `.env`. Default ports bind `127.0.0.1`: UI `3010`, API `8010`, Postgres `5433`, embedder `8091`.

Optional demo household, after the API is healthy:

```bash
docker compose exec backend python -m app.demo_seed --base-url http://127.0.0.1:8000
```

Use `--demo-profile paycheck-to-paycheck` for the tight family preset.

Optional AI attach: run `mcp-server/bin/run-stdio` for the masked Privacy Gate reader, or `mcp-server/bin/run-stdio-owner` for owner access. See [mcp-server/ATTACH.md](./mcp-server/ATTACH.md). Stdio MCP needs Python 3.11+ on the host.

## Architecture

```
frontend/      React 18 + MUI 5 web UI
backend/       FastAPI ledger, one available() / projected() balance function
mcp-server/    stdio MCP client + stateless AES-GCM Privacy Gate
postgres:15    local ledger volume
embedder       CPU MiniLM embeddings; model downloads on first use
```

Compose defaults to personal mode on loopback. Previously published example secrets are refused before a non-localhost bind. Write fresh values into `.env` as described in [INSTALL.md](./INSTALL.md). The owner agent secret is generated on first boot into `secrets/owner-agent-secret`. Rotate it with `docker compose exec -u appuser backend python -m app.rotate_owner_agent` (prints the path, not the secret).

To show the books to a CPA or partner, generate a signed JSON or PDF snapshot and send the file. There is no live share link. See [docs/signed-export.md](./docs/signed-export.md). The month package wraps that export for the outside accountant. NMR does not email it. See [docs/month-package.md](./docs/month-package.md).

Home-wifi bind: [docs/lan.md](./docs/lan.md). Accountant persona: [mcp-server/accountant/INSTRUCTIONS.md](./mcp-server/accountant/INSTRUCTIONS.md).

## Contributing

See [CONTRIBUTING.md](./CONTRIBUTING.md). Work happens on `feature/nmr-XX-slug` branches, merges to `dev`, and releases from `dev` to `main`. Use Conventional Commits with the ticket key. Write a failing test first, then the smallest change that makes it pass.

## License

NMR is licensed under the GNU Affero General Public License v3.0. See [LICENSE](./LICENSE). Report vulnerabilities as described in [SECURITY.md](./SECURITY.md).
