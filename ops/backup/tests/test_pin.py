"""AD-45: a same-user cert swap must not retarget the nightly backup.

The trust anchor is a root-owned pin outside the checkout. Tests simulate
ownership with uid_of; this VM cannot chown files to root, and nothing here
uses sudo.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from nmr_backup.pin import (
    DEFAULT_ACCEPTED_PATH,
    DEFAULT_ACK_PATH,
    DEFAULT_PIN_PATH,
    HOST_PIN_ATTESTATION_ENV,
    PIN_ATTESTATION,
    PIN_MISMATCH,
    PIN_MISSING,
    PIN_OWNERSHIP,
    PIN_SYMLINK,
    PIN_WRITABLE,
    PinError,
    authorize_recipient,
    host_pin_directory,
    mount_coverage,
    owner_uid,
    ownership_required,
    pin_paths_from_env,
    previous_recipient_fingerprint,
    rotation_baseline,
    verify_host_pin,
    verify_host_pin_dir,
)
from nmr_backup.pipeline import run_backup
from nmr_backup.seal import load_recipient

CERT_FP = "ab" * 32
OTHER_FP = "cd" * 32
ROOT = Path(__file__).resolve().parents[3]


def _root(_path: Path) -> int:
    return 0


def _write_pin(path: Path, fingerprint: str, mode: int = 0o644) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(fingerprint + "\n", encoding="utf-8")
    path.chmod(mode)
    path.parent.chmod(0o755)
    return path


def _authorize(pin: Path, *, previous: str | None = None, uid_of=_root, ack: Path | None = None) -> None:
    authorize_recipient(
        CERT_FP,
        pin_path=pin,
        ack_path=ack or (pin.parent / "backup-recipient.ack"),
        previous_fingerprint=previous,
        uid_of=uid_of,
    )


def test_default_pin_lives_outside_the_checkout() -> None:
    assert DEFAULT_PIN_PATH == Path("/Library/Application Support/ParseCI/backup-recipient.sha256")
    assert DEFAULT_ACK_PATH == Path("/Library/Application Support/ParseCI/backup-recipient.ack")
    assert DEFAULT_ACCEPTED_PATH == Path("/Library/Application Support/ParseCI/backup-recipient.accepted")
    assert pin_paths_from_env({}) == (DEFAULT_PIN_PATH, DEFAULT_ACK_PATH, DEFAULT_ACCEPTED_PATH)
    assert pin_paths_from_env(
        {"NMR_BACKUP_RECIPIENT_PIN_PATH": "/tmp/pin", "NMR_BACKUP_RECIPIENT_ACK_PATH": "/tmp/ack"}
    ) == (Path("/tmp/pin"), Path("/tmp/ack"), DEFAULT_ACCEPTED_PATH)


def test_matching_root_pin_authorizes_the_cert(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    _authorize(pin)


def test_pin_mismatch_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", OTHER_FP)
    with pytest.raises(PinError) as raised:
        _authorize(pin)
    assert raised.value.reason == PIN_MISMATCH


def test_missing_pin_refuses(tmp_path: Path) -> None:
    pin = tmp_path / "ParseCI" / "backup-recipient.sha256"
    with pytest.raises(PinError) as raised:
        _authorize(pin)
    assert raised.value.reason == PIN_MISSING
    assert "missing" in str(raised.value)


def test_writable_pin_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP, mode=0o666)
    assert stat.S_IMODE(pin.stat().st_mode) & 0o022
    with pytest.raises(PinError) as raised:
        _authorize(pin)
    assert raised.value.reason == PIN_WRITABLE
    assert "writable" in str(raised.value)


def test_writable_pin_directory_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    pin.parent.chmod(0o777)
    with pytest.raises(PinError) as raised:
        _authorize(pin)
    assert raised.value.reason == PIN_WRITABLE
    assert "writable" in str(raised.value)


def test_pin_not_root_owned_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    assert owner_uid(pin) != 0
    with pytest.raises(PinError) as raised:
        _authorize(pin, uid_of=owner_uid)
    assert raised.value.reason == PIN_OWNERSHIP
    assert "root" in str(raised.value)


def test_rotation_without_ack_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    with pytest.raises(PinError) as raised:
        _authorize(pin, previous=OTHER_FP)
    assert raised.value.reason == PIN_MISMATCH
    assert "ack" in str(raised.value)


def test_rotation_ack_for_a_different_fingerprint_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    ack = _write_pin(tmp_path / "ParseCI" / "backup-recipient.ack", OTHER_FP)
    with pytest.raises(PinError) as raised:
        _authorize(pin, previous=OTHER_FP, ack=ack)
    assert raised.value.reason == PIN_MISMATCH
    assert "ack" in str(raised.value)


def test_rotation_with_ack_authorizes(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    ack = _write_pin(tmp_path / "ParseCI" / "backup-recipient.ack", CERT_FP)
    _authorize(pin, previous=OTHER_FP, ack=ack)


def test_unreadable_pin_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP, mode=0o000)
    with pytest.raises(PinError) as raised:
        _authorize(pin)
    assert raised.value.reason == PIN_MISSING


def test_symlink_pin_refuses(tmp_path: Path) -> None:
    directory = tmp_path / "ParseCI"
    directory.mkdir()
    directory.chmod(0o755)
    real = directory / "real.sha256"
    real.write_text(CERT_FP + "\n", encoding="utf-8")
    real.chmod(0o644)
    pin = directory / "backup-recipient.sha256"
    pin.symlink_to(real)
    with pytest.raises(PinError) as raised:
        _authorize(pin)
    assert raised.value.reason == PIN_SYMLINK
    assert "symlink" in str(raised.value)


def test_stripped_sealed_history_counts_as_rotation(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    (root / "status.json").write_text(
        json.dumps({"last_success_id": "20261201T000000Z", "local_encryption": "cms-authenveloped/rsaes-oaep-sha256/aes-256-gcm"}),
        encoding="utf-8",
    )
    assert previous_recipient_fingerprint(root) == "0" * 64
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    with pytest.raises(PinError) as raised:
        _authorize(pin, previous=previous_recipient_fingerprint(root))
    assert raised.value.reason == PIN_MISMATCH


def test_recorded_fingerprint_is_the_rotation_baseline(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    (root / "status.json").write_text(
        json.dumps({"recipient_sha256": OTHER_FP, "local_encryption": "cms-authenveloped/rsaes-oaep-sha256/aes-256-gcm"}),
        encoding="utf-8",
    )
    assert previous_recipient_fingerprint(root) == OTHER_FP


def _throwaway_cert(tmp_path: Path) -> Path:
    cert = tmp_path / "recipient.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes",
            "-keyout", str(tmp_path / "key.pem"), "-out", str(cert),
            "-days", "90", "-subj", "/CN=pin-test-only",
        ],
        check=True,
        capture_output=True,
    )
    return cert


def _assert_no_dump(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_file():
            assert ".dump" not in path.name
            assert not path.read_bytes().startswith(b"PGDMP")


def test_run_backup_mismatch_writes_status_and_no_dump(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nmr_backup.pin.owner_uid", _root)
    cert = _throwaway_cert(tmp_path)
    recipient = load_recipient(cert)
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", OTHER_FP)
    root = tmp_path / "backups"
    with pytest.raises(PinError) as raised:
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=root,
            icloud_dir=tmp_path / "icloud",
            recipient="",
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
            recipient_cert=cert,
            recipient_pin_path=pin,
            recipient_ack_path=pin.parent / "backup-recipient.ack",
        )
    assert raised.value.reason == PIN_MISMATCH
    status = json.loads((root / "status.json").read_text(encoding="utf-8"))
    assert status["pin_reason"] == PIN_MISMATCH
    assert status["recipient_sha256_12"] == recipient.fp12
    assert status["last_error"]
    _assert_no_dump(root)


def test_run_backup_missing_pin_writes_status_and_no_dump(tmp_path: Path) -> None:
    cert = _throwaway_cert(tmp_path)
    recipient = load_recipient(cert)
    root = tmp_path / "backups"
    pin = tmp_path / "ParseCI" / "backup-recipient.sha256"
    with pytest.raises(PinError) as raised:
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=root,
            icloud_dir=tmp_path / "icloud",
            recipient="",
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
            recipient_cert=cert,
            recipient_pin_path=pin,
            recipient_ack_path=pin.parent / "backup-recipient.ack",
        )
    assert raised.value.reason == PIN_MISSING
    status = json.loads((root / "status.json").read_text(encoding="utf-8"))
    assert status["pin_reason"] == PIN_MISSING
    assert status["recipient_sha256_12"] == recipient.fp12
    _assert_no_dump(root)


def test_ops_doc_keeps_plaintext_unset_in_the_lab_and_shows_the_sudo_pin() -> None:
    doc = (ROOT / "docs/ops/database-and-backups.md").read_text(encoding="utf-8")
    assert "unset in the lab" in doc
    assert "NMR_BACKUP_ALLOW_PLAINTEXT" in doc
    assert "backup-recipient.sha256" in doc
    assert "backup-recipient.ack" in doc
    assert "sudo chown root:wheel" in doc


def test_compose_mounts_the_root_pin_readonly() -> None:
    text = (ROOT / "docker-compose.lab.yml").read_text(encoding="utf-8")
    assert "NMR_BACKUP_RECIPIENT_PIN_PATH" in text
    assert "NMR_BACKUP_RECIPIENT_ACK_PATH" in text
    assert "/run/nmr-backup-pin:ro" in text
    assert "backup-recipient.sha256" in text
    assert "NMR_BACKUP_PIN_DIR" not in text
    assert '"/Library/Application Support/ParseCI:/run/nmr-backup-pin:ro"' in text


def test_wiped_status_does_not_drop_the_rotation_ack(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    accepted = _write_pin(pin.parent / "backup-recipient.accepted", OTHER_FP)
    baseline = rotation_baseline(root, accepted, uid_of=_root)
    with pytest.raises(PinError) as raised:
        _authorize(pin, previous=baseline)
    assert raised.value.reason == PIN_MISMATCH
    assert "ack" in str(raised.value)


def test_accepted_record_matching_the_pin_survives_a_wiped_status(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    accepted = _write_pin(pin.parent / "backup-recipient.accepted", CERT_FP)
    baseline = rotation_baseline(root, accepted, uid_of=_root)
    _authorize(pin, previous=baseline)


def test_host_pin_directory_ignores_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_BACKUP_PIN_DIR", "/tmp/attacker-pin")
    assert host_pin_directory({"NMR_BACKUP_PIN_DIR": "/tmp/attacker-pin"}) == Path(
        "/Library/Application Support/ParseCI"
    )


def test_host_pin_refuses_a_user_owned_pin(tmp_path: Path) -> None:
    cert = _throwaway_cert(tmp_path)
    fingerprint = load_recipient(cert).sha256
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", fingerprint)
    assert owner_uid(pin) != 0
    with pytest.raises(PinError) as raised:
        verify_host_pin(cert, pin, uid_of=owner_uid)
    assert raised.value.reason == PIN_OWNERSHIP


def test_host_pin_accepts_a_root_owned_match(tmp_path: Path) -> None:
    cert = _throwaway_cert(tmp_path)
    fingerprint = load_recipient(cert).sha256
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", fingerprint)
    assert verify_host_pin(cert, pin, uid_of=_root) == fingerprint


def test_allow_plaintext_refused_when_a_cert_or_pin_is_configured(tmp_path: Path) -> None:
    cert = _throwaway_cert(tmp_path)
    when = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    cases = (
        {"recipient_cert": cert},
        {"recipient_pin_path": tmp_path / "pin" / "backup-recipient.sha256"},
        {"pin_dir": tmp_path / "ParseCI"},
    )
    for extra in cases:
        root = tmp_path / extra.get("pin_dir", tmp_path / "root").name
        with pytest.raises(RuntimeError, match="NMR_BACKUP_ALLOW_PLAINTEXT"):
            run_backup(
                database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
                backup_root=root,
                icloud_dir=tmp_path / "icloud",
                recipient="",
                now=when,
                allow_plaintext=True,
                **extra,
            )
        _assert_no_dump(root)


def test_ops_doc_describes_the_mac_docker_desktop_retest() -> None:
    doc = (ROOT / "docs/ops/database-and-backups.md").read_text(encoding="utf-8")
    assert "Docker Desktop re-test" in doc
    assert "docker compose config" in doc
    assert "lab user" in doc
    assert "backup-recipient.accepted" in doc
    startup = (ROOT / "scripts/nmr-up.sh").read_text(encoding="utf-8")
    assert "nmr_backup.host_pin" in startup
    assert "NMR_BACKUP_PIN_DIR" not in startup
    assert "cert_spki" in doc
    assert "key_spki" in doc
    assert "shasum -a 256 scripts/nmr-up.sh" in doc
    assert "/Library/Application Support/CI" in doc
    assert "mac-backup-pin-runbook.sh" in doc
    assert "cert SPKI sha256" in doc
    assert "NMR_BACKUP_PLAINTEXT_OPT_IN" in doc


def test_compose_fixes_path_and_tmpdir() -> None:
    text = (ROOT / "docker-compose.lab.yml").read_text(encoding="utf-8")
    assert "PATH: /usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" in text
    assert "TMPDIR: /tmp/nmr-backup-private" in text
    backup = text.split("\n  backup:\n", 1)[1].split("\n  mcp-server:", 1)[0]
    assert "env_file" not in backup
    assert "LD_PRELOAD" not in backup


def test_missing_accepted_record_requires_an_ack(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    missing = pin.parent / "backup-recipient.accepted"
    baseline = rotation_baseline(root, missing, uid_of=_root)
    assert baseline == "0" * 64
    with pytest.raises(PinError) as raised:
        _authorize(pin, previous=baseline)
    assert "ack" in str(raised.value)
    ack = _write_pin(pin.parent / "backup-recipient.ack", CERT_FP)
    _authorize(pin, ack=ack, previous=baseline)


def test_allow_plaintext_refused_when_compose_or_pin_config_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COMPOSE_FILE", "docker-compose.override.yml")
    with pytest.raises(RuntimeError, match="NMR_BACKUP_ALLOW_PLAINTEXT"):
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=tmp_path / "root",
            icloud_dir=tmp_path / "icloud",
            recipient="",
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
            allow_plaintext=True,
        )
    monkeypatch.delenv("COMPOSE_FILE")
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_SHA256", "ab" * 32)
    with pytest.raises(RuntimeError, match="NMR_BACKUP_ALLOW_PLAINTEXT"):
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=tmp_path / "root",
            icloud_dir=tmp_path / "icloud",
            recipient="",
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
            allow_plaintext=True,
        )
    override = tmp_path / "docker-compose.override.yml"
    override.write_text("services: {}\n", encoding="utf-8")
    from nmr_backup.pipeline import plaintext_is_configured

    assert plaintext_is_configured(environ={}, repo_root=tmp_path)


def test_main_fail_closes_when_the_seal_crashes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import nmr_backup.main as main

    root = tmp_path / "backups"
    root.mkdir()
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/nmr_v2_test")
    monkeypatch.setenv("NMR_BACKUP_ROOT", str(root))
    monkeypatch.setenv("NMR_BACKUP_ONCE", "1")
    monkeypatch.delenv("NMR_BACKUP_RECIPIENT_CERT", raising=False)
    monkeypatch.setenv("NMR_BACKUP_ALLOW_PLAINTEXT", "1")
    monkeypatch.setenv("NMR_BACKUP_PLAINTEXT_OPT_IN", "1")

    def crash(**_kwargs: object) -> None:
        raise AttributeError("module 'fcntl' has no attribute 'F_SEAL_WRITE'")

    monkeypatch.setattr(main, "run_backup", crash)
    with pytest.raises(SystemExit) as caught:
        main.run_loop()
    assert caught.value.code == 1
    status = json.loads((root / "status.json").read_text(encoding="utf-8"))
    assert "failed closed" in status["last_error"]
    assert "F_SEAL_WRITE" in status["last_error"]


def test_mac_runbook_only_starts_the_backup_service() -> None:
    script = (ROOT / "scripts/mac-backup-pin-runbook.sh").read_text(encoding="utf-8")
    for marker in ("1. pin mount", "2. root pin", "3. pin dir absent", "4. lab-user pin", "5. restart", "6. container stat"):
        assert marker in script
    lowered = script.lower()
    assert "down -v" not in lowered
    assert "volume rm" not in lowered
    assert "8792" not in script
    assert "8793" not in script
    assert "8795" not in script
    assert "drop schema" not in lowered
    assert "./scripts/nmr-up.sh up -d --no-deps --build --force-recreate backup" in script
    assert "--dry-run" in script
    assert "--reviewed-head" in script
    assert "sudo rmdir --" in script
    assert "rm -rf" not in script
    assert "sudo mktemp -d" in script
    assert "$(mktemp -d)" not in script
    assert "docker compose stop backup" in script
    stop_at = script.index("docker compose stop backup")
    chown_at = script.index('chown "$(id -un):$(id -gn)"')
    assert stop_at < chown_at
    assert '[[ "$target" == "/Library/Application Support/ParseCI" ]]' in script
    assert "pin content matches" in script


def test_sidecar_checks_the_pin_on_startup_before_a_dump_is_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cert = _throwaway_cert(tmp_path)
    root = tmp_path / "backups"
    root.mkdir()
    saved = os.environ.copy()
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/nmr_v2_test")
    monkeypatch.setenv("NMR_BACKUP_ROOT", str(root))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_CERT", str(cert))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_PIN_PATH", str(tmp_path / "missing-pin"))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_ACK_PATH", str(tmp_path / "missing-ack"))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_ACCEPTED_PATH", str(tmp_path / "missing-accepted"))
    monkeypatch.delenv("NMR_BACKUP_ONCE", raising=False)
    monkeypatch.delenv("NMR_BACKUP_ALLOW_PLAINTEXT", raising=False)
    from nmr_backup import main

    monkeypatch.setattr(main, "should_run", lambda **_kwargs: False)

    def stop(_seconds: int) -> None:
        raise SystemExit(0)

    monkeypatch.setattr(main.time, "sleep", stop)
    try:
        with pytest.raises(SystemExit):
            main.run_loop()
    finally:
        os.environ.clear()
        os.environ.update(saved)
    status = json.loads((root / "status.json").read_text(encoding="utf-8"))
    assert status["pin_reason"] == PIN_MISSING
    _assert_no_dump(root)


def test_plaintext_flag_without_the_opt_in_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_BACKUP_PLAINTEXT_OPT_IN", raising=False)
    with pytest.raises(RuntimeError, match="NMR_BACKUP_ALLOW_PLAINTEXT"):
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=tmp_path / "root",
            icloud_dir=tmp_path / "icloud",
            recipient="",
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
            allow_plaintext=True,
        )
    _assert_no_dump(tmp_path)


def test_image_layout_refuses_plaintext_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nmr_backup.pipeline.__file__", "/app/nmr_backup/pipeline.py")
    from nmr_backup.pipeline import plaintext_is_configured

    assert plaintext_is_configured(environ={}) is True


def test_stranger_compose_omits_the_lab_mounts_and_starts_personal() -> None:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "/Library/Application Support/ParseCI" not in text
    assert "Library/Logs" not in text
    assert "1110a243fdf4706b3f48f1d95db1a4f5529b4d41" not in text
    assert "\n  backup:\n" not in text
    assert "NMR_APP_DB_PASSWORD" in text
    assert "NMR_DEPLOYMENT: ${NMR_DEPLOYMENT:-personal}" in text
    assert "./logs:/var/log/nmr" in text


def test_lab_compose_keeps_the_household_mounts() -> None:
    text = (ROOT / "docker-compose.lab.yml").read_text(encoding="utf-8")
    assert "${NMR_RAG_LOG_DIR:-${HOME}/Library/Logs/nmr}:/var/log/nmr" in text
    assert "${HOME}/.cache/huggingface/hub:/hub:ro" in text
    assert "1110a243fdf4706b3f48f1d95db1a4f5529b4d41" in text
    assert 'NMR_DEPLOYMENT: "personal"' in text
    assert "${NMR_DEPLOYMENT" not in text
    assert '"/Library/Application Support/ParseCI:/run/nmr-backup-pin:ro"' in text
    backend = text.split("\n  backend:\n", 1)[1].split("\n  embedder:", 1)[0]
    assert "/Library/Application Support/ParseCI" not in backend
    assert "NMR_LAB_MARKER_PATH" not in backend
    startup = (ROOT / "scripts/nmr-up.sh").read_text(encoding="utf-8")
    assert startup.index("unset NMR_DEPLOYMENT") < startup.index("exec docker compose")
    assert startup.index("Do not pass -f") < startup.index("security find-generic-password")


@pytest.mark.parametrize(
    ("dotenv_deployment", "shell_deployment"),
    [
        ("customer", "customer"),
        ("", ""),
        ("customer", None),
        (None, ""),
    ],
)
def test_lab_compose_renders_personal_when_dotenv_or_shell_disagrees(
    tmp_path: Path, dotenv_deployment: str | None, shell_deployment: str | None
) -> None:
    """The lab mode is the literal in docker-compose.lab.yml."""
    lines = [
        "POSTGRES_PASSWORD=lab-config-postgres-password-32ch",
        "NMR_APP_DB_PASSWORD=lab-config-app-db-password-32chr",
        "SECRET_KEY=lab-config-secret-key-32-characters",
        "DEFAULT_ADMIN_PASSWORD=lab-config-admin",
    ]
    if dotenv_deployment is not None:
        lines.append(f"NMR_DEPLOYMENT={dotenv_deployment}")
    env_file = tmp_path / "lab.env"
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    env = os.environ.copy()
    env.pop("COMPOSE_FILE", None)
    if shell_deployment is None:
        env.pop("NMR_DEPLOYMENT", None)
    else:
        env["NMR_DEPLOYMENT"] = shell_deployment
    rendered = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "--project-directory",
            str(ROOT),
            "-f",
            "docker-compose.yml",
            "-f",
            "docker-compose.lab.yml",
            "config",
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    backend = rendered.split("\n  backend:\n", 1)[1].split("\n  backup:\n", 1)[0]
    deployment = [
        line.split(":", 1)[1].strip().strip("'\"")
        for line in backend.splitlines()
        if line.strip().startswith("NMR_DEPLOYMENT:")
    ]
    assert deployment == ["personal"]
    assert "target: /run/nmr-owner" in backend
    assert "ParseCI" not in backend
    assert "NMR_LAB_MARKER_PATH" not in backend
    assert 'published: "8010"' in backend or "127.0.0.1:8010" in backend
    backup = rendered.split("\n  backup:\n", 1)[1].split("\n  embedder:\n", 1)[0]
    assert "target: /run/nmr-backup-pin" in backup
    assert "ParseCI" in backup


def test_nmr_up_personal_lab_keeps_a_lan_bind_for_the_stored_admin_check(tmp_path: Path) -> None:
    """nmr-up.sh starts the personal lab and does not clear NMR_BIND_HOST.

    A stored published admin password then hits the same boot refusal as a
    stranger stack that sets NMR_BIND_HOST=0.0.0.0.
    """
    script = (ROOT / "scripts/nmr-up.sh").read_text(encoding="utf-8")
    assert "unset NMR_DEPLOYMENT" in script
    assert "unset NMR_BIND_HOST" not in script
    lab = (ROOT / "docker-compose.lab.yml").read_text(encoding="utf-8")
    assert 'NMR_DEPLOYMENT: "personal"' in lab
    assert "NMR_BIND_HOST" not in lab
    lines = [
        "POSTGRES_PASSWORD=lab-config-postgres-password-32ch",
        "NMR_APP_DB_PASSWORD=lab-config-app-db-password-32chr",
        "SECRET_KEY=lab-config-secret-key-32-characters",
        "DEFAULT_ADMIN_PASSWORD=lab-config-admin",
        "NMR_BIND_HOST=0.0.0.0",
        "NMR_DEPLOYMENT=customer",
    ]
    env_file = tmp_path / "lab.env"
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    env = os.environ.copy()
    env.pop("COMPOSE_FILE", None)
    env["NMR_BIND_HOST"] = "0.0.0.0"
    env["NMR_DEPLOYMENT"] = "customer"
    rendered = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "--project-directory",
            str(ROOT),
            "-f",
            "docker-compose.yml",
            "-f",
            "docker-compose.lab.yml",
            "config",
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    backend = rendered.split("\n  backend:\n", 1)[1].split("\n  backup:\n", 1)[0]
    deployment = [
        line.split(":", 1)[1].strip().strip("'\"")
        for line in backend.splitlines()
        if line.strip().startswith("NMR_DEPLOYMENT:")
    ]
    bind = [
        line.split(":", 1)[1].strip().strip("'\"")
        for line in backend.splitlines()
        if line.strip().startswith("NMR_BIND_HOST:")
    ]
    assert deployment == ["personal"]
    assert bind == ["0.0.0.0"]
    assert "host_ip: 0.0.0.0" in backend
    assert 'published: "8010"' in backend


def test_nmr_up_refuses_a_file_flag(tmp_path: Path) -> None:
    """-f would drop docker-compose.lab.yml. Refuse before Keychain."""
    del tmp_path
    script = ROOT / "scripts/nmr-up.sh"
    for args in (
        ["-f", "docker-compose.yml"],
        ["-fdocker-compose.yml"],
        ["--file", "docker-compose.yml"],
        ["--file=docker-compose.yml"],
        ["up", "-f", "docker-compose.yml"],
    ):
        result = subprocess.run(
            [str(script), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0
        assert "docker-compose.lab.yml" in result.stderr


def test_backend_service_does_not_mount_parsec_or_the_recipient() -> None:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    backend = text.split("\n  backend:\n", 1)[1].split("\n  embedder:", 1)[0]
    assert "nmr-backup-pin" not in backend
    assert "nmr-backup-recipient" not in backend
    assert "/Library/Application Support/ParseCI" not in backend


def test_backup_healthcheck_fails_when_the_pin_state_says_so() -> None:
    text = (ROOT / "docker-compose.lab.yml").read_text(encoding="utf-8")
    backup = text.split("\n  backup:\n", 1)[1].split("\n  mcp-server:", 1)[0]
    assert "healthcheck:" in backup
    assert "pin-state.json" in backup


def test_repeated_pin_failures_stay_unhealthy_and_do_not_seal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin failure must not exit. Docker's restart policy would loop with empty logs.

    The process stays up, logs the reason, and leaves pin-state for the healthcheck.
    It still must not dump.
    """
    from nmr_backup.pin_state import note_pin_failure

    root = tmp_path / "backups"
    root.mkdir()
    assert note_pin_failure(root, "pin_missing") == 1
    assert note_pin_failure(root, "pin_missing") == 2
    assert note_pin_failure(root, "pin_missing") == 3
    cert = _throwaway_cert(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/nmr_v2_test")
    monkeypatch.setenv("NMR_BACKUP_ROOT", str(root))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_CERT", str(cert))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_PIN_PATH", str(tmp_path / "missing-pin"))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_ACK_PATH", str(tmp_path / "missing-ack"))
    monkeypatch.setenv("NMR_BACKUP_RECIPIENT_ACCEPTED_PATH", str(tmp_path / "missing-accepted"))
    monkeypatch.delenv("NMR_BACKUP_ONCE", raising=False)
    monkeypatch.delenv("NMR_BACKUP_HOST_PIN_SHA256", raising=False)
    from nmr_backup import main

    def refuse_dump(**_kwargs: object) -> None:
        raise AssertionError("pin failure must not dump")

    monkeypatch.setattr(main, "run_backup", refuse_dump)
    monkeypatch.setattr(main, "should_run", lambda **_kwargs: True)

    def stop(_seconds: int) -> None:
        raise SystemExit(0)

    monkeypatch.setattr(main.time, "sleep", stop)
    saved = os.environ.copy()
    try:
        with pytest.raises(SystemExit) as raised:
            main.run_loop()
    finally:
        os.environ.clear()
        os.environ.update(saved)
    assert raised.value.code == 0
    error = capsys.readouterr().err
    assert "backup pin check failed: pin_missing" in error
    status = json.loads((root / "status.json").read_text(encoding="utf-8"))
    assert status["pin_reason"] == PIN_MISSING
    assert status["stale"] is True
    state = json.loads((root / "pin-state.json").read_text(encoding="utf-8"))
    assert state["pin_reason"] == PIN_MISSING
    assert state["consecutive_failures"] >= 4
    _assert_no_dump(root)


def _container_user(_path: Path) -> int:
    return 1000


def _mountinfo(directory: Path, fstype: str, *, read_only: bool) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    options = "ro,relatime" if read_only else "rw,relatime"
    return f"36 35 98:0 / {directory.resolve()} {options} - {fstype} host rw\n"


def _authorize_mounted(
    pin: Path,
    *,
    cert_fingerprint: str = CERT_FP,
    fstype: str = "virtiofs",
    read_only: bool = True,
    uid_of=_container_user,
    attestation: str | None = CERT_FP,
    previous: str | None = None,
) -> None:
    mounts = _mountinfo(pin.parent, fstype, read_only=read_only)
    environ = {} if attestation is None else {HOST_PIN_ATTESTATION_ENV: attestation}
    accepted = pin.parent / "backup-recipient.accepted"
    if previous is None and accepted.is_file():
        previous = rotation_baseline(pin.parent, accepted, uid_of=uid_of, mounts_text=mounts)
    authorize_recipient(
        cert_fingerprint,
        pin_path=pin,
        ack_path=pin.parent / "backup-recipient.ack",
        previous_fingerprint=previous if previous is not None else cert_fingerprint,
        uid_of=uid_of,
        mounts_text=mounts,
        environ=environ,
    )


def test_mount_coverage_prefers_the_longest_read_only_virtiofs_prefix(tmp_path: Path) -> None:
    pin_dir = tmp_path / "ParseCI"
    pin_dir.mkdir()
    mounts = (
        f"1 0 0:1 / {tmp_path.resolve()} rw - ext4 /dev/sda1 rw\n"
        f"2 1 0:2 / {pin_dir.resolve()} ro,relatime - virtiofs host rw\n"
    )
    pin = pin_dir / "backup-recipient.sha256"
    assert mount_coverage(pin, mounts) == ("virtiofs", True)


@pytest.mark.parametrize(
    "fstype",
    ["virtiofs", "fuse.virtiofs", "osxfs", "fuse.osxfs", "grpcfuse", "fuse.grpcfuse", "fakeowner", "fuse.fakeowner"],
)
def test_unreliable_read_only_mounts_do_not_require_root_ownership(tmp_path: Path, fstype: str) -> None:
    pin_dir = tmp_path / "ParseCI"
    pin = pin_dir / "backup-recipient.sha256"
    assert ownership_required(pin, _mountinfo(pin_dir, fstype, read_only=True)) is False


def test_linux_bind_mount_still_requires_root_ownership(tmp_path: Path) -> None:
    pin_dir = tmp_path / "ParseCI"
    pin = pin_dir / "backup-recipient.sha256"
    assert ownership_required(pin, _mountinfo(pin_dir, "ext4", read_only=True)) is True


def test_writable_virtiofs_mount_is_refused(tmp_path: Path) -> None:
    pin_dir = tmp_path / "ParseCI"
    pin = pin_dir / "backup-recipient.sha256"
    with pytest.raises(PinError) as raised:
        ownership_required(pin, _mountinfo(pin_dir, "virtiofs", read_only=False))
    assert raised.value.reason == PIN_WRITABLE


def test_virtiofs_accepts_container_uid_when_the_host_attestation_matches(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    _write_pin(pin.parent / "backup-recipient.accepted", CERT_FP)
    _authorize_mounted(pin)


def test_virtiofs_tampered_cert_still_mismatches(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    _write_pin(pin.parent / "backup-recipient.accepted", CERT_FP)
    with pytest.raises(PinError) as raised:
        _authorize_mounted(pin, cert_fingerprint=OTHER_FP, attestation=CERT_FP)
    assert raised.value.reason == PIN_MISMATCH
    with pytest.raises(PinError) as attacker_env:
        _authorize_mounted(pin, cert_fingerprint=OTHER_FP, attestation=OTHER_FP)
    assert attacker_env.value.reason == PIN_MISMATCH


def test_virtiofs_without_a_host_attestation_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    with pytest.raises(PinError) as raised:
        _authorize_mounted(pin, attestation=None, previous=CERT_FP)
    assert raised.value.reason == PIN_ATTESTATION


def test_virtiofs_attestation_that_disagrees_with_the_pin_refuses(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    with pytest.raises(PinError) as raised:
        _authorize_mounted(pin, attestation=OTHER_FP, previous=CERT_FP)
    assert raised.value.reason == PIN_ATTESTATION


def test_strict_mount_ignores_a_matching_host_attestation(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP)
    with pytest.raises(PinError) as raised:
        _authorize_mounted(pin, fstype="ext4", uid_of=_container_user)
    assert raised.value.reason == PIN_OWNERSHIP


def test_virtiofs_still_refuses_a_writable_pin_and_a_symlink(tmp_path: Path) -> None:
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", CERT_FP, mode=0o666)
    with pytest.raises(PinError) as writable:
        _authorize_mounted(pin, previous=CERT_FP)
    assert writable.value.reason == PIN_WRITABLE
    directory = tmp_path / "linked"
    directory.mkdir()
    directory.chmod(0o755)
    real = directory / "real.sha256"
    real.write_text(CERT_FP + "\n", encoding="utf-8")
    real.chmod(0o644)
    link = directory / "backup-recipient.sha256"
    link.symlink_to(real)
    with pytest.raises(PinError) as linked:
        _authorize_mounted(link, previous=CERT_FP)
    assert linked.value.reason == PIN_SYMLINK


def test_run_backup_on_virtiofs_refuses_a_tampered_cert_and_writes_no_dump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("nmr_backup.pin.ownership_required", lambda *_args, **_kwargs: False)
    monkeypatch.setattr("nmr_backup.pin.owner_uid", _container_user)
    cert = _throwaway_cert(tmp_path)
    real = load_recipient(cert).sha256
    pin = _write_pin(tmp_path / "ParseCI" / "backup-recipient.sha256", OTHER_FP)
    _write_pin(pin.parent / "backup-recipient.accepted", OTHER_FP)
    monkeypatch.setenv(HOST_PIN_ATTESTATION_ENV, real)
    root = tmp_path / "backups"
    with pytest.raises(PinError) as raised:
        run_backup(
            database_url="postgresql://u:p@127.0.0.1:1/never_contacted",
            backup_root=root,
            icloud_dir=tmp_path / "icloud",
            recipient="",
            now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
            recipient_cert=cert,
            recipient_pin_path=pin,
            recipient_ack_path=pin.parent / "backup-recipient.ack",
            recipient_accepted_path=pin.parent / "backup-recipient.accepted",
        )
    assert raised.value.reason == PIN_MISMATCH
    status = json.loads((root / "status.json").read_text(encoding="utf-8"))
    assert status["pin_reason"] == PIN_MISMATCH
    assert status["stale"] is True
    _assert_no_dump(root)


def test_host_pin_dir_refuses_a_user_owned_accepted_record(tmp_path: Path) -> None:
    cert = _throwaway_cert(tmp_path)
    fingerprint = load_recipient(cert).sha256
    pin_dir = tmp_path / "ParseCI"
    pin = _write_pin(pin_dir / "backup-recipient.sha256", fingerprint)
    accepted = _write_pin(pin_dir / "backup-recipient.accepted", fingerprint)

    def uid_of(path: Path) -> int:
        if path == accepted:
            return 1000
        return 0

    with pytest.raises(PinError) as raised:
        verify_host_pin_dir(cert, pin_dir, uid_of=uid_of)
    assert raised.value.reason == PIN_OWNERSHIP
    assert verify_host_pin(cert, pin, uid_of=uid_of) == fingerprint


def test_host_pin_records_the_fingerprint_on_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from nmr_backup.host_pin import main

    fingerprint = "ab" * 32
    monkeypatch.setattr("nmr_backup.host_pin.verify_host_pin_dir", lambda *_args, **_kwargs: fingerprint)
    main(["--root", str(tmp_path)])
    assert capsys.readouterr().out.strip() == fingerprint


def test_nmr_up_records_the_host_attestation_before_compose() -> None:
    startup = (ROOT / "scripts/nmr-up.sh").read_text(encoding="utf-8")
    record = 'NMR_BACKUP_HOST_PIN_SHA256="$(python3 -m nmr_backup.host_pin --root "$(pwd)")"'
    assert record in startup
    assert startup.index(record) < startup.index("exec docker compose")
    assert "export NMR_BACKUP_HOST_PIN_SHA256" in startup


def test_lab_compose_passes_the_host_attestation_and_logs_health() -> None:
    text = (ROOT / "docker-compose.lab.yml").read_text(encoding="utf-8")
    assert "NMR_BACKUP_HOST_PIN_SHA256: ${NMR_BACKUP_HOST_PIN_SHA256:-}" in text
    assert "backup unhealthy" in text
    assert "user:" not in text.split("\n  backup:\n", 1)[1]


def test_ops_doc_explains_virtiofs_attestation_and_removing_a_root_override() -> None:
    doc = (ROOT / "docs/ops/database-and-backups.md").read_text(encoding="utf-8")
    assert "NMR_BACKUP_HOST_PIN_SHA256" in doc
    assert "uid 1000" in doc
    assert 'user: "0:0"' in doc


def _nmr_up_stub_bin(tmp_path: Path, *, git_available: bool = True) -> Path:
    """Stand in for Keychain, the host pin check, and docker compose."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    real_python = shutil.which("python3")
    assert real_python is not None
    (bindir / "security").write_text(
        "#!/usr/bin/env bash\nprintf '%s' 'stub-secret'\n",
        encoding="utf-8",
    )
    (bindir / "python3").write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "-m" && "${2:-}" == "nmr_backup.host_pin" ]]; then\n'
        f"  printf '%s\\n' '{'ab' * 32}'\n"
        "  exit 0\n"
        "fi\n"
        f'exec "{real_python}" "$@"\n',
        encoding="utf-8",
    )
    (bindir / "docker").write_text(
        "#!/usr/bin/env bash\n"
        'printf "NMR_GIT_SHA=%s\\n" "${NMR_GIT_SHA-}"\n'
        'printf "NMR_GIT_COMMITTED_AT=%s\\n" "${NMR_GIT_COMMITTED_AT-}"\n'
        'printf "NMR_GIT_SHA_SET=%s\\n" "${NMR_GIT_SHA+set}"\n'
        'printf "NMR_GIT_COMMITTED_AT_SET=%s\\n" "${NMR_GIT_COMMITTED_AT+set}"\n',
        encoding="utf-8",
    )
    if not git_available:
        (bindir / "git").write_text(
            "#!/usr/bin/env bash\nexit 127\n",
            encoding="utf-8",
        )
        (bindir / "git").chmod(0o755)
    for name in ("security", "python3", "docker"):
        (bindir / name).chmod(0o755)
    return bindir


def _run_nmr_up(
    tmp_path: Path,
    extra_env: dict[str, str] | None = None,
    *,
    git_available: bool = True,
) -> subprocess.CompletedProcess[str]:
    bindir = _nmr_up_stub_bin(tmp_path, git_available=git_available)
    env = os.environ.copy()
    env["PATH"] = f"{bindir}{os.pathsep}{env.get('PATH', '')}"
    env.pop("NMR_GIT_SHA", None)
    env.pop("NMR_GIT_COMMITTED_AT", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [str(ROOT / "scripts/nmr-up.sh"), "config"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def test_nmr_up_exports_git_sha_and_committed_at_when_unset(tmp_path: Path) -> None:
    expected_sha = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
    ).strip()
    expected_when = subprocess.check_output(
        ["git", "show", "-s", "--format=%cI", "HEAD"], cwd=ROOT, text=True
    ).strip()
    result = _run_nmr_up(tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"NMR_GIT_SHA={expected_sha}" in result.stdout
    assert f"NMR_GIT_COMMITTED_AT={expected_when}" in result.stdout
    assert "NMR_GIT_SHA_SET=set" in result.stdout
    assert "NMR_GIT_COMMITTED_AT_SET=set" in result.stdout


def test_nmr_up_keeps_caller_provided_git_env(tmp_path: Path) -> None:
    result = _run_nmr_up(
        tmp_path,
        extra_env={
            "NMR_GIT_SHA": "cafebabe",
            "NMR_GIT_COMMITTED_AT": "2020-01-02T03:04:05+00:00",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "NMR_GIT_SHA=cafebabe" in result.stdout
    assert "NMR_GIT_COMMITTED_AT=2020-01-02T03:04:05+00:00" in result.stdout


def test_nmr_up_fills_empty_git_env_from_git(tmp_path: Path) -> None:
    expected_sha = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
    ).strip()
    expected_when = subprocess.check_output(
        ["git", "show", "-s", "--format=%cI", "HEAD"], cwd=ROOT, text=True
    ).strip()
    result = _run_nmr_up(
        tmp_path,
        extra_env={"NMR_GIT_SHA": "", "NMR_GIT_COMMITTED_AT": ""},
    )
    assert result.returncode == 0, result.stderr
    assert f"NMR_GIT_SHA={expected_sha}" in result.stdout
    assert f"NMR_GIT_COMMITTED_AT={expected_when}" in result.stdout


def test_nmr_up_exports_empty_git_env_when_git_is_unavailable(tmp_path: Path) -> None:
    result = _run_nmr_up(tmp_path, git_available=False)
    assert result.returncode == 0, result.stderr
    assert "NMR_GIT_SHA=\n" in result.stdout
    assert "NMR_GIT_COMMITTED_AT=\n" in result.stdout
    assert "NMR_GIT_SHA_SET=set" in result.stdout
    assert "NMR_GIT_COMMITTED_AT_SET=set" in result.stdout
