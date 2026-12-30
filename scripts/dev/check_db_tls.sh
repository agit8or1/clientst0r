#!/bin/bash
# Checks DB_TLS=verify against real servers (roadmap 157.14): a MariaDB with a certificate, and one without TLS.
# Everything lives in a temporary directory; the development server and its data are not touched.
#   PYTHON=/path/to/python scripts/dev/check_db_tls.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
export MARIADB_HOME=${MARIADB_HOME:-$HOME/.cache/mariadb-10.11}
PYTHON=${PYTHON:-python3}
T=$(mktemp -d "${TMPDIR:-/tmp}/dbtls.XXXXXX")
server() { MARIADB_STATE="$T/$1" MARIADB_PORT=$2 MARIADB_BUFFER_POOL=64M bash scripts/dev/local_mariadb.sh "$3"; }
cleanup() { server tls 3317 stop || true; server plain 3318 stop || true; rm -rf "$T"; }
trap cleanup EXIT

openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=test CA" -keyout "$T/ca.key" -out "$T/ca.pem" 2>/dev/null
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=other CA" -keyout "$T/other.key" -out "$T/other.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=127.0.0.1" -keyout "$T/server.key" -out "$T/server.csr" 2>/dev/null
printf 'subjectAltName=IP:127.0.0.1\n' > "$T/san"
openssl x509 -req -in "$T/server.csr" -CA "$T/ca.pem" -CAkey "$T/ca.key" -CAcreateserial -days 2 -extfile "$T/san" \
    -out "$T/server.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=db.example" -keyout "$T/name.key" -out "$T/name.csr" 2>/dev/null
openssl x509 -req -in "$T/name.csr" -CA "$T/ca.pem" -CAkey "$T/ca.key" -CAcreateserial -days 2 \
    -out "$T/name.pem" 2>/dev/null

MARIADB_TLS_CERT="$T/server.pem" MARIADB_TLS_KEY="$T/server.key" server tls 3317 start >/dev/null
server plain 3318 start >/dev/null
export PATH="$MARIADB_HOME/bin:$PATH"
"$PYTHON" scripts/dev/check_db_tls.py "$T" right
server tls 3317 stop >/dev/null
MARIADB_TLS_CERT="$T/name.pem" MARIADB_TLS_KEY="$T/name.key" server tls 3317 start >/dev/null
"$PYTHON" scripts/dev/check_db_tls.py "$T" wrong-name
