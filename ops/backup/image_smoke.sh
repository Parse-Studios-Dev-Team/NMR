#!/bin/bash
# Build the sidecar image and prove python -I can import it and seal one dump.
# Uses a throwaway Postgres container. Does not touch a lab database or pin.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v docker >/dev/null 2>&1; then
  echo "image smoke: docker is not available" >&2
  exit 1
fi

image="nmr-backup-smoke"
net="nmr-backup-smoke-net"
pg="nmr-backup-smoke-pg"
work="$(mktemp -d /tmp/nmr-backup-smoke.XXXXXXXX)"
cleanup() {
  docker rm -f "$pg" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

docker build -t "$image" .
docker run --rm --entrypoint /usr/local/bin/nmr-backup-entrypoint "$image" \
  python -c 'import nmr_backup, nmr_backup.main; print("import-ok")'
docker run --rm --entrypoint /usr/local/bin/nmr-backup-entrypoint "$image" \
  python -c 'import fcntl, os
from nmr_backup.seal import _sealed_cert_fd
for name in ("F_ADD_SEALS", "F_SEAL_SEAL", "F_SEAL_SHRINK", "F_SEAL_GROW", "F_SEAL_WRITE"):
    if hasattr(fcntl, name):
        delattr(fcntl, name)
with _sealed_cert_fd(b"recipient-pem") as fd:
    try:
        os.write(fd, b"x")
    except OSError:
        print("numeric-seal-ok")
    else:
        raise SystemExit("memfd was not sealed")'

mkdir -p "$work/recipient" "$work/pin" "$work/backups"
# The image runs as nmrbackup. The dump directory has to be writable by that user.
chmod 777 "$work/backups"
openssl req -x509 -newkey rsa:3072 -nodes \
  -keyout "$work/recipient/key.pem" -out "$work/recipient/recipient.pem" \
  -days 90 -subj "/CN=nmr-backup-smoke" >/dev/null 2>&1
fp="$(openssl x509 -in "$work/recipient/recipient.pem" -fingerprint -sha256 -noout | cut -d= -f2 | tr -d ':')"
printf '%s\n' "$fp" > "$work/pin/backup-recipient.sha256"
cp "$work/pin/backup-recipient.sha256" "$work/pin/backup-recipient.accepted"
chmod 755 "$work/pin" "$work/recipient"
chmod 644 "$work/pin/backup-recipient.sha256" "$work/pin/backup-recipient.accepted" "$work/recipient/recipient.pem"
PYTHONPATH="." python3 -c 'from pathlib import Path; from nmr_backup.hybrid import install_test_recipient_kem; install_test_recipient_kem(Path("'"$work"'/recipient/recipient.pem"))'
chmod 644 "$work/recipient/recipient.mlkem1024.pub"
rm -f "$work/recipient/recipient.mlkem1024.seed"
if [[ "$(id -u)" -eq 0 ]]; then
  chown root:root "$work/pin" "$work/pin/backup-recipient.sha256" "$work/pin/backup-recipient.accepted"
else
  sudo chown root:root "$work/pin" "$work/pin/backup-recipient.sha256" "$work/pin/backup-recipient.accepted"
fi

docker network rm "$net" >/dev/null 2>&1 || true
docker network create "$net" >/dev/null
docker run -d --name "$pg" --network "$net" \
  -e POSTGRES_PASSWORD=smoke -e POSTGRES_USER=smoke -e POSTGRES_DB=smoke \
  postgres:16 >/dev/null
ready=0
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  if docker exec "$pg" pg_isready -U smoke -d smoke >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" -ne 1 ]]; then
  echo "image smoke: throwaway postgres did not become ready" >&2
  exit 1
fi

# 24MB of incompressible bytes, so pg_dump -Fc stays in the 20-30MB range.
# gen_random_bytes accepts at most 1024 bytes per call.
docker exec -i "$pg" psql -U smoke -d smoke -v ON_ERROR_STOP=1 <<'SQL'
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE TABLE smoke_pad (blob bytea);
INSERT INTO smoke_pad SELECT gen_random_bytes(1024) FROM generate_series(1, 24576);
SQL

docker run --rm --network "container:${pg}" \
  -e DATABASE_URL="postgresql://smoke:smoke@127.0.0.1:5432/smoke" \
  -e NMR_BACKUP_ONCE=1 \
  -e NMR_BACKUP_ROOT=/backups \
  -e NMR_BACKUP_RECIPIENT_CERT=/run/recipient/recipient.pem \
  -e NMR_BACKUP_RECIPIENT_PIN_PATH=/run/nmr-backup-pin/backup-recipient.sha256 \
  -e NMR_BACKUP_RECIPIENT_ACK_PATH=/run/nmr-backup-pin/backup-recipient.ack \
  -e NMR_BACKUP_RECIPIENT_ACCEPTED_PATH=/run/nmr-backup-pin/backup-recipient.accepted \
  -e NMR_BACKUP_HOST_PIN_SHA256="$fp" \
  -v "$work/backups:/backups" \
  -v "$work/recipient:/run/recipient:ro" \
  -v "$work/pin:/run/nmr-backup-pin:ro" \
  "$image"

printf 'PGDMP not a cms file' > "$work/backups/local/renamed.dump.cms"
printf '%s\n' '{"sole_recipient":true,"plaintext_was_pgdmp":true,"pin_sha256":"ab"}' > "$work/backups/sealed.json"
docker run --rm -i \
  --entrypoint /usr/local/bin/nmr-backup-entrypoint \
  -v "$work/backups:/backups:ro" \
  -v "$work/pin:/pin:ro" \
  -v "$work/recipient:/recipient:ro" \
  "$image" python - /backups /pin/backup-recipient.sha256 /recipient/recipient.pem <<'PY'
import pathlib, sys
from nmr_backup.seal import SealError, check_sealed, cms_sole_recipient, load_recipient

root = pathlib.Path(sys.argv[1])
pin_path = pathlib.Path(sys.argv[2])
cert_path = pathlib.Path(sys.argv[3])
pinned = "".join(ch for ch in pin_path.read_text().lower() if ch in "0123456789abcdef")
recipient = load_recipient(cert_path)
if recipient.sha256 != pinned:
    raise SystemExit("image smoke: certificate fingerprint does not match the pin file")
good = []
saw_plaintext = False
for path in (root / "local").glob("*.dump.cms"):
    try:
        check_sealed(path, recipient)
    except SealError:
        if path.read_bytes().startswith(b"PGDMP"):
            saw_plaintext = True
            continue
        raise
    good.append(path)
if not saw_plaintext:
    raise SystemExit("image smoke: renamed plaintext was not rejected")
if len(good) != 1 or not cms_sole_recipient(good[0].read_bytes()):
    raise SystemExit("image smoke: independent check did not find one sealed dump")
size = good[0].stat().st_size
if size < 20 * 1024 * 1024 or size > 40 * 1024 * 1024:
    raise SystemExit(f"image smoke: sealed dump is {size} bytes, want a 20-30MB database")
print("seal-ok")
PY
