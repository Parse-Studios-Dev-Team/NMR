"""Pre-review quality gate: three suites on one SHA, fail closed.

Backend tree cache may skip rebuilding the backend+e2e gate. It never
certifies the frontend or MCP suites. An empty collection is a failure.
A missing or wrong pipeline pin is a failure.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

PIPELINE_PIN = "945d0daea51245be2d6638621ce92ac669295672"
MCP_TEST_MODULE_COUNT = 36
SUITES: tuple[str, ...] = ("gate", "frontend", "mcp")

_PYTEST_COLLECTED = re.compile(r"collected (\d+) items?")
_PYTEST_COLLECT_ONLY = re.compile(r"(\d+) tests? collected")
_PYTEST_NO_TESTS = re.compile(r"no tests ran", re.IGNORECASE)
_PYTEST_PASSED = re.compile(r"(\d+) passed")
_PYTEST_QUIET_MODULE = re.compile(r"^[\w./-]+\.py: (\d+)\s*$", re.MULTILINE)
_VITEST_TESTS = re.compile(r"Tests\s+(?:(\d+) failed \| )?(\d+) passed")
_VITEST_NONE = re.compile(r"No test files found", re.IGNORECASE)
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PYTEST_NODE = re.compile(r"^(?P<path>\S+\.py)::\S+", re.MULTILINE)
_GATE_PYTEST_SKIPPED = re.compile(r"pytest skipped|SKIP_PYTEST", re.IGNORECASE)


class CombinedReport:
    def __init__(self, ok: bool, text: str) -> None:
        self.ok = ok
        self.text = text


def suite_is_green(*, exit_code: int, collected: int) -> bool:
    return exit_code == 0 and collected > 0


def parse_pytest_collected(output: str) -> int:
    match = _PYTEST_COLLECTED.search(output)
    if match:
        return int(match.group(1))
    match = _PYTEST_COLLECT_ONLY.search(output)
    if match:
        return int(match.group(1))
    if _PYTEST_NO_TESTS.search(output):
        return 0
    match = _PYTEST_PASSED.search(output)
    if match:
        return int(match.group(1))
    quiet = _PYTEST_QUIET_MODULE.findall(output)
    if quiet:
        return sum(int(count) for count in quiet)
    return 0


def strip_ansi(output: str) -> str:
    return _ANSI.sub("", output)


def parse_vitest_collected(output: str) -> int:
    output = strip_ansi(output)
    if _VITEST_NONE.search(output):
        return 0
    match = _VITEST_TESTS.search(output)
    if not match:
        return 0
    failed = int(match.group(1) or 0)
    passed = int(match.group(2))
    return failed + passed


def certification_stamp_allowed(*, rev: str, porcelain: str) -> bool:
    """Dirty trees may run, but they must not read or write HEAD stamps.

    ``--rev`` archives an immutable commit, so a dirty caller checkout does
    not change what was tested.
    """
    if rev.strip():
        return True
    return porcelain.strip() == ""


def gate_pytest_collected(output: str) -> int:
    """Backend tests the gate log proves actually ran. Skipped pytest is 0."""
    text = strip_ansi(output)
    if _GATE_PYTEST_SKIPPED.search(text):
        return 0
    if "== pytest" not in text and "PASS pytest" not in text:
        return 0
    match = _PYTEST_PASSED.search(text)
    if not match:
        return 0
    return int(match.group(1))


def backend_tree_cache_certifies(suite: str) -> bool:
    return suite == "gate"


def combine_suite_results(*, sha: str, results: dict) -> CombinedReport:
    lines = [f"PRE-REVIEW sha={sha}"]
    ok = True
    for suite in SUITES:
        row = results.get(suite)
        if row is None:
            ok = False
            lines.append(f"  {suite}: FAIL missing result")
            continue
        suite_ok = bool(row.get("ok")) and int(row.get("collected") or 0) > 0
        if not suite_ok:
            ok = False
        status = "PASS" if suite_ok else "FAIL"
        detail = row.get("detail") or ""
        collected = row.get("collected")
        lines.append(f"  {suite}: {status} collected={collected} {detail}".rstrip())
    lines.append("PRE-REVIEW PASS" if ok else "PRE-REVIEW FAIL")
    return CombinedReport(ok=ok, text="\n".join(lines) + "\n")


def pipeline_pin_error(root: Path, pin: str) -> str | None:
    egress = Path(root) / "pipeline" / "privacy" / "egress.py"
    if not Path(root).is_dir() or not egress.is_file():
        return f"real egress missing; pinned commit {pin} must run, not skip"
    try:
        head = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.STDOUT,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        return f"pipeline git HEAD unreadable; pinned commit {pin} must run ({exc})"
    if head != pin:
        return f"pipeline HEAD {head} is not pinned commit {pin}"
    try:
        dirty = subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain"],
            text=True,
            stderr=subprocess.STDOUT,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        return f"pipeline git status unreadable; pinned commit {pin} must run ({exc})"
    if dirty.strip():
        return f"pipeline checkout is dirty; pinned commit {pin} must run, not skip"
    return None


def mcp_modules_on_disk(tests_dir: Path) -> list[Path]:
    return sorted(Path(tests_dir).glob("test_*.py"))


def mcp_collection_error(collect_output: str, tests_dir: Path) -> str | None:
    modules = mcp_modules_on_disk(tests_dir)
    if len(modules) < MCP_TEST_MODULE_COUNT:
        return (
            f"expected at least {MCP_TEST_MODULE_COUNT} MCP test modules on disk, "
            f"found {len(modules)}"
        )
    counts: dict[str, int] = {}
    for match in _PYTEST_NODE.finditer(collect_output):
        name = Path(match.group("path")).name
        counts[name] = counts.get(name, 0) + 1
    empty = [path.name for path in modules if counts.get(path.name, 0) < 1]
    if empty:
        return "MCP modules collected 0 tests: " + ", ".join(empty)
    return None


def _cmd_pin_check(args: argparse.Namespace) -> int:
    error = pipeline_pin_error(Path(args.root), args.pin)
    if error:
        print(error, file=sys.stderr)
        return 1
    print(f"pipeline pin ok {args.pin}")
    return 0


def _cmd_judge(args: argparse.Namespace) -> int:
    output = Path(args.output).read_text() if args.output else sys.stdin.read()
    if args.kind == "pytest":
        collected = parse_pytest_collected(output)
    elif args.kind == "vitest":
        collected = parse_vitest_collected(output)
    elif args.kind == "gate":
        collected = gate_pytest_collected(output)
    else:
        print(f"unknown kind {args.kind}", file=sys.stderr)
        return 2
    ok = suite_is_green(exit_code=args.exit_code, collected=collected)
    print(f"collected={collected}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def _cmd_mcp_collect(args: argparse.Namespace) -> int:
    output = Path(args.output).read_text()
    error = mcp_collection_error(output, Path(args.tests_dir))
    if error:
        print(error, file=sys.stderr)
        return 1
    print(f"mcp modules ok count={len(mcp_modules_on_disk(Path(args.tests_dir)))}")
    return 0


def _cmd_combine(args: argparse.Namespace) -> int:
    results = {}
    for suite in SUITES:
        raw = getattr(args, suite)
        # format: ok,collected,detail
        ok_s, collected_s, *detail = raw.split(",", 2)
        results[suite] = {
            "ok": ok_s == "1",
            "collected": int(collected_s),
            "detail": detail[0] if detail else "",
        }
    report = combine_suite_results(sha=args.sha, results=results)
    sys.stdout.write(report.text)
    return 0 if report.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    pin = sub.add_parser("pin-check")
    pin.add_argument("--root", required=True)
    pin.add_argument("--pin", default=PIPELINE_PIN)
    pin.set_defaults(func=_cmd_pin_check)

    judge = sub.add_parser("judge")
    judge.add_argument("--kind", choices=("pytest", "vitest", "gate"), required=True)
    judge.add_argument("--exit-code", type=int, required=True)
    judge.add_argument("--output")
    judge.set_defaults(func=_cmd_judge)

    collect = sub.add_parser("mcp-collect")
    collect.add_argument("--output", required=True)
    collect.add_argument("--tests-dir", required=True)
    collect.set_defaults(func=_cmd_mcp_collect)

    combine = sub.add_parser("combine")
    combine.add_argument("--sha", required=True)
    combine.add_argument("--gate", required=True)
    combine.add_argument("--frontend", required=True)
    combine.add_argument("--mcp", required=True)
    combine.set_defaults(func=_cmd_combine)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
