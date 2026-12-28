# Install NMR-V2

NMR keeps the ledger on this computer. Docker Compose starts Postgres, the API, the web UI, and a local embedder. An AI client is optional and attaches later over stdio MCP.

## System requirements

| Need | Detail |
| --- | --- |
| Docker | Docker Engine with the Compose v2 plugin on Linux, or Docker Desktop on macOS or Windows. Confirm with `docker compose version`. On a Mac without Docker Desktop, Homebrew Colima works: `brew install colima docker docker-compose`, then `colima start`. |
| Git | Any recent Git, or an unzipped source archive. A `.git` directory is not required. |
| Memory | About 4 GB RAM available to Docker. |
| Disk | About 3–5 GB free for images and the Postgres volume. The embedder image includes CPU PyTorch and a sentence-transformer model that downloads on first use, so leave extra room for that download. |
| Ports | Free on this machine: `3010` (web UI), `8010` (API), `5433` (Postgres), `8091` (embedder). |
| Python | macOS ships Python 3.9.6, which is enough for `scripts/setup.sh` and the web UI. Stdio MCP clients need Python 3.11+ on the host. The Compose stack itself does not need host Python. |

The Compose file runs PostgreSQL 15 (`postgres:15`). Default publish is `127.0.0.1` only.

## Quickstart

Work from a clone or an unzipped archive of this repository. The public repo ships `main`. A `.git` directory is optional.

```bash
git clone https://github.com/Parse-Studios-Dev-Team/NMR.git
cd NMR
```

If you downloaded a zip instead, unzip it and `cd` into the folder that contains `docker-compose.yml` and `INSTALL.md`. Do not require `[ -d .git ]`.

First-run bootstrap, including `.env`, Docker checks, `docker compose up -d --build`, and the health wait:

```bash
scripts/setup.sh
```

Optional demo data in the same run:

```bash
scripts/setup.sh --demo
scripts/setup.sh --demo-profile paycheck-to-paycheck
```

`scripts/setup.sh` is idempotent: it never overwrites an existing `.env`. It auto-detects the local timezone when it can and falls back to `America/Chicago`. If Docker prints a buildx classic-builder fallback warning, the image still builds.

On macOS without Docker Desktop, install Colima as in the requirements table. If `docker compose` is not recognized, add Homebrew's plugin directory to `~/.docker/config.json`:

```json
{ "cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"] }
```

On Intel Macs the path is often `/usr/local/lib/docker/cli-plugins`. Older Homebrew Colima formulae may document `stop_timeout` as a service and still not restart after reboot; run `colima start` manually.

Manual `.env` write, if you are not using `scripts/setup.sh`: write `.env` with fresh generated secrets before the first boot. If `.env` already exists, leave it unchanged. The snippet below creates the file, prints a status line only, and does not print the secrets. Set `APP_TIMEZONE` to the household timezone.

```bash
python3 - <<'PY'
from pathlib import Path
import base64
import os
import secrets

path = Path(".env")
if path.exists():
    raise SystemExit(".env already exists; leaving it unchanged")

def token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)

admin = token(24)
secret_key = token(48)
postgres = token(24)
app_db = token(24)
agent = token(48)
handle = "k1:" + base64.b64encode(os.urandom(32)).decode("ascii")

path.write_text(
    "\n".join(
        [
            "# Localhost defaults. The API, UI, and Postgres bind 127.0.0.1.",
            f"SECRET_KEY={secret_key}",
            f"POSTGRES_PASSWORD={postgres}",
            f"NMR_APP_DB_PASSWORD={app_db}",
            f"DATABASE_URL=postgresql://postgres:{postgres}@localhost:5433/nmr_v2",
            f"TEST_DATABASE_URL=postgresql://postgres:{postgres}@localhost:5433/nmr_v2_test",
            "DEFAULT_ADMIN_USERNAME=admin",
            "DEFAULT_ADMIN_EMAIL=admin@example.com",
            f"DEFAULT_ADMIN_PASSWORD={admin}",
            "ACCESS_TOKEN_EXPIRE_MINUTES=10080",
            "PROJECTION_HORIZON_DAYS=30",
            "STALE_PROCESSING_DAYS=7",
            "APP_TIMEZONE=America/Chicago",
            f"NMR_AGENT_SECRET={agent}",
            f"NMR_HANDLE_KEYS={handle}",
            "# Leave NMR_DEPLOYMENT unset. Compose defaults to personal mode.",
            "",
        ]
    ),
    encoding="utf-8",
)
os.chmod(path, 0o600)
print("Wrote fresh secrets into .env (values not shown).")
PY
```

On Windows PowerShell 5.1 or PowerShell 7+, paste the snippet below instead of the bash block. It writes UTF-8 with no BOM. Do not create `.env` with `>`, `Out-File`, or `Set-Content`: Windows PowerShell 5.1 writes UTF-16 from `>` and `Out-File`, and `Set-Content -Encoding utf8` writes a BOM. Keep values in single quotes or concatenate with `+` so `$` is not expanded. Do not use `cp`, `export`, `sed`, or `openssl`.

```powershell
if (Test-Path -LiteralPath .env) { throw ".env already exists; leaving it unchanged" }

function New-NmrToken([int]$ByteCount) {
    $bytes = New-Object byte[] $ByteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    return [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

$admin = New-NmrToken 24
$secretKey = New-NmrToken 48
$postgres = New-NmrToken 24
$appDb = New-NmrToken 24
$agent = New-NmrToken 48
$handleBytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($handleBytes)
$rng.Dispose()
$handle = "k1:" + [Convert]::ToBase64String($handleBytes)

$lines = @(
    "# Localhost defaults. The API, UI, and Postgres bind 127.0.0.1."
    ("SECRET_KEY=" + $secretKey)
    ("POSTGRES_PASSWORD=" + $postgres)
    ("NMR_APP_DB_PASSWORD=" + $appDb)
    ("DATABASE_URL=postgresql://postgres:" + $postgres + "@localhost:5433/nmr_v2")
    ("TEST_DATABASE_URL=postgresql://postgres:" + $postgres + "@localhost:5433/nmr_v2_test")
    "DEFAULT_ADMIN_USERNAME=admin"
    "DEFAULT_ADMIN_EMAIL=admin@example.com"
    ("DEFAULT_ADMIN_PASSWORD=" + $admin)
    "ACCESS_TOKEN_EXPIRE_MINUTES=10080"
    "PROJECTION_HORIZON_DAYS=30"
    "STALE_PROCESSING_DAYS=7"
    "APP_TIMEZONE=America/Chicago"
    ("NMR_AGENT_SECRET=" + $agent)
    ("NMR_HANDLE_KEYS=" + $handle)
    "# Leave NMR_DEPLOYMENT unset. Compose defaults to personal mode."
)

$utf8 = New-Object System.Text.UTF8Encoding $false
$target = Join-Path -Path (Get-Location).Path -ChildPath ".env"
[System.IO.File]::WriteAllText($target, (($lines -join "`n") + "`n"), $utf8)
Write-Output "Wrote fresh secrets into .env (values not shown)."
```

If the host has no Python, create `.env` yourself with a local password manager. Include `SECRET_KEY`, `POSTGRES_PASSWORD`, `NMR_APP_DB_PASSWORD`, `DEFAULT_ADMIN_PASSWORD`, `NMR_AGENT_SECRET`, `NMR_HANDLE_KEYS`, `DATABASE_URL`, and `TEST_DATABASE_URL`. `SECRET_KEY` and `NMR_AGENT_SECRET` must be at least 32 characters. `NMR_HANDLE_KEYS` is `id:` plus standard base64 of 32 random bytes, for example `k1:<base64>`. Keep `DATABASE_URL` and `TEST_DATABASE_URL` in sync with `POSTGRES_PASSWORD`. Then `chmod 600 .env`.

Previously published example passwords are public stand-ins. Customer and production refuse those passwords and the other published example secrets at boot. Personal mode (the Compose default) warns on loopback and still starts, which would leave a publicly known admin password on this machine. Any published example secret also blocks a non-localhost bind (`NMR_BIND_HOST=0.0.0.0`). Set a real `DEFAULT_ADMIN_PASSWORD` before you start the stack. Remember that password: the UI login is `admin` plus the value now in `.env`. Changing `DEFAULT_ADMIN_PASSWORD` later does not rewrite an admin row that already exists.

```bash
docker compose up -d --build
curl -fsS -o /dev/null -w "%{http_code}\n" http://localhost:8010/health
```

The health check should print `200`. Then open [http://localhost:3010](http://localhost:3010) and sign in as `admin` with the `DEFAULT_ADMIN_PASSWORD` you wrote into `.env`.

The API is [http://localhost:8010](http://localhost:8010). Postgres is on `127.0.0.1:5433`. The first embedder start downloads its model; `/health` on port `8091` reports that download and is not an API crash. The backup sidecar stays off unless you opt in.

Leave `NMR_DEPLOYMENT` unset in `.env`. Compose defaults the API to personal mode.

The owner agent secret is generated on first boot into `secrets/owner-agent-secret` (mode 0600). Rotate it with `docker compose exec -u appuser backend python -m app.rotate_owner_agent`. That command prints the path, not the secret.

## Optional next steps

**Demo household.** After the API is healthy:

```bash
docker compose exec backend python -m app.demo_seed --base-url http://127.0.0.1:8000
```

That seed is idempotent and signs in as the bootstrap admin. The default profile is the original demo household. For a tight family with two kids, recurring bills, and debts, use `--demo-profile paycheck-to-paycheck`. Add `--balanced-rta` to open Home and Budget at $0 Ready to assign. Host Python can also run `python -m app.demo_seed` from `backend/` if `httpx` and `python-dotenv` are installed. The seed prints a viewer password; keep that output private.

Creating a debt in the UI or API also creates a monthly payment schedule for the minimum. Do not add a second schedule for that same payment.

**Attach an AI client.** Follow [mcp-server/ATTACH.md](./mcp-server/ATTACH.md). Use `mcp-server/bin/run-stdio-owner` for owner writes, `forecast_what_if`, and local household reads. Use `mcp-server/bin/run-stdio` for the masked automation reader. Set `NMR_HOUSEHOLD_ACCOUNT_IDS` in `.env` to the account ids the accountant may see (placeholder shape: `11,12`). Recreate the backend after that change. Without that variable, accountant reads and writes stay off. Stdio MCP needs Python 3.11+ on the host, `mcp-server/.venv`, and `httpx` from `mcp-server/requirements.txt`.

**LAN access.** See [docs/lan.md](./docs/lan.md). Replace every published example secret, change the bootstrap admin password if it is still the example, then set `NMR_BIND_HOST=0.0.0.0`. Sign-in is still required. This is home wifi, not the public internet.

**Backups.** `docker compose up` does not start the backup sidecar. Turn it on only when you intend to keep sealed dumps. See [docs/ops/database-and-backups.md](./docs/ops/database-and-backups.md).

An AI agent with shell access can follow [docs/AGENT-SETUP.md](./docs/AGENT-SETUP.md) for the same install as a non-interactive runbook. Prefer `scripts/setup.sh` so first-run is one command. Grok Bot accountant role: [GROK_BOT_ACCOUNTANT.md](./GROK_BOT_ACCOUNTANT.md).
