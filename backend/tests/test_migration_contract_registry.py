"""Migration-to-test registry: new or changed migrations need a collected contract."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from migration_contract_check import (
    MIGRATION_CONTRACTS,
    SIDECAR_NAME,
    _node_skip_reason,
    changed_files_against_dev,
    contract_check,
    discover_migration_artifacts,
    live_contract_errors,
)

_GIT_MISSING = pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git CLI not installed in container",
)

REPO = Path(__file__).resolve().parents[2]
BACKEND = Path(__file__).resolve().parents[1]

PILOT_ALEMBIC = "a1b9c3d7e5f2"
PILOT_HELPER = "account_opening_statement"
PILOT_TESTS = (
    "tests/test_opening_statement_predecessor.py::test_alembic_upgrade_from_populated_predecessor",
    "tests/test_opening_statement_predecessor.py::test_startup_upgrade_from_populated_predecessor",
    "tests/test_opening_statement_predecessor.py::test_startup_upgrade_is_idempotent",
    "tests/test_opening_statement_predecessor.py::test_alembic_downgrade_restores_documented_predecessor",
)


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _fake_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _write(root / "backend" / "alembic" / "versions" / ".keep", "")
    _write(root / "backend" / "app" / "migrations" / "__init__.py", '"""helpers."""\n')
    _write(root / "backend" / "app" / "schema.py", "SCHEMA_STATEMENTS = []\n")
    _write(root / "backend" / "tests" / "test_placeholder.py", "def test_ok():\n    assert True\n")
    return root


def test_registry_maps_the_business_flag_backfill() -> None:
    helper = MIGRATION_CONTRACTS["helper:business_account_flag"]
    startup = MIGRATION_CONTRACTS["startup:business_account_flag"]
    apply_schema = MIGRATION_CONTRACTS["startup:apply_schema"]
    for node_id in (
        "tests/test_business_account_flag_predecessor.py::test_helper_upgrade_from_populated_predecessor",
        "tests/test_business_account_flag_predecessor.py::test_startup_backfill_from_populated_predecessor",
        "tests/test_business_account_flag_predecessor.py::test_startup_backfill_is_idempotent",
    ):
        assert node_id in helper
        assert node_id in startup
    assert (
        "tests/test_business_account_flag_predecessor.py::test_startup_backfill_from_populated_predecessor"
        in apply_schema
    )
    assert (
        "tests/test_business_account_flag_predecessor.py::test_startup_backfill_is_idempotent"
        in apply_schema
    )


def test_registry_maps_the_opening_statement_pilot() -> None:
    alembic = MIGRATION_CONTRACTS[f"alembic:{PILOT_ALEMBIC}"]
    helper = MIGRATION_CONTRACTS[f"helper:{PILOT_HELPER}"]
    startup = MIGRATION_CONTRACTS[f"startup:{PILOT_HELPER}"]
    for node_id in PILOT_TESTS:
        assert node_id in alembic
        assert node_id in helper
        assert node_id in startup


def test_discover_finds_revisions_helpers_and_startup_migrations() -> None:
    artifacts = discover_migration_artifacts(REPO)
    keys = {artifact.key for artifact in artifacts}
    assert f"alembic:{PILOT_ALEMBIC}" in keys
    assert f"helper:{PILOT_HELPER}" in keys
    assert f"startup:{PILOT_HELPER}" in keys
    assert "helper:account_opening" in keys
    assert "startup:account_opening" not in keys


def test_unmapped_new_alembic_revision_fails_the_check(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    revision = root / "backend" / "alembic" / "versions" / "bbbbbbbbbbbb_unmapped.py"
    _write(revision, 'revision = "bbbbbbbbbbbb"\n')
    errors = contract_check(
        root=root,
        changed_files=["backend/alembic/versions/bbbbbbbbbbbb_unmapped.py"],
        collected=set(),
        registry={},
    )
    assert errors
    assert any("bbbbbbbbbbbb" in error for error in errors)


def test_changed_helper_without_a_collected_test_fails_the_check(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(root / "backend" / "app" / "migrations" / "brand_new_helper.py", "UPGRADE_STATEMENTS = []\n")
    node_id = "tests/test_placeholder.py::test_ok"
    errors = contract_check(
        root=root,
        changed_files=["backend/app/migrations/brand_new_helper.py"],
        collected=set(),
        registry={"helper:brand_new_helper": (node_id,)},
    )
    assert errors
    assert any(node_id in error or "brand_new_helper" in error for error in errors)


def test_changed_startup_migration_without_a_passing_test_fails_the_check(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "app" / "schema.py",
        "from app.migrations.opening_copy import UPGRADE_STATEMENTS\n",
    )
    _write(root / "backend" / "app" / "migrations" / "opening_copy.py", "UPGRADE_STATEMENTS = []\n")
    node_id = "tests/test_placeholder.py::test_ok"
    errors = contract_check(
        root=root,
        changed_files=["backend/app/schema.py", "backend/app/migrations/opening_copy.py"],
        collected={node_id},
        passed=set(),
        registry={
            "helper:opening_copy": (node_id,),
            "startup:opening_copy": (node_id,),
        },
    )
    assert errors
    assert any("pass" in error.lower() or node_id in error for error in errors)


def test_mapped_collected_passing_contract_satisfies_the_check(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(root / "backend" / "alembic" / "versions" / "cccccccccccc_mapped.py", 'revision = "cccccccccccc"\n')
    node_id = "tests/test_placeholder.py::test_ok"
    errors = contract_check(
        root=root,
        changed_files=["backend/alembic/versions/cccccccccccc_mapped.py"],
        collected={node_id},
        passed={node_id},
        registry={"alembic:cccccccccccc": (node_id,)},
    )
    assert errors == []


def test_unchanged_historical_migrations_do_not_fail_the_check(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(root / "backend" / "alembic" / "versions" / "dddddddddddd_old.py", 'revision = "dddddddddddd"\n')
    errors = contract_check(
        root=root,
        changed_files=["backend/tests/test_placeholder.py"],
        collected=set(),
        registry={},
    )
    assert errors == []


@_GIT_MISSING
def test_dev_merge_base_with_no_migration_changes_is_clean(tmp_path: Path) -> None:
    root = tmp_path / "git-repo"
    _write(root / "backend" / "alembic" / "versions" / "eeeeeeeeeeee_base.py", 'revision = "eeeeeeeeeeee"\n')
    _write(root / "README.md", "base\n")
    subprocess.run(["git", "init", "-b", "dev"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=root, check=True, capture_output=True)
    changed = changed_files_against_dev(root)
    assert changed == []


@_GIT_MISSING
def test_feature_branch_reports_new_migration_against_dev_merge_base(tmp_path: Path) -> None:
    root = tmp_path / "git-repo"
    _write(root / "README.md", "base\n")
    subprocess.run(["git", "init", "-b", "dev"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-b", "feature"], cwd=root, check=True, capture_output=True)
    _write(
        root / "backend" / "alembic" / "versions" / "ffffffffffff_new.py",
        'revision = "ffffffffffff"\n',
    )
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "new migration"], cwd=root, check=True, capture_output=True)
    changed = changed_files_against_dev(root)
    assert changed is not None
    assert "backend/alembic/versions/ffffffffffff_new.py" in changed


def test_archived_tree_without_git_does_not_invent_a_merge_base(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    assert changed_files_against_dev(root) is None
    errors = live_contract_errors(root=root, collected=set(), passed=set())
    assert errors
    assert any("sidecar" in error.lower() or "git" in error.lower() for error in errors)


def test_archived_tree_uses_the_gate_sidecar_changed_file_list(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(root / "backend" / "alembic" / "versions" / "aaaaaaaaaaaa_new.py", 'revision = "aaaaaaaaaaaa"\n')
    _write(
        root / ".nmr-dev-merge-base-changed-files",
        "backend/alembic/versions/aaaaaaaaaaaa_new.py\n",
    )
    changed = changed_files_against_dev(root)
    assert changed == ["backend/alembic/versions/aaaaaaaaaaaa_new.py"]
    errors = live_contract_errors(root=root, collected=set(), passed=set(), registry={})
    assert errors
    assert any("aaaaaaaaaaaa" in error for error in errors)


def _registry_collection_errors(root: Path, collected: set[str]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for key, node_ids in MIGRATION_CONTRACTS.items():
        for node_id in node_ids:
            if node_id in seen:
                continue
            seen.add(node_id)
            if node_id not in collected:
                errors.append(f"{key} contract test {node_id} was not collected")
            reason = _node_skip_reason(root, node_id)
            if reason and (
                "marked skip" in reason or "marked skipif" in reason or "marked xfail" in reason
            ):
                errors.append(f"{key} contract test {reason}")
    return errors


def test_live_repo_changed_migrations_have_collected_contracts(request: pytest.FixtureRequest) -> None:
    collected = {item.nodeid for item in request.session.items}
    sidecar = REPO / SIDECAR_NAME
    has_git = (REPO / ".git").exists()
    strict = os.environ.get("NMR_GATE_STRICT_MIGRATION_CHECK") == "1"
    if not has_git and not sidecar.is_file() and not strict:
        errors = _registry_collection_errors(REPO, collected)
        assert errors == [], "\n".join(errors)
        return
    errors = live_contract_errors(root=REPO, collected=collected)
    assert errors == [], "\n".join(errors)


def test_gate_script_runs_the_migration_contract_check() -> None:
    text = (REPO / "scripts" / "gate.sh").read_text()
    assert "migration_contract_check.py" in text
    assert ".nmr-dev-merge-base-changed-files" in text
    assert "origin/dev" in (BACKEND / "tests" / "migration_contract_check.py").read_text()
    assert '--root "$SRC"' in text
    assert "$SRC/backend/tests/migration_contract_check.py" in text
    assert "--write-only" in text
    assert 'python3 "$CONTRACT_CHECK" --root "$SRC"' in text
    compose = (REPO / "ops" / "gate" / "docker-compose.gate.yml").read_text()
    assert 'NMR_GATE_STRICT_MIGRATION_CHECK: "1"' in compose


def test_gate_rev_archive_fails_closed_on_unmapped_migration_absent_from_tree(
    tmp_path: Path,
) -> None:
    tree = tmp_path / "tree"
    src = tmp_path / "src"
    _write(tree / "backend" / "alembic" / "versions" / "eeeeeeeeeeee_base.py", 'revision = "eeeeeeeeeeee"\n')
    _write(tree / "backend" / "app" / "migrations" / "__init__.py", '"""helpers."""\n')
    _write(tree / "backend" / "app" / "schema.py", "SCHEMA_STATEMENTS = []\n")
    _write(tree / "backend" / "tests" / "migration_contract_check.py", "MIGRATION_CONTRACTS = {}\n")
    _write(src / "backend" / "alembic" / "versions" / "eeeeeeeeeeee_base.py", 'revision = "eeeeeeeeeeee"\n')
    _write(
        src / "backend" / "alembic" / "versions" / "2026_12_unmapped.py",
        'revision: str = "2026_12_unmapped"\n',
    )
    _write(src / "backend" / "app" / "migrations" / "__init__.py", '"""helpers."""\n')
    _write(src / "backend" / "app" / "schema.py", "SCHEMA_STATEMENTS = []\n")
    _write(
        src / ".nmr-dev-merge-base-changed-files",
        "backend/alembic/versions/2026_12_unmapped.py\n",
    )
    tree_artifacts = {artifact.key for artifact in discover_migration_artifacts(tree)}
    src_artifacts = {artifact.key for artifact in discover_migration_artifacts(src)}
    assert "alembic:2026_12_unmapped" not in tree_artifacts
    assert "alembic:2026_12_unmapped" in src_artifacts
    errors = live_contract_errors(root=src, collected=set(), passed=set(), registry={})
    assert errors
    assert any("2026_12_unmapped" in error for error in errors)


def test_typed_revision_annotation_is_discovered(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "typed_revision.py",
        'revision: str = "typedrev01"\n',
    )
    keys = {artifact.key for artifact in discover_migration_artifacts(root)}
    assert "alembic:typedrev01" in keys


def test_union_typed_revision_annotation_is_discovered(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "union_revision.py",
        "from collections.abc import Sequence\n"
        'revision: str | Sequence[str] | None = "unionrev01"\n',
    )
    keys = {artifact.key for artifact in discover_migration_artifacts(root)}
    assert "alembic:unionrev01" in keys


def test_non_hex_revision_id_is_discovered(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "2026_12_foo.py",
        'revision = "2026_12_foo"\n',
    )
    keys = {artifact.key for artifact in discover_migration_artifacts(root)}
    assert "alembic:2026_12_foo" in keys


def test_unparseable_revision_fails_closed(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "broken_revision.py",
        "revision = None\n",
    )
    errors = contract_check(
        root=root,
        changed_files=["backend/alembic/versions/broken_revision.py"],
        collected=set(),
        registry={},
    )
    assert errors
    assert any("broken_revision.py" in error or "revision" in error.lower() for error in errors)


def test_missing_revision_fails_closed(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "no_revision.py",
        "down_revision = None\n",
    )
    errors = contract_check(
        root=root,
        changed_files=["backend/alembic/versions/no_revision.py"],
        collected=set(),
        registry={},
    )
    assert errors
    assert any("no_revision.py" in error or "revision" in error.lower() for error in errors)


def test_skipped_contract_test_fails_closed(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "skiprev000001.py",
        'revision = "skiprev000001"\n',
    )
    _write(
        root / "backend" / "tests" / "test_placeholder.py",
        "import pytest\n\n"
        "@pytest.mark.skip(reason='later')\n"
        "def test_ok():\n"
        "    assert True\n",
    )
    node_id = "tests/test_placeholder.py::test_ok"
    errors = contract_check(
        root=root,
        changed_files=["backend/alembic/versions/skiprev000001.py"],
        collected={node_id},
        passed={node_id},
        registry={"alembic:skiprev000001": (node_id,)},
    )
    assert errors
    assert any("skip" in error.lower() or node_id in error for error in errors)


def test_skipif_true_contract_test_fails_closed(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "skipifrev0001.py",
        'revision = "skipifrev0001"\n',
    )
    _write(
        root / "backend" / "tests" / "test_placeholder.py",
        "import pytest\n\n"
        "@pytest.mark.skipif(True, reason='later')\n"
        "def test_ok():\n"
        "    assert True\n",
    )
    node_id = "tests/test_placeholder.py::test_ok"
    errors = contract_check(
        root=root,
        changed_files=["backend/alembic/versions/skipifrev0001.py"],
        collected={node_id},
        passed={node_id},
        registry={"alembic:skipifrev0001": (node_id,)},
    )
    assert errors
    assert any("skip" in error.lower() or node_id in error for error in errors)


def test_xfail_contract_test_fails_closed(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(
        root / "backend" / "alembic" / "versions" / "xfailrev00001.py",
        'revision = "xfailrev00001"\n',
    )
    _write(
        root / "backend" / "tests" / "test_placeholder.py",
        "import pytest\n\n"
        "@pytest.mark.xfail(reason='later')\n"
        "def test_ok():\n"
        "    assert True\n",
    )
    node_id = "tests/test_placeholder.py::test_ok"
    errors = contract_check(
        root=root,
        changed_files=["backend/alembic/versions/xfailrev00001.py"],
        collected={node_id},
        passed={node_id},
        registry={"alembic:xfailrev00001": (node_id,)},
    )
    assert errors
    assert any("xfail" in error.lower() or "skip" in error.lower() or node_id in error for error in errors)


def test_cli_fails_closed_for_an_unmapped_changed_migration(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path)
    _write(root / "backend" / "alembic" / "versions" / "abababababab_cli.py", 'revision = "abababababab"\n')
    _write(
        root / ".nmr-dev-merge-base-changed-files",
        "backend/alembic/versions/abababababab_cli.py\n",
    )
    result = subprocess.run(
        [
            os.environ.get("PYTHON", "python3"),
            str(BACKEND / "tests" / "migration_contract_check.py"),
            "--root",
            str(root),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(BACKEND),
    )
    assert result.returncode != 0
    assert "abababababab" in (result.stdout + result.stderr)
