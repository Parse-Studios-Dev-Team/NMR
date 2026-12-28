"""Require a collected contract test for each new or changed migration.

The check compares the tree under test with the ``dev`` merge base. A normal
git checkout, a detached HEAD, and a ``git archive`` snapshot (via the sidecar
written by the gate) all work. Historical migrations that did not change are
left alone so ``dev`` itself does not fail closed.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SIDECAR_NAME = ".nmr-dev-merge-base-changed-files"
_STARTUP_IMPORT = re.compile(
    r"^from app\.migrations\.([A-Za-z_][A-Za-z0-9_]*) import\b",
    re.MULTILINE,
)
_NODE = re.compile(r"^(?P<path>.+\.py)::(?P<name>[A-Za-z_][A-Za-z0-9_]*)$")
_SKIP_MARKS = {"skip", "skipif", "xfail"}


class UnparseableRevision(ValueError):
    """An Alembic versions file has no parseable string revision id."""

PILOT_CONTRACT_TESTS: tuple[str, ...] = (
    "tests/test_opening_statement_predecessor.py::test_alembic_upgrade_from_populated_predecessor",
    "tests/test_opening_statement_predecessor.py::test_startup_upgrade_from_populated_predecessor",
    "tests/test_opening_statement_predecessor.py::test_startup_upgrade_is_idempotent",
    "tests/test_opening_statement_predecessor.py::test_alembic_downgrade_restores_documented_predecessor",
)

BUSINESS_FLAG_CONTRACT_TESTS: tuple[str, ...] = (
    "tests/test_business_account_flag_predecessor.py::test_helper_upgrade_from_populated_predecessor",
    "tests/test_business_account_flag_predecessor.py::test_startup_backfill_from_populated_predecessor",
    "tests/test_business_account_flag_predecessor.py::test_startup_backfill_is_idempotent",
)

MIGRATION_CONTRACTS: dict[str, tuple[str, ...]] = {
    "alembic:c4a1b2c3d4e5": (
        "tests/test_category_rule_account_scope.py::test_category_rule_scope_migration_upgrades_and_downgrades",
    ),
    "helper:category_rule_scope": (
        "tests/test_category_rule_account_scope.py::test_category_rule_scope_migration_upgrades_and_downgrades",
    ),
    "startup:category_rule_scope": (
        "tests/test_category_rule_account_scope.py::test_category_rule_scope_migration_upgrades_and_downgrades",
    ),
    "alembic:d7e3f1a2b9c0": (
        "tests/test_schema.py::test_required_tables_exist",
    ),
    "helper:client_access": (
        "tests/test_schema.py::test_required_tables_exist",
    ),
    "startup:client_access": (
        "tests/test_schema.py::test_required_tables_exist",
    ),
    "alembic:e5c3a9b7d1f2": (
        "tests/test_nmr_523_processing_flag.py::test_migration_defaults_existing_rows_to_unflagged",
    ),
    "helper:processing_flag": (
        "tests/test_nmr_523_processing_flag.py::test_migration_defaults_existing_rows_to_unflagged",
    ),
    "startup:processing_flag": (
        "tests/test_nmr_523_processing_flag.py::test_migration_defaults_existing_rows_to_unflagged",
    ),
    "alembic:a9c1e4b2d6f0": (
        "tests/test_ledger_delete_denied.py::test_deny_ledger_delete_migration_leaves_existing_users_able_to_delete",
    ),
    "helper:deny_ledger_delete": (
        "tests/test_ledger_delete_denied.py::test_deny_ledger_delete_migration_leaves_existing_users_able_to_delete",
    ),
    "startup:deny_ledger_delete": (
        "tests/test_ledger_delete_denied.py::test_deny_ledger_delete_migration_leaves_existing_users_able_to_delete",
    ),
    "alembic:b6d4e2a1c8f3": (
        "tests/test_gemini_findings.py::test_occurrence_downgrade_runs_when_nothing_was_matched",
    ),
    "helper:occurrence_reconcile": (
        "tests/test_gemini_findings.py::test_occurrence_downgrade_runs_when_nothing_was_matched",
    ),
    "startup:occurrence_reconcile": (
        "tests/test_gemini_findings.py::test_occurrence_downgrade_runs_when_nothing_was_matched",
    ),
    "alembic:b7d2e8a1c4f6": (
        "tests/test_floor.py::test_demo_household_cash_floor_is_one_thousand_on_every_screen",
    ),
    "helper:cash_floor": (
        "tests/test_floor.py::test_demo_household_cash_floor_is_one_thousand_on_every_screen",
    ),
    "startup:cash_floor": (
        "tests/test_floor.py::test_demo_household_cash_floor_is_one_thousand_on_every_screen",
    ),
    "alembic:f8c2a1d4e6b3": (
        "tests/test_schema.py::test_apply_schema_repeatedly_does_not_grow_account_attributes",
    ),
    "helper:account_opening": (
        "tests/test_schema.py::test_apply_schema_repeatedly_does_not_grow_account_attributes",
    ),
    "alembic:a1b9c3d7e5f2": PILOT_CONTRACT_TESTS,
    "helper:account_opening_statement": PILOT_CONTRACT_TESTS,
    "startup:account_opening_statement": PILOT_CONTRACT_TESTS,
    "helper:business_account_flag": BUSINESS_FLAG_CONTRACT_TESTS,
    "startup:business_account_flag": BUSINESS_FLAG_CONTRACT_TESTS,
    "helper:token_revocation": (
        "tests/test_jwt_revocation.py::test_token_revocation_migration_adds_version_and_blocklist",
        "tests/test_jwt_revocation.py::test_revoked_jwt_stays_rejected_after_schema_reapply",
    ),
    "startup:token_revocation": (
        "tests/test_jwt_revocation.py::test_token_revocation_migration_adds_version_and_blocklist",
        "tests/test_jwt_revocation.py::test_revoked_jwt_stays_rejected_after_schema_reapply",
    ),
    "startup:apply_schema": (
        "tests/test_schema.py::test_apply_schema_repeatedly_does_not_grow_account_attributes",
        "tests/test_opening_statement_predecessor.py::test_startup_upgrade_from_populated_predecessor",
        "tests/test_opening_statement_predecessor.py::test_startup_upgrade_is_idempotent",
        "tests/test_business_account_flag_predecessor.py::test_startup_backfill_from_populated_predecessor",
        "tests/test_business_account_flag_predecessor.py::test_startup_backfill_is_idempotent",
    ),
}


@dataclass(frozen=True)
class MigrationArtifact:
    key: str
    kind: str
    paths: tuple[str, ...]


def _repo_paths(root: Path) -> tuple[Path, Path, Path]:
    backend = root / "backend"
    return (
        backend / "alembic" / "versions",
        backend / "app" / "migrations",
        backend / "app" / "schema.py",
    )


def discover_migration_artifacts(root: Path) -> list[MigrationArtifact]:
    versions, helpers, schema = _repo_paths(root)
    artifacts: list[MigrationArtifact] = []
    startup_helpers = _startup_helpers(schema)

    if versions.is_dir():
        for path in sorted(versions.glob("*.py")):
            if path.name == "__init__.py":
                continue
            revision = _revision_id(path)
            rel = _relative(root, path)
            artifacts.append(MigrationArtifact(f"alembic:{revision}", "alembic", (rel,)))

    if helpers.is_dir():
        for path in sorted(helpers.glob("*.py")):
            if path.name == "__init__.py":
                continue
            rel = _relative(root, path)
            artifacts.append(MigrationArtifact(f"helper:{path.stem}", "helper", (rel,)))
            if path.stem in startup_helpers:
                artifacts.append(
                    MigrationArtifact(
                        f"startup:{path.stem}",
                        "startup",
                        (rel, "backend/app/schema.py"),
                    )
                )

    if schema.is_file():
        artifacts.append(
            MigrationArtifact("startup:apply_schema", "startup", ("backend/app/schema.py",))
        )
    return artifacts


def _startup_helpers(schema: Path) -> set[str]:
    if not schema.is_file():
        return set()
    return set(_STARTUP_IMPORT.findall(schema.read_text()))


def _revision_id(path: Path) -> str:
    try:
        tree = ast.parse(path.read_text(), filename=str(path))
    except SyntaxError as exc:
        raise UnparseableRevision(f"{path.name} has no parseable string revision") from exc
    for node in tree.body:
        value = _assigned_revision(node)
        if value is _MISSING:
            continue
        if isinstance(value, str) and value.strip():
            return value
        raise UnparseableRevision(f"{path.name} has no parseable string revision")
    raise UnparseableRevision(f"{path.name} has no parseable string revision")


_MISSING = object()


def _assigned_revision(node: ast.stmt) -> object:
    if isinstance(node, ast.Assign):
        if any(isinstance(target, ast.Name) and target.id == "revision" for target in node.targets):
            return _constant_str(node.value)
        return _MISSING
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "revision":
        if node.value is None:
            return None
        return _constant_str(node.value)
    return _MISSING


def _constant_str(node: ast.expr) -> object:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(root), *args],
        text=True,
        stderr=subprocess.DEVNULL,
    )


def _git_available(root: Path) -> bool:
    try:
        inside = _git(root, "rev-parse", "--is-inside-work-tree").strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False
    return inside == "true"


def _dev_ref(root: Path) -> str | None:
    for candidate in ("origin/dev", "dev"):
        try:
            _git(root, "rev-parse", "--verify", candidate)
        except subprocess.CalledProcessError:
            continue
        return candidate
    return None


def changed_files_against_dev(root: Path, rev: str | None = None) -> list[str] | None:
    """Files changed since the ``dev`` merge base.

    ``None`` means this tree has no git metadata and no gate sidecar, which is
    an archived snapshot. That is not a failure by itself.
    """
    root = Path(root)
    if _git_available(root):
        base_ref = _dev_ref(root)
        if base_ref is None:
            branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
            if branch == "dev" and not rev:
                return []
            raise RuntimeError("dev merge base is unavailable; fetch origin/dev")
        head = rev.strip() if rev else "HEAD"
        merge_base = _git(root, "merge-base", head, base_ref).strip()
        names = _git(root, "diff", "--name-only", merge_base, head).splitlines()
        extra: list[str] = []
        if not rev:
            extra.extend(_git(root, "diff", "--name-only", "HEAD").splitlines())
            extra.extend(_git(root, "ls-files", "--others", "--exclude-standard").splitlines())
        return sorted({name.strip() for name in [*names, *extra] if name.strip()})

    sidecar = root / SIDECAR_NAME
    if sidecar.is_file():
        return [line.strip() for line in sidecar.read_text().splitlines() if line.strip()]
    return None


def _artifact_changed(artifact: MigrationArtifact, changed: set[str]) -> bool:
    if artifact.key == "startup:apply_schema":
        return "backend/app/schema.py" in changed
    return any(path in changed for path in artifact.paths if path != "backend/app/schema.py")


def _test_file(root: Path, rel: str) -> Path | None:
    for path in (root / "backend" / rel, root / rel):
        if path.is_file():
            return path
    return None


def _node_skip_reason(root: Path, node_id: str) -> str | None:
    match = _NODE.match(node_id)
    if match is None:
        return f"{node_id} is not a collected contract test"
    path = _test_file(root, match.group("path"))
    if path is None:
        return f"{node_id} is not a collected contract test"
    try:
        tree = ast.parse(path.read_text(), filename=str(path))
    except SyntaxError:
        return f"{node_id} is not a collected contract test"
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == match.group("name"):
            mark = _skip_mark(node)
            if mark:
                return f"{node_id} is marked {mark}"
            return None
    return f"{node_id} is not a collected contract test"


def _skip_mark(node: ast.FunctionDef) -> str | None:
    for decorator in node.decorator_list:
        name = _decorator_mark(decorator)
        if name in _SKIP_MARKS:
            return name
    return None


def _decorator_mark(decorator: ast.expr) -> str | None:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    parts: list[str] = []
    while isinstance(target, ast.Attribute):
        parts.append(target.attr)
        target = target.value
    if isinstance(target, ast.Name):
        parts.append(target.id)
    parts.reverse()
    if parts[-1:] and parts[-1] in _SKIP_MARKS and "mark" in parts:
        return parts[-1]
    return None


def _node_exists(root: Path, node_id: str) -> bool:
    return _node_skip_reason(root, node_id) is None


def contract_check(
    *,
    root: Path,
    changed_files: list[str],
    collected: set[str] | None = None,
    passed: set[str] | None = None,
    registry: dict[str, tuple[str, ...]] | None = None,
) -> list[str]:
    registry = MIGRATION_CONTRACTS if registry is None else registry
    changed = set(changed_files)
    errors: list[str] = []
    required: dict[str, tuple[str, ...]] = {}

    try:
        artifacts = discover_migration_artifacts(root)
    except UnparseableRevision as exc:
        return [str(exc)]

    for artifact in artifacts:
        if not _artifact_changed(artifact, changed):
            continue
        tests = registry.get(artifact.key)
        if not tests:
            errors.append(f"{artifact.key} changed without a registered contract test")
            continue
        required[artifact.key] = tests

    for key, tests in required.items():
        for node_id in tests:
            skip_reason = _node_skip_reason(root, node_id)
            if skip_reason and ("marked skip" in skip_reason or "marked skipif" in skip_reason or "marked xfail" in skip_reason):
                errors.append(f"{key} contract test {skip_reason}")
                continue
            if collected is None:
                if skip_reason:
                    errors.append(f"{key} contract test {node_id} is not collected")
            elif node_id not in collected:
                errors.append(f"{key} contract test {node_id} was not collected")
            if passed is not None and node_id not in passed:
                errors.append(f"{key} contract test {node_id} did not pass")
    return errors


def live_contract_errors(
    *,
    root: Path,
    collected: set[str] | None = None,
    passed: set[str] | None = None,
    registry: dict[str, tuple[str, ...]] | None = None,
    rev: str | None = None,
) -> list[str]:
    try:
        changed = changed_files_against_dev(root, rev=rev)
    except RuntimeError as exc:
        return [str(exc)]
    if changed is None:
        return ["archived snapshot has neither git metadata nor a changed-files sidecar"]
    return contract_check(
        root=root,
        changed_files=changed,
        collected=collected,
        passed=passed,
        registry=registry,
    )


def write_changed_files_sidecar(root: Path, destination: Path, rev: str | None = None) -> None:
    changed = changed_files_against_dev(root, rev=rev)
    if changed is None:
        raise RuntimeError("cannot write changed-files sidecar without git metadata")
    destination.write_text("" if not changed else "\n".join(changed) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--rev", default="")
    parser.add_argument("--write-changed-files", default="")
    parser.add_argument("--write-only", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root)
    rev = args.rev.strip() or None
    if args.write_changed_files:
        try:
            write_changed_files_sidecar(root, Path(args.write_changed_files), rev=rev)
        except RuntimeError as exc:
            print("migration contract check failed:", file=sys.stderr)
            print(f"  {exc}", file=sys.stderr)
            return 1
        if args.write_only:
            print("migration contract changed-files sidecar written")
            return 0
    errors = live_contract_errors(root=root, rev=rev)
    if errors:
        print("migration contract check failed:", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return 1
    print("migration contract check ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
