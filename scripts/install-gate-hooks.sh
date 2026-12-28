#!/usr/bin/env bash
# Install the gate hooks (pre-merge-commit + pre-push) into this repo's shared
# hooks dir, so every worktree gets them. Refuses to overwrite a hook it did
# not install; re-running updates its own hooks.
#
#   scripts/install-gate-hooks.sh            # install / update
#   scripts/install-gate-hooks.sh --check    # report what is installed
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/ops/gate/hooks/gate-hook.sh"
HOOKS_PATH="$(git -C "$ROOT" config --get core.hooksPath || true)"
if [[ -n "$HOOKS_PATH" ]]; then
  echo "install-gate-hooks: core.hooksPath is set ($HOOKS_PATH); install there by hand" >&2
  exit 1
fi
DEST="$(cd "$(git -C "$ROOT" rev-parse --git-common-dir)" && pwd)/hooks"
MARK="# nmr-gate-hook"

status=0
for hook in pre-merge-commit pre-push; do
  target="$DEST/$hook"
  if [[ "${1:-}" == "--check" ]]; then
    if [[ -f "$target" ]] && grep -q "$MARK" "$target"; then echo "installed  $target"
    elif [[ -e "$target" ]]; then echo "foreign    $target"; status=1
    else echo "missing    $target"; status=1; fi
    continue
  fi
  if [[ -e "$target" ]] && ! grep -q "$MARK" "$target"; then
    echo "install-gate-hooks: $target exists and is not ours; leaving it alone" >&2
    status=1; continue
  fi
  mkdir -p "$DEST"
  { echo "#!/usr/bin/env bash"; echo "$MARK (from ops/gate/hooks/gate-hook.sh)"; tail -n +2 "$SRC"; } >"$target"
  chmod 755 "$target"
  echo "installed $target"
done
exit $status
