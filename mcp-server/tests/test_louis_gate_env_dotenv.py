"""Louis launcher reads NMR_PRIVACY_GATE and NMR_HOUSEHOLD_ACCOUNT_IDS from repo .env."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"


def _louis_gate_exports(
    tmp_path: Path,
    *,
    dotenv: str | None = None,
    louis_env: str,
    caller_env: dict[str, str] | None = None,
) -> dict[str, str | None]:
    """Source _louis-gate-env in bash; return gate and household exports only."""
    repo = tmp_path / "repo"
    mcp = repo / "mcp-server"
    (mcp / "bin").mkdir(parents=True)
    pipeline = tmp_path / "pipeline" / "pipeline" / "privacy"
    pipeline.mkdir(parents=True)
    (pipeline / "egress.py").write_text("# stub\n", encoding="utf-8")

    for name in ("_louis-gate-env", "_privacy-gate-env", "_read-repo-dotenv-keys"):
        src = BIN / name
        if src.is_file():
            (mcp / "bin" / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    langfuse_stub = ':\n'
    (mcp / "bin" / "_load-nmrv2-langfuse").write_text(langfuse_stub, encoding="utf-8")

    (repo / ".env.louis").write_text(louis_env, encoding="utf-8")
    if dotenv is not None:
        (repo / ".env").write_text(dotenv, encoding="utf-8")

    privacy_root = tmp_path / "privacy"
    privacy_root.mkdir()
    vault_key = privacy_root / "louis.key"
    vault_key.write_bytes(b"x" * 32)
    vault_key.chmod(vault_key.stat().st_mode | stat.S_IEXEC)

    venv_bin = mcp / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    python = venv_bin / "python"
    python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    python.chmod(python.stat().st_mode | stat.S_IEXEC)

    env = os.environ.copy()
    env["HOME"] = str(tmp_path)
    env["PARSE_PIPELINE_ROOT"] = str(tmp_path / "pipeline")
    env["PARSE_PRIVACY_ROOT"] = str(privacy_root)
    env["PARSE_VAULT_KEY_FILE"] = str(vault_key)
    if caller_env:
        env.update(caller_env)

    probe = """
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source bin/_louis-gate-env
printf 'NMR_PRIVACY_GATE=%s\\n' "${NMR_PRIVACY_GATE:-}"
if [[ -n "${NMR_HOUSEHOLD_ACCOUNT_IDS+x}" ]]; then
  printf 'NMR_HOUSEHOLD_ACCOUNT_IDS=%s\\n' "$NMR_HOUSEHOLD_ACCOUNT_IDS"
else
  printf 'NMR_HOUSEHOLD_ACCOUNT_IDS=\\n'
fi
printf 'NMR_SESSION_AUDIENCE=%s\\n' "${NMR_SESSION_AUDIENCE:-}"
"""
    probe_path = mcp / "bin" / "_probe-louis-gate-env"
    probe_path.write_text(probe, encoding="utf-8")

    result = subprocess.run(
        ["bash", str(probe_path)],
        cwd=mcp,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr + result.stdout

    out: dict[str, str | None] = {}
    for line in result.stdout.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key] = value if value != "" else None
    return out


_LOUIS_MIN = "NMR_AGENT_USER_SECRET=test-secret\n"


def test_louis_gate_defaults_when_dotenv_omits_privacy_keys(tmp_path: Path) -> None:
    exports = _louis_gate_exports(tmp_path, louis_env=_LOUIS_MIN, dotenv="NMR_AGENT_SECRET=ignored\n")
    assert exports["NMR_PRIVACY_GATE"] == "on"
    assert exports["NMR_HOUSEHOLD_ACCOUNT_IDS"] is None
    assert exports["NMR_SESSION_AUDIENCE"] == "outside"


def test_louis_gate_reads_partial_and_household_from_dotenv(tmp_path: Path) -> None:
    dotenv = "\n".join(
        [
            "NMR_PRIVACY_GATE=partial",
            "NMR_HOUSEHOLD_ACCOUNT_IDS=11,12",
            "NMR_AGENT_SECRET=must-not-leak",
        ]
    )
    exports = _louis_gate_exports(tmp_path, louis_env=_LOUIS_MIN, dotenv=dotenv)
    assert exports["NMR_PRIVACY_GATE"] == "partial"
    assert exports["NMR_HOUSEHOLD_ACCOUNT_IDS"] == "11,12"


def test_louis_gate_caller_env_overrides_dotenv(tmp_path: Path) -> None:
    dotenv = "NMR_PRIVACY_GATE=partial\nNMR_HOUSEHOLD_ACCOUNT_IDS=11,12\n"
    exports = _louis_gate_exports(
        tmp_path,
        louis_env=_LOUIS_MIN,
        dotenv=dotenv,
        caller_env={"NMR_PRIVACY_GATE": "on"},
    )
    assert exports["NMR_PRIVACY_GATE"] == "on"
    assert exports["NMR_HOUSEHOLD_ACCOUNT_IDS"] == "11,12"


def test_coordinator_launcher_still_forces_full_gate() -> None:
    text = (BIN / "run-stdio-coordinator").read_text(encoding="utf-8")
    assert "unset NMR_PRIVACY_GATE" in text or 'export NMR_PRIVACY_GATE=on' in text
    privacy = (BIN / "_privacy-gate-env").read_text(encoding="utf-8")
    assert "NMR_PRIVACY_GATE:-on" in privacy
    louis = (BIN / "_louis-gate-env").read_text(encoding="utf-8")
    assert "_read-repo-dotenv-keys" in louis


_BASH32_GUARD_SCRIPTS = (
    "_louis-gate-env",
    "_read-repo-dotenv-keys",
    "_privacy-gate-env",
    "run-stdio-louis",
    "run-stdio-coordinator",
)

_BASH32_FORBIDDEN = (
    (re.compile(r"\[\[\s+-v\s+"), "[[ -v ... ]] (Bash 4.2+)"),
    (re.compile(r"\$\{[^}]*,,[^}]*\}"), "${var,,} lowercase (Bash 4.0+)"),
    (re.compile(r"\$\{[^}]*\^\^[^}]*\}"), "${var^^} uppercase (Bash 4.0+)"),
    (re.compile(r"\$\{[^}:]+:\s+-"), "${var: -…} negative offset (Bash 4.2+)"),
)


def test_launcher_shell_scripts_avoid_bash4_syntax() -> None:
    """MCP launchers must run under macOS /bin/bash 3.2.57."""
    violations: list[str] = []
    for name in _BASH32_GUARD_SCRIPTS:
        path = BIN / name
        assert path.is_file(), f"missing launcher script: {name}"
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if line.lstrip().startswith("#"):
                continue
            for pattern, label in _BASH32_FORBIDDEN:
                if pattern.search(line):
                    violations.append(f"{name}:{lineno}: {label}: {line.strip()!r}")
    assert not violations, "Bash 4+ syntax in launcher scripts:\n" + "\n".join(violations)


def test_launcher_shell_scripts_pass_bash_n() -> None:
    """Syntax-check launcher shell scripts with bash -n."""
    for name in _BASH32_GUARD_SCRIPTS:
        path = BIN / name
        result = subprocess.run(
            ["bash", "-n", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"bash -n {name} failed:\n{result.stderr}"