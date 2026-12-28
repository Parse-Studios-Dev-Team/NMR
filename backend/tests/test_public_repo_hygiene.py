"""Public tree hygiene: no env templates, junk, or private Linear URLs."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_ENV_EXAMPLE = "".join((".env", ".example"))

_REQUIRED_GITIGNORE = (
    ".env",
    ".env.*",
    "*.log",
    ".DS_Store",
    "*.swp",
    "*.swo",
    "*.bak",
    "*.pem",
    "*.key",
)

_JUNK_NAMES = {".DS_Store", "Thumbs.db"}
_JUNK_SUFFIXES = (".swp", ".swo", ".bak", ".log")


def _tracked_files() -> list[str]:
    output = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True)
    return [line for line in output.splitlines() if line]


def test_env_example_is_not_tracked_or_referenced() -> None:
    tracked = _tracked_files()
    assert _ENV_EXAMPLE not in tracked
    assert not (ROOT / _ENV_EXAMPLE).exists()
    assert not any(Path(path).name.startswith(".env") for path in tracked)
    hits: list[str] = []
    for path in tracked:
        file_path = ROOT / path
        if not file_path.is_file():
            continue
        try:
            text = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if _ENV_EXAMPLE in text:
            hits.append(path)
    assert hits == []


def test_gitignore_blocks_env_logs_and_editor_junk() -> None:
    lines = [
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    for pattern in _REQUIRED_GITIGNORE:
        assert pattern in lines
    assert ("!" + _ENV_EXAMPLE) not in lines
    assert not any(line.startswith("!") and "env" in line for line in lines)


def test_tracked_tree_has_no_editor_or_backup_junk() -> None:
    tracked = _tracked_files()
    junk = [
        path
        for path in tracked
        if Path(path).name in _JUNK_NAMES or path.endswith(_JUNK_SUFFIXES)
    ]
    assert junk == []


def test_install_docs_write_env_with_generated_secrets() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    assert ("cp " + _ENV_EXAMPLE + " .env") not in readme
    assert ("cp " + _ENV_EXAMPLE + " .env") not in install
    assert "INSTALL.md" in readme
    assert 'Path(".env")' in install
    assert "secrets.token_urlsafe" in install
    assert "Wrote fresh secrets into .env" in install
    assert "POSTGRES_PASSWORD" in install
    assert "SECRET_KEY" in install
    assert "NMR_HANDLE_KEYS" in install


def test_windows_powershell_env_snippet_writes_utf8_without_bom() -> None:
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    agents = (ROOT / "scripts" / "public-agents.md").read_text(encoding="utf-8")
    lab_agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for text in (install, agents, lab_agents):
        lowered = text.casefold()
        assert "powershell" in lowered
        assert "utf-8" in lowered or "utf8" in lowered
        assert "bom" in lowered
    snippet_start = install.index("```powershell")
    snippet = install[snippet_start : install.index("```", snippet_start + 3)]
    assert "UTF8Encoding" in snippet
    assert "$false" in snippet
    assert "WriteAllText" in snippet or "WriteAllLines" in snippet
    assert "Out-File" not in snippet
    assert "Set-Content" not in snippet
    assert " > " not in snippet
    assert "cp " not in snippet
    assert "export " not in snippet
    assert "sed " not in snippet
    assert "openssl" not in snippet.casefold()
    agents_start = agents.casefold().index("powershell")
    assert "INSTALL.md" in agents[max(0, agents_start - 200) : agents_start + 240]


def test_public_design_notes_omit_private_linear_urls() -> None:
    signin = (ROOT / "design" / "signin" / "README.md").read_text(encoding="utf-8")
    linked = (ROOT / "docs" / "design" / "nmr-515-linked-transfer-delete.md").read_text(
        encoding="utf-8"
    )
    assert "linear.app" not in signin
    assert "linear.app" not in linked
    assert "NMR-290" in signin
    assert "NMR-515" in linked


_LAB_ONLY_PUBLIC_EXCLUDES = (
    "mcp-server/bin/_louis-gate-env",
    "mcp-server/bin/run-stdio-louis",
    "mcp-server/bin/run-stdio-louis-masked",
    "mcp-server/bin/seed-louis-vault",
    "mcp-server/bin/run-stdio-coordinator",
    "docker-compose.lab.yml",
    "scripts/mac-backup-pin-runbook.sh",
)

_USER_FACING_PUBLIC_DOCS = (
    "mcp-server/README.md",
    "docs/langfuse-mcp-observability.md",
    "docs/ops/database-and-backups.md",
    "docs/design/nmr-515-linked-transfer-delete.md",
)


def test_lab_mcp_launchers_and_pin_runbook_stay_in_the_private_tree() -> None:
    for rel in _LAB_ONLY_PUBLIC_EXCLUDES:
        assert (ROOT / rel).is_file(), rel


def test_public_export_excludes_lab_mcp_launchers_and_pin_runbook() -> None:
    exclude = (ROOT / "scripts" / "public-export.exclude").read_text(encoding="utf-8")
    listed = {
        line.strip()
        for line in exclude.splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    missing = [path for path in _LAB_ONLY_PUBLIC_EXCLUDES if path not in listed]
    assert missing == []


def test_user_facing_docs_omit_lab_bot_and_ci_names() -> None:
    hits: list[str] = []
    for rel in _USER_FACING_PUBLIC_DOCS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        lowered = text.casefold()
        if "louis" in lowered or "parseci" in lowered:
            hits.append(rel)
    assert hits == []


def test_public_agents_guide_is_short_and_omits_private_lab_names() -> None:
    text = (ROOT / "scripts" / "public-agents.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert 30 <= len(lines) <= 48
    lowered = text.casefold()
    assert "louis" not in lowered
    assert "parseci" not in lowered
    assert "parse" not in lowered
    assert "linear.app" not in lowered
    assert "install, verify, and optionally attach" in lowered
    assert "docker compose version" in text
    assert "3010" in text and "8010" in text and "5433" in text and "8091" in text
    assert "4 GB" in text
    assert "3–5 GB" in text or "3-5 GB" in text
    assert "Python 3.11+" in text
    assert "if prerequisites are missing" in lowered
    assert "permission" in lowered
    assert "docker desktop" in lowered
    assert "brew install --cask docker" in text
    assert "https://www.docker.com/products/docker-desktop/" in text
    assert "orbstack" in lowered
    assert "winget install Docker.DockerDesktop" in text
    assert "docker info" in text
    assert "xcode-select --install" in text
    assert "winget install Git.Git" in text
    assert "brew install python@3.12" in text
    assert "winget install Python.Python.3.12" in text
    assert "docs/AGENT-SETUP.md" in text
    assert "INSTALL.md" in text
    assert "chmod 600 .env" in text
    assert "never echo, print, or commit secret values" in lowered
    assert "docker compose up -d --build" in text
    assert "curl -fsS http://localhost:8010/health" in text
    assert "http://localhost:3010" in text
    assert "scripts/setup.sh" in text
    assert "GROK_BOT_ACCOUNTANT.md" in text
    assert "app.demo_seed" in text
    assert "mcp-server/ATTACH.md" in text
    assert "mcp-server/accountant/INSTRUCTIONS.md" in text
    assert "mcp-server/bin/run-stdio" in text
    assert "mcp-server/bin/run-stdio-owner" in text
    assert "NMR_HOUSEHOLD_ACCOUNT_IDS" in text
    assert "127.0.0.1" in text
    assert "docs/lan.md" in text
    assert "CONTRIBUTING.md" in text
    assert "failing test" in lowered
    private = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert private != text
    assert "linear.app" in private


def test_install_docs_cover_zip_colima_bootstrap_and_demo_presets() -> None:
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    agent = (ROOT / "docs" / "AGENT-SETUP.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    guide = (ROOT / "GROK_BOT_ACCOUNTANT.md").read_text(encoding="utf-8")
    instructions = (ROOT / "mcp-server" / "accountant" / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    setup = (ROOT / "scripts" / "setup.sh").read_text(encoding="utf-8")

    for text in (install, agent, readme):
        assert "GROK_BOT_ACCOUNTANT.md" in text
        assert "scripts/setup.sh" in text
    assert "paycheck-to-paycheck" in install
    assert "[ -d .git ]" in agent or "[ -d .git ]" in install
    assert "Colima" in install or "colima" in install
    assert "cliPluginsExtraDirs" in install
    assert "cliPluginsExtraDirs" in agent
    assert "Python 3.9" in install or "3.9.6" in install
    assert "APP_TIMEZONE" in install
    assert "buildx" in install.casefold() or "classic builder" in install.casefold()
    assert "confirm=true" in instructions
    assert "monthly payment schedule" in instructions.casefold() or "creates a monthly" in instructions.casefold()
    assert "confirm=true" in guide
    assert "monthly" in guide.casefold() and "debt" in guide.casefold()
    assert "bash" in setup.splitlines()[0]
    assert "America/Chicago" in setup
    assert "--demo-profile" in setup
    for banned in ("Amanda", "Janine", "MacBook"):
        assert banned not in guide
        assert banned not in install
        assert banned not in setup
