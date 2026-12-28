"""Seal a pre-restore dump through the same pin check as the nightly seal.

The restore script used to pipe ``pg_dump`` into ``openssl cms -recip`` on the
checkout certificate. That certificate is writable by the agent user. This
entrypoint refuses unless the root-owned pin (and the accepted baseline, or an
ack) matches, then seals with the pinned bytes.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from nmr_backup.client import pg_dump_command
from nmr_backup.db import sibling_url
from nmr_backup.pin import pin_paths_from_env
from nmr_backup.pipeline import _write_failure, ensure_pinned_recipient
from nmr_backup.runtime_env import ensure_private_tmp, scrub_process_environment, subprocess_env
from nmr_backup.seal import Recipient, SealError, _bind_pinned_cert, _cert_unchanged, _sealed_cert_fd, seal_command


def seal_command_to_stdout(recipient: Recipient, dump_cmd: list[str], stdout) -> None:
    """Stream ``dump_cmd`` into openssl and write the hybrid wrap to ``stdout``."""
    _cert_unchanged(recipient)
    from nmr_backup.hybrid import load_public_key, wrap_cms

    mlkem_public = load_public_key(recipient.path)
    private_tmp = ensure_private_tmp()
    child_env = subprocess_env()
    with tempfile.TemporaryFile(dir=private_tmp) as raw, _sealed_cert_fd(recipient.pem) as cert_fd:
        seal = subprocess.Popen(
            seal_command(cert_fd),
            stdin=subprocess.PIPE,
            stdout=raw,
            stderr=subprocess.DEVNULL,
            env=child_env,
            pass_fds=(cert_fd,),
        )
        dump = subprocess.Popen(dump_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env)
        assert dump.stdout is not None and seal.stdin is not None
        try:
            while True:
                chunk = dump.stdout.read(1 << 20)
                if not chunk:
                    break
                seal.stdin.write(chunk)
        except BrokenPipeError:
            dump.kill()
        finally:
            seal.stdin.close()
            dump_rc = dump.wait()
            seal_rc = seal.wait()
        if dump_rc != 0 or seal_rc != 0:
            raise SealError(f"pre-restore seal failed ({dump_rc}/{seal_rc})")
        raw.seek(0)
        bound = _bind_pinned_cert(raw.read(), recipient.der)
    stdout.write(wrap_cms(bound, recipient.pem, recipient.der, mlkem_public))
    stdout.flush()


def main() -> None:
    scrub_process_environment()
    database_url = (os.environ.get("DATABASE_URL") or "").strip()
    target = (os.environ.get("NMR_RESTORE_TARGET") or "").strip()
    cert_raw = (os.environ.get("NMR_BACKUP_RECIPIENT_CERT") or "").strip()
    if not database_url.startswith("postgresql://") or not target or not cert_raw:
        raise SystemExit("pre-restore seal needs DATABASE_URL, NMR_RESTORE_TARGET, and NMR_BACKUP_RECIPIENT_CERT")
    backup_root = Path(os.environ.get("NMR_BACKUP_ROOT") or "/backups")
    pin_path, ack_path, accepted_path = pin_paths_from_env()
    try:
        recipient = ensure_pinned_recipient(
            backup_root=backup_root,
            recipient_cert=Path(cert_raw),
            recipient_pin=(os.environ.get("NMR_BACKUP_RECIPIENT_SHA256") or "").strip() or None,
            recipient_pin_path=pin_path,
            recipient_ack_path=ack_path,
            recipient_accepted_path=accepted_path,
            now=datetime.now(timezone.utc),
            stale_hours=14,
        )
    except SealError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
    if recipient is None:
        raise SystemExit("pre-restore seal has no recipient certificate")
    url = sibling_url(database_url, target)
    try:
        seal_command_to_stdout(recipient, pg_dump_command(url), sys.stdout.buffer)
    except SystemExit:
        raise
    except Exception as exc:
        _write_failure(
            backup_root,
            f"pre-restore seal failed closed: {exc}",
            datetime.now(timezone.utc),
            14,
        )
        print(f"pre-restore seal failed closed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
