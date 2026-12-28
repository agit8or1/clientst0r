#!/bin/bash
# Bound only the index refresh. Never interrupt dpkg or retry a failed install.
set -euo pipefail
for attempt in 1 2 3; do
    if sudo timeout --kill-after=10s 180s apt-get update -q -o APT::Update::Error-Mode=any; then
        break
    else
        status=$?
        echo "MariaDB package index update $attempt/3 failed (exit $status)" >&2
        if [ "$attempt" -eq 3 ]; then
            exit "$status"
        fi
        sleep "$((attempt * 10))"
    fi
done
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
    mariadb-client libmariadb-dev pkg-config libldap2-dev libsasl2-dev
