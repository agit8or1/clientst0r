# High availability: two or more application hosts (roadmap 59.12)

Most installs run on one host, and that is a fully supported setup. This page is
for running one Clientst0r install on **two or more application hosts behind a
load balancer**, so that losing one host does not take the service down. It
describes the supported topology, what every host needs, how to upgrade, what
has been tested and what has not.

Status at a glance:

| Part | State |
|---|---|
| Two or more web hosts behind a load balancer, shared database and storage | Supported; web host failover tested on one CI runner, 2026-12-21 (see [Recorded failover test](#recorded-failover-test)) |
| Scheduler on every host, exactly one runner at a time | Supported; enforced in code (database lease), tested |
| Shared rate limits, sign-in step tokens and nonces | Supported with `SHARED_CACHE_BACKEND=database`, tested |
| Database high availability (replica promotion, managed database failover) | Approach documented; **not tested** |
| Coordinated upgrade: one database upgrade lock, maintenance page on every host, updater refusals (`CLUSTER_MULTI_HOST`) | Supported; tested in-process with two host identities (59.18); not yet run on separate machines |
| Rolling upgrade (hosts on different versions at once) | **Not supported**; upgrade with a short stop (below) |
| SQLite with more than one host | **Not supported** |

## Reference topology

```mermaid
flowchart TB
    users([Browsers, mobile app, API clients]) --> lb
    lb["Load balancer<br/>TLS, health check GET /health/ready/"]
    lb --> h1
    lb --> h2
    subgraph h1 [Application host 1]
        g1[gunicorn: web]
        s1[scheduler timer]
    end
    subgraph h2 [Application host 2]
        g2[gunicorn: web]
        s2[scheduler timer]
    end
    g1 & g2 & s1 & s2 --> db[("MariaDB 10.11+<br/>managed, or primary + replica")]
    g1 & g2 & s1 & s2 --> fs[["Shared storage<br/>MEDIA_ROOT and UPLOAD_ROOT"]]
```

Text version: clients reach a load balancer; it forwards each request to any
healthy application host (no sticky sessions needed). Every host runs the same
release with the same settings and keys, serves web requests, and runs the
scheduler timer. All hosts use one MariaDB database and one shared file store for
uploads. Exactly one scheduler process at a time runs tasks: the one holding the
database lease.

### Supported

- **Database:** MariaDB (or MySQL) reachable from every host. A managed database
  service with its own failover, or a primary with a replica you can promote
  (see [Database failover](#database-failover-not-tested)).
- **Application hosts:** two or more, same release, same `.env` (below), same
  vault and gateway key files.
- **Shared storage:** `MEDIA_ROOT` (`<install>/media`) and `UPLOAD_ROOT`
  (`/var/lib/itdocs/uploads` by default) on storage every host mounts at the same
  paths (NFS or similar).
- **Load balancer:** any HTTP balancer. Health check `GET /health/ready/`
  (200 when the host reaches the database, 503 when not). No sticky sessions:
  sessions and two-factor sign-in progress are in the database.
- **Scheduler:** the timer may be enabled on every host. Only the lease holder
  runs tasks (see [Scheduler](#scheduler-exactly-one-runner)).

### Not supported

- SQLite with more than one host (the database file cannot be shared safely;
  WAL needs a local disk).
- Hosts on different releases at the same time (no rolling upgrades: a newer
  host migrates the schema under the older one).
- Leaving `SHARED_CACHE_BACKEND` unset with more than one host (see below).
- Automatic (nightly) upgrades in a multi-host install. With
  `CLUSTER_MULTI_HOST=True` the updater refuses them (`upgrade_apply --auto`
  exits with "refused"), so a timer left enabled can no longer upgrade one host
  on its own; keep `clientst0r-auto-update.timer` disabled anyway, or it logs a
  refusal every night. Without the setting nothing stops it, so it is not safe.

## Configuration every host needs

Identical on every host:

| What | Where | Why |
|---|---|---|
| `SECRET_KEY` | `.env` | Session and CSRF signing; a request signed by one host must verify on another |
| `APP_MASTER_KEY` (and `APP_MASTER_KEY_PREVIOUS` during a rotation) | `.env` | Encrypts vault entries and integration credentials |
| `API_KEY_SECRET` | `.env` | API key hashing |
| `EMERGENCY_RESTART_SECRET`, other `.env` settings (`ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, mail, trusted proxies) | `.env` | Same behaviour on every host |
| `SHARED_CACHE_BACKEND=database` | `.env` | See next section |
| `CLUSTER_MULTI_HOST=True` | `.env` | Coordinated upgrades (see [Upgrading](#upgrading)) |
| Vault root key file (if used) | `VAULT_ROOT_KEY_FILE`, default `/etc/clientst0r/vault/root.key` | Vault key hierarchy (docs/vault_security/ROOT_KEY.md) |
| AI gateway keys (if the gateway is used) | `AI_GATEWAY_KEY_DIR` | Sealed provider keys |
| Release signers | `/etc/clientst0r/allowed_signers` | Same releases accepted everywhere |
| The release itself, including `local_apps/` | install directory | Same code on every host |

Settings pages that write `.env` (Settings → AI provider keys, the master key
helper under Settings → Data) change only the host that served the request:
in a multi-host install make such changes, then copy `.env` to the other hosts
and reload them. Tracked as planned item 59.20.

Per host (fine to differ): `CLUSTER_HOST_ID` (default: the hostname; set it
when two hosts share a hostname), `RATELIMIT_CACHE_DIR`, `UPDATE_PROGRESS_DIR`,
`LOG_DIR` (`ITDOCS_LOG_DIR`; collect logs centrally), the GeoIP database under
`data/geoip/` (refresh it on every host: `manage.py update_geoip_db`), upgrade
backups (`CLIENTST0R_BACKUP_DIR`).

### Shared cache: `SHARED_CACHE_BACKEND=database`

The application's default cache is per process and only speeds things up.
Authorization caches already invalidate through counters in the database, so a
change made on one host applies on every host at the next request. But a set of
counters and one-time values must be the same on every host. Without a shared
store they live in a private file cache on each host
(`<install>/var/ratelimit-cache`), and with two hosts:

- every rate limit and throttle (sign-in pages, portal, API, vault reveal and
  TOTP, Connect, CSP reports, OnlyOffice callbacks, secure-note password
  attempts, AI spend caps) is multiplied by the number of hosts;
- the mobile app's two-factor step token, issued by the host that checked the
  password, is unknown to the host that receives the code, so mobile sign-in
  fails about half the time;
- the browser extension's unlock nonce fails the same way.

`SHARED_CACHE_BACKEND=database` keeps all of these in the shared database
(table `core_shared_cache`, created by a normal migration; no extra service).
Counter increments lock the row and keep the window's expiry
(`core/cache_backends.py`), so a limit counts every hit from every host once.
Unset (or `file`) keeps the single-host behaviour. Redis is not used by the
application at this version (the `cache` profile in `docker-compose.yml` starts a
Redis container that nothing reads).

Login lockouts (django-axes), sessions, replay records (OIDC, Connect, Rem0te
inbound) and passkey challenges are already in the database.

### Health checks

- `GET /health/` — liveness: 200 whenever the process answers; never touches the
  database. Use it to restart a hung process.
- `GET /health/ready/` — readiness: 200 `{"ok": true, "database": "ok"}` when
  this host reaches the database, 503 otherwise. Use it in the load balancer so a
  host that lost its database connection is taken out. During an upgrade's
  maintenance window it answers 503 like every other page except `/health/`.

## Scheduler: exactly one runner

Every host may keep `clientst0r-scheduler.timer` (and the long-scan timer)
enabled. Each `run_scheduler` process first takes the lane's lease, a row in
`core_scheduler_lease` (`scheduler` for the normal lane, `scheduler-long` for
the long scans), with a conditional UPDATE. A process that does not get it
prints `Standby: scheduler lease 'scheduler' is held by <host>:<pid>:<id>` and
exits. The holder renews the lease every third of its lifetime from a heartbeat
thread, releases it when the run ends, and stops before the next task if it
ever finds the lease gone.

- Lease lifetime: `SCHEDULER_LEASE_SECONDS` (default 120). When the runner host
  dies, another host's timer takes over within that time plus the timer interval
  (one minute).
- Each task is also claimed separately (`ScheduledTask.claim()`), and the claim
  re-checks that the task is still due inside the same UPDATE. So even two runners
  holding a stale picture of the schedule cannot run a task twice.
- A task the dead runner was in the middle of is handed over (59.17). The task
  row records the runner that claimed it (`claimed_by`, its lease holder id) and
  the runner's heartbeat thread renews the claim (`claim_renewed_at`) while the
  task runs, also after the runner lost its lease. Another runner takes the task
  over once all of these hold, re-checked inside the claiming UPDATE: the holder
  has no live lease in any lane, it has not renewed the claim for one lease
  lifetime, and, when it ran on the same host, its process no longer exists. So
  the hand-over comes one to two lease lifetimes after the host died instead of
  after the 6-hour stale-run window, which still applies to rows claimed before
  this release. A runner that is alive but cut off from the database for longer
  than a lease lifetime is treated as dead: its task can then run a second time
  on another host, and its late result is not written over the new run's claim
  (`ScheduledTask.mark_completed()` writes only while the claim is still its own).
- Clocks: lease expiry is computed from the clock of the host writing it. Keep
  every host on NTP; the lease lifetime is far larger than normal NTP skew.

## Per-host state that is not shared

Known limits with more than one host, each tracked as a planned roadmap item:

| What | Effect with 2+ hosts | Planned |
|---|---|---|
| Apply update / repair | Upgrades only the host that runs it; the other hosts follow the [procedure](#upgrading) (59.18 coordinates, it does not install on other hosts) | — |
| Upgrade progress page (Settings → Updates) | Shows the progress only on the upgrading host; `manage.py upgrade_status` on any host shows the shared lock, stage and maintenance flag | — |
| Outbound webhooks (every event), browser and mobile push, vault incident push/e-mail/webhook/ticket notifications | **Durable since 59.19.** Stored in the database with the change (`webhook_outbox`, `delivery_outbox`), tried right after commit by the host that made the change and delivered by the scheduler runner on whichever host holds the lease if that host dies; claimed with a lease so no two hosts send one; retried with backoff, then `dead` (system warning, Django admin). So are the e-mails of the workflow step *E-mail a technician* (91.11). An e-mail sent just before a crash (vault incident, workflow) can be sent twice | 59.19 (shipped) |
| Operator alert e-mails sent from threads (API access repeat source, audit write failures, event source health and coverage, connected application status, break-glass use, vault lockdown) and the OS package scan of "Run full scan" | Run in a thread of the web process; lost if that host dies before they finish | 59.23 |
| Settings pages that write `.env`; restart buttons; fail2ban, apt, pip and Snyk actions | Act on the serving host only | 59.20 |
| Snyk scans started from the browser | **Durable since 59.19.** Queued `SnykScan` rows started at once by the serving host and claimed with a 15-minute lease; the scheduler task `snyk_scan_queue` (long lane) runs a queued scan no host started and runs a scan again once if its host died mid-scan. The CLI still runs on whichever host claims it (its install of the Snyk CLI and code tree) | 59.19 (shipped) |
| "Retry now" on the integration health page | **Durable since 59.24.** A queued `IntegrationRetry` row, started at once by the serving host; the lease is renewed while the sync runs. The scheduler task `integration_retry_queue` (long lane) runs a retry no host started, and runs one again about five minutes after its host stopped, three runs at most. A PSA or RMM retry may wait up to 30 minutes more for the sync lock the stopped process left on the connection | 59.24 (shipped) |
| Mobile app builds (`mobile-app/builds`) | Download only from the host that built them | 59.20 |
| Per-process cooldowns and audit deduplication (`api_access` repeat-source, vault policy denials, Customer 360 "check now", JWKS refetch) | More audit rows, per-process cooldowns; no security effect | — |
| Security policy values cached 30 s per process | A changed lockout or password policy reaches other processes within 30 s | — |

## Upgrading

Rolling upgrades are not supported. Upgrade every host to the same release with
one short stop.

### What the updater coordinates (59.18)

Set `CLUSTER_MULTI_HOST=True` in `.env` on every host. Then:

- **One host at a time.** Apply (Settings → Updates, `manage.py upgrade_apply`,
  repair and resume) takes a database lock (`core_upgrade_coordination`) in
  addition to the per-host file lock. A second host's Apply is refused with the
  holder, host and stage. The lock is renewed every minute while the upgrade
  runs and lapses `UPGRADE_LOCK_SECONDS` (default 20 minutes) after the
  upgrading process stops; a lock left by a process of the same host that no
  longer exists is free at once.
- **Other hosts stopped first.** Every scheduler run, runner or standby, writes
  a heartbeat row for its host (`core_cluster_host`). Apply is refused while
  another host's heartbeat is younger than `CLUSTER_HOST_ALIVE_SECONDS`
  (default 180), and the preflight check "application hosts" fails. Stopping a
  host's scheduler timers and gunicorn (step 3 below) makes it count as stopped
  after that time.
- **No automatic upgrades.** `upgrade_apply --auto` (the nightly timer) is
  refused.
- **Maintenance page on every host.** While the update script runs, the
  upgrading host also sets the maintenance flag in the database; every other
  host serves the maintenance page (`/health/ready/` answers 503, `/health/`
  200). The flag lapses 10 minutes after the upgrading process stops renewing
  it, and two hours after it was set at the latest. The upgrading host itself
  keeps using its local flag file around the migration, which works without the
  database. Each other host reads the database flag at most every 5 seconds
  per worker; a database error counts as no flag.
- **No old code on the new schema.** After a successful upgrade the release it
  installed is recorded; a host still running an older release serves the
  maintenance page ("this server is still being brought up to the same
  version") until it runs the same release.
- `manage.py upgrade_status` on any host shows the hosts seen in the last 15
  minutes, the lock holder, the stage and the flag.

Without the setting (a single host, the default) none of this changes anything
visible: the maintenance middleware never reads the database, Apply still runs
when the database lock cannot be taken (the file lock decides, as before), the
nightly update runs, and a second host seen in the heartbeats is reported as a
warning in the Apply output and the preflight checks.

What it does not do: install the release on the other hosts (step 5), stop
them for you, or make rolling upgrades possible.

### Procedure

1. Take a backup of the database and the shared storage (your database
   service's snapshot, or `manage.py upgrade_backup` on one host).
2. Disable the automatic updater on every host
   (`systemctl disable --now clientst0r-auto-update.timer`) if it is not already.
   With `CLUSTER_MULTI_HOST=True` it refuses to upgrade anyway.
3. Stop the scheduler timers and gunicorn on every host except one (host 1).
   The balancer's readiness check takes them out. Wait
   `CLUSTER_HOST_ALIVE_SECONDS` (3 minutes) so their heartbeats count as
   stopped; Apply refuses before that.
4. On host 1, upgrade as usual (Administration → System → System Updates, or
   the command line in [UPGRADE_AND_RECOVERY.md](UPGRADE_AND_RECOVERY.md)). This
   runs the migrations once; host 1 shows the maintenance page during the
   migration and any host still serving shows it for the whole update script.
5. On every other host: install the same release (`git checkout` the same tag,
   install the same locked requirements, `collectstatic`), **without** running
   `migrate` (it would find nothing to do; running it twice concurrently is what
   must be avoided). Start gunicorn and the scheduler timers. A host started on
   the old release by mistake serves the maintenance page instead of the app.
6. Check `GET /health/ready/` on every host, then the version on
   Administration → System.

With Docker: only the `app` service migrates (its entrypoint takes the
pre-upgrade backup first); `app-2` and the schedulers start with
`CLIENTST0R_SKIP_SETUP=1`. Stop `app-2` and the schedulers, pull the new image,
start `app`, wait until it is healthy, then start the rest. (The Docker image
is upgraded by pulling it, not through Apply, so the database lock and flag are
not used there.)

### Tested

`core/tests/test_upgrade_coordination.py` (threads with separate database
connections and distinct host ids: one of five simultaneous lock attempts wins,
a second host's Apply is refused while the first holds the lock, a flag set by
one host is seen by the other and not by itself; crash and expiry cases;
refusals; single-host regressions) and the existing upgrade and maintenance
tests. Not yet run with separate machines or during a real multi-host upgrade.

## Backups

- The database is the whole state apart from uploads: back it up with your
  database service, or `manage.py upgrade_backup` / `manage.py backup` from one
  host (docs/BACKUP_AND_RESTORE.md).
- Back up the shared storage (`MEDIA_ROOT`, `UPLOAD_ROOT`) once, not per host.
- Keep `.env`, the vault root key file and the AI gateway keys in your secret
  store; they are the same on every host.
- Restore with every host stopped but one, then start the others.

## Database failover (not tested)

The application holds no database state outside the database, so a database
that fails over to a promoted replica, or a managed database with automatic
failover behind one address, is used as soon as connections succeed again. What
to expect, **not tested in this project**:

- Requests and scheduler runs in flight during the switch fail (5xx). Each
  worker keeps its MariaDB connection for up to 600 s (`CONN_MAX_AGE`, without
  `CONN_HEALTH_CHECKS`), so the first query on a connection broken by the switch
  fails too; Django drops that connection at the end of the request and the next
  request opens a new one. `/health/ready/` answers 503 on a host until the
  database answers.
- Asynchronous replication can lose the last committed transactions on
  promotion. Use semi-synchronous replication or a managed service that
  guarantees no loss if that matters.
- Point `DB_HOST` at an address that follows the primary (a managed endpoint, a
  virtual IP, or a proxy), so hosts need no change at failover.
- Encrypt the connection when the database is on another host:

  ```ini
  DB_TLS=verify
  DB_TLS_CA=/etc/clientst0r/db-ca.pem
  ```

  `DB_TLS_CA` is the CA certificate that signed the server's certificate, readable by the service user. The
  certificate must carry the name in `DB_HOST`, also after a failover. The application, its backups, restores and
  the AI gateway then connect only with TLS and only to that server; a wrong value stops the start with its reason.
  These two stand in `.env` with the other `DB_*` values, because they are needed before the database can be read.
  In Docker, mount the file into the `app`, `scheduler` and other application containers. After a change, run
  `deploy/setup-ai-gateway-user.sh` again if the AI gateway has its own user. Settings → System Status shows what
  the connection uses. Client certificates are not supported.

This stays a readiness gap of 59.12 until a database failover is run and
recorded.

## Test topology with Docker

`docker-compose.ha.yml` adds a second application container, a second scheduler
and an nginx balancer to the standard stack:

```bash
docker compose -f docker-compose.yml -f docker-compose.ha.yml up -d
# balancer on http://<docker host>:8080 (HA_HTTP_PORT)
```

All containers run on one Docker host, so the media and upload volumes are
shared by being the same volume, and the database is a single MariaDB container.
It is a test bed for the application side of HA, not a highly available
deployment by itself. The balancer config is `docker/nginx/ha/clientst0r-ha.conf`
(passive failover: a host that refuses a connection is skipped for 10 s and the
request goes to the other host).

## Recorded failover test

`.github/workflows/ha-failover.yml` (manual, workflow_dispatch). Setup: one
MariaDB 10.11 service container; two application hosts as two gunicorn
instances (2 workers each) on one CI runner, ports 8001 and 8002, each with its
own cache and run directories; nginx with the HA balancer config above, upstreams
pointed at the two ports; two scheduler loops (one per host, every 10 s,
`SCHEDULER_LEASE_SECONDS=30`); `SHARED_CACHE_BACKEND=database`; synthetic data
(two organizations, vault entries, uploaded files, six users with TOTP).

Sequence: six load workers sign in through the balancer with password and TOTP
and then load the dashboard, an uploaded file (shared storage) and a vault entry
continuously, signing in again with a fresh session every ~30 s. After 75 s
every process of host A is killed (SIGKILL); after 75 s more host A is
restarted. Then host A's scheduler is replaced by a runner that takes the lease
and hangs inside a task, is left renewing the lease for twice its lifetime, and
is killed with SIGKILL.

Pass criteria (scripts/ha/evaluate.py):

- both hosts serve traffic before the kill; host A serves nothing while down and
  serves again after the restart;
- at most one failed request per load worker (a request in flight on host A at
  the instant it died), none outside 2 s before to 15 s after the kill; no failed
  sign-in outside that window; no session lost;
- host B's runner stands by while the hung runner renews the lease, takes over
  after the lease expires (within lease + loop + 30 s of the kill), and the lease
  row records the takeover from the killed runner;
- the task the killed runner claimed is not run while that runner lives, and is
  handed over once after the kill, within two lease lifetimes plus the loop
  interval plus 30 s (59.17; before 59.17 the check was that it stayed marked
  running until the 6-hour stale-run window); across both runners every
  one-minute task runs at least 50 s apart (no double run).

What it does not cover: separate machines and networks (both hosts share one
runner and one file system), the Docker overlay itself (CI checks that it resolves
and that its nginx config is valid, but the failover run uses native processes),
database failover, upgrades, and load beyond six
concurrent users (no capacity claim is made here; measured page timings are in
[optimization/SCALE.md](optimization/SCALE.md)).

Results:

<!-- ha-results -->
**2026-12-21, commit `a75c7aa1b` (branch `dev/w3-ha`), run
[50872393506](https://github.com/agit8or1/clientst0r/actions/runs/50872393506): PASS, 16/16 checks.**
MariaDB 10.11 single server, ubuntu-24.04 runner, `SCHEDULER_LEASE_SECONDS=30`, scheduler loops every 10 s,
six load workers, two gunicorn workers per host.

| Measure | Result |
|---|---|
| Requests through the balancer | 13,842, of them 90 two-factor sign-ins |
| Served before the kill | host A 1,107, host B 1,110 |
| Host A down (SIGKILL to restart, 75 s) | host A 0, host B 2,186; every request after the kill succeeded |
| After host A's restart | host A 4,907 (rejoined) |
| Failed requests / failed sign-ins / lost sessions | 0 / 0 / 0 (tolerance: up to 6, inside the kill window) |
| Hung runner holding the lease | 70 s (lease 30 s, renewed); host B's runner printed Standby 5 times and ran nothing |
| Takeover after SIGKILL of the runner | 40.9 s (lease expiry plus the next loop tick) |
| Lease row | `takeovers` 1, `taken_over_from` = the killed runner |
| Task the killed runner had claimed | still marked running, not run again |
| One-minute tasks across both runners | minimum gap 61 s (no double run): `cleanup_stuck_scans` 4 runs, `vault_rotation_tick` 6, `webhook_outbox` 6 |

The same workflow's `lease-tests-mariadb` job ran `core.tests.test_scheduler_lease`,
`core.tests.test_high_availability` and `core.tests.test_scheduler_stale_lock` on MariaDB 10.11:
39 tests OK. `compose-config` resolved `docker-compose.ha.yml` and passed `nginx -t` on the balancer config.

The first run ([50868895867](https://github.com/agit8or1/clientst0r/actions/runs/50868895867), commit
`6459a4b83`) failed 1 of 16 checks: three requests were counted as served by host A while it was down. They were
host A's own readiness probe and the balancer's first requests after host A had started again; the script took
the restart time after the start instead of before it. Fixed in the script (commit `a75c7aa1b`) and run again
above; no application change. Fresh `migrate` on the runner took 485 s.
**2026-12-22, commit `ebbf2ed9f` (branch `dev/w5-coord`, with 59.17), run
[50952286520](https://github.com/agit8or1/clientst0r/actions/runs/50952286520): PASS, 16/16 checks.** Same setup.
16,194 requests through the balancer (90 two-factor sign-ins), 0 failed requests, sign-ins or lost sessions; host A
served 1,354 before the kill and rejoined after its restart. The hung runner held the lease 70 s while host B stood by;
host B took the lease 42.9 s after the SIGKILL and ran the task the killed runner had claimed
(`cleanup_stuck_scans`) once, 43.0 s after the kill and never before it (before 59.17 that task stayed marked running
for the 360-minute stale-run window). One-minute tasks across both runners: minimum gap 64 s (no double run).
`lease-tests-mariadb`: 39 tests OK on MariaDB 10.11.
<!-- /ha-results -->
