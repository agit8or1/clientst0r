# systemd sandboxing of the Clientst0r services

Roadmap 117.57. The unit files in `deploy/` (and the gunicorn unit `install.sh` writes) carry systemd sandboxing
settings. They are applied in two tiers, because every sandbox setting of a unit also applies to the processes
it starts through `sudo`, including `clientst0r-root-helper`.

## Jobs that never call sudo: full sandbox

`clientst0r-monitor.service`, `clientst0r-psa-sync.service`, `clientst0r-rmm-sync.service`,
`clientst0r-accounting-sync.service` and `clientst0r-breach-scan.service` run one management command each, and
none of those commands calls `sudo` or the root helper (checked by `core/tests/test_systemd_sandboxing.py`).

| Setting | Effect |
|---|---|
| `NoNewPrivileges=true` | setuid binaries and file capabilities never raise privileges |
| `PrivateTmp=true` | own `/tmp` and `/var/tmp` |
| `PrivateDevices=true` | only pseudo devices (`/dev/null`, `/dev/urandom`, ...) |
| `ProtectSystem=full` | `/usr`, `/boot`, `/efi` and `/etc` read-only |
| `ProtectKernelTunables`, `ProtectKernelModules`, `ProtectKernelLogs`, `ProtectControlGroups`, `ProtectClock`, `ProtectHostname` | kernel settings, modules, the kernel log, cgroups, the clock and the hostname cannot be changed |
| `RestrictSUIDSGID`, `RestrictRealtime`, `RestrictNamespaces`, `LockPersonality`, `SystemCallArchitectures=native` | no setuid files, realtime scheduling, namespaces, personality changes or foreign-architecture system calls |
| `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK` | local sockets (database), IP and interface lookups only |
| `CapabilityBoundingSet=` (empty) | no Linux capabilities at all |

## Services that call the root helper: limited sandbox

`clientst0r-gunicorn.service` (the web app), `clientst0r-scheduler.service` and `clientst0r-scheduler-long.service` (scheduled tasks; they run management commands
that can reach the helper, so it is treated like the web app) and `clientst0r-auto-update.service` call `sudo -n clientst0r-root-helper` for the actions an
administrator starts in the app: graceful reload, `apt` upgrades, nginx and unit changes, fail2ban and office
setup. They get only the settings that are safe for the helper as well:

| Setting | Why it is safe for the helper |
|---|---|
| `PrivateTmp=true` | nothing is handed to another service through `/tmp`; the helper writes its temporary files next to their destination |
| `RestrictRealtime=true` | nothing the app or the helper runs needs realtime scheduling |
| `LockPersonality=true` | nothing changes its execution domain |

Left off on purpose, with the reason:

- `NoNewPrivileges` — `sudo` is a setuid program and refuses to run (v3.17.595 found nightly updates silently
  failing for exactly this reason).
- `ProtectSystem`, `ProtectHome`, `PrivateDevices`, kernel protections, `RestrictSUIDSGID`, an empty capability set —
  they bind the helper too, and the helper's `apt upgrade` writes `/usr`, `/boot` and kernel modules, and its other
  commands write `/etc/sudoers.d`, `/etc/systemd/system` and `/etc/nginx`.

Moving the remaining privileged actions out of the web process (a separate root service the app asks over a
socket, instead of `sudo` from inside the web service) would let the web service take the full sandbox; that is
not planned yet.

## Paths that stay writable

- The install directory (code, `.env`, SQLite database, `media/`, `logs/`, `static_collected/`): `ProtectHome` is
  off in every unit, because the reference install lives in the app user's home directory.
- `/var/log/itdocs`, `/var/log/clientst0r`, `/var/lib/itdocs` (uploads) and the backup directory: `ProtectSystem=full`
  leaves `/var` writable.
- `/etc/clientst0r/vault` (vault root key): only read by the services. It is written by `manage.py vault_keys`, which
  an administrator runs from a shell, never by a service.

The AI gateway worker (`clientst0r-ai-gateway.service`, OPTIONAL AI) keeps its own, stricter sandbox: it runs as its
own user with `ProtectHome=read-only` (see the unit file).

## Existing installs

The installer copies the units on a fresh install. An update does not overwrite installed units: it warns that
the installed gunicorn unit differs from the release (`deploy/unit_drift.sh`). To adopt the sandboxing on an
existing install:

```bash
cd /path/to/clientst0r
for u in gunicorn scheduler scheduler-long auto-update monitor psa-sync rmm-sync accounting-sync breach-scan; do
  f=deploy/clientst0r-$u.service
  [ -f /etc/systemd/system/clientst0r-$u.service ] || continue
  sed -e "s|/home/administrator|$PWD|g" -e "s|^User=administrator$|User=$USER|" \
      -e "s|^Group=administrator$|Group=$(id -gn)|" "$f" | sudo tee /etc/systemd/system/clientst0r-$u.service >/dev/null
done
sudo systemctl daemon-reload && sudo systemctl restart clientst0r-gunicorn.service
```

The background job changes of 153.85 are adopted by the update itself: after `self-update`, the root helper's
`apply-system-config` (from the signed release) installs `clientst0r-scheduler-long.service` and its timer when they
are missing, enables the timer, and writes `60-clientst0r-jobs.conf` drop-ins next to the installed units (it never
rewrites them): `TimeoutStartSec=6h` where a unit has no start timeout, `--lane short` on the scheduler, and
`--skip-if-scheduled` on the website-monitor and breach-scan timers, which then do nothing while the in-app scheduler
runs those jobs and take over when it does not (task turned off, scheduler stopped). A unit whose `ExecStart` was
customised keeps its command (the helper logs it). Deleting a drop-in undoes it; the helper writes it again at the
next update unless the unit itself has the setting. Until the long-scan scheduler runs, the every-minute scheduler
keeps running the long scans itself.

Keep a tuned worker count (`clientst0r-root-helper web-workers N`) by running it again afterwards. Check the
result with `systemd-analyze security clientst0r-monitor.service` (and the other units).
