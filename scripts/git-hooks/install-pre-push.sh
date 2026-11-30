#!/bin/bash
# Adds the roadmap reconciliation call to the repository's pre-push hook, keeping whatever the hook already does.
set -e
HOOK="$(git rev-parse --git-common-dir)/hooks/pre-push"
MARK='# roadmap-reconciliation'
if [ -f "$HOOK" ] && grep -q "$MARK" "$HOOK"; then
    echo "pre-push already runs the roadmap reconciliation"; exit 0
fi
if [ ! -f "$HOOK" ]; then
    printf '#!/bin/bash\nexit 0\n' > "$HOOK"
fi
tmp="$(mktemp)"
{
    head -n 1 "$HOOK"
    cat <<'BLOCK'
# roadmap-reconciliation: block pushes whose roadmap or development statistics are not reconciled
_roadmap_input="$(cat)"
if [ -x "$(git rev-parse --show-toplevel)/scripts/git-hooks/pre-push-roadmap.sh" ]; then
    printf '%s\n' "$_roadmap_input" | "$(git rev-parse --show-toplevel)/scripts/git-hooks/pre-push-roadmap.sh" || exit 1
fi
BLOCK
    tail -n +2 "$HOOK"
} > "$tmp"
cat "$tmp" > "$HOOK"; rm -f "$tmp"; chmod +x "$HOOK"
echo "pre-push now runs scripts/git-hooks/pre-push-roadmap.sh first"
