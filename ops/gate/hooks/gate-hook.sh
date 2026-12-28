#!/usr/bin/env bash
# Installed by scripts/install-gate-hooks.sh as pre-merge-commit and pre-push.
#
# pre-merge-commit: a merge commit onto dev, staging or main runs pre-review
#   on the merge result (the index) before the commit is written.
# pre-push: every branch push, including feature branches, runs pre-review
#   on each pushed commit unless that exact git tree already passed all three
#   suites (~/parse-dev/gate/passed-pre-review/<tree>).
#
# A backend-only gate cache (~/parse-dev/gate/passed/<tree>) never skips
# frontend or MCP. Fast-forward merges create no commit and skip
# pre-merge-commit; pre-push still catches them. `git --no-verify` bypasses
# both: don't, unless the CEO says so, and say so in the commit or push note.
set -euo pipefail

HOOK="$(basename "$0")"
TOP="$(git rev-parse --show-toplevel)"
COMMON="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
MAIN="$(dirname "$COMMON")"
GATED_RE='^(dev|staging|main)$'
LOG_DIR="${NMR_GATE_LOG_DIR:-$HOME/parse-dev/gate}"
PASSED_PRE_REVIEW="$LOG_DIR/passed-pre-review"

pre_review_script() {
  if [[ -x "$TOP/scripts/pre-review.sh" ]]; then echo "$TOP/scripts/pre-review.sh"
  elif [[ -x "$MAIN/scripts/pre-review.sh" ]]; then echo "$MAIN/scripts/pre-review.sh"
  else echo "gate-hook: scripts/pre-review.sh not found; refusing" >&2; exit 1; fi
}

case "$HOOK" in
  pre-merge-commit)
    branch="$(git symbolic-ref --short -q HEAD || true)"
    [[ "$branch" =~ $GATED_RE ]] || exit 0
    tree="$(git write-tree)"
    if [[ -f "$PASSED_PRE_REVIEW/$tree" ]]; then
      echo "gate-hook: merge tree already passed pre-review"; exit 0
    fi
    echo "gate-hook: merge into $branch, running pre-review on the merge result"
    # Staged merge result: gate the tree, then the three suites on HEAD after commit
    # would miss the index. Run the suites against the working tree snapshot.
    "$(pre_review_script)" --tree "$TOP"
    ;;
  pre-push)
    zero="0000000000000000000000000000000000000000"
    rc=0
    while read -r local_ref local_sha remote_ref remote_sha; do
      [[ "$local_sha" == "$zero" ]] && continue
      [[ "$remote_ref" == refs/heads/* ]] || continue
      branch="${remote_ref#refs/heads/}"
      tree="$(git rev-parse "$local_sha^{tree}")"
      stamp="$PASSED_PRE_REVIEW/$tree"
      if [[ -f "$stamp" ]]; then
        recorded="$(awk '{print $1}' "$stamp")"
        if [[ "$recorded" == "${local_sha:0:7}" || "$recorded" == "$local_sha" ]]; then
          echo "gate-hook: ${local_sha:0:7} -> $branch already passed pre-review"; continue
        fi
        echo "gate-hook: stamp for $tree does not match ${local_sha:0:7}; running pre-review"
      fi
      echo "gate-hook: push ${local_sha:0:7} -> $branch, running pre-review"
      "$(pre_review_script)" --tree "$TOP" --rev "$local_sha" </dev/null || rc=1
    done
    exit $rc
    ;;
  *) echo "gate-hook: unknown hook name $HOOK" >&2; exit 1 ;;
esac
