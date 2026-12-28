# NMR-V2 database and backups

**Read this before any Docker cleanup, volume prune, or database reset.**

Household data lives in one PostgreSQL database: `nmr_v2`, Docker volume `nmr_v2_postgres`. A volume prune or Docker VM wipe destroys it. Signed export (`POST /api/export`) is a CPA snapshot and cannot restore the database.

`POSTGRES_PASSWORD` is required. Compose does not supply a fallback. The volume keeps the password from the first init. If you change `.env` to a new password, the backend cannot log in until you `ALTER USER` (see [../lan.md](../lan.md)) or you point `.env` back at the password the volume already has. Do not delete the volume to fix a mismatch.

## What writes backups

A compose sidecar (`nmr_v2_backup`) talks to Postgres only. FastAPI does not dump and does not own the schedule.

1. `pg_dump -Fc` streams through the sidecar into two consumers at once: `openssl cms -encrypt -aes-256-gcm` seals it to the backup recipient certificate (RSA-OAEP-SHA256 key transport, AES-256-GCM AuthEnvelopedData) as `backups/local/<id>.dump.cms`, and `pg_restore` loads the same stream into `nmr_v2_verify`. No plaintext dump is written to `./backups` or anywhere else on disk. The CMS bytes are then wrapped with ML-KEM-1024. The content key needs both the RSA private key and the offline ML-KEM seed (`NMR_BACKUP_MLKEM_SEED`, 64 bytes, kept next to the RSA key and never on the backup Mac). The public key is `recipient.mlkem1024.pub` beside the certificate, or `NMR_BACKUP_MLKEM_PUB`. Without that public key the sidecar refuses and writes no dump. A file that is still raw CMS decrypts with the RSA key only. `age` recipients, including age1 X25519, are refused; the age binary in the image is pinned to the published v1.2.1 SHA-256 and is not used to encrypt.
2. `restored_ok` is true only after that verify restore matches table counts. The manifest `<id>.json` records the sealed file's sha256 and size plus `encryption.plaintext_sha256`, the recipient fingerprint and the scheme.
3. The recipient is a public certificate at `ops/backup/recipient/recipient.pem` (gitignored, mounted read-only; `NMR_BACKUP_RECIPIENT_DIR` moves it). It must be RSA ≥ 3072 bits, valid for 30+ days, and the file must not contain a private key. The private key is kept **off this Mac** (offline/USB). The same certificate seals CI's own backups. That directory is writable by the agent user, so it is not the trust anchor. Before every seal the sidecar compares the certificate's SHA-256 fingerprint to a root-owned pin and writes nothing (not even a plaintext dump) unless the pin matches. `NMR_BACKUP_RECIPIENT_SHA256` in `.env` is optional and is not the trust anchor; the agent user can edit `.env`.
4. With `NMR_BACKUP_ICLOUD_COPY=1` (or the legacy `NMR_BACKUP_AGE_RECIPIENT` set) the sealed file and manifest are also copied into `NMR_BACKUP_ICLOUD_DIR` (default compose path `./backups/icloud`), typically `~/Documents/NMRBackups` so iCloud Drive uploads it. They are copied as-is, not re-encrypted.

Without a recipient certificate the sidecar **refuses** to back up: `status.json` shows `refusing to write a plaintext dump` and the backup goes stale. `NMR_BACKUP_ALLOW_PLAINTEXT=1` is refused unless `NMR_BACKUP_PLAINTEXT_OPT_IN=1` is also set, and it is still refused whenever a recipient certificate, pin, or compose override is configured, including the lab compose file. A missing accepted fingerprint also requires an ack. In the backup image, where the compose project root cannot be found, the flag is refused. Leave both variables unset in the lab. The API container does not mount the pin directory or the recipient cert: Docker Desktop often does not share `/Library`, and a failed mount would take the app down when CI recreates the backend.

### Root pin and rotation

The pin file defaults to `/Library/Application Support/CI/backup-recipient.sha256`. The rotation ack defaults to `/Library/Application Support/CI/backup-recipient.ack`. The last-accepted fingerprint is `/Library/Application Support/CI/backup-recipient.accepted`. All three must be owned by root, mode 644, in a root-owned directory that is not group- or world-writable. Compose mounts that directory read-only at `/run/nmr-backup-pin`. The host path is hard-coded in `docker-compose.lab.yml`. `NMR_BACKUP_PIN_DIR` is not a mount source. A container `stat` is not the ownership check: Docker Desktop VirtioFS can report a lab-user-owned file as `root:root`. `scripts/nmr-up.sh` compares the certificate to the pin with the Mac's own `stat` before `docker compose`. A missing, unreadable, or non-matching pin fails closed: no dump, non-zero exit, and `status.json` records `recipient_sha256_12` plus `pin_reason`. The reason is `pin_missing`, `pin_ownership`, `pin_symlink`, `pin_writable`, or `pin_mismatch`.

The first sealed backup needs the pin and the accepted record, both holding the same fingerprint. If `backup-recipient.accepted` is missing, the sidecar treats that as a rotation and refuses until an ack is installed. A later certificate is a rotation. The sidecar compares the certificate to `backup-recipient.accepted` (a root-owned file). Deleting `status.json` does not drop that requirement and does not stand in for the accepted file. It will not seal to a new fingerprint until the ack file pins it. Do not rewrite `backup-recipient.accepted` in the same step as a new pin: that skips the ack. Update accepted only after the ack is installed and a sealed run has succeeded.

Before writing the pin, on the machine that holds the offline private key (not the lab Mac), compare the certificate to that key. The pin is the certificate fingerprint. It is safe to install only when the certificate's public key is the offline key's public key:

```bash
cert_spki="$(openssl x509 -in recipient.pem -pubkey -noout | openssl pkey -pubin -outform DER | openssl dgst -sha256)"
key_spki="$(openssl pkey -in offline-key.pem -pubout -outform DER | openssl dgst -sha256)"
if [[ "$cert_spki" != "$key_spki" ]]; then
  echo "certificate SPKI does not match the offline key; not installing the pin" >&2
  exit 1
fi
echo "cert SPKI sha256: $cert_spki"
```

`cert_spki` and `key_spki` must be the same digest. The `echo` line is the public fingerprint to carry to the lab. Do not print the key.

`.env` does not choose `PATH`, `TMPDIR`, `LD_*`, or `OPENSSL_*` for the backup sidecar. Compose sets a fixed `PATH` and `TMPDIR`, the entrypoint drops the linker and OpenSSL variables, and the process runs `openssl` and `pg_dump` by absolute path. The certificate bytes go to openssl on a sealed memfd (`/proc/self/fd`), not a file under `TMPDIR`.

CI pins `scripts/nmr-up.sh` by sha256. This change alters that script, so re-pin it before the next CI run:

```bash
shasum -a 256 scripts/nmr-up.sh
```

Until `/Library/Application Support/CI` exists, `nmr-up.sh` fails the host pin check and exits before `docker compose`. Keychain checks run first, so a missing keychain item fails before the pin check. Create the directory and the pin before the first start. The six-step Mac check is `scripts/mac-backup-pin-runbook.sh`. Preview it with `./scripts/mac-backup-pin-runbook.sh --dry-run`. A real run is `./scripts/mac-backup-pin-runbook.sh --reviewed-head <sha>` and refuses a dirty checkout or any other HEAD. Its start command is `./scripts/nmr-up.sh up -d --no-deps --build --force-recreate backup`, so the host pin check runs first and postgres is not recreated. Empty directories are removed with `rmdir`.

After a successful seal the sidecar may write `backups/sealed.json` as a note (dump hash, recipient SPKI, certificate fingerprint, one recipient, plaintext began with `PGDMP`). That file is not the trust root, and it does not contain a copy of the pin. The privacy page opens the root-owned pin at `/run/nmr-backup-pin/backup-recipient.sha256` or `/Library/Application Support/CI/backup-recipient.sha256` with `O_NOFOLLOW` and checks owner and mode with `fstat` on that fd. It checks the recipient certificate's fingerprint against the pin, and accepts the newest `.dump.cms` only when it is one AES-256-GCM AuthEnvelopedData (`id-ct-authEnvelopedData`) with exactly one KeyTransRecipientInfo. Key transport must be RSAES-OAEP with SHA-256 as both the hash and the MGF1 hash; a missing parameter, SHA-1, or a mix of SHA-1 and SHA-256 is rejected. PKCS#1 v1.5 is rejected. The AES-256-GCM parameter must state a 12-byte nonce and a 16-byte tag; tag lengths 12 and 4 are rejected. A second EncryptedContentInfo inside unauthenticated attributes is ignored. The page stats each file and does not read it whole. Classification uses a bounded prefix. The seal check reads the header, seeks over ciphertext chunks by their declared length, and reads the trailer from where that seek lands. Each file has its own node cap (4096), chunk cap (500,000, the same cap as the write path), and read cap (8 MiB of bytes actually read, enough to header-walk a seal at that chunk cap). `MemoryError` and `OSError` on one file do not 500 the page. The parser still requires the encrypted content to be the shape `openssl cms -encrypt -stream` writes: a definite primitive octet string, or constructed `04` chunks. On the page, the first non-empty chunk must not start with a full dump magic (`PGDMP`, SQL text or banners, base64 of `PGDMP`) or a full compressed frame (gzip `1f 8b 08`, xz, bzip2 `BZh` plus a level, zstd, lz4, zip, 7z, snappy. Zlib is not a ciphertext magic), and a sample of at least 24 bytes must not be plausibly text. The sidecar write path does not apply that heuristic: it just encrypted the bytes and only checks the shape. There is no 64MB size ceiling. The per-file parser time budget is 8 seconds. It was 1 second, and one node counter for the whole request made a later seal depend on how many healthy files came first. Node, chunk, and read caps are per file now. The request stops at 256 files, directory depth 8, 32 MiB of bytes the parser actually reads, 1,200,000 chunks or 16,384 nodes of parse work, or 20 seconds of wall clock, and any of those makes the page `unknown`. The 32 MiB cap is not the size of the files. A seal read is the header, a short ciphertext sample, and the trailer, so a multi-megabyte seal costs a few kilobytes. The per-file read cap stays 8 MiB. The 20 second deadline is checked before and during every file (listing, bookkeeping reads, classification, and the seal parse). Each parser is given only the time still left, so one request returns when that deadline is hit. That is the bound: the scan does not promise to finish sooner than 20 seconds. Hardlinks of one inode are parsed once. The scan runs off the API event loop, on two workers, and an unchanged folder reuses its verdict for 2 seconds. That verdict is keyed on the same capped walk (names, sizes, mtimes, and inodes). The walk is one iterative `os.scandir` and does not recurse. Any exception from the scan is `unknown`, never a 500. 256 covers the default retention (48 hours, 30 dailies, 12 weeklies) at a 3 hour interval, about 51 seals plus a manifest for each, with margin. A junk file that exceeds its own cap is unclassified, so the page is `partial`, and the real seals are still checked. The CMS value has to end at the last byte of the file. Bytes appended after a real CMS value are not sealed. id-envelopedData (including AES-256-CBC) is not sealed. The recipient identifier is the pinned certificate's issuer and serial, or a subject key identifier equal to that certificate's, and the encrypted key must be the size of that certificate's RSA modulus. The pinned SubjectPublicKeyInfo has to be in the dump (the sidecar inserts the recipient certificate). A certificate pasted into originatorInfo is not the recipient by itself. The sidecar writes that AuthEnvelopedData with `openssl cms -encrypt -aes-256-gcm`. A missing or unreadable pin or cert, a recorded pin failure, a missing or unparseable `pin-state.json`, or a dump encrypted to a different certificate is status `unknown`: "Sealed status cannot be verified from this container". A recorded pin failure says that even when no dump is on disk; it does not say "No backup dumps yet". Only a recorded clean pin check clears it: `pin-state.json` with `pin_reason` null and `consecutive_failures` 0, and a status object whose `pin_reason` is empty, which the sidecar writes after a successful pinned seal. Renaming a dump, or a newer dump id, does not clear it. A malformed or oversized `pin-state.json` with no dump says the seal cannot be verified, not "No backup dumps yet". A missing `pin-state.json` with no dump still says "No backup dumps yet". It is not described as unencrypted or sealed. With no dump and no recorded pin failure the page says "No backup dumps yet". "Local backup dumps are unencrypted" appears only when a content-classified plaintext dump exists. `NMR_BACKUP_RECIPIENT_PIN_PATH` in the API environment is not consulted. Plaintext is judged from the bytes only, in the first 128KiB: a pg_dump custom dump (`PGDMP`, including one with leading padding, a leading `0x30` that is not `30 80`, or `PGDMP` after 70KiB), plain SQL (`PostgreSQL database dump`, `INSERT`, `COPY`, or `CREATE TABLE` without a banner), pg_dumpall (`PostgreSQL database cluster dump`), base64 of `PGDMP`, or a gzip, xz, bzip2, zstd, zlib, lz4, zip, 7z, or snappy frame, whatever the name is, including `.backup.dump`, `.dump.age`, `.dump.cms.partial`, and `.DS_Store`. Any of those beside a sealed dump is `partial`, never `yes`. Any unclassified file is `partial`, never `yes`. That includes a `30 80` shell that is not a seal, a notes file, and a genuine seal with SQL or a custom dump appended past the first 128KiB. Sidecar bookkeeping that matches the name and the body is not unclassified. A sealed file that opens `30 80` and then has trailing bytes is unverifiable, not a plaintext dump. A file that is neither a dump nor a CMS ciphertext is reported separately as unclassified. `status.json`, `pin-state.json`, `CURRENT`, `backup.lock`, `sealed.json`, and `<id>.json` are opened with `O_NOFOLLOW|O_NONBLOCK`, then `fstat` on that fd. Anything that is not a regular file, including a FIFO or a symlink, is refused without a read, and the read stops at 1MB. The recipient certificate is opened with that same reader. A symlink at `backups/local` is not followed. Dump files are not opened through a symlink (`lstat` / `O_NOFOLLOW`). A symlink whose name looks like a dump is unclassified, so the page is `partial`. A directory listing error anywhere under the backup root, including `EACCES` and mode `000` or `300`, makes the page `unknown`, never `yes`. A bad bookkeeping file fails closed to `unknown`. A Finder `.DS_Store` is ignored only when it is at most 1 MiB and the Bud1 header is intact: magic `00 00 00 01` then `Bud1`, the two allocator offsets match, and the allocator and its blocks fit in the file. A Bud1 prefix is not enough. The plaintext classifier runs before that exclusion, so a custom dump or SQL in those bytes still counts. The name alone does not ignore a file. An age replica under `backups/icloud` is ignored only when the file is at most 1 GiB, the header finishes within 64 KiB (the version line `age-encryption.org/v1`, one or more recipient stanzas, then a `---` MAC line), and a sample of the payload after the header is non-text and high-entropy. A version-line prefix is not enough. Plaintext after that header still counts. The page does not decrypt the payload. The sidecar's own files are not counted when the name and the body match and the file is at most 1MB: `status.json` with schema `nmr.backup.status.v1`, `pin-state.json`, `CURRENT`, an empty `backup.lock`, `sealed.json`, and `<id>.json` manifests with schema `nmr.backup.v1`. A healthy folder then shows no unclassified files. A status file that is larger than 1MB, recursive, or otherwise unreadable fails closed: the page is `unknown` and does not raise. A manifest over 1MB is not accepted as bookkeeping, so it is unclassified. A BER value that is too deep or too wide in the header or trailer is not a seal. The newest dump over its own chunk or time budget is `unknown`, because that is the seal the page would trust. Any other file over its own node, chunk, or time budget is unclassified, so a folder that also has a real seal is `partial`.

The API container still does not mount the pin directory (a missing `/Library` share must not stop the app from starting). Until that file is readable inside the API process, the page says the seal cannot be verified from this container. Adding the mount is an operations decision. A container `stat` of the pin, including uid 0, is not host-side proof; `nmr-up.sh` is the host check, and step 6 of the Mac runbook only records the container view. A readable pin and a dump this sidecar wrote are what the page calls sealed.

### VirtioFS ownership (Docker Desktop on macOS)

Docker Desktop's virtiofs bind mounts do not report host ownership. A pin file that is `root:wheel` on the Mac appears inside `nmr_v2_backup` as uid 1000, the `nmrbackup` user. The same filesystem can report a lab-user-owned file as uid 0. An in-container `st_uid` check cannot pass on a correct pin, and it cannot be trusted when it looks like root.

`scripts/nmr-up.sh` still checks ownership with the Mac's own `stat` before compose. On success it records the certificate SHA-256 in `NMR_BACKUP_HOST_PIN_SHA256` and passes that into the sidecar. On a read-only virtiofs, osxfs, grpcfuse, or fakeowner mount, the sidecar does not require uid 0. It still rejects symlinks and group- or world-writable files. It seals only when the certificate SHA-256, the mounted pin file, and `NMR_BACKUP_HOST_PIN_SHA256` are the same value. A swapped certificate is `pin_mismatch` even if that variable is edited to match the swapped certificate, because the mounted pin file is still the root-owned fingerprint. A missing attestation is `pin_attestation`. A writable virtiofs mount is refused. Linux bind mounts keep the uid 0 check. A host attestation does not skip it.

A failed pin check is printed to the sidecar's stderr (`backup pin check failed: <reason>`), written to `backups/status.json` (`pin_reason`, `stale`) and `backups/pin-state.json`, and the process stays up. The compose healthcheck prints `backup unhealthy: <reason>` and exits 1, so `docker compose ps` shows the backup service unhealthy instead of restarting with empty logs. Settings → System shows "Backup failed" when there has been no success, and "Backup stale" when an older success is still on record. `/health` on the API stays liveness.

### Remove a temporary root override

A compose override that sets the backup service to `user: "0:0"` makes virtiofs label every file as uid 0, including a pin the lab user can rewrite. Remove that override before starting this build. `nmr-up.sh` sets `COMPOSE_FILE` to `docker-compose.yml:docker-compose.lab.yml`, so an automatic `docker-compose.override.yml` is not merged by that script. A `user:` line in a file you pass yourself, or a container created with `--user 0`, is still root.

```bash
docker inspect nmr_v2_backup --format '{{.Config.User}}'
grep -n -E 'user:[[:space:]]*["'\'']?(0|root)' docker-compose*.yml compose*.yml 2>/dev/null || true
```

`{{.Config.User}}` must be empty or `nmrbackup`. uid 1000 is the image user. If a local override file exists only to force root, delete that file. If it has other settings, delete only the backup `user:` key. Then recreate the sidecar:

```bash
./scripts/nmr-up.sh up -d --no-deps --build --force-recreate backup
docker exec nmr_v2_backup id
```

The id line must be `uid=1000(nmrbackup)`. Do not put `user: "0:0"` back. CI pins `scripts/nmr-up.sh`, and this change alters that script, so re-pin it before the next CI run:

```bash
shasum -a 256 scripts/nmr-up.sh
```

Confirm the sidecar logged `backup pin trust: attested virtiofs read-only` (or `fakeowner` / `osxfs` / `grpcfuse` if that is the mount type). `docker inspect --format '{{.State.Health.Status}}' nmr_v2_backup` should become `healthy` after a pin check with `pin_reason` null in `backups/pin-state.json`. A wrong fingerprint stays `unhealthy` and Settings shows Backup failed.

The sidecar does not start until the image is rebuilt: `python -I` only imports an installed package. This change does not delete old plaintext dumps and does not change `scripts/nmr-up.sh`.

Create the directory and install the pin with sudo (do this on the lab Mac; do not generate the private key there):

```bash
PIN_DIR="/Library/Application Support/CI"
sudo mkdir -p "$PIN_DIR"
sudo chown root:wheel "$PIN_DIR"
sudo chmod 755 "$PIN_DIR"

lab_spki="$(openssl x509 -in ops/backup/recipient/recipient.pem -pubkey -noout | openssl pkey -pubin -outform DER | openssl dgst -sha256)"
if [[ "$lab_spki" != "$cert_spki" ]]; then
  echo "lab cert SPKI does not match the offline fingerprint; not writing the pin" >&2
  exit 1
fi
fp="$(openssl x509 -in ops/backup/recipient/recipient.pem -noout -fingerprint -sha256 | sed 's/.*=//; s/://g' | tr '[:upper:]' '[:lower:]')"
printf '%s\n' "$fp" | sudo tee "$PIN_DIR/backup-recipient.sha256" >/dev/null
sudo chown root:wheel "$PIN_DIR/backup-recipient.sha256"
sudo chmod 644 "$PIN_DIR/backup-recipient.sha256"
printf '%s\n' "$fp" | sudo tee "$PIN_DIR/backup-recipient.accepted" >/dev/null
sudo chown root:wheel "$PIN_DIR/backup-recipient.accepted"
sudo chmod 644 "$PIN_DIR/backup-recipient.accepted"
```

Rotation, after the new certificate is in `ops/backup/recipient/recipient.pem`. Recompute `$lab_spki` and `$fp`. Compare `$lab_spki` to the offline fingerprint before writing anything:

```bash
lab_spki="$(openssl x509 -in ops/backup/recipient/recipient.pem -pubkey -noout | openssl pkey -pubin -outform DER | openssl dgst -sha256)"
if [[ "$lab_spki" != "$cert_spki" ]]; then
  echo "lab cert SPKI does not match the offline fingerprint; not writing the pin" >&2
  exit 1
fi
fp="$(openssl x509 -in ops/backup/recipient/recipient.pem -noout -fingerprint -sha256 | sed 's/.*=//; s/://g' | tr '[:upper:]' '[:lower:]')"
printf '%s\n' "$fp" | sudo tee "$PIN_DIR/backup-recipient.ack" >/dev/null
sudo chown root:wheel "$PIN_DIR/backup-recipient.ack"
sudo chmod 644 "$PIN_DIR/backup-recipient.ack"
printf '%s\n' "$fp" | sudo tee "$PIN_DIR/backup-recipient.sha256" >/dev/null
sudo chown root:wheel "$PIN_DIR/backup-recipient.sha256"
sudo chmod 644 "$PIN_DIR/backup-recipient.sha256"
```

Leave `backup-recipient.accepted` at the previous fingerprint until that sealed run has succeeded. Then record the new fingerprint:

```bash
printf '%s\n' "$fp" | sudo tee "$PIN_DIR/backup-recipient.accepted" >/dev/null
sudo chown root:wheel "$PIN_DIR/backup-recipient.accepted"
sudo chmod 644 "$PIN_DIR/backup-recipient.accepted"
```

### Docker Desktop re-test

Run this on the lab Mac with Docker Desktop. A Linux VM cannot reproduce VirtioFS ownership. Do not leave the pin owned by the lab user. The evidence is those host-side steps.

1. Show that `.env` cannot retarget the pin mount:

```bash
docker compose config | awk '/nmr-backup-pin/{print}'
```

The source must be `/Library/Application Support/CI` and the destination `/run/nmr-backup-pin`, read-only. Any other host path means stop. `NMR_BACKUP_PIN_DIR` in `.env` must not change that line.

2. Hand the pin to the lab user and start the stack. This must fail before compose, from the host check, even if a container would report the file as root:

```bash
PIN_DIR="/Library/Application Support/CI"
PIN="$PIN_DIR/backup-recipient.sha256"
ls -ld "$PIN_DIR" "$PIN"
sudo chown "$(id -un)" "$PIN"
./scripts/nmr-up.sh
```

`nmr-up.sh` runs `python3 -m nmr_backup.host_pin` on the Mac. It must exit non-zero and print `backup pin check failed: pin_ownership`. The stack must not come up. Do not treat `docker run --rm -v "$PIN_DIR:/run/nmr-backup-pin:ro" alpine stat -c '%u' /run/nmr-backup-pin/backup-recipient.sha256` as the result: VirtioFS may print `0` for a lab-user-owned file.

3. Put the pin back to root before any real backup:

```bash
sudo chown root:wheel "$PIN"
sudo chmod 644 "$PIN"
sudo chown root:wheel "$PIN_DIR"
sudo chmod 755 "$PIN_DIR"
```

Older plaintext `<id>.dump` files from before sealing are left in `backups/local` untouched; `status.json` reports how many (`legacy_plaintext_dumps`) and the privacy page says so. Retention does not remove them unless `NMR_BACKUP_PRUNE_LEGACY_PLAINTEXT=1`; deleting them is the owner's call.

5. `backups/status.json` and `backups/CURRENT` are rewritten. Owner-only `GET /api/ops/backup` reads the status file. Settings → System (`GET /api/ops/build`, same roles) shows app version, build date, database status, and backup status. `/health` stays liveness and does not fail if backups are stale.

Schedule: every 12 hours, plus catch-up when the sidecar starts if the last success is older than `NMR_BACKUP_STALE_HOURS` (default 14). Drop `backups/run-now` or run `./scripts/nmr-up.sh run --rm -e NMR_BACKUP_ONCE=1 backup` for a manual run. Start the lab stack with `./scripts/nmr-up.sh` (it defaults to `up -d` and loads `docker-compose.yml` plus `docker-compose.lab.yml`). That lab file sets `NMR_DEPLOYMENT` to the literal `personal`. The script refuses `-f`, `-fdocker-compose.yml`, and `--file`. Do not use a bare `docker compose up` or `docker compose run` for this stack: those skip the host pin check and do not start the backup sidecar. The API container does not mount `/Library/Application Support/CI`. The sidecar also refuses to seal, at start and on every loop including a container restart, unless the mounted pin verifies. A stranger install uses the bare command on purpose. Sealing in the lab file is unchanged.

Retention (sealed local dumps and the iCloud folder): every success for 48 hours, one daily for 30 days, one weekly for 12 weeks.

## Restore

`scripts/restore-nmr.sh` is the only documented restore. It is destructive.

```bash
RESTORE_CONFIRM=nmr_v2 ./scripts/restore-nmr.sh 20260906T153001Z
```

The script runs `pg_dump`/`pg_restore` inside the backup container (`nmr_v2_backup`), the same PostgreSQL 17 tools that wrote the dump. The `postgres:15` server image can't read those dumps ("unsupported version (1.16) in file header"), so the old `docker exec nmr_v2_postgres pg_restore` path is gone. It checks the dump against the manifest sha256, writes a pre-restore dump, runs `DROP SCHEMA public CASCADE` and `pg_restore` into `nmr_v2`, then requires table counts to match the manifest.

Sealed dumps (`<id>.dump.cms`, picked automatically when present) need the offline private key and OpenSSL 3 on this Mac (Homebrew's; the script does not use macOS LibreSSL):

```bash
NMR_BACKUP_KEY=/Volumes/<usb>/nmr-backup-key.pem RESTORE_CONFIRM=nmr_v2 ./scripts/restore-nmr.sh 20261203T153001Z
```

Before any database step the whole file is decrypted (AES-256-GCM AuthEnvelopedData, so a flipped ciphertext byte fails) and its plaintext sha256 must equal the manifest's `encryption.plaintext_sha256`; then it is decrypted again straight into `pg_restore`. The key is read on the host and never enters a container. The pre-restore dump is sealed inside the backup container to the same certificate (`prerestore_<ts>.dump.cms`). `NMR_RESTORE_VIA=local` handles only legacy plaintext dumps and writes a plaintext pre-restore dump, so it needs `NMR_RESTORE_ALLOW_PLAINTEXT_PREDUMP=1`.

Test restore into a throwaway database (never touches `nmr_v2`; the name must start with `nmr_v2_restore`; it is dropped at the end unless `NMR_RESTORE_KEEP=1`):

```bash
NMR_RESTORE_SCRATCH=1 NMR_RESTORE_DB=nmr_v2_restoretest RESTORE_CONFIRM=nmr_v2_restoretest \
  ./scripts/restore-nmr.sh 20261027T153021Z
```

It prints the manifest count check and a per-table comparison with live.

To restore an iCloud replica, point the script at it (`NMR_BACKUP_DUMP=~/Documents/NMRBackups/<id>.dump.cms`; the manifest sits next to it). Legacy age replicas: `age -d -i ~/.config/nmr/backup.age -o <dir>/<id>.dump <id>.dump.age`.

## Agent rules

Do not, without explicit approval:

- `docker system prune` with `--volumes`
- `docker volume rm` of `nmr_v2_postgres`
- delete `backups/` or the iCloud backup folder (including the legacy plaintext `.dump` files)
- replace or remove `ops/backup/recipient/recipient.pem`, the root pin, or the rotation ack, or put a private key anywhere in this repo
- set `NMR_BACKUP_ALLOW_PLAINTEXT` on the lab Mac
- run `scripts/restore-nmr.sh` or `DROP SCHEMA public CASCADE`

Safer Docker cleanup: `docker image prune -a` only.

## Remove an import batch

To drop one `import_key` after a mistaken second import, take a backup first, then use the confirm-gated API / MCP tool / `scripts/remove-import-batch.py`. See [remove-import-batch.md](./remove-import-batch.md). Never run that confirm path from CI against a household database.
