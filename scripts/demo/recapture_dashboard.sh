#!/usr/bin/env bash
# Recapture every documentation image that shows the dashboard (Phase 152),
# from both manifests, then rebuild docs/screenshots.md and the guide figure
# blocks. Re-run it whenever the dashboard changes.
#
#   DEMO_DIR=/var/tmp/clientst0r-demo DEMO_PORT=8099 \
#     bash scripts/demo/recapture_dashboard.sh
#
# Uses the demo database already in $DEMO_DIR (build one with
# `scripts/demo/recapture.sh --rebuild` or scripts/demo/setup_demo.py). If a
# server is already answering on $DEMO_PORT it is used as is; otherwise one
# is started for the run and stopped afterwards. A server that was started
# before the code changed must be restarted first (it runs with --noreload).
#
# Environment: DEMO_DIR (required), DEMO_PORT (default 8099), PYTHON,
# PLAYWRIGHT_PYTHONPATH (as for recapture.sh).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
: "${DEMO_DIR:?set DEMO_DIR to the demo instance directory (outside the repository)}"
case "$DEMO_DIR" in "$ROOT"*) echo "DEMO_DIR must be outside the repository" >&2; exit 2;; esac
[ -f "$DEMO_DIR/demo.sqlite3" ] || { echo "no demo database in $DEMO_DIR" >&2; exit 2; }
DEMO_PORT="${DEMO_PORT:-8099}"
PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  if [ -x "$ROOT/venv/bin/python" ]; then PYTHON="$ROOT/venv/bin/python"; else PYTHON=python3; fi
fi
export DEMO_DIR DJANGO_SETTINGS_MODULE=demo_settings PYTHONUNBUFFERED=1
export PYTHONPATH="scripts/demo:.${PLAYWRIGHT_PYTHONPATH:+:$PLAYWRIGHT_PYTHONPATH}"
BASE="http://127.0.0.1:$DEMO_PORT"

# The entries that show the dashboard page (github set, then guide set).
GITHUB=(client-dashboard-light client-dashboard-dark global-dashboard-dark dashboard-customise-light
        dashboard-map-popup-light dashboard-connected-services-light dashboard-admin-dark
        dashboard-technician-light phone-dashboard-dark phone-drawer-dark update-badge-light
        command-palette-dark recent-menu-dark)
GUIDES=(guide-dashboard guide-x1-what-dashboard guide-dash-global guide-dash-customer guide-dash-map
        guide-dash-services guide-dash-edit guide-dash-phone)

if ! curl -fsS -o /dev/null "$BASE/health/" 2>/dev/null; then
  LOG="$DEMO_DIR/runserver-dashboard.log"
  AXES_COOLOFF_TIME=1 AXES_FAILURE_LIMIT=5 AGIT8OR_CONNECT_ENABLED=True \
    AGIT8OR_CONNECT_PUBLIC_URL=https://desk.beaconmanaged.example setsid "$PYTHON" manage.py runserver \
    "127.0.0.1:$DEMO_PORT" --settings=demo_settings --noreload >"$LOG" 2>&1 &
  SERVER=$!
  trap 'kill -- -"$SERVER" 2>/dev/null || kill "$SERVER" 2>/dev/null || true' EXIT
  for _ in $(seq 1 120); do curl -fsS -o /dev/null "$BASE/health/" 2>/dev/null && break; sleep 1; done
  curl -fsS -o /dev/null "$BASE/health/" || { echo "demo server did not start; see $LOG" >&2; exit 1; }
fi

# The map remembers where each user left it (locations.DashboardMapView); a
# popup capture pans it. Forget the saved views before each pass so every
# capture starts from the map's own fit of the sites.
clear_map_views() {
  "$PYTHON" -c "import os, django; django.setup()
from django.conf import settings
assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR']), 'not the demo database'
from locations.models import DashboardMapView
DashboardMapView.objects.all().delete()"
}

status=0
clear_map_views
"$PYTHON" scripts/capture_screenshots.py --out docs/images/github --base "$BASE" --only "${GITHUB[@]}" || status=$?
clear_map_views
"$PYTHON" scripts/capture_screenshots.py --manifest scripts/guide_screenshots.json --out docs/images/guides \
  --base "$BASE" --only "${GUIDES[@]}" || status=$?
"$PYTHON" scripts/build_gallery.py || status=$?
"$PYTHON" scripts/guide_figures.py || status=$?
exit $status
