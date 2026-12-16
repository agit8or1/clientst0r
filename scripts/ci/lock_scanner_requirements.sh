#!/usr/bin/env bash
# Regenerate scripts/ci/scanner-requirements.txt, the hash-locked CI scanner environment (semgrep, bandit, ruff,
# pip-audit, cyclonedx-bom), from scripts/ci/scanner-requirements.in and the security overrides in
# scripts/ci/scanner-overrides.txt (roadmap 117.110).
#
#     bash scripts/ci/lock_scanner_requirements.sh                  # keep current pins, apply .in / override changes
#     bash scripts/ci/lock_scanner_requirements.sh --upgrade        # move every package to its newest allowed release
#     bash scripts/ci/lock_scanner_requirements.sh --upgrade-package <name>
#
# Needs uv (https://docs.astral.sh/uv/) on PATH or in $LOCK_UV, in a throwaway venv: pip-compile has no way to
# override a dependency that a package pins exactly, which semgrep does for mcp. The lock targets CPython 3.12 on
# x86_64 Linux (CI) and is also installed on 3.13. CI installs it with `pip install --require-hashes --no-deps`, so
# every package, including transitive ones, must be in the lock with its sha256 hashes.
set -euo pipefail
cd "$(dirname "$0")/../.."
UV="${LOCK_UV:-uv}"
command -v "$UV" >/dev/null 2>&1 || { echo "uv not found (set LOCK_UV)" >&2; exit 2; }
out=scripts/ci/scanner-requirements.txt
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
# Start from the current lock so unchanged packages keep their versions and hashes unless asked to upgrade.
awk 'body || !/^#/ { body = 1; print }' "$out" > "$tmp"
"$UV" pip compile scripts/ci/scanner-requirements.in \
    --override scripts/ci/scanner-overrides.txt \
    --generate-hashes --no-header --python-version 3.12 --python-platform x86_64-manylinux_2_28 \
    -o "$tmp" "$@" >/dev/null
{ awk '!/^#/ { exit } { print }' "$out"; cat "$tmp"; } > "$out.new"
mv "$out.new" "$out"
python3 - "$out" <<'PY'
import re, sys
text = open(sys.argv[1]).read()
pins = re.findall(r'^[A-Za-z0-9_.-]+==\S+', text, re.M)
hashed = re.findall(r'^[A-Za-z0-9_.-]+==\S+ \\\n\s+--hash=sha256:', text, re.M)
if not pins or len(pins) != len(hashed):
    sys.exit(f'{sys.argv[1]}: {len(pins)} pins, {len(hashed)} with hashes')
print(f'{sys.argv[1]}: {len(pins)} packages, all hash-pinned')
PY
