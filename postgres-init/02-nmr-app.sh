#!/bin/bash
# Least-privilege role for a new data directory. Does not run again on a volume
# that already exists, and does not ALTER a role that is already there.
set -euo pipefail

if [[ -z "${NMR_APP_DB_PASSWORD:-}" ]]; then
  echo "NMR_APP_DB_PASSWORD is required to create the nmr_app role" >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="$NMR_APP_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE nmr_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nmr_app')
\gexec
GRANT CONNECT ON DATABASE nmr_v2 TO nmr_app;
SQL
