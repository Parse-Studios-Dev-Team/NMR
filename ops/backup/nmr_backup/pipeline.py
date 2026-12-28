"""One backup run: dump, restore-verify, replicate, status.

With a recipient certificate (the default deployment) the dump is sealed while
it streams: no plaintext dump is written. The certificate must match a
root-owned pin before any bytes are dumped. Without a certificate the run
refuses unless plaintext is explicitly allowed (tests and non-lab installs
only; leave that unset in the lab)."""

import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nmr_backup.client import pg_dump_command, pg_restore_command
from nmr_backup.db import drop_database, pg_version, recreate_database, sibling_url, table_counts
from nmr_backup.dump import dump_database
from nmr_backup.lock import BackupLock
from nmr_backup.manifest import build_manifest, new_backup_id, write_manifest
from nmr_backup.prune import prune_directory
from nmr_backup.replica import replicate_to_icloud
from nmr_backup.schedule import is_stale
from nmr_backup.pin_state import note_pin_failure, note_pin_ok
from nmr_backup.pin import (
    DEFAULT_ACCEPTED_PATH,
    DEFAULT_ACK_PATH,
    DEFAULT_PIN_PATH,
    PinError,
    authorize_recipient,
    rotation_baseline,
)
from nmr_backup.checksum import sha256_file
from nmr_backup.seal import (
    SCHEME,
    SEALED_SUFFIX,
    Recipient,
    SealError,
    cms_sole_recipient,
    dump_and_seal,
    encryption_manifest,
    load_recipient,
)
from nmr_backup.sealed_record import write_sealed_record
from nmr_backup.status import point_current, write_status
from nmr_backup.verify import VERIFY_DB, verify_restore

MIN_DISK_BYTES = 100 * 1024 * 1024
LEGACY_SUFFIX = ".dump"
CARRIED_STATUS_KEYS = (
    "local_encryption",
    "recipient_sha256",
    "recipient_sha256_12",
    "legacy_plaintext_dumps",
)
MAX_RETRIES = 3
RETRY_DELAY_SECONDS = 5
_PLAINTEXT_ENV_KEYS = (
    "COMPOSE_FILE",
    "COMPOSE_PATH",
    "COMPOSE_OVERRIDE",
    "NMR_BACKUP_RECIPIENT_CERT",
    "NMR_BACKUP_RECIPIENT_SHA256",
    "NMR_BACKUP_RECIPIENT_PIN_PATH",
    "NMR_BACKUP_RECIPIENT_ACK_PATH",
    "NMR_BACKUP_RECIPIENT_ACCEPTED_PATH",
    "NMR_BACKUP_RECIPIENT_DIR",
    "NMR_BACKUP_PIN_DIR",
)


def _project_root(start: Path) -> Path | None:
    """Repo root, or None when this file is the image copy under ``/app``."""
    try:
        here = start.resolve()
    except OSError:
        return None
    for parent in here.parents:
        try:
            if (parent / "docker-compose.yml").is_file() and (parent / "ops").is_dir():
                return parent
        except OSError:
            return None
    return None


def _plaintext_opt_in(env: dict[str, str]) -> bool:
    return (env.get("NMR_BACKUP_PLAINTEXT_OPT_IN") or "").strip().lower() in {"1", "true", "yes"}


def plaintext_is_configured(
    *,
    recipient_cert: Path | None = None,
    recipient_pin_path: Path | None = None,
    pin_dir: Path | None = None,
    environ: dict[str, str] | None = None,
    repo_root: Path | None = None,
) -> bool:
    """True when a plaintext dump must be refused. Unknown compose state fails closed."""
    if recipient_cert is not None or recipient_pin_path is not None or pin_dir is not None:
        return True
    env = os.environ if environ is None else environ
    for key in _PLAINTEXT_ENV_KEYS:
        if (env.get(key) or "").strip():
            return True
    if repo_root is not None:
        repo = repo_root
    else:
        repo = _project_root(Path(__file__))
        if repo is None:
            return True
    try:
        for name in ("docker-compose.override.yml", "compose.override.yml", "docker-compose.override.yaml"):
            if (repo / name).is_file():
                return True
    except OSError:
        return True
    return False


@dataclass(frozen=True)
class BackupResult:
    manifest: dict[str, Any]
    dump_path: Path
    status: dict[str, Any]


def _ensure_dirs(backup_root: Path) -> tuple[Path, Path]:
    staging = backup_root / "staging"
    local = backup_root / "local"
    staging.mkdir(parents=True, exist_ok=True)
    local.mkdir(parents=True, exist_ok=True)
    return staging, local


def _preflight(backup_root: Path, icloud_dir: Path) -> None:
    backup_root.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(backup_root)
    if usage.free < MIN_DISK_BYTES:
        raise RuntimeError(f"insufficient disk space: {usage.free} bytes free")
    icloud_dir.mkdir(parents=True, exist_ok=True)
    icloud_usage = shutil.disk_usage(icloud_dir)
    if icloud_usage.free < MIN_DISK_BYTES:
        raise RuntimeError(f"insufficient iCloud folder space: {icloud_usage.free} bytes free")


def _write_failure(
    backup_root: Path,
    error: str,
    now: datetime,
    stale_hours: int,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    status = {
        "schema": "nmr.backup.status.v1",
        "last_success_id": None,
        "last_success_at": None,
        "last_error": error,
        "stale": True,
        "replicas": {},
        "restored_ok": False,
        "updated_at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stale_hours": stale_hours,
    }
    existing = backup_root / "status.json"
    if existing.exists():
        prior = json.loads(existing.read_text(encoding="utf-8"))
        for key in CARRIED_STATUS_KEYS:
            if key in prior:
                status[key] = prior[key]
        status["last_success_id"] = prior.get("last_success_id")
        status["last_success_at"] = prior.get("last_success_at")
        last_at = prior.get("last_success_at")
        if last_at:
            last_dt = datetime.fromisoformat(last_at.replace("Z", "+00:00"))
            status["stale"] = is_stale(last_success=last_dt, now=now, stale_hours=stale_hours)
    if extra:
        status.update(extra)
    write_status(backup_root, status)
    return status


def legacy_plaintext_count(local: Path) -> int:
    """Plaintext ``<id>.dump`` files left from before sealing (never removed here)."""
    if not local.exists():
        return 0
    return sum(1 for p in local.iterdir() if p.is_file() and p.name.endswith(LEGACY_SUFFIX))


def _seal_with_verify(database_url: str, dest: Path, recipient: Recipient, verify_database_url: str | None):
    """Dump once, sealing to ``dest`` while pg_restore loads the same stream into the verify DB."""
    verify_url = verify_database_url or sibling_url(database_url, VERIFY_DB)
    verify_name = verify_url.rsplit("/", 1)[-1]
    recreate_database(database_url, verify_name)
    try:
        sealed = dump_and_seal(
            pg_dump_command(database_url),
            dest,
            recipient,
            restore_cmd=pg_restore_command(verify_url),
        )
        counts = table_counts(database_url)
        restored = sealed.restore_rc in {0, 1} and table_counts(verify_url) == counts
        return sealed, counts, restored
    finally:
        try:
            drop_database(database_url, verify_name)
        except Exception:
            pass


def ensure_pinned_recipient(
    *,
    backup_root: Path,
    recipient_cert: Path | None,
    recipient_pin: str | None,
    recipient_pin_path: Path | None,
    recipient_ack_path: Path | None,
    recipient_accepted_path: Path | None,
    now: datetime,
    stale_hours: int,
) -> Recipient | None:
    """Check the mounted pin before a seal. A failure is recorded and raised.

    Called when the sidecar starts and on every loop, including restarts that
    are not yet due for a dump.
    """
    if recipient_cert is None:
        return None
    moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    try:
        sealing_to = load_recipient(recipient_cert, pin=recipient_pin)
    except SealError as exc:
        note_pin_failure(backup_root, getattr(exc, "reason", None) or "pin_missing")
        _write_failure(backup_root, str(exc), moment, stale_hours)
        raise
    pin_path = recipient_pin_path or DEFAULT_PIN_PATH
    ack_path = recipient_ack_path or DEFAULT_ACK_PATH
    accepted_path = recipient_accepted_path or DEFAULT_ACCEPTED_PATH
    try:
        authorize_recipient(
            sealing_to.sha256,
            pin_path=pin_path,
            ack_path=ack_path,
            previous_fingerprint=rotation_baseline(backup_root, accepted_path),
        )
    except PinError as exc:
        note_pin_failure(backup_root, exc.reason)
        _write_failure(
            backup_root,
            str(exc),
            moment,
            stale_hours,
            extra={"recipient_sha256_12": sealing_to.fp12, "pin_reason": exc.reason},
        )
        raise
    note_pin_ok(backup_root)
    return sealing_to


def run_backup(
    *,
    database_url: str,
    backup_root: Path,
    icloud_dir: Path,
    recipient: str,
    now: datetime | None = None,
    verify_database_url: str | None = None,
    stale_hours: int = 14,
    recipient_cert: Path | None = None,
    recipient_pin: str | None = None,
    allow_plaintext: bool = False,
    copy_sealed: bool = False,
    prune_legacy_plaintext: bool = False,
    recipient_pin_path: Path | None = None,
    recipient_ack_path: Path | None = None,
    recipient_accepted_path: Path | None = None,
    pin_dir: Path | None = None,
) -> BackupResult:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    _preflight(backup_root, icloud_dir)
    staging, local = _ensure_dirs(backup_root)
    backup_id = new_backup_id(moment)
    if allow_plaintext and (
        not _plaintext_opt_in(os.environ)
        or plaintext_is_configured(
            recipient_cert=recipient_cert,
            recipient_pin_path=recipient_pin_path,
            pin_dir=pin_dir,
        )
    ):
        error = (
            "NMR_BACKUP_ALLOW_PLAINTEXT is refused unless NMR_BACKUP_PLAINTEXT_OPT_IN is set "
            "and no recipient certificate, pin, or compose override is configured; "
            "refusing to write a plaintext dump"
        )
        _write_failure(backup_root, error, moment, stale_hours)
        raise RuntimeError(error)
    if recipient_cert is None:
        if not allow_plaintext:
            error = "no backup recipient certificate (NMR_BACKUP_RECIPIENT_CERT); refusing to write a plaintext dump"
            _write_failure(backup_root, error, moment, stale_hours)
            raise RuntimeError(error)
    else:
        try:
            sealing_to = load_recipient(recipient_cert, pin=recipient_pin)
        except SealError as exc:
            _write_failure(backup_root, str(exc), moment, stale_hours)
            raise
        pin_path = recipient_pin_path or DEFAULT_PIN_PATH
        ack_path = recipient_ack_path or DEFAULT_ACK_PATH
        accepted_path = recipient_accepted_path or DEFAULT_ACCEPTED_PATH
        try:
            authorize_recipient(
                sealing_to.sha256,
                pin_path=pin_path,
                ack_path=ack_path,
                previous_fingerprint=rotation_baseline(backup_root, accepted_path),
            )
        except PinError as exc:
            _write_failure(
                backup_root,
                str(exc),
                moment,
                stale_hours,
                extra={
                    "recipient_sha256_12": sealing_to.fp12,
                    "pin_reason": exc.reason,
                },
            )
            raise
        return _run_sealed(
            database_url=database_url,
            backup_root=backup_root,
            icloud_dir=icloud_dir,
            local=local,
            backup_id=backup_id,
            moment=moment,
            recipient=recipient,
            sealing_to=sealing_to,
            verify_database_url=verify_database_url,
            stale_hours=stale_hours,
            copy_sealed=copy_sealed,
            prune_legacy_plaintext=prune_legacy_plaintext,
        )
    dump_path = local / f"{backup_id}.dump"
    partial = staging / f"{backup_id}.dump.partial"

    with BackupLock(backup_root / "backup.lock"):
        last_error: str | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                dump_database(database_url, dump_path)
                last_error = None
                break
            except Exception as exc:
                last_error = str(exc)
                if partial.exists():
                    partial.unlink()
                if dump_path.exists() and attempt < MAX_RETRIES:
                    dump_path.unlink()
                if attempt == MAX_RETRIES:
                    status = _write_failure(backup_root, last_error, moment, stale_hours)
                    raise RuntimeError(last_error) from exc
                time.sleep(RETRY_DELAY_SECONDS)

        counts = table_counts(database_url)
        restored = verify_restore(
            dump_path,
            verify_database_url,
            source_url=database_url,
            expected_counts=counts,
        )
        manifest_path = local / f"{backup_id}.json"
        replica_status = "pending"
        manifest = build_manifest(
            backup_id=backup_id,
            created_at=moment,
            pg_version=pg_version(database_url),
            dump_path=dump_path,
            table_counts=counts,
            restored_ok=restored,
            replicas={"icloud": replica_status},
        )
        write_manifest(manifest_path, manifest)
        if restored:
            replica_status = replicate_to_icloud(
                dump_path=dump_path,
                manifest_path=manifest_path,
                icloud_dir=icloud_dir,
                recipient=recipient,
            )
            manifest["replicas"]["icloud"] = replica_status
            write_manifest(manifest_path, manifest)
            point_current(backup_root, backup_id)
            prune_directory(local, now=moment, suffix=".dump")
            prune_directory(icloud_dir, now=moment, suffix=".dump.age")
            status = {
                "schema": "nmr.backup.status.v1",
                "last_success_id": backup_id,
                "last_success_at": manifest["created_at"],
                "last_error": None,
                "stale": False,
                "replicas": manifest["replicas"],
                "restored_ok": True,
                "updated_at": manifest["created_at"],
                "stale_hours": stale_hours,
            }
            write_status(backup_root, status)
            return BackupResult(manifest=manifest, dump_path=dump_path, status=status)

        status = _write_failure(backup_root, "restore verify failed", moment, stale_hours)
        return BackupResult(manifest=manifest, dump_path=dump_path, status=status)


def _run_sealed(
    *,
    database_url: str,
    backup_root: Path,
    icloud_dir: Path,
    local: Path,
    backup_id: str,
    moment: datetime,
    recipient: str,
    sealing_to: Recipient,
    verify_database_url: str | None,
    stale_hours: int,
    copy_sealed: bool,
    prune_legacy_plaintext: bool,
) -> BackupResult:
    dump_path = local / f"{backup_id}{SEALED_SUFFIX}"
    with BackupLock(backup_root / "backup.lock"):
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                sealed, counts, restored = _seal_with_verify(database_url, dump_path, sealing_to, verify_database_url)
                break
            except Exception as exc:
                dump_path.unlink(missing_ok=True)
                if attempt == MAX_RETRIES:
                    _write_failure(backup_root, str(exc), moment, stale_hours)
                    raise RuntimeError(str(exc)) from exc
                time.sleep(RETRY_DELAY_SECONDS)

        manifest_path = local / f"{backup_id}.json"
        manifest = build_manifest(
            backup_id=backup_id,
            created_at=moment,
            pg_version=pg_version(database_url),
            dump_path=dump_path,
            table_counts=counts,
            restored_ok=restored,
            replicas={"icloud": "pending"},
            encryption=encryption_manifest(sealing_to, sealed),
        )
        write_manifest(manifest_path, manifest)
        if not restored:
            status = _write_failure(backup_root, "restore verify failed", moment, stale_hours)
            return BackupResult(manifest=manifest, dump_path=dump_path, status=status)

        manifest["replicas"]["icloud"] = replicate_to_icloud(
            dump_path=dump_path,
            manifest_path=manifest_path,
            icloud_dir=icloud_dir,
            recipient=recipient,
            copy_sealed=copy_sealed,
        )
        write_manifest(manifest_path, manifest)
        note_pin_ok(backup_root)
        spki_sha = hashlib.sha256(sealing_to.spki).hexdigest()
        write_sealed_record(
            backup_root,
            dump_sha256=sha256_file(dump_path),
            recipient_spki_sha256=spki_sha,
            sole_recipient=cms_sole_recipient(dump_path.read_bytes()),
            plaintext_was_pgdmp=sealed.plaintext_was_pgdmp,
            cert_sha256=sealing_to.sha256,
        )
        point_current(backup_root, backup_id)
        prune_directory(local, now=moment, suffix=SEALED_SUFFIX)
        prune_directory(icloud_dir, now=moment, suffix=SEALED_SUFFIX)
        prune_directory(icloud_dir, now=moment, suffix=".dump.age")
        if prune_legacy_plaintext:
            prune_directory(local, now=moment, suffix=LEGACY_SUFFIX)
        status = {
            "schema": "nmr.backup.status.v1",
            "last_success_id": backup_id,
            "last_success_at": manifest["created_at"],
            "last_error": None,
            "stale": False,
            "replicas": manifest["replicas"],
            "restored_ok": True,
            "updated_at": manifest["created_at"],
            "stale_hours": stale_hours,
            "local_encryption": SCHEME,
            "recipient_sha256": sealing_to.sha256,
            "recipient_sha256_12": sealing_to.fp12,
            "legacy_plaintext_dumps": legacy_plaintext_count(local),
        }
        write_status(backup_root, status)
        return BackupResult(manifest=manifest, dump_path=dump_path, status=status)
