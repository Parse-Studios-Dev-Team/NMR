# Agent setup runbook

This runbook is for an AI agent with shell and system access. It installs the same local stack as [INSTALL.md](../INSTALL.md). Prefer one command, `scripts/setup.sh`, instead of chaining many separate shell approvals. Do the remaining steps in order. Stop and report the failed check instead of guessing. Grok Bot accountant role: [GROK_BOT_ACCOUNTANT.md](../GROK_BOT_ACCOUNTANT.md).

Human install instructions stay in `INSTALL.md`. Client wiring stays in [mcp-server/ATTACH.md](../mcp-server/ATTACH.md).

## Safety rules

- Never print `.env`, never `cat` or `echo` secret values, and never copy `secrets/owner-agent-secret` into logs, chat, tickets, or command output.
- Never run `docker compose down -v` on an existing ledger. That deletes the Postgres volume and the books.
- Never bind `0.0.0.0` unless the human explicitly asks **and** every published example secret has been replaced, including the bootstrap admin password.
- Do not start the backup sidecar unless the human asks.
- Do not paste demo-seed output that contains a generated viewer password into a public log.

## Preflight

Run these checks before cloning or booting. Each command should succeed without printing secrets.

**Docker daemon**

```bash
docker info >/dev/null
docker compose version
```

If `docker info` fails, the daemon is not running. Start Docker Desktop or the Docker Engine service, then retry. On macOS without Docker Desktop: `brew install colima docker docker-compose` and `colima start`. Older Homebrew Colima may not restart after reboot; run `colima start` manually.

**Compose v2**

`docker compose version` must report Compose v2. The legacy `docker-compose` binary is not the install path. If Homebrew installed `docker-compose` but `docker compose` is unknown, add `cliPluginsExtraDirs` to `~/.docker/config.json`, for example `["/opt/homebrew/lib/docker/cli-plugins"]` (Intel Macs often use `/usr/local/lib/docker/cli-plugins`).

**Ports 3010, 8010, 5433, and 8091 are free**

```bash
python3 - <<'PY'
import socket
ports = (3010, 8010, 5433, 8091)
busy = []
for port in ports:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        if sock.connect_ex(("127.0.0.1", port)) == 0:
            busy.append(port)
    finally:
        sock.close()
if busy:
    raise SystemExit("ports in use: " + ",".join(str(p) for p in busy))
print("ports free")
PY
```

If a port is busy, identify the listener and ask the human before stopping anything. An already running NMR stack on these ports is not a failed install; verify `/health` instead of starting a second copy.

**Disk space**

Need about 3–5 GB free, plus room for the embedder model download on first use. About 4 GB RAM should be available to Docker.

```bash
df -Pk .
```

**Python 3.11+ when MCP is requested**

Skip this check when the human only wants the web UI. macOS ships Python 3.9.6, which can run `scripts/setup.sh`. Stdio MCP still needs 3.11+.

```bash
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'
python3 --version
```

## Install

### 1. Clone, unzip, or verify the repo

If the working tree already contains `docker-compose.yml` and `INSTALL.md`, stay there. A zip download has no `.git` directory; that is fine.

```bash
if [ -d .git ]; then
  git rev-parse --is-inside-work-tree
  git remote -v
  git pull --ff-only
fi
```

Otherwise clone:

```bash
git clone https://github.com/Parse-Studios-Dev-Team/NMR.git
cd NMR
```

Confirm `docker-compose.yml` and `INSTALL.md` exist. Then run the single bootstrap:

```bash
scripts/setup.sh
```

Use `scripts/setup.sh --demo` or `scripts/setup.sh --demo-profile paycheck-to-paycheck` when the human wants sample data. Skip the manual `.env` and `docker compose` steps below when `scripts/setup.sh` already succeeded.

### 2. Write `.env` with fresh secrets

If `.env` already exists, do not overwrite it. Report that a previous install is present and ask before changing secrets. An existing Postgres volume keeps the password from first init.

Generate `DEFAULT_ADMIN_PASSWORD`, `SECRET_KEY`, `POSTGRES_PASSWORD`, `NMR_AGENT_SECRET`, `NMR_HANDLE_KEYS` (`k1:` plus standard base64 of 32 bytes), and `NMR_APP_DB_PASSWORD`. Write `DATABASE_URL` and `TEST_DATABASE_URL` so they use the new Postgres password. Write the file directly. Print a status line only.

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

postgres = token(24)
path.write_text(
    "\n".join(
        [
            "# Localhost defaults. The API, UI, and Postgres bind 127.0.0.1.",
            f"SECRET_KEY={token(48)}",
            f"POSTGRES_PASSWORD={postgres}",
            f"NMR_APP_DB_PASSWORD={token(24)}",
            f"DATABASE_URL=postgresql://postgres:{postgres}@localhost:5433/nmr_v2",
            f"TEST_DATABASE_URL=postgresql://postgres:{postgres}@localhost:5433/nmr_v2_test",
            "DEFAULT_ADMIN_USERNAME=admin",
            "DEFAULT_ADMIN_EMAIL=admin@example.com",
            f"DEFAULT_ADMIN_PASSWORD={token(24)}",
            "ACCESS_TOKEN_EXPIRE_MINUTES=10080",
            "PROJECTION_HORIZON_DAYS=30",
            "STALE_PROCESSING_DAYS=7",
            "APP_TIMEZONE=America/Chicago",
            f"NMR_AGENT_SECRET={token(48)}",
            "NMR_HANDLE_KEYS=k1:" + base64.b64encode(os.urandom(32)).decode("ascii"),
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

Confirm mode `600` without reading the file contents:

```bash
python3 -c 'import os, stat; mode = stat.S_IMODE(os.stat(".env").st_mode); raise SystemExit(0 if mode == 0o600 else 1)'
```

Tell the human that the admin username is `admin` and that the password is the `DEFAULT_ADMIN_PASSWORD` now stored in `.env`. Do not print that password. They can read it locally from `.env` if they need it.

### 3. Boot the stack

```bash
docker compose up -d --build
```

Poll until both endpoints return HTTP 200. First boot builds images and can take several minutes.

```bash
python3 - <<'PY'
import time
import urllib.error
import urllib.request

targets = (
    "http://127.0.0.1:8010/health",
    "http://127.0.0.1:3010",
)
deadline = time.time() + 600
pending = set(targets)
while pending and time.time() < deadline:
    ready = []
    for url in pending:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    ready.append(url)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
    for url in ready:
        pending.remove(url)
        print(f"ready {url}")
    if pending:
        time.sleep(3)
if pending:
    raise SystemExit("timed out waiting for: " + ", ".join(sorted(pending)))
print("stack ready")
PY
```

The embedder on `8091` downloads `sentence-transformers/all-MiniLM-L6-v2` on first use. `GET http://127.0.0.1:8091/health` can return HTTP 200 with `"ok": false` and `"detail": "embedding model is downloading"`. That is expected. A failed download names the error on that same embedder health payload. Neither case is an API crash. The API health check is `http://127.0.0.1:8010/health`.

After a successful boot, `secrets/owner-agent-secret` should exist. Check presence and mode only:

```bash
python3 -c 'from pathlib import Path; import os, stat; p = Path("secrets/owner-agent-secret"); raise SystemExit(0 if p.is_file() and stat.S_IMODE(p.stat().st_mode) == 0o600 else 1)'
```

## Optional MCP verification

Do this only when the human asked to attach an AI client. Requires Python 3.11+.

```bash
python3 -m venv mcp-server/.venv
mcp-server/.venv/bin/pip install -r mcp-server/requirements.txt
```

Confirm launcher readiness without printing secrets:

```bash
test -x mcp-server/bin/run-stdio
test -x mcp-server/bin/run-stdio-owner
mcp-server/.venv/bin/python -c 'import mcp, httpx, cryptography'
python3 - <<'PY'
from pathlib import Path

def env_value(name: str) -> str:
    prefix = name + "="
    for line in Path(".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            return line[len(prefix):]
    return ""

handle = env_value("NMR_HANDLE_KEYS")
agent = env_value("NMR_AGENT_SECRET")
if not handle or handle.startswith("k1:UkVQTEFDRV9NRV9IQU5ETEVfS0VZ"):
    raise SystemExit("NMR_HANDLE_KEYS is missing or still the published example")
if not agent or agent.startswith("REPLACE_ME_"):
    raise SystemExit("NMR_AGENT_SECRET is missing or still the published example")
owner = Path("secrets/owner-agent-secret")
if not owner.is_file() or owner.stat().st_size < 32:
    raise SystemExit("owner agent secret file is missing")
print("MCP launchers and secret files are present (values not shown).")
PY
```

The probe above reads `.env` in process and prints no values. Do not add `echo`, `cat`, or debug prints.

`run-stdio` is the masked automation reader. `run-stdio-owner` is the owner launcher and reads `secrets/owner-agent-secret`. Both are stdio servers: they wait on a client and are not HTTP daemons.

Tell the human how to wire their client from [mcp-server/ATTACH.md](../mcp-server/ATTACH.md). Point them at an absolute path to the chosen launcher. Remind them to set `NMR_HOUSEHOLD_ACCOUNT_IDS` in `.env` to real account ids, then recreate the backend. Do not put secrets in the client config.

## Troubleshooting

| Symptom | What to check | What to do |
| --- | --- | --- |
| API exits or login fails with the published example password | `.env` still has `DEFAULT_ADMIN_PASSWORD=REPLACE_ME_ADMIN_PASSWORD`, or customer/production mode is on | Write a real admin password before first boot. Customer and production refuse published examples at boot. Personal loopback warns and can still start, which leaves a public password in place. |
| Bind refused / container will not listen on wifi | `NMR_BIND_HOST` is not loopback while a published example secret remains, or the stored admin hash is still the example | Replace every published example, change the bootstrap admin password if needed, then set the bind. See [lan.md](./lan.md). |
| Port conflict | Preflight reports `3010`, `8010`, `5433`, or `8091` in use | Find the listener. If it is this stack, verify health. Otherwise ask the human before stopping another process. |
| Docker not running | `docker info` fails | Start Docker Desktop, the Engine daemon, or `colima start`, then retry `docker compose version`. |
| `docker compose` unknown on Mac | Homebrew `docker-compose` is installed | Add `cliPluginsExtraDirs` to `~/.docker/config.json`. See [INSTALL.md](../INSTALL.md). |
| Zip archive, `git` commands fail | No `.git` directory | Skip git. Confirm `docker-compose.yml` and run `scripts/setup.sh`. |
| Missing `NMR_HANDLE_KEYS` | MCP exits 2, or `.env` has an empty handle key | Write `k1:` plus standard base64 of 32 bytes. The published example key is not a usable install key. |
| Backend cannot connect to Postgres after a password edit | Volume was initialized with a different `POSTGRES_PASSWORD` | Put the original password back, or rotate with `ALTER USER` as in [lan.md](./lan.md). Do not delete the volume. |
| Embedder health says the model is downloading | First boot, or a slow model download | Wait. This is not an API crash. If the payload names a download error, check network access and disk space. |
| `docker compose up` fails on a missing variable | `.env` was not written, or a required password is empty | Write `.env` with fresh secrets as in step 2. Compose requires `POSTGRES_PASSWORD`, `NMR_APP_DB_PASSWORD`, `SECRET_KEY`, and `DEFAULT_ADMIN_PASSWORD`. |
