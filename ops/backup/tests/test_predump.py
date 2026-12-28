"""AD-53: the pre-restore dump uses the pinned sealer and refuses when the pin fails."""

import io
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from nmr_backup.hybrid import install_test_recipient_kem
from nmr_backup.pipeline import ensure_pinned_recipient
from nmr_backup.predump import seal_command_to_stdout
from nmr_backup.seal import load_recipient

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "restore-nmr.sh"


def _throwaway_cert(tmp_path: Path) -> Path:
    cert = tmp_path / "recipient.pem"
    key = tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "90", "-subj", "/CN=predump-test",
        ],
        check=True,
        capture_output=True,
    )
    key.unlink()
    install_test_recipient_kem(cert)
    return cert


def test_restore_script_seals_through_the_pinned_entrypoint() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("sealed_predump()")
    body = text[start:text.index("\n}\n", start)]
    assert "nmr_backup.predump" in body
    assert "-recip" not in body


def test_predump_refuses_before_pg_dump_when_the_pin_is_missing(tmp_path: Path) -> None:
    cert = _throwaway_cert(tmp_path)
    pin_dir = tmp_path / "pin"
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": str(ROOT / "ops" / "backup"),
        "DATABASE_URL": "postgresql://u:p@127.0.0.1:1/nmr_v2_test",
        "NMR_RESTORE_TARGET": "nmr_v2",
        "NMR_BACKUP_RECIPIENT_CERT": str(cert),
        "NMR_BACKUP_ROOT": str(tmp_path / "backups"),
        "NMR_BACKUP_RECIPIENT_PIN_PATH": str(pin_dir / "backup-recipient.sha256"),
        "NMR_BACKUP_RECIPIENT_ACK_PATH": str(pin_dir / "backup-recipient.ack"),
        "NMR_BACKUP_RECIPIENT_ACCEPTED_PATH": str(pin_dir / "backup-recipient.accepted"),
    })
    completed = subprocess.run(
        [sys.executable, "-m", "nmr_backup.predump"],
        check=False,
        capture_output=True,
        env=env,
    )
    assert completed.returncode == 1
    assert b"PGDMP" not in completed.stdout
    assert not list(tmp_path.rglob("*.dump.cms"))


def test_predump_seals_after_a_matching_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cert = _throwaway_cert(tmp_path)
    fingerprint = load_recipient(cert).sha256
    pin_dir = tmp_path / "pin"
    pin_dir.mkdir()
    pin_dir.chmod(0o755)
    for name in ("backup-recipient.sha256", "backup-recipient.accepted"):
        path = pin_dir / name
        path.write_text(fingerprint + "\n", encoding="utf-8")
        path.chmod(0o644)
    monkeypatch.setattr("nmr_backup.pin.owner_uid", lambda _path: 0)
    recipient = ensure_pinned_recipient(
        backup_root=tmp_path / "backups",
        recipient_cert=cert,
        recipient_pin=None,
        recipient_pin_path=pin_dir / "backup-recipient.sha256",
        recipient_ack_path=pin_dir / "backup-recipient.ack",
        recipient_accepted_path=pin_dir / "backup-recipient.accepted",
        now=datetime(2026, 12, 2, tzinfo=timezone.utc),
        stale_hours=14,
    )
    assert recipient is not None
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"PGDMP synthetic predump")
    out = io.BytesIO()
    seal_command_to_stdout(
        recipient,
        [sys.executable, "-c", "import sys;sys.stdout.buffer.write(open(sys.argv[1],'rb').read())", str(payload)],
        out,
    )
    sealed = out.getvalue()
    assert sealed
    assert payload.read_bytes() not in sealed


def test_predump_fail_closes_when_the_seal_crashes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import nmr_backup.predump as predump

    root = tmp_path / "backups"
    root.mkdir()
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/nmr_v2_test")
    monkeypatch.setenv("NMR_RESTORE_TARGET", "nmr_v2_restore_scratch")
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_CERT", str(tmp_path / "recipient.pem"))
    monkeypatch.setenv("NMR_BACKUP_ROOT", str(root))
    monkeypatch.setattr(predump, "ensure_pinned_recipient", lambda **_kwargs: object())

    def crash(*_args: object, **_kwargs: object) -> None:
        raise AttributeError("module 'fcntl' has no attribute 'F_ADD_SEALS'")

    monkeypatch.setattr(predump, "seal_command_to_stdout", crash)
    with pytest.raises(SystemExit) as caught:
        predump.main()
    assert caught.value.code == 1
    status = json.loads((root / "status.json").read_text(encoding="utf-8"))
    assert "failed closed" in status["last_error"]
    assert "F_ADD_SEALS" in status["last_error"]
