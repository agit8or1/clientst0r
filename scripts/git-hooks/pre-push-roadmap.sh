#!/bin/bash
# Roadmap reconciliation before a push (CLAUDE.md "Roadmap discipline").
# Called by the pre-push hook with the hook's stdin (<local ref> <local sha> <remote ref> <remote sha> per line).
# For each branch pushed, checks the pushed commit itself (not the working tree): records valid, generated files
# current, and nothing removed compared with what the remote had (or origin/main for a new branch).
# Install: scripts/git-hooks/install-pre-push.sh. Never bypass with --no-verify for a code change.
set -u
ROOT="$(git rev-parse --show-toplevel)"
SCRIPT="$ROOT/scripts/roadmap_dashboard.py"
[ -f "$SCRIPT" ] || exit 0
ZERO=0000000000000000000000000000000000000000
status=0
while read -r local_ref local_sha remote_ref remote_sha; do
    case "$remote_ref" in refs/heads/*) ;; *) continue ;; esac
    [ "$local_sha" = "$ZERO" ] && continue   # branch deletion
    if [ "$remote_sha" != "$ZERO" ] && git cat-file -e "$remote_sha^{commit}" 2>/dev/null; then
        base="$remote_sha"
    else
        base="$(git merge-base "$local_sha" origin/main 2>/dev/null || true)"
    fi
    echo "Roadmap reconciliation: ${remote_ref#refs/heads/} at ${local_sha:0:9}${base:+ against ${base:0:9}}"
    if [ -n "$base" ]; then
        python3 "$SCRIPT" --ref "$local_sha" --compare "$base" || status=1
    else
        python3 "$SCRIPT" --ref "$local_sha" || status=1
    fi
done
if [ "$status" -ne 0 ]; then
    echo "Push blocked: reconcile docs/ROADMAP.md, run python3 scripts/roadmap_dashboard.py and commit the result." >&2
fi
exit "$status"
