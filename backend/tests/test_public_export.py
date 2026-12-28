"""The public export drops lab files and sweeps a caller-supplied denylist.

The committed scanner and this test do not carry household terms. A denylist
source file in the archived tree fails the export, and the scanner does not
exempt itself.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

ROOT = Path(__file__).resolve().parents[2]
SCAN = ROOT / "scripts" / "public_export_scan.py"
_spec = importlib.util.spec_from_file_location("public_export_scan", SCAN)
assert _spec is not None and _spec.loader is not None
_scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_scan)
load_allowlist = _scan.load_allowlist
load_denylist = _scan.load_denylist
sweep = _scan.sweep
transform_tree = _scan.transform_tree
denylist_sources = _scan.denylist_sources
unexpected_trufflehog = _scan.unexpected_trufflehog

SELF_EXEMPT = {
    "scripts/public_export_scan.py",
    "scripts/public-export.allowlist",
    "backend/tests/test_public_export.py",
}


def test_word_terms_do_not_match_inside_ordinary_words(tmp_path: Path) -> None:
    sample = tmp_path / "notes.txt"
    sample.write_text("A portable challenge.\nPorter paid.\n", encoding="utf-8")
    hits, _review = sweep(tmp_path, set(), substrings=(), words=("Port", "Porter"))
    assert any(hit.endswith(":Porter") for hit in hits)
    assert not any(hit.endswith(":Port") for hit in hits)


def test_allowlist_keeps_one_listed_file(tmp_path: Path) -> None:
    rel = Path("backend/tests/test_lan.py")
    target = tmp_path / rel
    target.parent.mkdir(parents=True)
    target.write_text('assert is_lan_ip("10.9.0.8")\n', encoding="utf-8")
    other = tmp_path / "docs" / "lan.md"
    other.parent.mkdir()
    other.write_text("open http://10.9.1.9:8788\n", encoding="utf-8")
    allowed = {("backend/tests/test_lan.py", "10.9")}
    hits, _review = sweep(tmp_path, allowed, substrings=("10.9",), words=())
    assert hits == ["docs/lan.md:1:10.9"]


def test_scanner_file_is_not_exempt(tmp_path: Path) -> None:
    listed = tmp_path / "scripts" / "public_export_scan.py"
    listed.parent.mkdir(parents=True)
    listed.write_text("term Porter\n", encoding="utf-8")
    hits, _review = sweep(tmp_path, set(), substrings=("Porter",), words=())
    assert hits == ["scripts/public_export_scan.py:1:Porter"]


def test_transform_rewrites_caller_supplied_replacements(tmp_path: Path) -> None:
    note = tmp_path / "readme.md"
    note.write_text(
        "Pin lives in LabMarker. See https://pins.example/org and ~/lab-home/gate.\n",
        encoding="utf-8",
    )
    replacements = (
        ("LabMarker", "PublicMarker"),
        ("pins.example", "example.invalid"),
        ("lab-home", "nmr-local"),
    )
    assert transform_tree(tmp_path, replacements) == 1
    text = note.read_text(encoding="utf-8")
    assert "LabMarker" not in text
    assert "pins.example" not in text
    assert "lab-home" not in text
    assert "PublicMarker" in text
    assert "example.invalid" in text
    assert "nmr-local" in text


def test_denylist_file_supplies_terms_and_allow_rules(tmp_path: Path) -> None:
    path = tmp_path / "denylist"
    path.write_text(
        "# comment\n"
        "substring\tPorter\n"
        "word\tQuilt\n"
        "replace\tLabMarker\tPublicMarker\n"
        "allow\tdocs/ok.txt\tPorter\n",
        encoding="utf-8",
    )
    substrings, words, replacements, allowed = load_denylist(path)
    assert substrings == ("Porter",)
    assert words == ("Quilt",)
    assert replacements == (("LabMarker", "PublicMarker"),)
    assert allowed == {("docs/ok.txt", "porter")}


def test_missing_denylist_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_denylist(tmp_path / "missing")


def test_denylist_source_file_is_reported(tmp_path: Path) -> None:
    listed = tmp_path / "scripts" / "public-export.denylist.local"
    listed.parent.mkdir(parents=True)
    listed.write_text("substring\tPorter\n", encoding="utf-8")
    assert denylist_sources(tmp_path) == ["scripts/public-export.denylist.local"]
    assert denylist_sources(tmp_path / "empty") == []


def test_sweep_cli_fails_closed_without_a_denylist(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(SCAN),
            "sweep",
            str(tmp_path),
            "--denylist",
            str(tmp_path / "missing"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "denylist file is missing" in result.stderr


def test_scanner_allowlist_covers_ollama_credential_fixture() -> None:
    """The refused-URL fixture embeds user:pass; export scanners must allow that test file."""
    allowed = load_allowlist(ROOT / "scripts" / "public-export.scanner-allowlist")
    assert ("backend/tests/test_ollama_docker_host.py", "uri") in allowed


def test_trufflehog_allowlist_matches_detector_names_ignoring_case(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    root = tmp_path / "tree"
    root.mkdir()
    finding = {
        "DetectorName": "Postgres",
        "SourceMetadata": {
            "Data": {"Filesystem": {"file": str(root / "ops/gate/docker-compose.gate.yml")}}
        },
    }
    report.write_text(json.dumps(finding) + "\n", encoding="utf-8")
    allowed = {("ops/gate/docker-compose.gate.yml", "postgres")}
    assert unexpected_trufflehog(report, allowed, root) == []


def _git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=path, check=True)


def _commit_all(path: Path) -> None:
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)


@requires_git
def test_export_script_writes_a_local_tree_and_refuses_a_remote(tmp_path: Path) -> None:
    repo = tmp_path / "src"
    repo.mkdir()
    _git_repo(repo)
    (repo / "AGENTS.md").write_text("Lab pin LabMarker.\n", encoding="utf-8")
    (repo / "docker-compose.lab.yml").write_text("lab: true\n", encoding="utf-8")
    (repo / "LICENSE").write_text("GNU AFFERO GENERAL PUBLIC LICENSE\n", encoding="utf-8")
    (repo / "SECURITY.md").write_text("Report issues to contact@example.com\n", encoding="utf-8")
    sample = repo / "docs" / "samples"
    sample.mkdir(parents=True)
    (sample / "nmr-354-note.txt").write_text("sample\n", encoding="utf-8")
    (repo / "hello.txt").write_text("hello\n", encoding="utf-8")
    (repo / "HOUSEHOLD.md").write_text("lab household notes\n", encoding="utf-8")
    nested = repo / "mcp-server" / "accountant"
    nested.mkdir(parents=True)
    (nested / "HOUSEHOLD.md").write_text("nested household notes\n", encoding="utf-8")
    _commit_all(repo)

    denylist = tmp_path / "denylist"
    denylist.write_text("# synthetic\nsubstring\tLabMarker\n", encoding="utf-8")
    env = os.environ.copy()
    env["NMR_EXPORT_DENYLIST"] = str(denylist)

    out = tmp_path / "public"
    script = ROOT / "scripts" / "public-export.sh"
    subprocess.run(
        [str(script), "--repo", str(repo), "--skip-scanners", "HEAD", str(out)],
        check=True,
        env=env,
    )
    assert (out / "hello.txt").read_text(encoding="utf-8") == "hello\n"
    public_agents = (ROOT / "scripts" / "public-agents.md").read_text(encoding="utf-8")
    exported_agents = (out / "AGENTS.md").read_text(encoding="utf-8")
    assert exported_agents == public_agents
    assert "LabMarker" not in exported_agents
    assert (out / "CLAUDE.md").read_text(encoding="utf-8") == "See [AGENTS.md](./AGENTS.md).\n"
    assert not (out / "docker-compose.lab.yml").exists()
    assert not (out / "docs" / "samples" / "nmr-354-note.txt").exists()
    assert not (out / "HOUSEHOLD.md").exists()
    assert not (out / "mcp-server" / "accountant" / "HOUSEHOLD.md").exists()
    contributing = (out / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "Contributing" in contributing
    assert "LabMarker" not in contributing
    assert (out / "LICENSE").is_file()
    assert (out / "SECURITY.md").is_file()

    remote = subprocess.run(
        [str(script), "--repo", str(repo), "--skip-scanners", "HEAD", "https://example.invalid/repo.git"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert remote.returncode != 0

    allow = load_allowlist(ROOT / "scripts" / "public-export.allowlist")
    assert all(path not in SELF_EXEMPT for path, _term in allow)
    scanner = SCAN.read_text(encoding="utf-8")
    assert "SUBSTRING_TERMS" not in scanner
    assert "WORD_TERMS" not in scanner
    assert SCAN.is_file()


@requires_git
def test_export_fails_when_a_denylist_source_file_is_in_the_tree(tmp_path: Path) -> None:
    repo = tmp_path / "src"
    repo.mkdir()
    _git_repo(repo)
    listed = repo / "scripts"
    listed.mkdir()
    (listed / "public-export.denylist.local").write_text("substring\tPorter\n", encoding="utf-8")
    (repo / "hello.txt").write_text("hello\n", encoding="utf-8")
    _commit_all(repo)

    denylist = tmp_path / "denylist"
    denylist.write_text("# synthetic\n", encoding="utf-8")
    env = os.environ.copy()
    env["NMR_EXPORT_DENYLIST"] = str(denylist)
    out = tmp_path / "public"
    script = ROOT / "scripts" / "public-export.sh"
    result = subprocess.run(
        [str(script), "--repo", str(repo), "--skip-scanners", "HEAD", str(out)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode != 0
    assert "denylist source file is in the export" in result.stderr


def test_export_fails_when_the_denylist_file_is_missing(tmp_path: Path) -> None:
    repo = tmp_path / "src"
    repo.mkdir()
    out = tmp_path / "public"
    env = os.environ.copy()
    env["NMR_EXPORT_DENYLIST"] = str(tmp_path / "missing-denylist")
    script = ROOT / "scripts" / "public-export.sh"
    result = subprocess.run(
        [str(script), "--repo", str(repo), "--skip-scanners", "HEAD", str(out)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode != 0
    assert "denylist file is missing" in result.stderr
    assert not out.exists()


@requires_git
def test_public_export_keeps_mcp_server_and_setup_docs(tmp_path: Path) -> None:
    """PR 328's export archives the tree. mcp-server and its attach docs stay."""
    # HEAD includes this test file. Build the probe at runtime so the archive
    # cannot match the denylist term against this source.
    probe = "".join(("Nmr", "Export", "Probe"))
    assert probe not in Path(__file__).read_text(encoding="utf-8")
    denylist = tmp_path / "denylist"
    denylist.write_text(f"# synthetic\nsubstring\t{probe}\n", encoding="utf-8")
    env = os.environ.copy()
    env["NMR_EXPORT_DENYLIST"] = str(denylist)
    out = tmp_path / "public"
    script = ROOT / "scripts" / "public-export.sh"
    result = subprocess.run(
        [str(script), "--repo", str(ROOT), "--skip-scanners", "HEAD", str(out)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (out / "mcp-server" / "README.md").is_file()
    assert (out / "mcp-server" / "ATTACH.md").is_file()
    assert (out / "mcp-server" / "accountant" / "INSTRUCTIONS.md").is_file()
    assert (out / "GROK_BOT_ACCOUNTANT.md").is_file()
    assert (out / "scripts" / "setup.sh").is_file()
    exported_guide = (out / "GROK_BOT_ACCOUNTANT.md").read_text(encoding="utf-8")
    assert "INSTALL.md" in exported_guide
    assert "Amanda" not in exported_guide
    assert "Janine" not in exported_guide
    contributing = (out / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "mcp-server/README.md" in contributing
    assert "mcp-server/ATTACH.md" in contributing
    assert (out / "LICENSE").is_file()
    assert (out / "SECURITY.md").is_file()
    public_agents = (ROOT / "scripts" / "public-agents.md").read_text(encoding="utf-8")
    exported_agents = (out / "AGENTS.md").read_text(encoding="utf-8")
    assert exported_agents == public_agents
    private_agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert exported_agents != private_agents
    lowered = exported_agents.casefold()
    assert "louis" not in lowered
    assert "parseci" not in lowered
    assert "linear.app" not in lowered
    assert (out / "CLAUDE.md").read_text(encoding="utf-8") == "See [AGENTS.md](./AGENTS.md).\n"
    exclude = (ROOT / "scripts" / "public-export.exclude").read_text(encoding="utf-8")
    listed = {
        line.strip()
        for line in exclude.splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "mcp-server" not in listed
    assert "mcp-server/" not in listed
    assert "mcp-server/bin/run-stdio" not in listed
    assert "mcp-server/bin/run-stdio-owner" not in listed


def test_export_script_does_not_require_globstar() -> None:
    text = (ROOT / "scripts" / "public-export.sh").read_text(encoding="utf-8")
    assert "globstar" not in text
    assert "shopt -s globstar" not in text


@requires_git
def test_nested_exclusions_and_local_exclude_entries_without_globstar(tmp_path: Path) -> None:
    """Recursive exclude rules and a local exclude file must drop nested paths.

    macOS /bin/bash 3.2 cannot enable globstar, so `**` must not depend on it.
    """
    repo = tmp_path / "src"
    repo.mkdir()
    _git_repo(repo)
    (repo / "LICENSE").write_text("GNU AFFERO GENERAL PUBLIC LICENSE\n", encoding="utf-8")
    (repo / "SECURITY.md").write_text("Report issues to contact@example.com\n", encoding="utf-8")
    (repo / "hello.txt").write_text("hello\n", encoding="utf-8")
    cursor_dir = repo / ".cursor"
    cursor_dir.mkdir()
    (cursor_dir / "mcp.json").write_text("{}\n", encoding="utf-8")
    github_dir = repo / ".github" / "workflows"
    github_dir.mkdir(parents=True)
    (github_dir / "pre-review.yml").write_text("name: lab\n", encoding="utf-8")
    nested = repo / "mcp-server" / "accountant"
    nested.mkdir(parents=True)
    (nested / "HOUSEHOLD.md").write_text("nested household notes\n", encoding="utf-8")
    lab = repo / "docs" / "lab-only"
    lab.mkdir(parents=True)
    (lab / "secret-runbook.md").write_text("local exclude fixture\n", encoding="utf-8")
    deeper = repo / "notes" / "deep"
    deeper.mkdir(parents=True)
    (deeper / "HOUSEHOLD.md").write_text("deeper household notes\n", encoding="utf-8")
    _commit_all(repo)

    denylist = tmp_path / "denylist"
    denylist.write_text("# synthetic\n", encoding="utf-8")
    local_exclude = tmp_path / "exclude.local"
    local_exclude.write_text("docs/lab-only/\n**/secret-runbook.md\n", encoding="utf-8")
    env = os.environ.copy()
    env["NMR_EXPORT_DENYLIST"] = str(denylist)
    env["NMR_EXPORT_EXCLUDE"] = str(local_exclude)

    out = tmp_path / "public"
    script = ROOT / "scripts" / "public-export.sh"
    result = subprocess.run(
        ["bash", str(script), "--repo", str(repo), "--skip-scanners", "HEAD", str(out)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (out / "hello.txt").read_text(encoding="utf-8") == "hello\n"
    assert not (out / "mcp-server" / "accountant" / "HOUSEHOLD.md").exists()
    assert not (out / "notes" / "deep" / "HOUSEHOLD.md").exists()
    assert not (out / "docs" / "lab-only" / "secret-runbook.md").exists()
    assert not (out / "docs" / "lab-only").exists()
    assert not (out / ".cursor" / "mcp.json").exists()
    assert not (out / ".cursor").exists()
    assert not (out / ".github" / "workflows" / "pre-review.yml").exists()
    assert not (out / ".github").exists()


def test_exclude_cli_drops_recursive_matches_and_fails_if_a_match_remains(
    tmp_path: Path,
) -> None:
    tree = tmp_path / "tree"
    nested = tree / "mcp-server" / "accountant"
    nested.mkdir(parents=True)
    (tree / "hello.txt").write_text("hello\n", encoding="utf-8")
    (nested / "HOUSEHOLD.md").write_text("nested household notes\n", encoding="utf-8")
    rules = tmp_path / "exclude"
    rules.write_text("**/HOUSEHOLD.md\n", encoding="utf-8")

    dropped = subprocess.run(
        [sys.executable, str(SCAN), "exclude", str(tree), "--exclude", str(rules)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    assert (tree / "hello.txt").is_file()
    assert not (nested / "HOUSEHOLD.md").exists()

    leftover = nested / "HOUSEHOLD.md"
    leftover.write_text("still here\n", encoding="utf-8")
    checked = subprocess.run(
        [sys.executable, str(SCAN), "exclude-check", str(tree), "--exclude", str(rules)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked.returncode != 0
    assert "excluded path remains" in checked.stderr
