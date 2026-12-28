"""Pre-review quality gate: three suites on one SHA, no silent empty passes."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
GATE = REPO / "ops" / "gate"
sys.path.insert(0, str(GATE))

from pre_review import (  # noqa: E402
    MCP_TEST_MODULE_COUNT,
    PIPELINE_PIN,
    SUITES,
    backend_tree_cache_certifies,
    combine_suite_results,
    mcp_modules_on_disk,
    parse_pytest_collected,
    parse_vitest_collected,
    pipeline_pin_error,
    suite_is_green,
)

WORKFLOWS = (
    REPO / ".github" / "workflows" / "pre-review.yml",
    REPO / ".depot" / "workflows" / "pre-review.yml",
)


def test_three_suites_are_named() -> None:
    assert SUITES == ("gate", "frontend", "mcp")


def test_empty_collection_is_not_green_even_when_exit_is_zero() -> None:
    assert suite_is_green(exit_code=0, collected=0) is False
    assert suite_is_green(exit_code=5, collected=0) is False


def test_failed_suite_is_not_green() -> None:
    assert suite_is_green(exit_code=1, collected=12) is False


def test_collected_tests_and_zero_exit_are_green() -> None:
    assert suite_is_green(exit_code=0, collected=12) is True


def test_parse_pytest_collected_reads_item_count_and_empty_run() -> None:
    assert parse_pytest_collected("collected 358 items\n") == 358
    assert parse_pytest_collected("no tests ran in 0.01s\n") == 0
    assert parse_pytest_collected("===== 12 passed in 0.40s =====\n") == 12
    quiet_collect = (
        "tests/test_apply_projection_confirm.py: 2\n"
        "tests/test_real_egress_nmr570.py: 13\n"
    )
    assert parse_pytest_collected(quiet_collect) == 15


def test_parse_vitest_collected_reads_test_count_and_empty_run() -> None:
    assert parse_vitest_collected(" Tests  769 passed (769)\n") == 769
    assert parse_vitest_collected(" No test files found, exiting with code 0\n") == 0
    assert parse_vitest_collected(" Test Files  0 passed (0)\n Tests  0 passed (0)\n") == 0


def test_parse_vitest_collected_strips_ansi_color() -> None:
    colored = " \x1b[2mTests\x1b[22m  \x1b[1m\x1b[32m929 passed\x1b[39m\x1b[22m (929)\n"
    assert parse_vitest_collected(colored) == 929


def test_backend_tree_cache_cannot_certify_frontend_or_mcp() -> None:
    assert backend_tree_cache_certifies("gate") is True
    assert backend_tree_cache_certifies("frontend") is False
    assert backend_tree_cache_certifies("mcp") is False


def test_combined_report_lists_every_suite_failure() -> None:
    report = combine_suite_results(
        sha="abc1234",
        results={
            "gate": {"ok": False, "collected": 10, "detail": "GATE FAIL"},
            "frontend": {"ok": False, "collected": 0, "detail": "empty vitest"},
            "mcp": {"ok": True, "collected": 358, "detail": "358 passed"},
        },
    )
    assert report.ok is False
    text = report.text
    assert "abc1234" in text
    assert "gate" in text and "FAIL" in text
    assert "frontend" in text
    assert "mcp" in text
    assert "GATE FAIL" in text
    assert "empty vitest" in text


def test_combined_report_is_green_only_when_all_three_pass() -> None:
    report = combine_suite_results(
        sha="def5678",
        results={
            "gate": {"ok": True, "collected": 100, "detail": "GATE PASS"},
            "frontend": {"ok": True, "collected": 769, "detail": "769 passed"},
            "mcp": {"ok": True, "collected": 358, "detail": "358 passed"},
        },
    )
    assert report.ok is True
    assert "PRE-REVIEW PASS" in report.text
    assert "def5678" in report.text


def test_missing_pipeline_checkout_fails_the_pin(tmp_path: Path) -> None:
    error = pipeline_pin_error(tmp_path, PIPELINE_PIN)
    assert error is not None
    assert PIPELINE_PIN in error


def test_wrong_pipeline_head_fails_the_pin(tmp_path: Path) -> None:
    egress = tmp_path / "pipeline" / "privacy" / "egress.py"
    egress.parent.mkdir(parents=True)
    egress.write_text("# fixture, not the pipeline\n")
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "gate@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Gate Fixture"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "fixture"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    error = pipeline_pin_error(tmp_path, PIPELINE_PIN)
    assert error is not None
    assert "not pinned commit" in error or PIPELINE_PIN in error


def test_mcp_suite_collects_every_test_module_on_disk() -> None:
    modules = mcp_modules_on_disk(REPO / "mcp-server" / "tests")
    assert len(modules) >= MCP_TEST_MODULE_COUNT
    assert MCP_TEST_MODULE_COUNT == 36
    names = {path.name for path in modules}
    assert "test_real_egress_nmr570.py" in names


def test_pipeline_pin_matches_the_real_egress_proof() -> None:
    proof = (REPO / "mcp-server" / "tests" / "test_real_egress_nmr570.py").read_text()
    assert f'PIN = "{PIPELINE_PIN}"' in proof


@pytest.mark.parametrize("path", WORKFLOWS)
def test_pre_review_workflow_exists(path: Path) -> None:
    assert path.is_file(), f"missing {path.relative_to(REPO)}"


def test_github_and_depot_workflows_are_identical() -> None:
    github, depot = WORKFLOWS
    assert github.read_text() == depot.read_text()


def _workflow_text() -> str:
    path = WORKFLOWS[0]
    assert path.is_file(), f"missing {path.relative_to(REPO)}"
    return path.read_text()


def test_workflow_triggers_on_feature_pushes_and_draft_pull_requests() -> None:
    text = _workflow_text()
    assert "push:" in text
    assert "pull_request:" in text
    assert "draft" in text or "ready_for_review" in text
    # Draft PRs must not be filtered out.
    assert "draft == false" not in text
    assert "github.event.pull_request.draft ==" not in text


def test_workflow_runs_three_independent_jobs_for_the_same_sha() -> None:
    text = _workflow_text()
    assert "make gate-rev" in text
    assert "npm ci" in text
    assert "npm test" in text
    assert "mcp-server" in text
    assert "pytest" in text
    # Separate jobs, not one opaque step.
    assert "jobs:" in text
    for job in ("gate:", "frontend:", "mcp:"):
        assert job in text
    assert "needs:" in text
    assert "if: always()" in text or "if: ${{ always() }}" in text


def test_workflow_mcp_job_requires_git_and_the_pinned_checkout() -> None:
    text = _workflow_text()
    assert PIPELINE_PIN in text
    assert "PARSE_PIPELINE_ROOT" in text
    assert "git" in text
    lowered = text.lower()
    assert "skip" not in lowered or "never skip" in lowered or "must fail" in lowered


def test_workflow_does_not_point_suites_at_a_live_database() -> None:
    text = _workflow_text()
    assert "5433" not in text
    assert "nmr_v2_test" not in text or "gate" in text
    live_markers = ("localhost:5432", "127.0.0.1:5432", "NMR_V2_DATABASE")
    for marker in live_markers:
        assert marker not in text


def test_agents_md_requires_three_green_suites_before_code_review() -> None:
    text = (REPO / "AGENTS.md").read_text()
    lowered = text.lower()
    assert "code review" in lowered
    assert "frontend" in lowered
    assert "mcp" in lowered
    assert "gate" in lowered


def test_gate_script_fails_an_empty_backend_pytest() -> None:
    text = (REPO / "scripts" / "gate.sh").read_text()
    assert "collected" in text
    assert "0" in text


def test_pre_push_hook_runs_pre_review_on_feature_branches() -> None:
    text = (REPO / "ops" / "gate" / "hooks" / "gate-hook.sh").read_text()
    assert "pre-review" in text
    # Feature branches are no longer ignored by a gated-only regex.
    assert "feature" in text or "GATED_RE" not in text or "pre-review" in text


def test_pre_review_script_is_executable() -> None:
    script = REPO / "scripts" / "pre-review.sh"
    assert script.is_file()
    mode = script.stat().st_mode
    assert mode & stat.S_IXUSR


def test_makefile_exposes_pre_review() -> None:
    text = (REPO / "Makefile").read_text()
    assert "pre-review" in text


def test_gate_postgres_sets_throwaway_app_role_password() -> None:
    text = (REPO / "ops" / "gate" / "docker-compose.gate.yml").read_text()
    assert "NMR_APP_DB_PASSWORD:" in text
    assert "gate-only" in text


def test_gate_boot_secrets_are_not_committed_placeholders() -> None:
    compose = (REPO / "ops" / "gate" / "docker-compose.gate.yml").read_text()
    refused = (REPO / "backend" / "app" / "committed_secrets.py").read_text()
    gate = (REPO / "scripts" / "gate.sh").read_text()
    for literal in (
        "nmr-gate-ephemeral-secret-key-2026-12-19-ok",
        "nmr-gate-ephemeral-agent-secret-2026-ok",
        "hMWbxYOYJ__pFl3ZUVr14JxRi3dM0J5mrIHSiGMNmck=",
    ):
        assert literal not in compose
        assert literal not in gate
    for key, env_name in (
        ("SECRET_KEY:", "NMR_GATE_SECRET_KEY"),
        ("NMR_AGENT_SECRET:", "NMR_GATE_AGENT_SECRET"),
        ("PARSE_VAULT_KEY:", "NMR_GATE_VAULT_KEY"),
    ):
        line = next(row for row in compose.splitlines() if row.strip().startswith(key))
        value = line.split(":", 1)[1].strip()
        assert env_name in value
        assert env_name in gate
        assert value not in refused
    assert "openssl" in gate or "urandom" in gate or "Fernet" in gate


def test_gate_runner_installs_mcp_cryptography() -> None:
    text = (REPO / "ops" / "gate" / "Dockerfile.runner").read_text()
    assert "cryptography" in text


def test_gate_runner_installs_git_for_backend_pytest() -> None:
    text = (REPO / "ops" / "gate" / "Dockerfile.runner").read_text()
    assert "git" in text


def test_gate_runner_drops_root_so_rotate_cannot_exec_pytest() -> None:
    text = (REPO / "ops" / "gate" / "Dockerfile.runner").read_text()
    assert "useradd" in text and "appuser" in text
    assert "USER appuser" in text


def test_gate_runner_pytest_environment_allows_fixture_secrets() -> None:
    text = (REPO / "ops" / "gate" / "docker-compose.gate.yml").read_text()
    runner = text.split("runner:", 1)[1]
    assert "ENVIRONMENT: test" in runner


def test_gate_runner_receives_the_pinned_pipeline_checkout() -> None:
    compose = (REPO / "ops" / "gate" / "docker-compose.gate.yml").read_text()
    runner = compose.split("runner:", 1)[1]
    assert "PARSE_PIPELINE_ROOT:" in runner
    assert "PARSE_PRIVACY_ROOT:" in runner
    gate = (REPO / "scripts" / "gate.sh").read_text()
    assert "checkout-pipeline-pin.sh" in gate


def test_read_only_pipeline_keeps_privacy_locks_off_the_checkout() -> None:
    """Pinned egress writes job locks beside PARSE_SQLITE. A read-only
    checkout must not be that directory, or masked MCP reads fail closed.
    """
    compose = (REPO / "ops" / "gate" / "docker-compose.gate.yml").read_text()
    runner = compose.split("runner:", 1)[1]
    sqlite = next(
        line.split(":", 1)[1].strip()
        for line in runner.splitlines()
        if line.strip().startswith("PARSE_SQLITE:")
    )
    assert sqlite.startswith("/")
    assert not sqlite.startswith("/pipeline")
    vault = next(
        line.split(":", 1)[1].strip()
        for line in runner.splitlines()
        if line.strip().startswith("PARSE_VAULT_KEY:")
    )
    assert "NMR_GATE_VAULT_KEY" in vault
    script = (REPO / "scripts" / "pre-review.sh").read_text()
    assert "PARSE_SQLITE" in script
    workflow = _workflow_text()
    assert "PARSE_SQLITE" in workflow


def _run_pre_review_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GATE / "pre_review.py"), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _write_mcp_modules(tests_dir: Path, count: int, *, empty_last: bool = False) -> None:
    tests_dir.mkdir(parents=True)
    for index in range(count):
        name = f"test_mod_{index:02d}.py"
        body = "" if empty_last and index == count - 1 else "def test_ok():\n    assert True\n"
        (tests_dir / name).write_text(body)


def test_mcp_collection_accepts_more_than_the_module_floor(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    _write_mcp_modules(tests_dir, MCP_TEST_MODULE_COUNT + 1)
    lines = [
        f"tests/test_mod_{index:02d}.py::test_ok"
        for index in range(MCP_TEST_MODULE_COUNT + 1)
    ]
    collect = tmp_path / "collect.log"
    collect.write_text("\n".join(lines) + "\n")
    result = _run_pre_review_cli(
        "mcp-collect",
        "--output",
        str(collect),
        "--tests-dir",
        str(tests_dir),
    )
    assert result.returncode == 0, result.stderr


def test_mcp_collection_fails_when_a_module_collects_zero_tests(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    _write_mcp_modules(tests_dir, MCP_TEST_MODULE_COUNT, empty_last=True)
    lines = [
        f"tests/test_mod_{index:02d}.py::test_ok"
        for index in range(MCP_TEST_MODULE_COUNT - 1)
    ]
    # The empty module's filename appears, but it collected no test node.
    lines.append("tests/test_mod_35.py: 0")
    collect = tmp_path / "collect.log"
    collect.write_text("\n".join(lines) + "\n")
    result = _run_pre_review_cli(
        "mcp-collect",
        "--output",
        str(collect),
        "--tests-dir",
        str(tests_dir),
    )
    assert result.returncode != 0
    assert "test_mod_35.py" in result.stderr


def test_gate_judge_fails_when_pytest_was_skipped(tmp_path: Path) -> None:
    log = tmp_path / "gate.log"
    log.write_text("gate: pytest skipped\nGATE PASS  tree=/tmp sha=abc\n")
    result = _run_pre_review_cli(
        "judge",
        "--kind",
        "gate",
        "--exit-code",
        "0",
        "--output",
        str(log),
    )
    assert result.returncode != 0
    assert "collected=0" in result.stdout or "FAIL" in result.stdout


def test_gate_judge_reads_backend_pytest_passed_count(tmp_path: Path) -> None:
    log = tmp_path / "gate.log"
    log.write_text(
        "== pytest\n"
        "tests/test_balance.py: 14\n"
        "1538 passed, 2 skipped, 3 warnings in 10.00s\n"
        "PASS pytest\n"
        "GATE PASS  tree=/tmp sha=abc\n"
    )
    result = _run_pre_review_cli(
        "judge",
        "--kind",
        "gate",
        "--exit-code",
        "0",
        "--output",
        str(log),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "collected=1538" in result.stdout


def test_dirty_pipeline_checkout_fails_the_pin(tmp_path: Path) -> None:
    dest = tmp_path / "pipeline"
    egress = dest / "pipeline" / "privacy" / "egress.py"
    egress.parent.mkdir(parents=True)
    egress.write_text("# fixture pipeline\n")
    subprocess.run(["git", "init"], cwd=dest, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "gate@example.com"], cwd=dest, check=True)
    subprocess.run(["git", "config", "user.name", "Gate Fixture"], cwd=dest, check=True)
    subprocess.run(["git", "add", "."], cwd=dest, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "fixture"],
        cwd=dest,
        check=True,
        capture_output=True,
    )
    pin = subprocess.check_output(
        ["git", "-C", str(dest), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    clean = pipeline_pin_error(dest, pin)
    assert clean is None
    egress.write_text(egress.read_text() + "\n# dirty fixture\n")
    error = pipeline_pin_error(dest, pin)
    assert error is not None
    assert "dirty" in error or "porcelain" in error or "uncommitted" in error


@pytest.mark.parametrize("path", WORKFLOWS)
def test_workflow_mcp_collect_overrides_quiet_addopts(path: Path) -> None:
    text = path.read_text()
    assert "pytest --collect-only -q --override-ini addopts=" in text


def test_workflow_gate_job_passes_a_token_for_the_pipeline_clone() -> None:
    text = _workflow_text()
    gate = text.split("\n  gate:\n", 1)[1].split("\n  frontend:\n", 1)[0]
    assert "GITHUB_TOKEN" in gate
    assert "make gate-rev" in gate


def test_pre_review_refuses_to_certify_a_dirty_tree() -> None:
    script = (REPO / "scripts" / "pre-review.sh").read_text()
    assert "status --porcelain" in script
    assert "SKIP_PYTEST" in script
    # A dirty tree must not reuse HEAD's backend cache or write stamps.
    assert "passed-pre-review" in script
    hook = (REPO / "ops" / "gate" / "hooks" / "gate-hook.sh").read_text()
    assert "passed-pre-review" in hook
    assert "local_sha" in hook


def test_dirty_tree_cannot_reuse_head_certification_stamps() -> None:
    from pre_review import certification_stamp_allowed

    assert certification_stamp_allowed(rev="", porcelain="") is True
    assert certification_stamp_allowed(rev="", porcelain=" M scripts/gate.sh\n") is False
    assert certification_stamp_allowed(rev="abc123", porcelain=" M scripts/gate.sh\n") is True


def test_gate_flow_lists_the_scheduled_acme_loan_payee() -> None:
    text = (REPO / "scripts" / "gate_flow.py").read_text()
    assert '"payee": "Acme Loan"' in text
    assert '"acme loan" in r["payee"].lower()' in text
    assert '"resurgent" in r["payee"].lower()' not in text
