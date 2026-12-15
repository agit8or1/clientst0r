#!/usr/bin/env bash
# Regenerate the hash-locked dependency files (every package pinned with its sha256 hashes):
#   requirements-lock.txt           from requirements.txt            (the core set)
#   requirements-graphql-lock.txt   from requirements-graphql.txt    (optional GraphQL API, roadmap 117.82)
#   requirements-optional-lock.txt  from requirements-optional.txt   (optional LDAP / AD, roadmap 117.82)
#   requirements-build-lock.txt     from requirements-build.txt      (build dependencies of source builds, 117.16)
#
#     bash scripts/lock_requirements.sh            # needs pip-tools 7.x on PATH or in $LOCK_PIP_COMPILE
#
# Run with Python 3.12 on Linux x86_64 (the Docker image and the supported installs). pip-tools is not an
# application dependency: install it in a separate, throwaway venv, never in the application's venv.
# Resolving python-ldap builds it from source: install libldap2-dev and libsasl2-dev first.
#
# The optional sets are compiled with the core lock as a constraint, so a package both need resolves to the core
# lock's version (a conflict fails here), and then only the packages the core lock does not already pin are kept.
# They are installed together with it: pip install --require-hashes -r requirements-lock.txt -r <optional lock>.
set -euo pipefail
cd "$(dirname "$0")/.."
LOCK_PIP_COMPILE="${LOCK_PIP_COMPILE:-pip-compile}"
command -v "$LOCK_PIP_COMPILE" >/dev/null 2>&1 || { echo "pip-compile not found (set LOCK_PIP_COMPILE)" >&2; exit 2; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
compile() {  # compile <output> <requirements file> [pip-compile options...]
    local out=$1 reqs=$2
    shift 2
    "$LOCK_PIP_COMPILE" --quiet --generate-hashes --allow-unsafe --strip-extras --no-header "$@" \
        -o "$out" "$reqs"
}
keep_header() {  # keep_header <lock file> <new body>: the explanatory comment block at the top survives
    { sed -n '/^#/!q;p' "$1" 2>/dev/null; cat "$2"; } > "$tmp/new.txt"
    mv "$tmp/new.txt" "$1"
}

compile "$tmp/lock.txt" requirements.txt
keep_header requirements-lock.txt "$tmp/lock.txt"

for pair in requirements-graphql-lock.txt:requirements-graphql.txt \
            requirements-optional-lock.txt:requirements-optional.txt; do
    lock=${pair%%:*} reqs=${pair#*:}
    compile "$tmp/opt.txt" "$reqs" -c requirements-lock.txt
    # Drop every entry (requirement line, its hashes and its "# via" comments) the core lock already pins.
    python3 - requirements-lock.txt "$tmp/opt.txt" > "$tmp/only.txt" <<'PY'
import re, sys
name = lambda line: re.sub(r'[-_.]+', '-', re.split(r'[=<>!~ \[;]', line, 1)[0]).lower()
core = {name(l) for l in open(sys.argv[1]) if l[:1].isalnum()}
keep = True
for line in open(sys.argv[2]):
    if line[:1].isalnum():
        keep = name(line) not in core
    if keep:
        sys.stdout.write(line)
PY
    keep_header "$lock" "$tmp/only.txt"
done
# Build dependencies (roadmap 117.16): what pip installs into the isolated build environment of a source build
# (mysqlclient, python-ldap, maxminddb on 3.13). Every --require-hashes install passes this file as
# PIP_BUILD_CONSTRAINT; constrained by the core lock so a shared package (setuptools, packaging) is the same version.
# When a new source build needs another build dependency, add it to requirements-build.txt.
compile "$tmp/build.txt" requirements-build.txt -c requirements-lock.txt
sed -i 's|^\(\s*#\s*\)-c .*requirements-lock\.txt$|\1-c requirements-lock.txt|' "$tmp/build.txt"
keep_header requirements-build-lock.txt "$tmp/build.txt"
python3 scripts/check_requirements_lock.py
