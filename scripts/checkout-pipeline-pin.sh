#!/usr/bin/env bash
# Check out parse-langgraph-pipeline at the pin required by
# mcp-server/tests/test_real_egress_nmr570.py. A missing or wrong pin fails.
# Never skip the proof.
#
#   scripts/checkout-pipeline-pin.sh /tmp/parse-langgraph-pipeline
#
# Env:
#   PARSE_PIPELINE_ROOT  existing checkout; verified, not replaced
#   NMR_PIPELINE_REPO    clone URL (default: Origin parse-langgraph-pipeline)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIN="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pre_review import PIPELINE_PIN; print(PIPELINE_PIN)' "$ROOT/ops/gate")"
DEST="${1:-}"
REPO_URL="${NMR_PIPELINE_REPO:-https://origin.cursor.com/parsestudios/parse-langgraph-pipeline.git}"

if ! command -v git >/dev/null 2>&1; then
  echo "pipeline-pin: git is required; pinned commit $PIN must run, not skip" >&2
  exit 1
fi

verify() {
  local root="$1"
  python3 "$ROOT/ops/gate/pre_review.py" pin-check --root "$root" --pin "$PIN" >&2
}

if [[ -n "${PARSE_PIPELINE_ROOT:-}" ]]; then
  verify "$PARSE_PIPELINE_ROOT"
  echo "$PARSE_PIPELINE_ROOT"
  exit 0
fi

if [[ -z "$DEST" ]]; then
  echo "pipeline-pin: destination path required" >&2
  exit 2
fi

if [[ -d "$DEST/.git" ]]; then
  chmod -R u+w "$DEST" || true
  git -C "$DEST" fetch --quiet origin "$PIN" || git -C "$DEST" fetch --quiet origin
  git -C "$DEST" checkout --quiet --detach "$PIN"
else
  rm -rf "$DEST"
  # Prefer an unauthenticated clone. CI always sets GITHUB_TOKEN, and that
  # token is not valid on every forge that hosts the pipeline.
  if ! git clone --quiet "$REPO_URL" "$DEST"; then
    if [[ -z "${GITHUB_TOKEN:-}" ]]; then
      echo "pipeline-pin: clone failed; pinned commit $PIN must run, not skip" >&2
      exit 1
    fi
    rm -rf "$DEST"
    AUTH_URL="${REPO_URL/https:\/\//https://x-access-token:${GITHUB_TOKEN}@}"
    git clone --quiet "$AUTH_URL" "$DEST"
  fi
  git -C "$DEST" checkout --quiet --detach "$PIN"
fi

verify "$DEST"
# Read-only after the pin is verified. Tests import; they do not write.
chmod -R a-w "$DEST" || true
echo "$DEST"
