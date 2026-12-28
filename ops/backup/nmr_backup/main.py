"""Sidecar entrypoint: interval loop plus catch-up on start."""

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from nmr_backup.pin import PinError, describe_pin_trust, pin_paths_from_env
from nmr_backup.pin_state import PIN_FAILURE_LIMIT, read_pin_state
from nmr_backup.pipeline import _write_failure, ensure_pinned_recipient, run_backup
from nmr_backup.runtime_env import scrub_process_environment
from nmr_backup.schedule import should_run
from nmr_backup.seal import SealError

RUN_NOW_NAME = "run-now"


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    return int(raw)


def _env_flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in {"1", "true", "yes"}


def _last_success_at(backup_root: Path) -> datetime | None:
    path = backup_root / "status.json"
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    stamp = payload.get("last_success_at")
    if not stamp:
        return None
    return datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))


def _consume_run_now(backup_root: Path) -> bool:
    path = backup_root / RUN_NOW_NAME
    if not path.exists():
        return False
    path.unlink()
    return True


def run_loop() -> None:
    scrub_process_environment()
    database_url = (os.environ.get("DATABASE_URL") or "").strip()
    if not database_url.startswith("postgresql://"):
        raise RuntimeError("DATABASE_URL must be a postgresql:// URL")
    backup_root = Path(os.environ.get("NMR_BACKUP_ROOT") or "/backups")
    icloud_dir = Path(os.environ.get("NMR_BACKUP_ICLOUD_DIR") or "/replicas/icloud")
    recipient = (os.environ.get("NMR_BACKUP_AGE_RECIPIENT") or "").strip()
    cert_raw = (os.environ.get("NMR_BACKUP_RECIPIENT_CERT") or "").strip()
    recipient_cert = Path(cert_raw) if cert_raw else None
    recipient_pin = (os.environ.get("NMR_BACKUP_RECIPIENT_SHA256") or "").strip() or None
    pin_path, ack_path, accepted_path = pin_paths_from_env()
    pin_dir_raw = (os.environ.get("NMR_BACKUP_PIN_DIR") or "").strip()
    pin_configured = bool(
        (os.environ.get("NMR_BACKUP_RECIPIENT_PIN_PATH") or "").strip()
        or (os.environ.get("NMR_BACKUP_RECIPIENT_ACK_PATH") or "").strip()
        or (os.environ.get("NMR_BACKUP_RECIPIENT_ACCEPTED_PATH") or "").strip()
        or pin_dir_raw
    )
    allow_plaintext = _env_flag("NMR_BACKUP_ALLOW_PLAINTEXT")
    copy_sealed = _env_flag("NMR_BACKUP_ICLOUD_COPY")
    prune_legacy = _env_flag("NMR_BACKUP_PRUNE_LEGACY_PLAINTEXT")
    interval_hours = _env_int("NMR_BACKUP_INTERVAL_HOURS", 12)
    stale_hours = _env_int("NMR_BACKUP_STALE_HOURS", 14)
    once = (os.environ.get("NMR_BACKUP_ONCE") or "").strip().lower() in {"1", "true", "yes"}
    if recipient_cert is not None:
        print(f"backup pin trust: {describe_pin_trust(pin_path)}", file=sys.stderr, flush=True)

    starting = True
    while True:
        now = datetime.now(timezone.utc)
        force = _consume_run_now(backup_root)
        due = should_run(
            last_success=_last_success_at(backup_root),
            now=now,
            interval_hours=interval_hours,
            stale_hours=stale_hours,
            starting=starting,
            force=force or once,
        )
        starting = False
        if recipient_cert is not None:
            try:
                ensure_pinned_recipient(
                    backup_root=backup_root,
                    recipient_cert=recipient_cert,
                    recipient_pin=recipient_pin,
                    recipient_pin_path=pin_path if (not allow_plaintext or pin_configured) else None,
                    recipient_ack_path=ack_path if (not allow_plaintext or pin_configured) else None,
                    recipient_accepted_path=None if allow_plaintext else accepted_path,
                    now=now,
                    stale_hours=stale_hours,
                )
            except (PinError, SealError) as exc:
                reason = getattr(exc, "reason", "seal")
                print(f"backup pin check failed: {reason}: {exc}", file=sys.stderr, flush=True)
                if once:
                    raise
                failures = read_pin_state(backup_root).get("consecutive_failures") or 0
                try:
                    count = int(failures)
                except (TypeError, ValueError):
                    count = 0
                if count >= PIN_FAILURE_LIMIT:
                    print(
                        f"backup pin check still failing after {count} attempts ({reason}); "
                        "sidecar staying up so the healthcheck stays unhealthy",
                        file=sys.stderr,
                        flush=True,
                    )
                time.sleep(60)
                continue
        if due:
            try:
                run_backup(
                    database_url=database_url,
                    backup_root=backup_root,
                    icloud_dir=icloud_dir,
                    recipient=recipient,
                    now=now,
                    stale_hours=stale_hours,
                    recipient_cert=recipient_cert,
                    recipient_pin=recipient_pin,
                    recipient_pin_path=pin_path if (not allow_plaintext or pin_configured) else None,
                    recipient_ack_path=ack_path if (not allow_plaintext or pin_configured) else None,
                    recipient_accepted_path=None if allow_plaintext else accepted_path,
                    pin_dir=Path(pin_dir_raw) if pin_dir_raw else None,
                    allow_plaintext=allow_plaintext,
                    copy_sealed=copy_sealed,
                    prune_legacy_plaintext=prune_legacy,
                )
            except SystemExit:
                raise
            except Exception as exc:
                _write_failure(backup_root, f"backup failed closed: {exc}", now, stale_hours)
                raise SystemExit(1) from exc
        if once:
            return
        time.sleep(60)


def main() -> None:
    run_loop()


if __name__ == "__main__":
    main()
