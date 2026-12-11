#!/usr/bin/env bash
# Regenerate requirements-lock.txt from requirements.txt (every package pinned with its sha256 hashes).
#
#     bash scripts/lock_requirements.sh            # needs pip-tools 7.x on PATH or in $LOCK_PIP_COMPILE
#
# Run with Python 3.12 on Linux x86_64 (the Docker image and the supported installs). pip-tools is not an
# application dependency: install it in a separate, throwaway venv, never in the application's venv.
set -euo pipefail
cd "$(dirname "$0")/.."
LOCK_PIP_COMPILE="${LOCK_PIP_COMPILE:-pip-compile}"
command -v "$LOCK_PIP_COMPILE" >/dev/null 2>&1 || { echo "pip-compile not found (set LOCK_PIP_COMPILE)" >&2; exit 2; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
"$LOCK_PIP_COMPILE" --quiet --generate-hashes --allow-unsafe --strip-extras --no-header \
    -o "$tmp/lock.txt" requirements.txt
# Keep the explanatory header (the comment block at the top of the current file).
{ sed -n '/^#/!q;p' requirements-lock.txt 2>/dev/null; cat "$tmp/lock.txt"; } > "$tmp/new.txt"
mv "$tmp/new.txt" requirements-lock.txt
python3 scripts/check_requirements_lock.py
