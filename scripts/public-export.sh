#!/usr/bin/env bash
# Build a local public tree from a git ref. Never creates a remote and never pushes.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$ROOT"
SKIP_SCANNERS=0

usage() {
  echo "usage: scripts/public-export.sh [--repo DIR] [--skip-scanners] REF OUTPUT_DIR" >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)
      REPO="$2"
      shift 2
      ;;
    --skip-scanners)
      SKIP_SCANNERS=1
      shift
      ;;
    -h|--help)
      usage
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "unknown flag: $1" >&2
      usage
      ;;
    *)
      break
      ;;
  esac
done

[[ $# -eq 2 ]] || usage
REF="$1"
OUT="$2"

case "$OUT" in
  *://*|git@*)
    echo "refusing to write to a remote: $OUT" >&2
    exit 2
    ;;
esac
if [[ "$REF" == "push" || "$OUT" == "push" ]]; then
  echo "this script does not push" >&2
  exit 2
fi
if [[ -e "$OUT" ]]; then
  echo "output already exists: $OUT" >&2
  exit 2
fi

DENYLIST="${NMR_EXPORT_DENYLIST:-$ROOT/scripts/public-export.denylist.local}"
if [[ ! -f "$DENYLIST" ]]; then
  echo "export denylist file is missing" >&2
  exit 1
fi

mkdir -p "$OUT"
git -C "$REPO" archive --format=tar "$REF" | tar -x -C "$OUT"

# A denylist source file in the archive is a failed export, not an exemption.
python3 "$ROOT/scripts/public_export_scan.py" sources "$OUT"

# Path exclusion walks the tree in Python. macOS /bin/bash 3.2 cannot recurse
# `**` patterns, and a failed exclusion must not leave those files in the tree.
EXCLUDE_FILE="$ROOT/scripts/public-export.exclude"
if [[ ! -f "$EXCLUDE_FILE" ]]; then
  echo "export exclude file is missing" >&2
  exit 1
fi
python3 "$ROOT/scripts/public_export_scan.py" exclude "$OUT" --exclude "$EXCLUDE_FILE"
LOCAL_EXCLUDE="${NMR_EXPORT_EXCLUDE:-}"
if [[ -z "$LOCAL_EXCLUDE" && -f "$ROOT/scripts/public-export.exclude.local" ]]; then
  LOCAL_EXCLUDE="$ROOT/scripts/public-export.exclude.local"
fi
if [[ -n "$LOCAL_EXCLUDE" ]]; then
  if [[ ! -f "$LOCAL_EXCLUDE" ]]; then
    echo "export exclude file is missing" >&2
    exit 1
  fi
  python3 "$ROOT/scripts/public_export_scan.py" exclude "$OUT" --exclude "$LOCAL_EXCLUDE"
  python3 "$ROOT/scripts/public_export_scan.py" exclude-check "$OUT" --exclude "$LOCAL_EXCLUDE"
fi
python3 "$ROOT/scripts/public_export_scan.py" exclude-check "$OUT" --exclude "$EXCLUDE_FILE"

# Private AGENTS.md stays in the lab tree. The public export ships the
# public-safe agent guide, plus a one-line CLAUDE.md that points at it.
rm -f "$OUT/AGENTS.md" "$OUT/CLAUDE.md"
cp "$ROOT/scripts/public-agents.md" "$OUT/AGENTS.md"
printf '%s\n' 'See [AGENTS.md](./AGENTS.md).' > "$OUT/CLAUDE.md"
# Keep a committed root CONTRIBUTING.md when the archive already has one.
# Fall back to the public contributing guide for older refs.
if [[ ! -f "$OUT/CONTRIBUTING.md" ]]; then
  cp "$ROOT/scripts/public-contributing.md" "$OUT/CONTRIBUTING.md"
fi
for required in LICENSE SECURITY.md CONTRIBUTING.md AGENTS.md CLAUDE.md; do
  if [[ ! -f "$OUT/$required" ]]; then
    echo "public export is missing $required" >&2
    exit 1
  fi
done

python3 "$ROOT/scripts/public_export_scan.py" transform "$OUT" --denylist "$DENYLIST"
python3 "$ROOT/scripts/public_export_scan.py" sweep "$OUT" --allowlist "$ROOT/scripts/public-export.allowlist" --denylist "$DENYLIST"

if [[ "$SKIP_SCANNERS" -eq 0 ]]; then
  gitleaks detect --no-git --no-banner --redact --source "$OUT" --config "$ROOT/scripts/public-export.gitleaks.toml"
  if ! trufflehog filesystem "$OUT" --no-verification --no-update --json > "$OUT.trufflehog.json"; then
    echo "trufflehog failed" >&2
    exit 1
  fi
  if ! python3 "$ROOT/scripts/public_export_scan.py" trufflehog "$OUT" "$OUT.trufflehog.json" --allowlist "$ROOT/scripts/public-export.scanner-allowlist"; then
    exit 1
  fi
  echo "gitleaks and trufflehog: no non-allowlisted findings"
fi

echo "public export written to $OUT"
