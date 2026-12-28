#!/usr/bin/env bash
# Pre-review quality gate. Runs three independent suites on one commit SHA
# and publishes one combined result. Exit 0 = PASS.
#
#   scripts/pre-review.sh                      # this checkout's HEAD
#   scripts/pre-review.sh --rev <sha>          # that commit
#   scripts/pre-review.sh --suite gate --rev <sha>
#   scripts/pre-review.sh --suite frontend --rev <sha>
#   scripts/pre-review.sh --suite mcp --rev <sha>
#   make pre-review REV=<sha>
#
# Suites:
#   gate      make gate-rev REV=<sha>   (backend + e2e, disposable gate Postgres)
#   frontend  npm ci && npm test        (Vitest)
#   mcp       pytest in mcp-server      (all MCP test modules + pinned pipeline)
#
# A backend tree cache hit (~/parse-dev/gate/passed/<tree>) may skip rebuilding
# the gate. It never certifies frontend or MCP. An empty collection fails.
# Never touches the live lab database.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
JUDGE=(python3 "$ROOT/ops/gate/pre_review.py")
REV=""
SUITE="all"
WORKDIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rev) REV="$2"; shift 2 ;;
    --suite) SUITE="$2"; shift 2 ;;
    --tree) WORKDIR="$(cd "$2" && pwd)"; shift 2 ;;
    -h|--help) sed -n 2,20p "$0"; exit 0 ;;
    *) echo "pre-review: unknown arg $1" >&2; exit 2 ;;
  esac
done

if [[ -n "${SKIP_PYTEST:-}" && "${SKIP_PYTEST}" != "0" ]]; then
  echo "pre-review: SKIP_PYTEST is set; refusing to certify a skipped backend suite" >&2
  exit 1
fi
unset SKIP_PYTEST || true

TREE_ROOT="${WORKDIR:-$ROOT}"
PORCELAIN=""
if [[ -n "$REV" ]]; then
  SHA="$(git -C "$TREE_ROOT" rev-parse "$REV^{commit}")"
  TREE_ID="$(git -C "$TREE_ROOT" rev-parse "$REV^{tree}")"
else
  SHA="$(git -C "$TREE_ROOT" rev-parse HEAD)"
  PORCELAIN="$(git -C "$TREE_ROOT" status --porcelain)"
  TREE_ID="$(git -C "$TREE_ROOT" rev-parse 'HEAD^{tree}')"
fi
STAMP_OK=0
if python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pre_review import certification_stamp_allowed; raise SystemExit(0 if certification_stamp_allowed(rev=sys.argv[2], porcelain=sys.argv[3]) else 1)' "$ROOT/ops/gate" "$REV" "$PORCELAIN"; then
  STAMP_OK=1
fi
SHORT="$(git -C "$TREE_ROOT" rev-parse --short "$SHA")"
LOG_DIR="${NMR_GATE_LOG_DIR:-$HOME/parse-dev/gate}"
RUN_DIR="$LOG_DIR/pre-review/$SHA"
mkdir -p "$RUN_DIR" "$LOG_DIR/passed-pre-review"

# Snapshot the commit (or the working tree when --rev is omitted).
SRC="$(mktemp -d /tmp/nmr-pre-review-src.XXXXXX)"
cleanup() {
  [[ "$SRC" == /tmp/nmr-pre-review-src.* ]] && rm -rf "$SRC"
}
trap cleanup EXIT
if [[ -n "$REV" ]]; then
  git -C "$TREE_ROOT" archive "$SHA" | tar -x -C "$SRC"
else
  (cd "$TREE_ROOT" && git ls-files -z -co --exclude-standard) | python3 -c '
import os, shutil, sys
src, dst = sys.argv[1], sys.argv[2]
for rel in sys.stdin.buffer.read().decode().split("\0"):
    path = os.path.join(src, rel)
    if not rel or not os.path.isfile(path):
        continue
    target = os.path.join(dst, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copy2(path, target)
' "$TREE_ROOT" "$SRC"
fi

judge_suite() {
  local kind="$1" rc="$2" log="$3"
  set +e
  "${JUDGE[@]}" judge --kind "$kind" --exit-code "$rc" --output "$log" >"$log.judge"
  local jrc=$?
  set -e
  local collected
  collected="$(sed -n 's/^collected=//p' "$log.judge" | tail -n 1)"
  collected="${collected:-0}"
  if [[ $jrc -eq 0 ]]; then
    echo "1,$collected,$(tr '\n' ' ' <"$log.judge" | sed 's/ *$//')"
  else
    echo "0,$collected,$(tr '\n' ' ' <"$log.judge" | sed 's/ *$//')"
  fi
}

run_gate() {
  local log="$RUN_DIR/gate.log"
  if [[ "$STAMP_OK" == "1" && -n "$TREE_ID" && -f "$LOG_DIR/passed/$TREE_ID" ]]; then
    echo "pre-review: backend tree $TREE_ID already passed the gate; frontend and MCP still run" | tee "$log" >&2
    echo "1,1,backend tree cache"
    return 0
  fi
  if [[ "$STAMP_OK" != "1" ]]; then
    echo "pre-review: dirty tree; not reusing a HEAD gate stamp" >&2
  fi
  set +e
  if [[ -n "$REV" ]]; then
    NMR_GATE_LOG_DIR="$LOG_DIR" make -C "$ROOT" gate-rev REV="$SHA" >"$log" 2>&1
  else
    NMR_GATE_LOG_DIR="$LOG_DIR" "$ROOT/scripts/gate.sh" --tree "$TREE_ROOT" >"$log" 2>&1
  fi
  local rc=$?
  set -e
  cat "$log" >&2
  judge_suite gate "$rc" "$log"
}

run_frontend() {
  local log="$RUN_DIR/frontend.log"
  set +e
  (
    cd "$SRC/frontend"
    npm ci
    npm test
  ) >"$log" 2>&1
  local rc=$?
  set -e
  cat "$log" >&2
  judge_suite vitest "$rc" "$log"
}

ensure_mcp_python() {
  local venv="$RUN_DIR/venv-mcp"
  if [[ ! -x "$venv/bin/python" ]]; then
    python3 -m venv "$venv"
    "$venv/bin/pip" install -q -r "$SRC/mcp-server/requirements.txt" pytest==8.3.4
  fi
  echo "$venv/bin/python"
}

run_mcp() {
  local log="$RUN_DIR/mcp.log"
  local collect_log="$RUN_DIR/mcp.collect.log"
  local pin_root="${PARSE_PIPELINE_ROOT:-}"
  set +e
  if [[ -z "$pin_root" ]]; then
    pin_root="$("$ROOT/scripts/checkout-pipeline-pin.sh" "$RUN_DIR/pipeline" 2>"$RUN_DIR/pipeline.err")"
    local prc=$?
    if [[ $prc -ne 0 ]]; then
      cat "$RUN_DIR/pipeline.err" | tee "$log" >&2
      echo "0,0,pipeline pin failed"
      return 0
    fi
  else
    if ! "${JUDGE[@]}" pin-check --root "$pin_root" >"$RUN_DIR/pipeline.err" 2>&1; then
      cat "$RUN_DIR/pipeline.err" | tee "$log" >&2
      echo "0,0,pipeline pin failed"
      return 0
    fi
  fi
  set -e

  local py
  py="$(ensure_mcp_python)"
  set +e
  (
    cd "$SRC/mcp-server"
    export PARSE_PIPELINE_ROOT="$pin_root"
    export PARSE_SQLITE="$RUN_DIR/mcp-runs/checkpoints.sqlite"
    mkdir -p "$RUN_DIR/mcp-runs"
    unset DATABASE_URL TEST_DATABASE_URL || true
    "$py" -m pytest --collect-only -q --override-ini addopts=
  ) >"$collect_log" 2>&1
  local crc=$?
  "${JUDGE[@]}" mcp-collect --output "$collect_log" --tests-dir "$SRC/mcp-server/tests"
  local mrc=$?
  if [[ $crc -ne 0 || $mrc -ne 0 ]]; then
    cat "$collect_log" | tee "$log" >&2
    echo "0,0,MCP collection failed"
    return 0
  fi
  (
    cd "$SRC/mcp-server"
    export PARSE_PIPELINE_ROOT="$pin_root"
    export PARSE_SQLITE="$RUN_DIR/mcp-runs/checkpoints.sqlite"
    mkdir -p "$RUN_DIR/mcp-runs"
    unset DATABASE_URL TEST_DATABASE_URL || true
    "$py" -m pytest -p no:cacheprovider -rfE
  ) >"$log" 2>&1
  local rc=$?
  set -e
  cat "$collect_log" >&2
  cat "$log" >&2
  judge_suite pytest "$rc" "$log"
}

publish() {
  local gate_row="$1" frontend_row="$2" mcp_row="$3"
  set +e
  "${JUDGE[@]}" combine --sha "$SHA" --gate "$gate_row" --frontend "$frontend_row" --mcp "$mcp_row" | tee "$RUN_DIR/summary.txt"
  local rc=$?
  set -e
  if [[ $rc -eq 0 && "$STAMP_OK" == "1" ]]; then
    echo "$SHORT $RUN_DIR/summary.txt" >"$LOG_DIR/passed-pre-review/$TREE_ID"
    echo "$SHORT $RUN_DIR/summary.txt" >"$LOG_DIR/passed-pre-review/$SHA"
  elif [[ $rc -eq 0 ]]; then
    echo "pre-review: dirty tree; not writing passed-pre-review stamps" >&2
  fi
  return $rc
}

suite_exit() {
  local row="$1"
  [[ "$row" == 1,* ]]
}

case "$SUITE" in
  gate) suite_exit "$(run_gate | tail -n 1)"; exit $? ;;
  frontend) suite_exit "$(run_frontend | tail -n 1)"; exit $? ;;
  mcp) suite_exit "$(run_mcp | tail -n 1)"; exit $? ;;
  all) ;;
  *) echo "pre-review: suite must be gate, frontend, mcp, or all" >&2; exit 2 ;;
esac

echo "pre-review: sha=$SHA tree=$TREE_ID"
GATE_ROW="$(run_gate | tail -n 1)"
FRONTEND_ROW="$(run_frontend | tail -n 1)"
MCP_ROW="$(run_mcp | tail -n 1)"
publish "$GATE_ROW" "$FRONTEND_ROW" "$MCP_ROW"
