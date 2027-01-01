# Background tasks and exports (153.81, 153.82)

Workstream W5 of the Platform optimization program (roadmap Phase 153). Review date 2026-12-18, base commit
`69be7e26d`, branch `dev/opt-runtime`. Findings use the `RUN-NN` (background tasks) and `EXP-NN` (exports) series.
Every "fixed" row has a regression test that was run against the previous code and failed there.

## Background tasks (153.81)

### What runs, and what keeps two runs apart

| Unit (deploy/) | Runs | Interval | Overlap protection |
|---|---|---|---|
| `clientst0r-scheduler` | `run_scheduler`: every `ScheduledTask` that is due (about 110 task types, `COMMAND_TASKS` plus built-ins), one after another | timer every minute | systemd does not start a oneshot unit that is still active; each task row is claimed with a conditional UPDATE (`ScheduledTask.claim`), a run left `running` is reclaimed after 360 min |
| `clientst0r-monitor` | `check_websites` | 5 min | systemd only; **also run by the scheduler task `website_monitoring`** (enabled by default, 5 min) — see RUN-01 |
| `clientst0r-psa-sync` | `sync_psa` | 1 h | systemd only; the scheduler's `psa_sync` (off by default) runs the same command; no per-connection lock (RUN-09) |
| `clientst0r-rmm-sync` | `sync_rmm` | 1 h | per-connection lock in the database (`RMMConnection.sync_lock_until`, 30 min) |
| `clientst0r-accounting-sync` | `accounting_sync` | 1 h | systemd; scheduler task `accounting_sync` off by default |
| `clientst0r-breach-scan` | `check_password_breaches` | daily 02:00 | systemd; the scheduler's `password_breach_scan` is also enabled daily; per-entry scan frequency makes the second run skip entries checked within it, but two runs at the same moment both check (RUN-10) |
| `clientst0r-auto-update` | `scripts/auto_update.sh` | daily 02:00 | systemd |

None of the units sets `TimeoutStartSec`; for `Type=oneshot` that means no start timeout, so a run that hangs
keeps its timer from firing again (RUN-08).

### Findings

| ID | Job | Finding | Severity | Status | Test (fails on the old code) |
|---|---|---|---|---|---|
| RUN-01 | `check_websites` | Two overlapping runs (scheduler task and monitor timer, both every 5 min) read the monitor list once and both checked every due monitor: two outbound requests and two history rows per monitor. Each check is now claimed with a conditional UPDATE of `last_checked_at` (only when still due); `--force` unchanged | Low | fixed | `monitoring/tests_check_overlap.py::OverlappingRunsTests` |
| RUN-02 | `payments/autopay.py` | **Double charge.** A timeout, connection error or provider 5xx (the charge may have gone through) was recorded as a failed attempt; the retry then made attempt n+1 with a new idempotency key, which the provider treats as a new payment. Now the attempt stays open (`failure_code=outcome_unknown`) and the next run re-sends it with the same key within 23 h (providers keep a key's answer at least 24 h); past that it is left for staff to check in the provider and nothing is charged. The same path re-sends an attempt left `created` by a process stopped before the provider call (it blocked the cycle for good). Declines are unchanged (failed, retry scheduled). Stripe and GoCardless | High | fixed | `payments/tests.py::AutopayUnknownOutcomeTests` |
| RUN-03 | `run_scheduled_reports` | One refused recipient address made the run fail and retry (15 min, doubling up to a day, without end), and every retry re-sent the report to every recipient already served. Now each address is tried; when some were sent the schedule rolls forward with `delivery_failed` and the addresses in the error; when none were sent it retries as before | Medium | fixed | `reports/tests_scheduled_delivery.py::PartialDeliveryTests` |
| RUN-04 | `psa_apply_late_fees` | The "already charged" check matched `description__startswith='Late fee for INV-1'`, which also matches INV-10's fee, so INV-1 never got its late fee once INV-10 had one. Now the tag followed by its separator | Low | fixed | `psa/tests/test_scheduled_job_idempotency.py::LateFeeTagTests` |
| RUN-05 | `psa_run_recurring_tickets` | `next_run_at` was saved once after the catch-up loop: a run stopped part-way left its tickets and the old date, and the next run made them again; the error recorded on a failed cycle was wiped by the final save. Ticket and advance now commit together per cycle; the error is kept until a run succeeds | Medium | fixed | `psa/tests/test_scheduled_job_idempotency.py::RecurringTicketCatchUpTests` |
| RUN-06 | SMTP without `core.mailer` | `django.core.mail` with no connection (e-mail digests, licensing and warranty alerts, KB reminders, threaded replies) had no socket timeout: one unanswering mail server kept a task `running` until the 6-hour reclaim, which then started a second run beside it. `EMAIL_TIMEOUT` (default 30 s, env `EMAIL_TIMEOUT`) | Medium | fixed | `core/tests/test_background_jobs.py::EmailTimeoutTests` |
| RUN-07 | `psa/workflow_engine.py` (fire-once rules, `psa_sla_workflow_tick`) | Reported by the review, not reproduced: the firing marker is written after all actions; an exception other than held / skipped in a later action leaves the earlier actions (internal note, assignment, watcher) to run again every tick, capped at 20 per ticket per hour. Reproduced (an internal note written at each of three updates). The marker is now claimed in its own transaction before the actions run (unique rule/ticket pair; a concurrent run skips); a failed action is recorded in the rule and its run, not retried (153.85) | Medium | fixed | `psa/tests/test_workflow_fire_once.py::FireOnceFailureTests` |
| RUN-08 | systemd units | No start timeout on oneshot units; a hung run blocks its timer. Outbound calls inside have their own timeouts (requests 5-30 s, SMTP now 30 s). Owner accepted 2026-12-18: `TimeoutStartSec=6h` on the scheduler, sync, monitor, breach-scan and accounting units (the updater left alone: stopping it during a migration is worse). 6h is the scheduler's stale-run window; no run lengths could be measured (the journal is not readable by the app user), so it is an upper bound to tighten from observed durations. New installs from the units; existing installs from a drop-in the root helper writes at the update (`apply-system-config`, docs/SYSTEMD_SANDBOXING.md) (153.85) | Low | fixed | `core/tests/test_scheduler_lanes.py::SchedulerUnitTests` |
| RUN-09 | `sync_psa` | No overlap lock per connection (RMM has one): the timer, the scheduler task and a retry from the UI can sync one connection at once; the unique `(connection, external_id)` constraints stop duplicate rows, the losing writes are counted as errors. `PSAConnection.sync_lock_until` (integrations 0054) and the same conditional-UPDATE lock as RMM; an overlapping run raises `SyncAlreadyRunning` without recording a failure; the manual sync answers 409 "already running" (153.85) | Low | fixed | `integrations/tests_unifi_sync_health.py::PsaRmmHealthTests` |
| RUN-10 | `check_password_breaches`, `check_websites` | Shipped both as a systemd timer and as an enabled scheduler task; the duplicate work is bounded (per-entry and per-monitor intervals, RUN-01). Owner accepted 2026-12-18: the scheduler tasks stay (on by default, they honour Settings > Scheduler); `install.sh` installs the `monitor` and `breach-scan` timers but no longer enables them. On an existing install the timers stay and run with `--skip-if-scheduled` (root helper drop-in): they do nothing while the scheduler runs the job and take over when it does not (`core/scheduler_routes.py`) (153.85) | Low | fixed | `core/tests/test_scheduler_lanes.py::SchedulerUnitTests` |
| RUN-11 | `psa_run_recurring_purchases` (`psa/models.py` `spawn_pr`) | Reported by the review, not reproduced: requisition, lines and the template advance are not one transaction; a bad snapshot value raises after the requisition exists and the template never advances (one partial draft a day). Reproduced (a draft left behind, template not advanced). `spawn_pr` is one transaction: a bad value leaves nothing and the template stays due; the command reports it and goes on with the other templates (153.85) | Medium | fixed | `psa/tests/test_phase3_5_features.py::RecurringPurchaseTemplateTests` |
| RUN-12 | `kb_review_reminders` | No sent marker (the docstring's 7-day de-duplication does not exist): any extra run re-mails every owner of an overdue article. Reproduced (two mails from two runs). `Document.review_reminder_sent_at` (docs 0024), set when the reminder listing the article is sent; an article is reminded at most every 7 days; a failed send is not marked (153.85) | Low | fixed | `docs/tests.py::KBReviewReminderCommandTests` |
| RUN-13 | `run_scheduler` | Tasks run one after another in one process: a long task (breach scan, security scan) delays every other due task, including outbound mail, for its duration. Owner accepted 2026-12-18: `run_scheduler --lane short|long`; the new `clientst0r-scheduler-long` unit (every 5 min) runs the breach, security and Python dependency scans, the every-minute scheduler the rest. The short lane leaves them only while the long lane ran within 15 min, so an install without the new unit (or Docker, which keeps `--lane all`) runs them as before; the root helper installs the unit on existing native installs at the update; `claim()` keeps the lanes from running one task twice (153.85) | Low | fixed | `core/tests/test_scheduler_lanes.py::SchedulerLaneTests` |
| RUN-14 | `integrations/health_overview.py` retry lock | Kept in the per-process cache: two workers can both start a retry of one connection (RMM is protected by its database lock). Now `core.shared_counter.acquire`/`release` in the shared store (153.84): one of six processes takes it. Since 59.24 the unique key of the queued `IntegrationRetry` row keeps one retry per connection instead | Low | fixed | `core/tests/test_shared_counter.py::SharedFileCounterTests` |

Reviewed, safe (claim before send, unique constraint, or marker in the same transaction): `psa_ticket_reminders`,
`vehicles_service_alerts`, `agreement_usage_alerts`, `pulse_send_due`, `psa_send_outbound`,
`psa_generate_recurring_invoices` (unique per period), autopay re-runs (unique (invoice, cycle, attempt)),
`check_incident_sla_breaches`, `send_security_digests`; mail sent before its marker is written with a window of one
crash (`send_email_digests`, `licensing_alerts`, `agreement_reminders`, `assets_warranty_alerts`).

## Exports (153.82)

### Changed

| ID | Export | Before | After | Same output | Test |
|---|---|---|---|---|---|
| EXP-01 | Audit log CSV (`audit/views.py` `export_audit_logs`, cap 5,000 rows) | `HttpResponse` holding the whole file; every row object | `StreamingHttpResponse` (`core.csv_safe.streaming_response`) over `QuerySet.iterator(chunk_size=500)`; same filters (customer, action, user, type, dates), order and cap | byte-identical to the previous code (kept as the oracle in the test) on rows with formula-like text, unicode, newlines, empty fields | `audit/tests_export_streaming.py::AuditCsvStreamingTests` |
| EXP-02 | Managed devices CSV (`mdm/views.py` `_devices_csv`, cap 20,000) | whole file in memory; customer, asset and connection read per device | streamed; `select_related('organization', 'asset', 'connection')`; same queryset from the view (customer scope, filters) | byte-identical (oracle in the test); customer isolation covered by `mdm/tests.py::ViewTests` | `mdm/tests_export_streaming.py::DeviceCsvStreamingTests` |
| EXP-03 (153.86) | Audit log JSON (`audit/views.py` `export_audit_logs`, cap 5,000) | `json.dumps` of a list of every row | `StreamingHttpResponse`: each entry `json.dumps(..., indent=2)` indented one level, `,\n` between, `[]` when empty; rows in key chunks (`core.csv_safe.iter_rows`) | byte-identical to `json.dumps(rows, indent=2)` (oracle; quotes, tabs, line breaks, unicode, empty, one row) | `audit/tests_export_streaming.py::AuditJsonStreamingTests` |
| EXP-04 (153.86) | Mileage CSV (`psa/field_mode.py` `mileage_report`, `?format=csv`, unbounded) | whole file in memory | streamed, rows in key chunks | byte-identical (oracle) | `psa/tests/test_export_streaming_153_86.py::ExportTests` |
| EXP-05 (153.86) | Payroll CSV (`psa/views/time_tracking.py` `timesheet_payroll_export`) | two queries per submission (each total reads `entries.all()`) | `prefetch_related('entries')`: 26 → 26 queries from 2 to 12 submissions (was 26 → 46) | byte-identical (oracle) | `psa/tests/test_export_streaming_153_86.py::ExportTests` |

**MariaDB (found by the 153.90 CI run).** `QuerySet.iterator(chunk_size=500)` streams on SQLite and PostgreSQL, but the MySQL/MariaDB driver loads the whole result set into client memory, so on MariaDB both exports still held every row (CI: 1,000 audit rows 0.6 MB, 4,000 rows 2.5 MB, `test_memory_does_not_grow_with_rows` failed). Both now read the ordered keys first and the rows in chunks of 500 by key through the same queryset (`core.csv_safe.iter_rows`, `core/tests/test_csv_safe.py::IterRowsTests`): 1 + ceil(n / 500) queries, one chunk of rows in memory, output unchanged (the byte-identical tests pass).

Measured 2026-12-18 in the test database (SQLite, in-process, tracemalloc peak while building and reading the whole
response; old = the previous implementation run on the same rows; median of 3 runs; host load average 11-16, so
times are indicative):

| Export | Rows | Old peak | New peak | Old queries | New queries | Old time | New time | Bytes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Audit log CSV | 1,000 | 1.21 MB | 0.68 MB | 1 | 1 | 0.18 s | 0.21 s | 114,957 |
| Audit log CSV | 5,000 | 5.92 MB | 1.77 MB | 1 | 1 | 1.02 s | 1.06 s | 574,640 |
| Managed devices CSV | 1,000 | 12.32 MB | 3.14 MB | 2,501 | 1 | 7.0 s | 1.0 s | 111,441 |
| Managed devices CSV | 5,000 | 54.79 MB | 3.76 MB | not counted (query log of 9,000 entries overflowed) | not counted | 62.7 s | 6.5 s | 565,441 |

Peak memory of the streamed exports grows far less than the row count (audit log ×2.6 for ×5 rows, the chunk
and the queryset machinery; devices ×1.2); the buffered ones grew with it (×4.9, ×4.4). The test pins that the peak
at 4,000 rows stays under three times the peak at 1,000 (the buffered export: about four times).

### Reviewed, not changed

| Export | Why |
|---|---|
| Report CSV exports (`reports/views/*`, 17, and `reports/views/common.py` `_csv_response`) | Reviewed in 153.86 after the split: each writes rows the report has already computed for its page (aggregates per customer, technician, priority, month, or a capped list), so the rows are in memory either way; streaming would save only the response buffer. The slow part of the heavy ones is the computation (DB-014 fixed the ticket reads) |
| Saved query CSV | The same rows the page shows, capped at 1,000 |
| Licensing CSV | Needs the whole list first to decide which customers' costs the viewer may see (`_cost_orgs`); bounded by the customer's subscriptions |
| Threat explorer CSV (`EXPORT_LIMIT`), TI dashboard CSV, request builder CSV, pulse CSV, executive drill-down CSV, billing integrity CSV, dashboard CSV | Bounded lists or aggregates (one row per group), already built for the page |
| Connector import errors CSV | Already iterates (`.iterator()`) |
| PDF and XLSX exports | The libraries build the whole document before writing it; the format does not allow row-by-row output here |
| Backups | Excluded from 153.82 |
