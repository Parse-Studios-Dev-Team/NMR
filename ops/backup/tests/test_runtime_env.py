"""AD-52: .env must not be able to execute code in the backup sidecar."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from nmr_backup.runtime_env import subprocess_env

ROOT = Path(__file__).resolve().parents[3]
ENTRYPOINT = ROOT / "ops" / "backup" / "entrypoint.sh"
COMPOSE = ROOT / "docker-compose.lab.yml"

BACKUP_ENV_ALLOWLIST = (
    "DATABASE_URL",
    "NMR_BACKUP_ROOT",
    "NMR_BACKUP_ICLOUD_DIR",
    "NMR_BACKUP_AGE_RECIPIENT",
    "NMR_BACKUP_RECIPIENT_CERT",
    "NMR_BACKUP_MLKEM_PUB",
    "NMR_BACKUP_RECIPIENT_SHA256",
    "NMR_BACKUP_RECIPIENT_PIN_PATH",
    "NMR_BACKUP_RECIPIENT_ACK_PATH",
    "NMR_BACKUP_RECIPIENT_ACCEPTED_PATH",
    "NMR_BACKUP_HOST_PIN_SHA256",
    "NMR_BACKUP_ICLOUD_COPY",
    "NMR_BACKUP_PRUNE_LEGACY_PLAINTEXT",
    "NMR_BACKUP_INTERVAL_HOURS",
    "NMR_BACKUP_STALE_HOURS",
    "PATH",
    "TMPDIR",
)


def _backup_block() -> str:
    text = COMPOSE.read_text(encoding="utf-8")
    start = text.index("\n  backup:\n")
    rest = text[start:]
    marker = "\n  mcp-server:"
    if marker in rest:
        return rest[: rest.index(marker)]
    return rest


def _backup_env_keys() -> list[str]:
    keys: list[str] = []
    in_env = False
    for line in _backup_block().splitlines():
        if line.startswith("    environment:"):
            in_env = True
            continue
        if not in_env:
            continue
        if line.startswith("    ") and not line.startswith("      "):
            break
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        keys.append(stripped.split(":", 1)[0])
    return keys


def test_backup_service_has_no_env_file_and_only_the_allowlist() -> None:
    block = _backup_block()
    assert "env_file" not in block
    for forbidden in (
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "LD_AUDIT",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "DYLD_",
        "OPENSSL_",
    ):
        assert forbidden not in block
    assert tuple(_backup_env_keys()) == BACKUP_ENV_ALLOWLIST


def test_subprocess_env_drops_interpreter_and_linker_overrides() -> None:
    cleaned = subprocess_env(
        {
            "PATH": "/tmp/evil",
            "PYTHONPATH": "/tmp/evil",
            "PYTHONHOME": "/tmp/evil",
            "PYTHONSTARTUP": "/tmp/evil.py",
            "PYTHONUNBUFFERED": "1",
            "LD_AUDIT": "/tmp/audit.so",
            "LD_PRELOAD": "/tmp/preload.so",
            "DYLD_INSERT_LIBRARIES": "/tmp/lib.dylib",
            "DYLD_LIBRARY_PATH": "/tmp/dyld",
            "OPENSSL_CONF": "/tmp/openssl.cnf",
            "DATABASE_URL": "postgresql://example",
        }
    )
    assert cleaned["PATH"].startswith("/usr/local/sbin:")
    assert cleaned["DATABASE_URL"] == "postgresql://example"
    assert cleaned["PYTHONUNBUFFERED"] == "1"
    for key in (
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "LD_AUDIT",
        "LD_PRELOAD",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "OPENSSL_CONF",
    ):
        assert key not in cleaned


def _entrypoint_env(**extra: str) -> dict[str, str]:
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/tmp",
    }
    env.update(extra)
    return env


def test_entrypoint_runs_python_isolated() -> None:
    python = "python3" if subprocess.run(["python3", "-V"], check=False, capture_output=True).returncode == 0 else "python"
    completed = subprocess.run(
        ["sh", str(ENTRYPOINT), python, "-c", "import sys; print(sys.flags.isolated)"],
        check=False,
        capture_output=True,
        text=True,
        env=_entrypoint_env(),
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "1"


@pytest.mark.parametrize("name", ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "LD_AUDIT", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES"])
def test_entrypoint_refuses_code_execution_variables(tmp_path: Path, name: str) -> None:
    completed = subprocess.run(
        ["sh", str(ENTRYPOINT), "python3", "-c", "print('ran')"],
        check=False,
        capture_output=True,
        text=True,
        env=_entrypoint_env(**{name: str(tmp_path / "evil")}),
    )
    assert completed.returncode != 0
    assert "ran" not in completed.stdout
