#!/usr/bin/env bash
# unit_drift.sh SRC DEST — exit 0 when the installed systemd unit (DEST) runs
# what the release ships (SRC), 1 when it differs, 2 on usage errors.
#
# Ignored on purpose, because they are not drift:
#   * comments and blank lines;
#   * Description= (display text only);
#   * gunicorn's --workers N, which administrators set with
#     `clientst0r-root-helper web-workers N` (it rewrites the installed unit).
# Everything else — ExecStart flags such as --timeout, bind address, limits,
# environment — still counts, so a release that changes them is reported.
set -u
[ $# -eq 2 ] && [ -f "$1" ] && [ -f "$2" ] || { echo "usage: $0 SRC DEST" >&2; exit 2; }
normalise() {
    grep -vE '^\s*(#|$)' "$1" \
        | grep -vE '^\s*Description=' \
        | sed -E 's/--workers([ =])[0-9]+/--workers\1N/'
}
diff -q <(normalise "$1") <(normalise "$2") >/dev/null 2>&1
