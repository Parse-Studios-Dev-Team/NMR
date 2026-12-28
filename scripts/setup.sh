#!/usr/bin/env bash
# First-run NMR bootstrap. One invocation writes .env if needed, checks Docker,
# starts the Compose stack, and optionally seeds demo data.
# Works from a git clone or an unzipped archive. Compatible with macOS /bin/bash 3.2.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

DEMO=0
DEMO_PROFILE="default"
HEALTH_TIMEOUT="${NMR_SETUP_HEALTH_TIMEOUT:-600}"

usage() {
  echo "usage: scripts/setup.sh [--demo] [--demo-profile default|paycheck-to-paycheck]" >&2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --demo)
      DEMO=1
      shift
      ;;
    --demo-profile)
      if [ $# -lt 2 ]; then
        echo "setup.sh: --demo-profile needs a name" >&2
        exit 2
      fi
      DEMO=1
      DEMO_PROFILE="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "setup.sh: unknown argument: $1" >&2
      usage
      exit 2
      ;;
  esac
done

if [ ! -f "$ROOT/docker-compose.yml" ] || [ ! -f "$ROOT/INSTALL.md" ]; then
  echo "setup.sh: run this from an NMR tree that contains docker-compose.yml and INSTALL.md" >&2
  exit 1
fi

if [ -d "$ROOT/.git" ]; then
  echo "Git checkout detected."
else
  echo "No .git directory; treating this as an unzipped archive."
fi

detect_timezone() {
  tz=""
  if [ -n "${TZ:-}" ]; then
    tz="$TZ"
  fi
  if [ -z "$tz" ] && [ -f /etc/timezone ]; then
    tz="$(tr -d ' \n' < /etc/timezone)"
  fi
  if [ -z "$tz" ] && [ -L /etc/localtime ]; then
    link="$(readlink /etc/localtime || true)"
    case "$link" in
      *zoneinfo/*) tz="${link##*zoneinfo/}" ;;
    esac
  fi
  if [ -z "$tz" ] && command -v timedatectl >/dev/null 2>&1; then
    tz="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
  fi
  if [ -z "$tz" ]; then
    tz="America/Chicago"
  fi
  printf '%s' "$tz"
}

write_env_if_missing() {
  if [ -f "$ROOT/.env" ]; then
    echo ".env already exists; leaving it unchanged."
    return 0
  fi
  tz="$(detect_timezone)"
  if command -v python3 >/dev/null 2>&1; then
    NMR_SETUP_TIMEZONE="$tz" python3 - <<'PY'
from pathlib import Path
import base64
import os
import secrets

path = Path(".env")
if path.exists():
    raise SystemExit(0)

def token(nbytes=32):
    return secrets.token_urlsafe(nbytes)

admin = token(24)
secret_key = token(48)
postgres = token(24)
app_db = token(24)
agent = token(48)
handle = "k1:" + base64.b64encode(os.urandom(32)).decode("ascii")
tz = os.environ.get("NMR_SETUP_TIMEZONE") or "America/Chicago"

path.write_text(
    "\n".join(
        [
            "# Localhost defaults. The API, UI, and Postgres bind 127.0.0.1.",
            "SECRET_KEY=" + secret_key,
            "POSTGRES_PASSWORD=" + postgres,
            "NMR_APP_DB_PASSWORD=" + app_db,
            "DATABASE_URL=postgresql://postgres:" + postgres + "@localhost:5433/nmr_v2",
            "TEST_DATABASE_URL=postgresql://postgres:" + postgres + "@localhost:5433/nmr_v2_test",
            "DEFAULT_ADMIN_USERNAME=admin",
            "DEFAULT_ADMIN_EMAIL=admin@example.com",
            "DEFAULT_ADMIN_PASSWORD=" + admin,
            "ACCESS_TOKEN_EXPIRE_MINUTES=10080",
            "PROJECTION_HORIZON_DAYS=30",
            "STALE_PROCESSING_DAYS=7",
            "APP_TIMEZONE=" + tz,
            "NMR_AGENT_SECRET=" + agent,
            "NMR_HANDLE_KEYS=" + handle,
            "# Leave NMR_DEPLOYMENT unset. Compose defaults to personal mode.",
            "",
        ]
    ),
    encoding="utf-8",
)
os.chmod(path, 0o600)
print("Wrote fresh secrets into .env (values not shown).")
print("APP_TIMEZONE=" + tz)
PY
    return 0
  fi
  echo "setup.sh: python3 is required to generate .env secrets. macOS ships Python 3.9.6, which is enough for this step." >&2
  exit 1
}

warn_compose_plugin() {
  if docker compose version >/dev/null 2>&1; then
    return 0
  fi
  echo "docker compose is not available to the Docker CLI." >&2
  if command -v docker-compose >/dev/null 2>&1; then
    echo "Homebrew docker-compose is installed, but Docker may need cliPluginsExtraDirs in ~/.docker/config.json:" >&2
    echo '  { "cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"] }' >&2
    echo "On Intel Macs the path is often /usr/local/lib/docker/cli-plugins." >&2
  fi
  echo "Install the Compose v2 plugin, then re-run scripts/setup.sh." >&2
  exit 1
}

check_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "Docker is not installed. On macOS without Docker Desktop, install Colima:" >&2
    echo "  brew install colima docker docker-compose" >&2
    echo "  colima start" >&2
    echo "Older Homebrew may not restart Colima after reboot; run colima start manually." >&2
    exit 1
  fi
  if ! docker info >/dev/null 2>&1; then
    echo "Docker is installed but the daemon is not running." >&2
    echo "Start Docker Desktop, or on a Colima install run: colima start" >&2
    echo "Older Homebrew Colima formulae may ignore stop_timeout as a service; start Colima manually after reboot." >&2
    exit 1
  fi
  warn_compose_plugin
}

wait_for_health() {
  url="http://127.0.0.1:8010/health"
  deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    code="$(curl -fsS -o /dev/null -w "%{http_code}" "$url" 2>/dev/null || true)"
    if [ "$code" = "200" ]; then
      echo "Backend health is HTTP 200."
      return 0
    fi
    sleep 2
  done
  echo "setup.sh: timed out waiting for $url" >&2
  exit 1
}

write_env_if_missing
check_docker

echo "Starting the stack with docker compose up -d --build."
echo "If Docker prints a buildx classic-builder fallback warning, the image still builds."
docker compose up -d --build

wait_for_health

if [ "$DEMO" -eq 1 ]; then
  echo "Seeding demo profile ${DEMO_PROFILE}."
  docker compose exec -T backend python -m app.demo_seed --base-url http://127.0.0.1:8000 --demo-profile "$DEMO_PROFILE"
  echo "Demo seed finished. Keep the viewer password private."
fi

echo "NMR is up. UI http://localhost:3010  API http://localhost:8010"
echo "Sign in as admin with DEFAULT_ADMIN_PASSWORD from .env (value not shown)."
