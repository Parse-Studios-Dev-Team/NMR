#!/usr/bin/env bash
# NMR staging gate (lab). Builds the backend from a source tree, starts a
# throwaway postgres + backend in their own compose project, seeds demo data,
# runs the NMR flow end to end plus the forecast invariants, runs pytest,
# tears it all down. Exit 0 = PASS, nonzero = FAIL.
#
#   scripts/gate.sh                       # gate this checkout
#   scripts/gate.sh --tree /tmp/nmr-old   # gate another tree with these scripts
#   scripts/gate.sh --rev <commit>        # gate a commit (git archive, no checkout)
#   make gate
#
# Env: NMR_GATE_PORT (default 18110), NMR_GATE_KEEP=1 to leave the stack up
# for debugging (you then run: docker compose -p <project> down).
# A PASS on a clean tree or a --rev records the git tree id under
# ~/parse-dev/gate/passed/ so the hooks do not rebuild an identical tree.
# Never touches the live lab stack (nmr_v2_*), staging 8788, or any volume.
set -euo pipefail

HARNESS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TREE="$HARNESS"
REV=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tree) TREE="$(cd "$2" && pwd)"; shift 2 ;;
    --rev) REV="$2"; shift 2 ;;
    --skip-pytest) SKIP_PYTEST=1; shift ;;
    -h|--help) sed -n 2,17p "$0"; exit 0 ;;
    *) echo "gate: unknown arg $1" >&2; exit 2 ;;
  esac
done

# Per-run secrets. Compose reads these; they are not committed literals.
NMR_GATE_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
NMR_GATE_AGENT_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
NMR_GATE_VAULT_KEY="$(python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
export NMR_GATE_SECRET_KEY NMR_GATE_AGENT_SECRET NMR_GATE_VAULT_KEY

PORT="${NMR_GATE_PORT:-18110}"
case "$PORT" in
  8010|8788|8793|8795|8797|5432|5433|3010|8091)
    echo "gate: port $PORT belongs to the live lab or staging, refusing" >&2; exit 2 ;;
esac
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "gate: port $PORT is already in use, set NMR_GATE_PORT" >&2; exit 2
fi

DIRTY=""
TREE_ID=""
if [[ -n "$REV" ]]; then
  SHA="$(git -C "$TREE" rev-parse --short "$REV^{commit}")"
  TREE_ID="$(git -C "$TREE" rev-parse "$REV^{tree}")"
else
  SHA="$(git -C "$TREE" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  if [[ -n "$(git -C "$TREE" status --porcelain 2>/dev/null)" ]]; then
    DIRTY="+dirty"
    # Staged-only changes (e.g. a merge in progress) still have a stable tree id.
    if git -C "$TREE" diff --quiet 2>/dev/null && \
       [[ -z "$(git -C "$TREE" ls-files -o --exclude-standard)" ]]; then
      TREE_ID="$(git -C "$TREE" write-tree)"
    fi
  else
    TREE_ID="$(git -C "$TREE" rev-parse 'HEAD^{tree}' 2>/dev/null || true)"
  fi
fi
PROJECT="nmr-gate-$$"
# Snapshot the tree: tracked + untracked-not-ignored files as they sit in the
# working tree. Ignored files (.env, node_modules, .venv) never reach Docker.
SRC="$(mktemp -d /tmp/nmr-gate-src.XXXXXX)"
COMPOSE=(docker compose -p "$PROJECT" -f "$HARNESS/ops/gate/docker-compose.gate.yml")
# Backend tests import the MCP server. Customer-mode reads need the pinned
# pipeline checkout. A missing or wrong pin fails the gate.
if [[ -n "${PARSE_PIPELINE_ROOT:-}" ]]; then
  python3 "$HARNESS/ops/gate/pre_review.py" pin-check --root "$PARSE_PIPELINE_ROOT"
  PIPELINE_ROOT="$PARSE_PIPELINE_ROOT"
else
  PIPELINE_ROOT="$("$HARNESS/scripts/checkout-pipeline-pin.sh" "/tmp/nmr-gate-pipeline-$$")"
fi
export NMR_GATE_PROJECT="$PROJECT" NMR_GATE_PORT="$PORT" NMR_GATE_TREE="$SRC" \
       NMR_GATE_HARNESS="$HARNESS" NMR_GATE_TAG="$PROJECT" \
       NMR_GATE_PIPELINE="$PIPELINE_ROOT"
LOG_DIR="${NMR_GATE_LOG_DIR:-$HOME/parse-dev/gate}"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/gate-$(date +%Y%m%d-%H%M%S)-$SHA.log"

teardown() {
  local rc=$?
  if [[ "${NMR_GATE_KEEP:-0}" == "1" ]]; then
    echo "gate: NMR_GATE_KEEP=1, leaving project $PROJECT up"
  else
    # Only this gate project. Data lives on tmpfs, so there is no volume to remove.
    "${COMPOSE[@]}" --profile run down --remove-orphans >>"$LOG" 2>&1 || true
    docker image rm "nmr-gate-backend:$PROJECT" "nmr-gate-runner:$PROJECT" >>"$LOG" 2>&1 || true
    [[ "$SRC" == /tmp/nmr-gate-src.* ]] && rm -rf "$SRC"
    if [[ "${PIPELINE_ROOT:-}" == /tmp/nmr-gate-pipeline-* ]]; then
      chmod -R u+w "$PIPELINE_ROOT" 2>/dev/null || true
      rm -rf "$PIPELINE_ROOT"
    fi
  fi
  if [[ $rc -eq 0 ]]; then
    if [[ -n "$TREE_ID" && "${SKIP_PYTEST:-0}" != "1" ]]; then
      mkdir -p "$LOG_DIR/passed" && echo "$SHA$DIRTY $LOG" >"$LOG_DIR/passed/$TREE_ID"
    fi
    echo "GATE PASS  tree=$TREE sha=$SHA$DIRTY  log=$LOG"
  else
    echo "GATE FAIL  tree=$TREE sha=$SHA$DIRTY  rc=$rc  log=$LOG"
  fi
  exit $rc
}
trap teardown EXIT
trap 'exit 130' INT TERM

step() { echo "gate: $*"; echo "== $* ($(date +%T))" >>"$LOG"; }

step "snapshot $TREE ${REV:+rev }($SHA$DIRTY)"
if [[ -n "$REV" ]]; then
  git -C "$TREE" archive "$REV" | tar -x -C "$SRC"
else
(cd "$TREE" && git ls-files -z -co --exclude-standard) | python3 -c '
import os, shutil, sys
src, dst = sys.argv[1], sys.argv[2]
for rel in sys.stdin.buffer.read().decode().split("\0"):
    path = os.path.join(src, rel)
    if not rel or not os.path.isfile(path):
        continue
    target = os.path.join(dst, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copy2(path, target)
' "$TREE" "$SRC"
fi
[[ -f "$SRC/backend/Dockerfile" ]] || { echo "gate: $TREE has no backend/Dockerfile"; exit 2; }
[[ ! -e "$SRC/.env" ]] || { echo "gate: refusing, .env reached the snapshot"; exit 2; }

CONTRACT_WRITER="$TREE/backend/tests/migration_contract_check.py"
CONTRACT_CHECK="$SRC/backend/tests/migration_contract_check.py"
if [[ -f "$CONTRACT_CHECK" ]]; then
  step "migration contract check against the dev merge base"
  WRITE_ARGS=(--root "$TREE" --write-changed-files "$SRC/.nmr-dev-merge-base-changed-files" --write-only)
  if [[ -n "$REV" ]]; then
    WRITE_ARGS+=(--rev "$REV")
  fi
  if [[ -f "$CONTRACT_WRITER" ]]; then
    python3 "$CONTRACT_WRITER" "${WRITE_ARGS[@]}"
  else
    python3 "$CONTRACT_CHECK" "${WRITE_ARGS[@]}"
  fi
  python3 "$CONTRACT_CHECK" --root "$SRC"
fi

step "build backend + runner"
"${COMPOSE[@]}" --profile run build >>"$LOG" 2>&1

step "start throwaway postgres + backend (project $PROJECT, 127.0.0.1:$PORT)"
"${COMPOSE[@]}" up -d --wait postgres backend >>"$LOG" 2>&1

run() { "${COMPOSE[@]}" --profile run run --rm --no-deps -T runner "$@"; }

step "seed demo data"
run python -m app.demo_seed --base-url http://backend:8000 >>"$LOG" 2>&1

FAILED=0
step "end-to-end flow + forecast invariants"
set +e
run python /gate/gate_flow.py 2>&1 | grep -v '^ Container ' | tee -a "$LOG"
frc=${PIPESTATUS[0]}
set -e
[[ $frc -eq 0 ]] || FAILED=1

if [[ "${SKIP_PYTEST:-0}" != "1" ]]; then
  step "pytest"
  set +e
  collect_out="$(run sh -c 'cd /repo/backend && python -m pytest --collect-only -q' 2>&1)"
  crc=$?
  printf '%s\n' "$collect_out" >>"$LOG"
  collected="$(printf '%s\n' "$collect_out" | python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pre_review import parse_pytest_collected; print(parse_pytest_collected(sys.stdin.read()))' "$HARNESS/ops/gate")"
  run sh -c 'cd /repo/backend && python -m pytest -p no:cacheprovider -rfE' >>"$LOG" 2>&1
  prc=$?
  set -e
  { sed -n '/^== pytest/,$p' "$LOG" | grep -E '(passed|failed|error)[^a-z]*.* in [0-9.]+s|^(FAILED|ERROR) ' | tail -n 15 | sed 's/^/  pytest: /'; } || true
  if [[ $crc -ne 0 || "${collected:-0}" -eq 0 ]]; then
    echo "FAIL pytest (collected ${collected:-0} tests)"
    FAILED=1
  elif [[ $prc -eq 0 ]]; then
    echo "PASS pytest"
  else
    echo "FAIL pytest (rc=$prc)"
    FAILED=1
  fi
fi

exit $FAILED
