"""Named-string sweep and text transforms for a public export tree.

Terms live in a gitignored local denylist (or NMR_EXPORT_DENYLIST). This
file does not contain them, and it does not exempt itself.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import sys
from pathlib import Path

SKIP_SUFFIXES = {
    ".png",
    ".pdf",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".ico",
    ".zip",
    ".gz",
    ".webp",
    ".gif",
    ".jpg",
    ".jpeg",
}
REVIEW_SUFFIXES = {".png", ".pdf"}
DENYLIST_SOURCE_PREFIX = "public-export.denylist"


def default_denylist_path() -> Path:
    env = (os.environ.get("NMR_EXPORT_DENYLIST") or "").strip()
    if env:
        return Path(env)
    return Path(__file__).with_name("public-export.denylist.local")


def load_denylist(
    path: Path,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[tuple[str, str], ...], set[tuple[str, str]]]:
    """Load substring terms, word terms, replacements, and allow rules."""
    if not path.is_file():
        raise FileNotFoundError(path)
    substrings: list[str] = []
    words: list[str] = []
    replacements: list[tuple[str, str]] = []
    allowed: set[tuple[str, str]] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        kind, _, payload = stripped.partition("\t")
        kind = kind.strip()
        payload = payload.strip()
        if kind == "substring" and payload:
            substrings.append(payload)
        elif kind == "word" and payload:
            words.append(payload)
        elif kind == "replace" and "\t" in payload:
            old, new = payload.split("\t", 1)
            if old:
                replacements.append((old, new))
        elif kind == "allow" and "\t" in payload:
            rel, term = payload.split("\t", 1)
            rel = rel.strip().replace("\\", "/")
            term = term.strip()
            if rel and term:
                allowed.add((rel, term.casefold()))
    return tuple(substrings), tuple(words), tuple(replacements), allowed


def load_allowlist(path: Path) -> set[tuple[str, str]]:
    allowed: set[tuple[str, str]] = set()
    if not path.is_file():
        return allowed
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "\t" not in stripped:
            continue
        rel, term = stripped.split("\t", 1)
        allowed.add((rel.strip().replace("\\", "/"), term.strip().casefold()))
    return allowed


def load_exclude_rules(path: Path) -> tuple[str, ...]:
    """Load path-exclusion rules from a committed or local exclude file."""
    if not path.is_file():
        raise FileNotFoundError(path)
    rules: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        rule = raw.split("#", 1)[0].strip().replace("\\", "/")
        if rule:
            rules.append(rule)
    return tuple(rules)


def _normalize_rule(rule: str) -> str:
    return rule.strip().replace("\\", "/").rstrip("/")


def rule_matches(rel: str, rule: str) -> bool:
    """Return True when a relative export path matches an exclude rule.

    `**` is handled here so macOS Bash 3.2 does not need globstar.
    """
    path = rel.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    pattern = _normalize_rule(rule)
    if not path or not pattern:
        return False
    if path == pattern or path.startswith(pattern + "/"):
        return True
    if pattern.startswith("**/"):
        rest = pattern[3:]
        if not rest:
            return True
        parts = path.split("/")
        for index in range(len(parts)):
            candidate = "/".join(parts[index:])
            if candidate == rest or candidate.startswith(rest + "/"):
                return True
            if any(char in rest for char in "*?[") and fnmatch.fnmatch(candidate, rest):
                return True
        return False
    if any(char in pattern for char in "*?["):
        return fnmatch.fnmatch(path, pattern)
    return False


def excluded_paths(root: Path, rules: tuple[str, ...]) -> list[str]:
    """Relative paths still in the tree that match any exclude rule."""
    if not root.exists():
        return []
    found: list[str] = []
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if any(rule_matches(rel, rule) for rule in rules):
            found.append(rel)
    return sorted(found)


def apply_excludes(root: Path, rules: tuple[str, ...]) -> int:
    """Delete every path that matches an exclude rule. Returns the delete count."""
    matches = excluded_paths(root, rules)
    removed = 0
    for rel in sorted(matches, key=lambda item: item.count("/"), reverse=True):
        target = root / rel
        if not target.exists() and not target.is_symlink():
            continue
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
        removed += 1
    leftover = excluded_paths(root, rules)
    if leftover:
        raise RuntimeError("excluded path remains: " + leftover[0])
    return removed


def denylist_sources(root: Path) -> list[str]:
    """Relative paths of denylist source files inside an export tree."""
    if not root.exists():
        return []
    found: list[str] = []
    for path in root.rglob("*"):
        if path.is_file() and path.name.startswith(DENYLIST_SOURCE_PREFIX):
            found.append(path.relative_to(root).as_posix())
    return sorted(found)


def _is_text(path: Path) -> bool:
    if path.suffix.lower() in SKIP_SUFFIXES:
        return False
    sample = path.read_bytes()[:8192]
    return b"\x00" not in sample


def transform_tree(root: Path, replacements: tuple[tuple[str, str], ...] | None = None) -> int:
    """Rewrite lab names in text files. Returns the number of files changed."""
    pairs = replacements if replacements is not None else load_denylist(default_denylist_path())[2]
    changed = 0
    for path in root.rglob("*"):
        if not path.is_file() or not _is_text(path):
            continue
        text = path.read_text(encoding="utf-8", errors="surrogateescape")
        updated = text
        for old, new in pairs:
            updated = updated.replace(old, new)
        if updated != text:
            path.write_text(updated, encoding="utf-8", errors="surrogateescape")
            changed += 1
    return changed


def _term_pattern(term: str, *, word: bool) -> re.Pattern[str]:
    body = re.escape(term)
    if word:
        body = rf"\b{body}\b"
    return re.compile(body, re.IGNORECASE)


def sweep(
    root: Path,
    allowlist: set[tuple[str, str]],
    *,
    substrings: tuple[str, ...] | None = None,
    words: tuple[str, ...] | None = None,
) -> tuple[list[str], list[str]]:
    """Return (hits, review paths). A hit is `path:line:term`.

    Terms are required. This function does not skip the scanner, the
    allowlist, or its tests.
    """
    if substrings is None or words is None:
        loaded_sub, loaded_words, _replacements, extra_allow = load_denylist(default_denylist_path())
        if substrings is None:
            substrings = loaded_sub
        if words is None:
            words = loaded_words
        allowlist = set(allowlist) | extra_allow
    hits: list[str] = []
    review: list[str] = []
    patterns = [(_term_pattern(term, word=False), term) for term in substrings]
    patterns.extend((_term_pattern(term, word=True), term) for term in words)
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if path.suffix.lower() in REVIEW_SUFFIXES:
            review.append(rel)
        if not _is_text(path):
            continue
        lines = path.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
        for number, line in enumerate(lines, start=1):
            for pattern, term in patterns:
                if pattern.search(line) is None:
                    continue
                if (rel, term.casefold()) in allowlist:
                    continue
                hits.append(f"{rel}:{number}:{term}")
    return hits, review


def unexpected_trufflehog(report: Path, allowlist: set[tuple[str, str]], root: Path) -> list[str]:
    """Findings whose file and detector are not on the scanner allowlist."""
    unexpected: list[str] = []
    if not report.is_file():
        return ["trufflehog report missing"]
    for line in report.read_text(encoding="utf-8").splitlines():
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        detector = obj.get("DetectorName")
        if not detector:
            continue
        filesystem = ((obj.get("SourceMetadata") or {}).get("Data") or {}).get("Filesystem") or {}
        raw_path = filesystem.get("file") or filesystem.get("File") or ""
        try:
            rel = Path(raw_path).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel = raw_path
        if (rel, str(detector).casefold()) not in allowlist:
            unexpected.append(f"{rel}:{detector}")
    return unexpected


def _flag(argv: list[str], name: str) -> str | None:
    if name not in argv:
        return None
    index = argv.index(name)
    if index + 1 >= len(argv):
        return None
    return argv[index + 1]


def _flags(argv: list[str], name: str) -> list[str]:
    values: list[str] = []
    index = 0
    while index < len(argv):
        if argv[index] == name and index + 1 < len(argv):
            values.append(argv[index + 1])
            index += 2
            continue
        index += 1
    return values


def _exclude_rules_from_argv(argv: list[str]) -> tuple[str, ...]:
    files = _flags(argv, "--exclude")
    if not files:
        files = [str(Path(__file__).with_name("public-export.exclude"))]
    rules: list[str] = []
    for raw in files:
        rules.extend(load_exclude_rules(Path(raw)))
    return tuple(rules)


def _denylist_from_argv(argv: list[str]) -> Path:
    flagged = _flag(argv, "--denylist")
    if flagged:
        return Path(flagged)
    return default_denylist_path()


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] not in {
        "transform",
        "sweep",
        "trufflehog",
        "sources",
        "exclude",
        "exclude-check",
    }:
        print(
            "usage: public_export_scan.py transform|sweep|sources|trufflehog|exclude|exclude-check "
            "ROOT [REPORT] [--allowlist FILE] [--denylist FILE] [--exclude FILE]",
            file=sys.stderr,
        )
        return 2
    root = Path(argv[2]).resolve()
    if argv[1] in {"exclude", "exclude-check"}:
        try:
            rules = _exclude_rules_from_argv(argv)
        except FileNotFoundError:
            print("export exclude file is missing", file=sys.stderr)
            return 1
        if argv[1] == "exclude":
            try:
                removed = apply_excludes(root, rules)
            except OSError as exc:
                print(f"exclusion failed: {exc}", file=sys.stderr)
                return 1
            except RuntimeError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"excluded paths: {removed}")
            return 0
        leftover = excluded_paths(root, rules)
        if leftover:
            print("excluded path remains", file=sys.stderr)
            for rel in leftover:
                print(rel, file=sys.stderr)
            return 1
        print("excluded paths remaining: 0")
        return 0
    if argv[1] == "sources":
        found = denylist_sources(root)
        if found:
            print("denylist source file is in the export", file=sys.stderr)
            for rel in found:
                print(rel, file=sys.stderr)
            return 1
        print("denylist source files: 0")
        return 0
    allow_path = Path(__file__).with_name("public-export.allowlist")
    flagged_allow = _flag(argv, "--allowlist")
    if flagged_allow:
        allow_path = Path(flagged_allow)
    if argv[1] == "trufflehog":
        report = Path(argv[3])
        unexpected = unexpected_trufflehog(report, load_allowlist(allow_path), root)
        if unexpected:
            print(f"trufflehog findings: {len(unexpected)}")
            for hit in unexpected:
                print(hit)
            return 1
        print("trufflehog findings: 0")
        return 0
    try:
        substrings, words, replacements, extra_allow = load_denylist(_denylist_from_argv(argv))
    except FileNotFoundError:
        print("export denylist file is missing", file=sys.stderr)
        return 1
    if argv[1] == "transform":
        print(f"transformed {transform_tree(root, replacements)} files")
        return 0
    allowlist = load_allowlist(allow_path) | extra_allow
    hits, review = sweep(root, allowlist, substrings=substrings, words=words)
    review_path = root.parent / f"{root.name}.manual-review.txt"
    review_path.write_text("\n".join(review) + ("\n" if review else ""), encoding="utf-8")
    print(f"manual review files: {len(review)} ({review_path})")
    if hits:
        print(f"named-string hits: {len(hits)}")
        for hit in hits:
            print(hit)
        return 1
    print("named-string hits: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
