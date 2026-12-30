#!/usr/bin/env bash
# Local, user-space MariaDB for development and tests (no root, no Docker).
#
#   scripts/dev/local_mariadb.sh start|stop|status|env|client
#
# Runs the official MariaDB binary tarball (unpacked by you into
# $MARIADB_HOME, default ~/.cache/mariadb-10.11) with its own data directory,
# a unix socket and a TCP port bound to 127.0.0.1 only. It reads no global
# option files (--no-defaults) and writes nothing outside $MARIADB_STATE.
# Server settings follow the db service in docker-compose.yml and
# docker/mariadb/conf.d/clientst0r.cnf (utf8mb4 / utf8mb4_unicode_ci,
# 256M packets, strict mode comes from the app's init_command).
#
# Settings (environment):
#   MARIADB_HOME   unpacked tarball          (default ~/.cache/mariadb-10.11)
#   MARIADB_STATE  datadir, socket, logs     (default ~/.cache/mariadb-10.11-state)
#   MARIADB_PORT   TCP port on 127.0.0.1     (default 3307)
#   MARIADB_SOCKET unix socket path          (default $MARIADB_STATE/mysqld.sock)
#   MARIADB_ROOT_PASSWORD  root password for 127.0.0.1 (default dev-root; local only)
#   MARIADB_BUFFER_POOL    innodb_buffer_pool_size (default 512M)
#
# `env` prints the DB_* variables config/settings.py reads, e.g.
#   eval "$(scripts/dev/local_mariadb.sh env)"; python manage.py migrate
# See docs/LOCAL_MARIADB.md.
set -euo pipefail

MARIADB_HOME=${MARIADB_HOME:-$HOME/.cache/mariadb-10.11}
MARIADB_STATE=${MARIADB_STATE:-$HOME/.cache/mariadb-10.11-state}
MARIADB_PORT=${MARIADB_PORT:-3307}
MARIADB_SOCKET=${MARIADB_SOCKET:-$MARIADB_STATE/mysqld.sock}
MARIADB_ROOT_PASSWORD=${MARIADB_ROOT_PASSWORD:-dev-root}
MARIADB_BUFFER_POOL=${MARIADB_BUFFER_POOL:-512M}
DATADIR=$MARIADB_STATE/data
PIDFILE=$MARIADB_STATE/mysqld.pid
LOG=$MARIADB_STATE/mysqld.log

die() { echo "local_mariadb: $*" >&2; exit 1; }
client() { "$MARIADB_HOME/bin/mariadb" --no-defaults --socket="$MARIADB_SOCKET" -uroot "$@"; }
running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

init_datadir() {
    [ -x "$MARIADB_HOME/bin/mariadbd" ] || die "no MariaDB at $MARIADB_HOME (see docs/LOCAL_MARIADB.md)"
    [ -d "$DATADIR/mysql" ] && return 0
    mkdir -p "$DATADIR"
    chmod 700 "$MARIADB_STATE" "$DATADIR"
    "$MARIADB_HOME/scripts/mariadb-install-db" --no-defaults --basedir="$MARIADB_HOME" \
        --datadir="$DATADIR" --auth-root-authentication-method=normal \
        --skip-test-db >"$MARIADB_STATE/install-db.log" 2>&1 || die "mariadb-install-db failed: $MARIADB_STATE/install-db.log"
    FRESH=1
}

start() {
    if running; then echo "already running (pid $(cat "$PIDFILE"))"; return 0; fi
    FRESH=0
    init_datadir
    "$MARIADB_HOME/bin/mariadbd" --no-defaults --basedir="$MARIADB_HOME" --datadir="$DATADIR" \
        --socket="$MARIADB_SOCKET" --pid-file="$PIDFILE" --log-error="$LOG" \
        --bind-address=127.0.0.1 --port="$MARIADB_PORT" \
        --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci \
        --max-allowed-packet=256M --innodb-buffer-pool-size="$MARIADB_BUFFER_POOL" \
        --innodb-log-file-size=128M --innodb-flush-log-at-trx-commit=2 \
        --max-connections=200 --local-infile=0 --skip-name-resolve \
        ${MARIADB_TLS_CERT:+--ssl-cert="$MARIADB_TLS_CERT" --ssl-key="$MARIADB_TLS_KEY"} \
        </dev/null >/dev/null 2>&1 &
    for _ in $(seq 1 60); do
        if [ -S "$MARIADB_SOCKET" ] && client -e 'SELECT 1' >/dev/null 2>&1; then break; fi
        sleep 0.5
    done
    client -e 'SELECT 1' >/dev/null 2>&1 || die "did not start; see $LOG"
    if [ "$FRESH" = 1 ]; then
        # Root over TCP from 127.0.0.1 only (the app connects with DB_HOST=127.0.0.1).
        client -e "CREATE USER IF NOT EXISTS 'root'@'127.0.0.1';
                   ALTER USER 'root'@'127.0.0.1' IDENTIFIED BY '$MARIADB_ROOT_PASSWORD';
                   GRANT ALL PRIVILEGES ON *.* TO 'root'@'127.0.0.1' WITH GRANT OPTION;
                   DROP USER IF EXISTS 'root'@'::1'; DROP USER IF EXISTS 'root'@'$(hostname)';
                   DROP USER IF EXISTS ''@'localhost'; DROP USER IF EXISTS ''@'$(hostname)'; FLUSH PRIVILEGES;"
    fi
    # Time zone tables (Django converts to TIME_ZONE in SQL; empty tables give NULL dates).
    if [ "$(client -N -e 'SELECT COUNT(*) FROM mysql.time_zone_name')" = "0" ] && [ -d /usr/share/zoneinfo ]; then
        "$MARIADB_HOME/bin/mariadb-tzinfo-to-sql" /usr/share/zoneinfo 2>/dev/null | client mysql \
            || echo "local_mariadb: could not load the time zone tables" >&2
    fi
    echo "running: socket $MARIADB_SOCKET, 127.0.0.1:$MARIADB_PORT, pid $(cat "$PIDFILE")"
}

stop() {
    running || { echo "not running"; return 0; }
    local pid; pid=$(cat "$PIDFILE")
    kill "$pid"
    for _ in $(seq 1 120); do kill -0 "$pid" 2>/dev/null || { echo "stopped"; return 0; }; sleep 0.5; done
    die "pid $pid still running after 60 s"
}

status() {
    if running; then
        echo "running (pid $(cat "$PIDFILE")): socket $MARIADB_SOCKET, 127.0.0.1:$MARIADB_PORT"
        client -N -e 'SELECT VERSION()'
    else
        echo "not running"; return 3
    fi
}

case "${1:-}" in
    start) start ;;
    stop) stop ;;
    status) status ;;
    restart) stop; start ;;
    env)
        cat <<EOF
export DB_ENGINE=mysql DB_HOST=127.0.0.1 DB_PORT=$MARIADB_PORT DB_USER=root DB_PASSWORD=$MARIADB_ROOT_PASSWORD
export DB_NAME=\${DB_NAME:-clientst0r}
EOF
        ;;
    client) shift; client "$@" ;;
    *) echo "usage: $0 start|stop|status|restart|env|client [args]" >&2; exit 2 ;;
esac
