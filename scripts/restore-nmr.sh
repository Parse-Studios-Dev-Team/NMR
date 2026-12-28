#!/usr/bin/env bash
# Restore an NMR custom-format dump. Destructive for the target database.
#
#   RESTORE_CONFIRM=nmr_v2 scripts/restore-nmr.sh YYYYMMDDTHHMMSSZ            # live restore
#   NMR_RESTORE_SCRATCH=1 NMR_RESTORE_DB=nmr_v2_restoretest \
#     RESTORE_CONFIRM=nmr_v2_restoretest scripts/restore-nmr.sh <id>          # test restore
#
# Default path (NMR_RESTORE_VIA=backup): pg_dump/pg_restore run inside the backup
# container (nmr_v2_backup), the same tools that wrote the dump, so the dump
# format always matches. The postgres:15 server image can't read pg17 dumps.
# NMR_RESTORE_VIA=local uses this Mac's pg tools with DATABASE_URL and refuses
# if pg_restore is older than the dump.
#
# Live restore: pre-restore dump, DROP SCHEMA public, pg_restore, table counts
# must match the manifest. Scratch restore (NMR_RESTORE_SCRATCH=1): refuses
# nmr_v2, creates the target fresh, checks counts, compares with live, then
# drops it (NMR_RESTORE_KEEP=1 keeps it). No URL or password is printed.
#
# Sealed dumps (<id>.dump.cms, the default since dumps are encrypted) need the
# offline private key: NMR_BACKUP_KEY=/Volumes/<usb>/nmr-backup-key.pem.
# A dump that starts with NMHB also needs NMR_BACKUP_MLKEM_SEED (the 64-byte
# ML-KEM-1024 seed, kept with that key). Older CMS dumps need the RSA key only.
# The whole file is decrypted and checked against the plaintext sha256 in the
# manifest before anything is dropped, then decrypted again into pg_restore.
# Decryption runs on this Mac with OpenSSL 3 (NMR_OPENSSL, default Homebrew's);
# the key never enters a container. The pre-restore dump is sealed inside the
# backup container to the same recipient certificate.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DB_NAME="${NMR_RESTORE_DB:-nmr_v2}"
SCRATCH="${NMR_RESTORE_SCRATCH:-0}"
VIA="${NMR_RESTORE_VIA:-backup}"
BACKUP_CONTAINER="${NMR_BACKUP_CONTAINER:-nmr_v2_backup}"
HELPER="$ROOT/scripts/restore_nmr_helper.py"

if [[ "${RESTORE_CONFIRM:-}" != "$DB_NAME" ]]; then
  echo "Refusing to restore. Set RESTORE_CONFIRM=$DB_NAME and pass a backup id." >&2
  exit 1
fi
if [[ "$SCRATCH" == "1" && "$DB_NAME" == "nmr_v2" ]]; then
  echo "Refusing: a scratch restore can't target the live database nmr_v2." >&2
  exit 1
fi
if [[ "$SCRATCH" == "1" && ! "$DB_NAME" =~ ^nmr_v2_restore[a-z0-9_]*$ ]]; then
  echo "Refusing: scratch database names start with nmr_v2_restore (got $DB_NAME)." >&2
  exit 1
fi
if [[ "$SCRATCH" != "1" && "$DB_NAME" != "nmr_v2" ]]; then
  echo "Refusing: restoring into $DB_NAME needs NMR_RESTORE_SCRATCH=1." >&2
  exit 1
fi

BACKUP_ID="${1:?usage: RESTORE_CONFIRM=$DB_NAME $0 YYYYMMDDTHHMMSSZ}"
if [[ -n "${NMR_BACKUP_DUMP:-}" ]]; then
  DUMP="$NMR_BACKUP_DUMP"
elif [[ -f "$ROOT/backups/local/${BACKUP_ID}.dump.cms" ]]; then
  DUMP="$ROOT/backups/local/${BACKUP_ID}.dump.cms"
else
  DUMP="$ROOT/backups/local/${BACKUP_ID}.dump"
fi
# Sealed unless the file is a plaintext custom-format dump (decided by content, not name).
SEALED=1
[[ "$(head -c 5 "$DUMP" 2>/dev/null || true)" == "PGDMP" ]] && SEALED=0
MANIFEST="${DUMP%.cms}"; MANIFEST="${MANIFEST%.dump}.json"
[[ -f "$DUMP" ]] || { echo "Dump not found: $DUMP" >&2; exit 1; }
[[ -f "$MANIFEST" ]] || { echo "Manifest not found: $MANIFEST" >&2; exit 1; }

# Dump must match its manifest checksum before anything is dropped.
want_sha="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("sha256",""))' "$MANIFEST")"
if [[ -n "$want_sha" ]]; then
  have_sha="$(shasum -a 256 "$DUMP" 2>/dev/null || sha256sum "$DUMP")"
  [[ "${have_sha%% *}" == "$want_sha" ]] || { echo "Checksum mismatch for $DUMP; not restoring." >&2; exit 1; }
fi

if [[ "$SEALED" == "1" ]]; then
  [[ "$VIA" == "backup" ]] || { echo "Sealed dumps restore with NMR_RESTORE_VIA=backup only." >&2; exit 1; }
  KEY="${NMR_BACKUP_KEY:-}"
  [[ -n "$KEY" && -f "$KEY" ]] || { echo "Sealed dump: set NMR_BACKUP_KEY to the offline private key file." >&2; exit 1; }
  OSSL="${NMR_OPENSSL:-}"
  if [[ -z "$OSSL" ]]; then
    for c in /opt/homebrew/bin/openssl /usr/local/bin/openssl "$(command -v openssl || true)"; do
      [[ -n "$c" && -x "$c" ]] && "$c" version 2>/dev/null | grep -q '^OpenSSL 3' && { OSSL="$c"; break; }
    done
  fi
  [[ -n "$OSSL" ]] && "$OSSL" version 2>/dev/null | grep -q '^OpenSSL 3' || {
    echo "Sealed dump: OpenSSL 3 is required (LibreSSL can't read this CMS). Set NMR_OPENSSL." >&2; exit 1; }
  HYBRID=0
  [[ "$(head -c 4 "$DUMP" 2>/dev/null || true)" == "NMHB" ]] && HYBRID=1
  if [[ "$HYBRID" == "1" ]]; then
    SEED="${NMR_BACKUP_MLKEM_SEED:-}"
    [[ -n "$SEED" && -f "$SEED" ]] || {
      echo "Hybrid dump: set NMR_BACKUP_MLKEM_SEED to the offline ML-KEM-1024 seed." >&2; exit 1; }
  fi
  want_plain="$(python3 -c 'import json,sys;print((json.load(open(sys.argv[1])).get("encryption") or {}).get("plaintext_sha256",""))' "$MANIFEST")"
  [[ ${#want_plain} -eq 64 ]] || { echo "Manifest has no plaintext_sha256 for the sealed dump; not restoring." >&2; exit 1; }
  unseal() {
    if [[ "$HYBRID" == "1" ]]; then
      NMR_OPENSSL="$OSSL" PYTHONPATH="$ROOT/ops/backup${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -m nmr_backup.hybrid "$DUMP" "$KEY" "$SEED"
    else
      "$OSSL" cms -decrypt -binary -inform DER -in "$DUMP" -inkey "$KEY" -out /dev/stdout
    fi
  }
  echo "Decrypting and authenticating $BACKUP_ID before any database step"
  have_plain="$(set -o pipefail; unseal | { shasum -a 256 2>/dev/null || sha256sum; })" || {
    echo "Sealed dump failed to decrypt or authenticate; not restoring." >&2; exit 1; }
  [[ "${have_plain%% *}" == "$want_plain" ]] || { echo "Decrypted dump does not match the manifest; not restoring." >&2; exit 1; }
fi

dump_stream() {  # plaintext custom-format dump on stdout
  if [[ "$SEALED" == "1" ]]; then unseal; else cat "$DUMP"; fi
}

sealed_predump() {  # pg_dump of the target, sealed only after the same root pin check as the nightly backup
  docker exec -i -e NMR_RESTORE_TARGET="$DB_NAME" "$BACKUP_CONTAINER" \
    python3 -m nmr_backup.predump
}

helper() {  # helper <cmd> [args...]: runs scripts/restore_nmr_helper.py in the backup container
  docker exec -i -e NMR_RESTORE_SCRATCH="$SCRATCH" "$BACKUP_CONTAINER" python3 - "$@" < "$HELPER"
}

in_backup() {  # in_backup <pg tool and args>: target URL built inside the container, never echoed
  docker exec -i -e NMR_RESTORE_TARGET="$DB_NAME" "$BACKUP_CONTAINER" sh -c \
    'u="$(python3 -c "import os; from nmr_backup.db import sibling_url; print(sibling_url(os.environ[\"DATABASE_URL\"], os.environ[\"NMR_RESTORE_TARGET\"]))")"; exec "$@" --dbname "$u"' sh "$@"
}

if [[ "$VIA" == "backup" ]]; then
  [[ "$(docker inspect -f '{{.State.Running}}' "$BACKUP_CONTAINER" 2>/dev/null)" == "true" ]] || {
    echo "Backup container $BACKUP_CONTAINER is not running; start the stack or use NMR_RESTORE_VIA=local." >&2; exit 1; }
  helper url "$DB_NAME"

  cleanup() { [[ "$SCRATCH" == "1" && "${NMR_RESTORE_KEEP:-0}" != "1" ]] && helper drop "$DB_NAME" && echo "Dropped scratch database $DB_NAME."; true; }
  if [[ "$SCRATCH" == "1" ]]; then
    trap cleanup EXIT
    echo "Creating scratch database $DB_NAME"
    helper recreate "$DB_NAME"
  else
    PRE_DIR="${NMR_BACKUP_ROOT:-$ROOT/backups}/local"; mkdir -p "$PRE_DIR"
    PRE_DUMP="$PRE_DIR/prerestore_$(date -u +%Y%m%dT%H%M%SZ).dump.cms"
    echo "Writing sealed pre-restore dump to $PRE_DUMP"
    sealed_predump > "$PRE_DUMP" || { echo "Sealed pre-restore dump failed; not restoring." >&2; rm -f "$PRE_DUMP"; exit 1; }
    [[ -s "$PRE_DUMP" ]] || { echo "Pre-restore dump is empty; not restoring." >&2; exit 1; }
    helper reset-schema "$DB_NAME"
  fi

  echo "Restoring $BACKUP_ID into $DB_NAME (pg_restore in $BACKUP_CONTAINER)"
  set +e
  dump_stream | in_backup pg_restore --no-owner --no-acl 2> "${TMPDIR:-/tmp}/nmr-restore-$$.err"
  ps=("${PIPESTATUS[@]}"); rc="${ps[1]}"
  [[ "${ps[0]}" == "0" ]] || { echo "Decrypt stream failed during restore." >&2; rc=2; }
  set -e
  if [[ $rc -gt 1 ]]; then
    echo "pg_restore failed ($rc):" >&2; grep -v -i "postgres://\|postgresql://\|password" "${TMPDIR:-/tmp}/nmr-restore-$$.err" | tail -20 >&2
    rm -f "${TMPDIR:-/tmp}/nmr-restore-$$.err"; exit 1
  fi
  [[ $rc -eq 1 ]] && echo "pg_restore finished with warnings: $(grep -c . "${TMPDIR:-/tmp}/nmr-restore-$$.err") line(s); table counts decide."
  rm -f "${TMPDIR:-/tmp}/nmr-restore-$$.err"

  helper check-counts "$DB_NAME" "$(cat "$MANIFEST")"
  [[ "$SCRATCH" == "1" ]] && helper compare-live "$DB_NAME"
  if [[ "$SCRATCH" != "1" && -n "${NMR_HEALTH_URL:-}" ]]; then curl -fsS "${NMR_HEALTH_URL}" >/dev/null; fi
  echo "Restore of ${BACKUP_ID} into ${DB_NAME} complete.${PRE_DUMP:+ Pre-restore dump: $PRE_DUMP}"
  exit 0
fi

# NMR_RESTORE_VIA=local: this Mac's pg tools and DATABASE_URL (live target only).
[[ "$VIA" == "local" ]] || { echo "NMR_RESTORE_VIA must be backup or local" >&2; exit 1; }
[[ "$SCRATCH" != "1" ]] || { echo "Scratch restores use NMR_RESTORE_VIA=backup." >&2; exit 1; }
[[ "${NMR_RESTORE_ALLOW_PLAINTEXT_PREDUMP:-0}" == "1" ]] || {
  echo "NMR_RESTORE_VIA=local writes an unencrypted pre-restore dump; set NMR_RESTORE_ALLOW_PLAINTEXT_PREDUMP=1 to accept that, or use NMR_RESTORE_VIA=backup." >&2; exit 1; }
[[ -n "${DATABASE_URL:-}" ]] || { echo "NMR_RESTORE_VIA=local needs DATABASE_URL" >&2; exit 1; }
command -v pg_restore >/dev/null || { echo "pg_restore not on PATH" >&2; exit 1; }
local_major="$(pg_restore --version | sed -E 's/.* ([0-9]+)\..*/\1/')"
if ! pg_restore --list "$DUMP" >/dev/null 2>&1; then
  echo "Local pg_restore $local_major can't read $DUMP (newer dump format). Use NMR_RESTORE_VIA=backup." >&2
  exit 1
fi
PRE_DIR="${NMR_BACKUP_ROOT:-$ROOT/backups}/local"; mkdir -p "$PRE_DIR"
PRE_DUMP="$PRE_DIR/prerestore_$(date -u +%Y%m%dT%H%M%SZ).dump"
echo "Writing pre-restore dump to $PRE_DUMP"
pg_dump --format=custom --no-owner --no-acl --dbname "$DATABASE_URL" --file "$PRE_DUMP"
echo "Restoring $DUMP into the DATABASE_URL database"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -qc "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
pg_restore --no-owner --no-acl --dbname "$DATABASE_URL" "$DUMP" || [[ $? -eq 1 ]]
python3 - "$MANIFEST" <<'PY'
import json, os, sys
import psycopg2
expected = json.load(open(sys.argv[1])).get("table_counts") or {}
if not expected:
    raise SystemExit("manifest has no table_counts; can't confirm the restore")
conn = psycopg2.connect(os.environ["DATABASE_URL"])
cur = conn.cursor()
for table, count in expected.items():
    if not table.replace("_", "").isalnum():
        raise SystemExit(f"unsafe table name in manifest: {table}")
    cur.execute(f"SELECT count(*) FROM {table}")
    actual = int(cur.fetchone()[0])
    if actual != int(count):
        raise SystemExit(f"{table}: restored {actual} != manifest {count}")
print("Table counts match the manifest.")
PY
echo "Restore of ${BACKUP_ID} complete. Pre-restore dump: $PRE_DUMP"
