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
- Running the automatic updater (`clientst0r-auto-update.timer`) on more than
  one host, or at all, in a multi-host install (it upgrades only the host it
  runs on).

## Configuration every host needs

Identical on every host:

| What | Where | Why |
|---|---|---|
| `SECRET_KEY` | `.env` | Session and CSRF signing; a request signed by one host must verify on another |
| `APP_MASTER_KEY` (and `APP_MASTER_KEY_PREVIOUS` during a rotation) | `.env` | Encrypts vault entries and integration credentials |
| `API_KEY_SECRET` | `.env` | API key hashing |
| `EMERGENCY_RESTART_SECRET`, other `.env` settings (`ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, mail, trusted proxies) | `.env` | Same behaviour on every host |
| `SHARED_CACHE_BACKEND=database` | `.env` | See next section |
| Vault root key file (if used) | `VAULT_ROOT_KEY_FILE`, default `/etc/clientst0r/vault/root.key` | Vault key hierarchy (docs/vault_security/ROOT_KEY.md) |
| AI gateway keys (if the gateway is used) | `AI_GATEWAY_KEY_DIR` | Sealed provider keys |
| Release signers | `/etc/clientst0r/allowed_signers` | Same releases accepted everywhere |
| The release itself, including `local_apps/` | install directory | Same code on every host |

Settings pages that write `.env` (Settings → AI provider keys, the master key
helper under Settings → Data) change only the host that served the request:
in a multi-host install make such changes, then copy `.env` to the other hosts
and reload them. Tracked as planned item 59.20.

Per host (fine to differ): `RATELIMIT_CACHE_DIR`, `UPDATE_PROGRESS_DIR`,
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
- the browser extension's unlock nonce fails the same way;
- "one retry per connection" in the integration health overview becomes one per
  host.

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
- A task the dead runner was in the middle of stays marked running and is taken
  over only after the stale-run window (`STALE_RUN_MINUTES`, 6 hours), the same
  rule as on one host. It is never run twice, but it is late. Faster hand-over of
  a dead runner's claimed tasks is planned item 59.17.
- Clocks: lease expiry is computed from the clock of the host writing it. Keep
  every host on NTP; the lease lifetime is far larger than normal NTP skew.

## Per-host state that is not shared

Known limits with more than one host, each tracked as a planned roadmap item:

| What | Effect with 2+ hosts | Planned |
|---|---|---|
| Maintenance flag (`var/run/maintenance.json`) and upgrade progress | Set only on the host running the upgrade; other hosts keep serving | 59.18 |
| Apply update / repair / auto-update | Upgrades only the host that runs it | 59.18 |
| Outbound webhooks (every event), browser and mobile push, vault incident push/e-mail/webhook/ticket notifications | **Durable since 59.19.** Stored in the database with the change (`webhook_outbox`, `delivery_outbox`), tried right after commit by the host that made the change and delivered by the scheduler runner on whichever host holds the lease if that host dies; claimed with a lease so no two hosts send one; retried with backoff, then `dead` (system warning, Django admin). A vault incident e-mail sent just before a crash can be sent twice | 59.19 (shipped) |
| Operator alert e-mails sent from threads (API access repeat source, audit write failures, event source health and coverage, connected application status, break-glass use, vault lockdown, integration retry) and the OS package scan of "Run full scan" | Run in a thread of the web process; lost if that host dies before they finish | 59.23 |
| Settings pages that write `.env`; restart buttons; fail2ban, apt, pip and Snyk actions | Act on the serving host only | 59.20 |
| Snyk scans started from the browser | **Durable since 59.19.** Queued `SnykScan` rows started at once by the serving host and claimed with a 15-minute lease; the scheduler task `snyk_scan_queue` (long lane) runs a queued scan no host started and runs a scan again once if its host died mid-scan. The CLI still runs on whichever host claims it (its install of the Snyk CLI and code tree) | 59.19 (shipped) |
| Mobile app builds (`mobile-app/builds`) | Download only from the host that built them | 59.20 |
| Per-process cooldowns and audit deduplication (`api_access` repeat-source, vault policy denials, Customer 360 "check now", JWKS refetch) | More audit rows, per-process cooldowns; no security effect | — |
| Security policy values cached 30 s per process | A changed lockout or password policy reaches other processes within 30 s | — |

## Upgrading

Rolling upgrades are not supported. Upgrade every host to the same release with
one short stop:

1. Take a backup of the database and the shared storage (your database
   service's snapshot, or `manage.py upgrade_backup` on one host).
2. Disable the automatic updater on every host
   (`systemctl disable --now clientst0r-auto-update.timer`) if it is not already.
3. Stop the scheduler timers and gunicorn on every host except one (host 1).
   The balancer's readiness check takes them out.
4. On host 1, upgrade as usual (Administration → System → System Updates, or
   the command line in [UPGRADE_AND_RECOVERY.md](UPGRADE_AND_RECOVERY.md)). This
   runs the migrations once, with the maintenance page on host 1.
5. On every other host: install the same release (`git checkout` the same tag,
   install the same locked requirements, `collectstatic`), **without** running
   `migrate` (it would find nothing to do; running it twice concurrently is what
   must be avoided). Start gunicorn and the scheduler timers.
6. Check `GET /health/ready/` on every host, then the version on
   Administration → System.

With Docker: only the `app` service migrates (its entrypoint takes the
pre-upgrade backup first); `app-2` and the schedulers start with
`CLIENTST0R_SKIP_SETUP=1`. Stop `app-2` and the schedulers, pull the new image,
start `app`, wait until it is healthy, then start the rest.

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
- the task the killed runner claimed is not run again; across both runners every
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
<!-- /ha-results -->
