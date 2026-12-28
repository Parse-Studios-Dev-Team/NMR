"""First-run bootstrap script: one command, no .git required, never overwrite .env."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "setup.sh"


def _write_stub(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _fake_bin(tmp_path: Path) -> Path:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "docker.log"
    _write_stub(
        bindir / "docker",
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        'if [ "$1" = "info" ]; then exit 0; fi\n'
        'if [ "$1" = "compose" ]; then\n'
        '  if [ "$2" = "version" ]; then echo "Docker Compose version v2.29.0"; exit 0; fi\n'
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
    )
    _write_stub(
        bindir / "curl",
        "#!/bin/sh\n"
        'for arg in "$@"; do\n'
        '  case "$arg" in\n'
        "    *health*) echo 200; exit 0 ;;\n"
        "  esac\n"
        "done\n"
        "echo 200\n"
        "exit 0\n",
    )
    return bindir


def _tree_without_git(tmp_path: Path) -> Path:
    tree = tmp_path / "NMR"
    tree.mkdir()
    (tree / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (tree / "INSTALL.md").write_text("install\n", encoding="utf-8")
    scripts = tree / "scripts"
    scripts.mkdir()
    target = scripts / "setup.sh"
    target.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    target.chmod(target.stat().st_mode | stat.S_IEXEC)
    return tree


def _run(tree: Path, bindir: Path, args: list[str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PATH"] = f"{bindir}:{env.get('PATH', '')}"
    env["NMR_SETUP_HEALTH_TIMEOUT"] = "2"
    return subprocess.run(
        ["bash", str(tree / "scripts" / "setup.sh"), *(args or [])],
        cwd=tree,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_setup_script_is_bash32_safe_and_documents_demo_flags() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash")
    assert "declare -A" not in text
    assert "mapfile" not in text
    assert "${" + "var^^" not in text
    assert "--demo" in text
    assert "--demo-profile" in text
    assert ".git" in text


def test_setup_writes_env_without_git_and_does_not_print_secrets(tmp_path: Path) -> None:
    tree = _tree_without_git(tmp_path)
    bindir = _fake_bin(tmp_path)
    result = _run(tree, bindir)
    assert result.returncode == 0, result.stdout + result.stderr
    env_path = tree / ".env"
    assert env_path.is_file()
    body = env_path.read_text(encoding="utf-8")
    assert "SECRET_KEY=" in body
    assert "POSTGRES_PASSWORD=" in body
    assert "DEFAULT_ADMIN_PASSWORD=" in body
    assert "APP_TIMEZONE=" in body
    combined = result.stdout + result.stderr
    for line in body.splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        if key in {"SECRET_KEY", "POSTGRES_PASSWORD", "DEFAULT_ADMIN_PASSWORD", "NMR_AGENT_SECRET"}:
            assert value
            assert value not in combined
    mode = stat.S_IMODE(env_path.stat().st_mode)
    assert mode == 0o600
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "compose" in docker_log
    assert "up" in docker_log


def test_setup_does_not_overwrite_existing_env(tmp_path: Path) -> None:
    tree = _tree_without_git(tmp_path)
    original = "SECRET_KEY=keep-this-secret-value-do-not-replace\n"
    (tree / ".env").write_text(original, encoding="utf-8")
    bindir = _fake_bin(tmp_path)
    result = _run(tree, bindir)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tree / ".env").read_text(encoding="utf-8") == original
    assert "keep-this-secret-value-do-not-replace" not in (result.stdout + result.stderr)


def test_setup_demo_profile_invokes_seed(tmp_path: Path) -> None:
    tree = _tree_without_git(tmp_path)
    bindir = _fake_bin(tmp_path)
    result = _run(tree, bindir, ["--demo-profile", "paycheck-to-paycheck"])
    assert result.returncode == 0, result.stdout + result.stderr
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "demo_seed" in docker_log
    assert "paycheck-to-paycheck" in docker_log
