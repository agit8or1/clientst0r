# Backup Monitoring

Backup Monitoring shows the health of your customers' backups in one place: which jobs ran, which failed or went missing, how full the repositories are, and when a restore was last actually tested. It lives under **Assets > Backup Monitoring**.

This is not the platform's own pre-upgrade backup (that is separate and unchanged).

The dashboard shows one row per customer, worst health first; it follows the customer switcher until you click *Show every customer you can see*.

<!-- guide-figure: guide-stock-backup-dashboard -->
![The Backup Monitoring dashboard with numbered callouts on the tabs, a customer, its health, newest success, repository capacity, restore test state and open alerts](images/guides/guide-stock-backup-dashboard.png "Assets → Backup Monitoring → Dashboard.")

1. Dashboard, Alerts, Restore Tests and Connections (Connections needs permission to manage backup integrations).
2. A customer. Click it for its jobs, systems, repositories and alert policy.
3. Health on current evidence: Failed, Missed, Stale data, Warning, No data or Healthy. The worst customers sort first.
4. How long ago the newest successful backup finished.
5. Repository capacity; the bar turns amber and red as it fills.
6. Restore test state, tracked apart from backup health. Never tested means no restore was recorded.
7. Open alerts; the number opens the Alerts tab.
<!-- /guide-figure -->

## What is supported

| Source | How it works | Status |
|---|---|---|
| Proxmox Backup Server | Polled over the REST API (`/api2/json`) with an API token | Supported |
| restic | Push: the backup host POSTs a signed JSON report | Supported |
| BorgBackup | Push (same endpoint) | Supported |
| Kopia | Push (same endpoint) | Supported |
| Comet Backup | Polled through the Management Server admin API with a read-only administrator account | Supported (read-only) |
| Veeam Backup & Replication | Polled through the REST API (v12+, port 9419) with a Backup Viewer account; job level | Supported (read-only) |
| Acronis, Cove, Datto, Synology | | Planned, not implemented |

Planned sources have no code yet and do not appear in the provider list.

## Principles

- **Stale is never healthy.** Every health figure shows how old its evidence is. A polled connection that has not been reached for two hours (or whose last poll failed) turns all its jobs to "Stale data", and raises one alert. A job that never reported shows "No data".
- **Restore tests are separate.** A successful backup does not prove a restore works. Restore tests are recorded by people (or imported) and tracked independently; a customer with all-green backups and no restore test shows "Never tested". They never change job health.
- **Warnings count as completed backups** (a backup was produced) but display as warnings.
- Customers only ever see their own data: every row is scoped to the customer, and every query is restricted to the customers the user's role reaches.

## Customers and MSP-wide connections

One install serves one MSP, and each organization is one of its customers. A connection is either:

- **Customer-specific**: choose the customer as its organization. Everything it reports belongs to that customer.
- **MSP-wide**: leave the organization empty (only users whose role reaches every customer may do this), for example one Proxmox Backup Server protecting many customers. Its systems, jobs and repositories start **unmapped** and are visible only to users who reach every customer, under *Unmapped (MSP-wide)* on the dashboard. Map each system to its customer from the link icon next to the system; its jobs and alerts then move to that customer and appear only for people who reach that customer. Setting the connection's **Customer** pin instead maps everything it discovers to that customer automatically.

Server-level items (repositories of an MSP-wide connection) stay MSP-side. Unmapped alerts cannot be turned into tickets until the system is mapped, since a ticket needs a customer.

## Permissions

| Permission | Allows |
|---|---|
| `view_backup_status` | See dashboards, jobs, runs, repositories, alerts, restore tests, and the Device Workspace backup panel |
| `manage_backup_integrations` | Create / edit / delete connections (credentials, signing secrets), alert policies, protected systems; record restore tests; acknowledge, resolve and ticket alerts |
| `approve_backup_restore` | Approve or deny restore requests for the customer (never your own request; asks for your password and authenticator code) |

Raising a restore request needs `view_backup_status`; recording its progress needs `manage_backup_integrations`.
`approve_backup_restore` is on for the built-in Owner and Organization Administrator roles (left as seeded) and off on
every other role; grant it explicitly where needed.

Both are staff-only. Owners and Organization Administrators get both; Service Managers, Level 1-3 technicians and Auditors get view. Existing built-in roles you have customized are left as they are.

## Proxmox Backup Server

1. In PBS create an API token (Configuration > Access Control > API Token) for a user with at least `Datastore.Audit` on the datastores and `Sys.Audit` for the task list.
2. In Clientst0r: **Backup Monitoring > Connections**, **Add** on the *Proxmox Backup Server* tile (every source has its own setup screen), the `https://host:8007` URL, and the token as `user@realm!tokenname:secret`. The token is stored encrypted and never shown again.
3. Use **Test**, then **Poll now**.

Each PBS backup group (for example `vm/100`) becomes a job and a protected system; each backup task becomes a run; datastores become repositories with capacity. PBS does not hold the backup schedule (the client does), so the schedule shows that. Retention comes from the PBS prune jobs when the token may read them.

Set the connection's **Customer** to pin everything it discovers to one customer; otherwise systems start at the owning organization and are reassigned from the customer page (the link icon next to a job's system).

## Push reports (restic, Borg, Kopia)

Create a connection with the provider; the signing secret and report URL are shown once. Each report is a JSON document:

```json
{
  "job":        {"id": "nightly-home", "name": "Nightly home", "schedule": "daily 02:00", "retention": "keep-daily 7"},
  "system":     {"id": "web01", "name": "web01"},
  "run":        {"id": "web01-2026-11-16T02:00:11Z", "status": "success",
                 "started_at": "2026-11-16T02:00:11Z", "finished_at": "2026-11-16T02:04:40Z",
                 "bytes": 123456789, "message": ""},
  "repository": {"id": "b2-main", "name": "B2 bucket", "total_bytes": 1000000000000, "used_bytes": 420000000000, "available": true}
}
```

`run.status` is `success`, `warning`, `failed` or `running`. `run.id` must be unique per run: it is what makes retries and replays harmless (a repeated report is acknowledged as `duplicate` and changes nothing; a `running` run is finished by a second report with the same id). `repository` is optional and may be sent alone.

Sign the exact request body: `X-Backup-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>." + body)>` with `X-Backup-Timestamp` as unix seconds. Requests more than five minutes off, or with a wrong signature, get `401`. Bodies over 256 KB get `413`.

Example wrapper around restic (run after `restic backup`, with `$SECRET`, `$URL` set):

```sh
#!/bin/sh
set -u
START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
restic backup /data --quiet; RC=$?
END=$(date -u +%Y-%m-%dT%H:%M:%SZ)
STATUS=success; [ "$RC" -ne 0 ] && STATUS=failed
BODY=$(printf '{"job":{"id":"nightly-data","name":"Nightly data"},"system":{"id":"%s","name":"%s"},"run":{"id":"%s-%s","status":"%s","started_at":"%s","finished_at":"%s"}}' \
  "$(hostname)" "$(hostname)" "$(hostname)" "$START" "$STATUS" "$START" "$END")
TS=$(date +%s)
SIG=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')
curl -fsS -X POST "$URL" -H 'Content-Type: application/json' \
  -H "X-Backup-Timestamp: $TS" -H "X-Backup-Signature: sha256=$SIG" --data "$BODY"
```

The same wrapper works for `borg create` or `kopia snapshot create`; only the backup command and exit-code handling change. Send the body with `--data` unchanged between signing and posting.

## Comet Backup

One connection per Comet Management Server (several allowed). Enter the server address, and the user name and password
of a dedicated administrator account restricted to read-only access (Comet 26.8.2 and later), limited to the tenants you
want to monitor; an account with two-factor sign-in cannot be used by the poller. Credentials are stored encrypted.

Each poll reads users, devices, protected items, storage vaults and the job history (`list-users-full`,
`get-jobs-for-date-range`) plus the server version and licensing counts (`meta/version`, `meta/stats`). Each device
becomes a protected system, each protected item a job and each storage vault a repository (size as the client measured
it, against the vault quota when one is set). Restore jobs are counted on the connection, not treated as backups. The
connection list shows the version, licensing counts and account, device and item counts from the last poll.

Comet users (or tenants) are mapped to customers explicitly under **Connections → Accounts**; nothing is matched by
name. Devices of a mapped account belong to that customer. **Console** links open the device in the Comet console; the
console's page addresses are not part of Comet's documented API, so check them against your console.

## Veeam Backup & Replication

Polled through the REST API with a user holding the *Veeam Backup Viewer* role. Jobs come from `jobs/states`, runs from
job sessions, repositories (capacity and used space) from `backupInfrastructure/repositories/states`. Veeam jobs protect
many machines and report per job, so no protected systems are created: machines behind a Veeam job stay *Unknown* in
coverage until another source links them or you record a decision.

## Overview and protection coverage

**Overview & coverage** lists every protected system from every provider, and every server, workstation, desktop,
laptop, NAS and SAN in the asset inventory, with customer, provider, coverage, last success, RPO, replication,
integrity check, restore verification, storage, open alerts and tickets. Filter by customer, provider, coverage or
name. Coverage states:

| State | Meaning |
|---|---|
| Protected (verified) | Linked to an asset; newest completed backup within the RPO |
| Failed | Latest backup failed |
| Overdue | Newest completed backup older than the RPO (or the job's missed threshold) |
| Not protected | An administrator confirmed that no provider covers the asset |
| Not required | An administrator decided the asset needs no backup |
| Unknown | No confirmed match yet, or the data is stale — never shown as not protected |

Backup success, replication (PBS sync jobs), integrity checks (PBS snapshot verification) and restore tests are
separate columns; none is inferred from another. The RPO is the device's recovery objective from Customer 360 when one
is set, otherwise the customer's alert policy RPO.

Matching: a provider system is linked to an asset only by a technician. After each poll, systems with the same serial
number, host name or name as one asset of the same customer get a *suggested match*; **Review suggested matches**
confirms or rejects them. Confirmed links are kept by the provider's stable identifier.

## Protection report

Each customer page has **Protection report** (on screen, PDF or CSV): every device with its coverage, last success,
RPO, replication, integrity check, restore verification and data age, plus the restore-test history. The compliance
evidence pack includes the same coverage figures (`backup_coverage.csv` in the download).

## Recovery points and retention

Each protected system has a page (**Recovery** on the overview, or the system name on the customer page) listing the
recovery points its provider reports, read-only, with the time each was taken, size, integrity check and whether it is
pinned against pruning, and an **as of** time (when the provider last listed them).

| Provider | Source of recovery points |
|---|---|
| Proxmox Backup Server | Every snapshot of every readable datastore. A datastore that cannot be read keeps its old points (never treated as pruned). |
| Veeam Backup & Replication | `GET /api/v1/restorePoints`, tied to jobs through `GET /api/v1/backups`. Job level: points appear on the job, not on a protected system. |
| Comet Backup | The snapshot named by each successful backup job in the job history. The admin API lists vault snapshots only through a live device, which Clientst0r never uses, so pruning is not visible; these points are labelled as taken from job history. |
| restic, Borg, Kopia | Not reported (shown as "Not reported", never as "no points"). |

Retention compliance compares the points with the customer's policy (**Alert policy**: minimum number of points and
how many days back the oldest point must reach). Without a policy nothing is judged. While the connection is stale the
points are shown as **Stale data** and are not assessed.

## Restore requests

A technician (**Request restore** on a system page, or Restore requests → Request restore), or a customer portal user
where the customer's policy allows it, asks for a system to be restored from a recovery point (or the newest good one),
with the scope, target and details. The request opens a ticket and a PSA approval. A second person holding
`approve_backup_restore` for that customer approves or denies it on the request page after confirming their password;
the PSA Approvals page sends them there. A technician with `manage_backup_integrations` then records progress
(in progress, completed or failed, with notes). Every step is in the audit log and noted on the ticket.

**Clientst0r never starts a restore in the backup product**: no step of a request calls a provider. The restore is
done in the backup product's own console. A completed request is not a verified restore; record a restore test for that
(**Record as restore test** on the request).

## Restore tests and reminders

A restore test is recorded by a person with evidence: notes, an evidence file (stored privately as an attachment,
downloadable only by staff who see backup status for that customer), or both. Only a **passed** restore test counts as a
verified restore; successful backups, recovery points and completed restore requests never do. A failed or missing test
is shown as such.

With **Remind when a protected system is due a restore test** in the policy (off by default), every protected system
with a backup job that was never restore-tested, or whose latest test is older than the policy's restore test age, gets
a *Restore test due* alert (and a ticket when automatic tickets are on), evaluated by the scheduled poll.

## Customer portal

Two policy switches, both off by default:

- **Recovery report**: the portal's Backups page shows the customer's protected and unprotected systems, last
  successful backup, last verified restore, recovery points summary and open restore requests. Customer-scoped; no
  provider configuration (addresses, accounts, console links) is shown; stale data is labelled.
- **Restore requests**: portal users who may file tickets can request a restore, approved by MSP staff as above.

## Alerts

Evaluated after each poll and each accepted report. Thresholds are per customer (Alert policy on the customer page), with built-in defaults of:

| Rule | Default |
|---|---|
| Missed: no completed backup within | 26 hours (per-job override available) |
| Failed: latest run failed | always |
| Repeated failures: last N runs failed | 2 |
| Repository capacity | 85% (critical from 95%) |
| Repository unavailable | always |
| Protected system with no job | on |
| No recent data from a connection | polled: 2 hours |
| Backup older than the RPO | off until an RPO is set (policy or device objective) |
| Replication failed / lagging | always / 24 hours without a successful copy |
| Device not protected | on; only for assets confirmed as not protected (never for unknown ones) |
| Restore test failed | on; the latest restore test of a system failed |
| Restore test due | off; reminder when a system was never restore-tested or its latest test is too old |

Backup alerts are written to the event layer (Events) like every other source. A ticket opened for an alert about a
backup job is resolved automatically only when a later backup succeeds (and nobody has worked on the ticket and the
closure requirements allow it); when an alert clears any other way the ticket stays open with a note for a technician
to decide. Resolving an alert by hand records who resolved it and an optional note.

One live alert exists per (connection, rule key); re-evaluation updates it. Alerts clear themselves when the condition clears, but never on stale data. Lifecycle: open, acknowledged, resolved. **Create ticket** opens one PSA ticket per alert (never a second); with *Open a PSA ticket for each new alert* on in the policy, new alerts open a ticket automatically.

The Alerts tab lists every live alert for the customers you can see, whichever customer is selected.

<!-- guide-figure: guide-stock-backup-alerts -->
![The backup alert list with numbered callouts on the Live and All filter, an alert's rule and title, its status, when it was last seen, its ticket and the Acknowledge, Create ticket and Resolve buttons](images/guides/guide-stock-backup-alerts.png "Assets → Backup Monitoring → Alerts.")

1. Live alerts only, or all alerts including resolved ones.
2. The rule that fired (amber for warning, red for critical) and what it found.
3. Status: open, acknowledged or resolved.
4. When it was last seen, and how many times the check has found it.
5. The ticket opened for this alert. An alert never gets a second one.
6. Acknowledge, Create ticket or Resolve. Shown to people who may manage backup integrations for that customer.
<!-- /guide-figure -->

The alert-to-ticket policy engine used for RMM alerts is tied to RMM connections, so backup alerts use their own ticket path for now.

## Scheduling

The poller is `manage.py poll_backup_monitoring [--connection ID] [--no-alerts]`, registered with the scheduler as *Backup Monitoring Poll + Alerts* (every 15 minutes by default). It exits non-zero when any connection fails to poll, so the scheduler records the failure.

## Planned

Acronis, Cove, Datto and Synology adapters; Comet replication status and webhooks; starting a backup and an opt-in,
approved restore action in a provider that supports one (74.13); Comet vault snapshot listing; importing restore-test
records from other tools; routing backup alerts through the shared alert policy engine.
