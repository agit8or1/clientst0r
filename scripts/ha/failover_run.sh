#!/bin/bash
# HA failover test (roadmap 59.12): two application hosts behind nginx, two
# scheduler runners, one MariaDB; continuous two-factor sign-ins and page loads
# while host A is killed (SIGKILL) and restarted, then a scheduler runner is
# killed in the middle of a task. scripts/ha/evaluate.py gives the verdict.
#
# The two "hosts" are two gunicorn instances on one CI runner (ports 8001 and
# 8002) with separate per-host cache directories; killing every process of one
# is what the balancer and the other host see when a host dies. Runs from the
# repository root after migrate, collectstatic and the seeds (see
# .github/workflows/ha-failover.yml). CI only: it writes .env-style settings
# through the environment and uses disposable data.
#
#   HA_RUN_DIR=/tmp/ha bash scripts/ha/failover_run.sh
set -euo pipefail

RUN=${HA_RUN_DIR:?}
PY=${HA_PYTHON:-venv/bin/python}
LEASE=${SCHEDULER_LEASE_SECONDS:-30}
LOOP=${HA_LOOP_SECONDS:-10}
WORKERS=${HA_WORKERS:-6}
mkdir -p "$RUN/nginx-tmp"

now() { python3 -c 'import time; print(f"{time.time():.3f}")'; }
stamp() { python3 -u -c '
import sys, time
for line in sys.stdin:
    sys.stdout.write(f"{time.time():.3f} {line}")
    sys.stdout.flush()'; }

start_web() {   # name port
    RATELIMIT_CACHE_DIR="$RUN/ratelimit-$1" UPDATE_PROGRESS_DIR="$RUN/run-$1" \
    "$PY" -m gunicorn config.wsgi:application -b "127.0.0.1:$2" --workers 2 --timeout 120 \
        --access-logfile "$RUN/access-$1.log" --access-logformat '%(t)s "%(r)s" %(s)s' \
        --error-logfile "$RUN/gunicorn-$1.log" --daemon --pid "$RUN/gunicorn-$1.pid"
    for _ in $(seq 1 60); do
        if curl -fsS "http://127.0.0.1:$2/health/ready/" > /dev/null 2>&1; then echo "host $1 ready on :$2"; return 0; fi
        sleep 1
    done
    echo "host $1 did not become ready"; tail -50 "$RUN/gunicorn-$1.log"; return 1
}

sched_loop() {  # name
    while [ ! -f "$RUN/stop-sched-$1" ]; do
        RATELIMIT_CACHE_DIR="$RUN/ratelimit-$1" UPDATE_PROGRESS_DIR="$RUN/run-$1" \
            "$PY" -u manage.py run_scheduler 2>&1 | stamp >> "$RUN/sched-$1.log" || true
        sleep "$LOOP"
    done
}

# --- load balancer: the compose HA config with the upstreams pointed at the two hosts
sed -e 's#server app:8000#server 127.0.0.1:8001#' -e 's#server app-2:8000#server 127.0.0.1:8002#' \
    -e 's#listen 80;#listen 8080;#' -e "s#alias /app/static/;#alias $PWD/static_collected/;#" \
    docker/nginx/ha/clientst0r-ha.conf > "$RUN/lb.conf"
cat > "$RUN/nginx.conf" <<NGINX
worker_processes 1;
pid $RUN/nginx.pid;
error_log $RUN/nginx-error.log warn;
events { worker_connections 1024; }
http {
    access_log $RUN/nginx-access.log;
    client_body_temp_path $RUN/nginx-tmp/body;
    proxy_temp_path $RUN/nginx-tmp/proxy;
    fastcgi_temp_path $RUN/nginx-tmp/fastcgi;
    uwsgi_temp_path $RUN/nginx-tmp/uwsgi;
    scgi_temp_path $RUN/nginx-tmp/scgi;
    include $RUN/lb.conf;
}
NGINX

start_web a 8001
start_web b 8002
nginx -e "$RUN/nginx-error.log" -c "$RUN/nginx.conf" -p "$RUN"
curl -fsS http://127.0.0.1:8080/health/ready/ && echo " <- through the balancer"

sched_loop a & SCHED_A=$!
sched_loop b & SCHED_B=$!

T_START=$(now)
"$PY" scripts/ha/load_driver.py --base http://127.0.0.1:8080 --state "$RUN/state.json" \
    --events "$RUN/events.jsonl" --stop-file "$RUN/stop-load" --workers "$WORKERS" \
    > "$RUN/load.log" 2>&1 & LOAD=$!

echo "phase 1: both hosts, both runners (75 s)"; sleep 75
T_WEB_KILL=$(now)
echo "phase 2: SIGKILL every process of host A"
pkill -9 -f "gunicorn.*127.0.0.1:8001" || true
sleep 75
echo "phase 3: host A restarted"
# Taken before the start: host A's own readiness probes and the balancer's first
# requests to it come right after, and belong to "after the restart".
T_WEB_RESTART=$(now)
start_web a 8001
sleep 45

echo "phase 4: runner A replaced by a runner that hangs in a task"
touch "$RUN/stop-sched-a"; wait "$SCHED_A" || true
T_CLAIM=""
for _ in $(seq 1 60); do
    "$PY" -u manage.py shell -c "exec(open('scripts/ha/stuck_runner.py').read())" \
        > >(stamp >> "$RUN/stuck.log") 2>&1 & STUCK=$!
    for _ in $(seq 1 30); do
        if grep -q 'STUCK-IN ' "$RUN/stuck.log" 2>/dev/null; then T_CLAIM=$(now); break 2; fi
        kill -0 "$STUCK" 2>/dev/null || break
        sleep 1
    done
    wait "$STUCK" 2>/dev/null || true
    sleep 2
done
[ -n "$T_CLAIM" ] || { echo "the hanging runner never claimed a task"; cat "$RUN/stuck.log"; exit 1; }
grep 'STUCK-IN ' "$RUN/stuck.log"
sleep $((LEASE * 2 + 10))
T_RUNNER_KILL=$(now)
echo "phase 5: SIGKILL the hanging runner (lease $LEASE s)"
kill -9 "$STUCK"
sleep $((LEASE + LOOP + 60))
T_END=$(now)

touch "$RUN/stop-load" "$RUN/stop-sched-b"
wait "$LOAD" || true
wait "$SCHED_B" || true
nginx -e "$RUN/nginx-error.log" -c "$RUN/nginx.conf" -p "$RUN" -s stop || true
pkill -f "gunicorn.*127.0.0.1:800" || true

cat > "$RUN/timeline.json" <<JSON
{"start": $T_START, "web_kill": $T_WEB_KILL, "web_restart": $T_WEB_RESTART,
 "stuck_claimed": $T_CLAIM, "runner_kill": $T_RUNNER_KILL, "end": $T_END}
JSON
cat > "$RUN/params.json" <<JSON
{"lease_seconds": $LEASE, "loop_seconds": $LOOP, "workers": $WORKERS,
 "web_workers_per_host": 2, "database": "MariaDB 10.11 (single server)"}
JSON
HA_STATE="$RUN/state.json" HA_DB_OUT="$RUN/db.json" \
    "$PY" manage.py shell -c "exec(open('scripts/ha/dump_state.py').read())" > /dev/null
echo "run recorded in $RUN"
