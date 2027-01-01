"""Scheduled tasks.

core.models.scheduling: moved verbatim from core/models.py (roadmap 153.71).
"""
from django.db import models


class ScheduledTask(models.Model):
    """
    Database-driven task scheduler.
    Defines recurring tasks with their schedules.
    """
    TASK_TYPES = [
        ('asset_age_check', 'Asset Age Warning Check'),
        ('cleanup_stuck_scans', 'Cleanup Stuck Security Scans'),
        ('domain_expiry_check', 'Domain Expiry Check'),
        ('equipment_catalog_update', 'Equipment Catalog Update'),
        ('firmware_check', 'Firmware Update Check'),
        ('password_breach_scan', 'Password Breach Scanning'),
        ('python_dep_scan', 'Python Dependency Vulnerability Scan'),
        ('system_warnings_digest', 'System Warnings Digest Email'),
        ('vault_password_expiry', 'Vault Password Expiry Notifications'),
        # Phase 40.1 (v3.17.538). Trims the website check history that uptime
        # percentages are computed from — the highest-volume table in the app.
        ('prune_monitor_checks', 'Prune Website and WAN Check History'),
        # Phase 34.2 (v3.17.545). Collects device configs over SSH; the
        # per-device cadence lives on the target, so running this hourly is
        # fine and each device is still only polled as often as configured.
        ('network_config_backup', 'Network Device Config Backup'),
        ('psa_sync', 'PSA Synchronization'),
        # Phase 44.3 (v3.17.531). A systemd timer is also shipped; this
        # entry is for installs that run the in-app scheduler instead.
        ('accounting_sync', 'Accounting Sync (QuickBooks Online / Xero)'),
        ('rmm_sync', 'RMM Synchronization'),
        ('scheduling_alerts', 'Scheduled Task Alerts'),
        ('security_scan', 'Automated Security Scan'),
        ('ssl_expiry_check', 'SSL Certificate Expiry Check'),
        ('update_check', 'System Update Check'),
        ('warranty_check', 'Warranty Expiry Check'),
        ('website_monitoring', 'Website Monitoring Checks'),
        # v3.17.599: periodic management commands that were scheduled only by
        # a crontab the update script installed (or by nothing at all). Each
        # one is dispatched by name through run_scheduler.COMMAND_TASKS, so
        # every install type — native, Docker, updated — runs them from this
        # one scheduler with no crontab.
        ('psa_generate_recurring_invoices', 'PSA Recurring Invoices (current period only)'),
        ('psa_advance_subscription_lifecycle', 'PSA Contract Lifecycle (resume / cancel / expire)'),
        ('psa_auto_renew_contracts', 'PSA Contract Auto-Renewal'),
        ('rmm_warranty_tickets', 'Warranty-Expiring Tickets'),
        ('psa_sla_workflow_tick', 'PSA SLA Workflow Tick'),
        ('psa_escalate_idle_approvals', 'PSA Idle Approval Escalation'),
        ('psa_run_recurring_purchases', 'PSA Recurring Purchase Requisitions'),
        ('psa_generate_workflow_suggestions', 'PSA Workflow Suggestions (optional AI)'),
        ('psa_run_recurring_tickets', 'PSA Recurring Tickets'),
        ('psa_poll_email', 'PSA Email-to-Ticket Polling'),
        ('psa_send_outbound', 'PSA Outbound Email Retry Worker'),
        ('psa_auto_replenish_suggestions', 'Stock Minimum Scan'),
        ('psa_apply_late_fees', 'PSA Late Fees'),
        ('psa_count_usage', 'PSA Usage Counts (checked against inventory)'),
        ('kb_review_reminders', 'KB Review Reminders'),
        ('auto_document_field_visits', 'Field Visit Auto-Documentation (GPS)'),
        ('prune_technician_locations', 'Prune Technician Location History'),
        ('sync_distributors', 'Distributor Health Probe'),
        ('run_scheduled_reports', 'Scheduled Reports'),
        ('poll_security_alerts', 'Security Alert Polling'),
        ('poll_backup_monitoring', 'Backup Monitoring Poll + Alerts'),
        ('mdm_sync', 'Device Management (MDM) Sync + Compliance Alerts'),
        ('check_incident_sla_breaches', 'Security Incident SLA Breach Check'),
        ('recompute_exposure_scores', 'Security Exposure Score Recompute'),
        ('assets_warranty_alerts', 'Asset Warranty Expiry Emails'),
        ('assets_capture_baselines', 'Asset Configuration Baselines'),
        ('assets_generate_remediation_suggestions', 'Asset Remediation Suggestions (optional AI)'),
        ('send_compliance_recertifications', 'Compliance Recertification Reminders'),
        ('sync_network_assets', 'Network Device Asset Sync'),
        ('update_geoip_db', 'GeoIP Country Database Refresh'),
        ('check_wans', 'WAN Connection Checks'),
        ('sync_licenses', 'Software License Sync (Microsoft 365 / Pax8)'),
        ('licensing_alerts', 'Software License Renewal and Utilization Alerts'),
        # v3.17.648: recovers missed rem0te callbacks for ticket analysis jobs
        # and expires stale ones (OPTIONAL AI; nothing to do when unused).
        ('poll_analysis_jobs', 'Ticket AI Analysis Job Recovery (optional AI)'),
        ('run_migration_rehearsals', 'IT Glue / Hudu Migration Rehearsal Worker'),
        # Phase 9.4: weekly digest of unresolved security alerts to opted-in
        # customer contacts; Phase 12: erase secure ticket replies past retention.
        ('send_security_digests', 'Security Alert Weekly Digest (customer contacts)'),
        ('psa_purge_secure_replies', 'Erase Expired Secure Ticket Replies'),
        ('agreement_reminders', 'Agreement Signature Reminders'),
        ('kb_link_check', 'KB Dead Link Check'),
        ('ldap_group_sync', 'LDAP Group Mapping Sync'),
        # Office documents: remove unaccepted editor saves past retention and
        # expired diagnostics files; close sessions nobody closed.
        ('office_purge_quarantine', 'Purge Office Quarantine'),
        # Managed Local ONLYOFFICE: advances the queued lifecycle operation
        # (drain, server operation, verification). Nothing to do when unused.
        ('office_managed_operations', 'Managed ONLYOFFICE Operations'),
        ('upgrade_backup_prune', 'Pre-upgrade Backup Cleanup'),
        ('snyk_cli_update_check', 'Snyk CLI Update Check'),
        # Contract documents: e-mail / finalization jobs, and hourly upkeep.
        ('contracts_jobs', 'Contract Jobs'),
        ('contracts_maintenance', 'Contract Reminders and Expirations'),
        # Edit in Microsoft 365: reminders and cleanup of idle sessions.
        ('m365_edit_sessions', 'Microsoft 365 Edit Sessions'),
        # Pulse checks: monthly / quarterly service-feedback sends.
        ('pulse_send_due', 'Pulse Check Scheduled Sends'),
        # Payments: charge due invoices against authorized default methods.
        ('run_autopay', 'Invoice Autopay (payment providers)'),
        # Agit8or Connect: signed event delivery queue and key rotation.
        # Both do nothing unless AGIT8OR_CONNECT_ENABLED and a connection exists.
        ('connect_deliver_events', 'Connected Applications: Event Delivery'),
        ('connect_rotate_keys', 'Connected Applications: Key Rotation'),
        # Health checks, automatic reconnection with backoff, ordered event
        # queue drain (Quick Connect increment D). Does nothing unless Connect is on.
        ('connect_monitor', 'Connected Applications: Health Monitor'),
        ('connect_directory_previews', 'Connected Applications: Scheduled Customer Directory Previews'),
        # Customer health score: nightly snapshot per client.
        ('compute_health_scores', 'Customer Health Score Snapshots'),
        # Pricing Advisor: nightly profitability facts and detectors (never changes prices).
        ('run_advisor', 'Pricing Advisor (profitability findings)'),
        # API Access Control: undo changes whose rollback window ended, prune old
        # refusals and expired webhook replay records (v3.17.717).
        ('api_access_tick', 'API Access Control Maintenance'),
        ('events_tick', 'Shared Event Layer Ingestion'),
        ('audit_chain', 'Audit Log Seal and Tamper Check'),
        ('psa_ticket_reminders', 'PSA Ticket Reminders'),
        ('vehicles_service_alerts', 'Vehicle Service Alerts'),
        # Phase 94.3 / SR-17: encrypted backups of this install to another
        # host, plus weekly restore verification. Does nothing until a
        # destination and backup key are set up in Settings -> Off-host Backups.
        ('offhost_backup', 'Off-host Backup and Restore Verification'),
        ('send_email_digests', 'Notification E-mail Digests'),
        # Phase 115.6 (OPTIONAL AI): queued automatic internal AI notes and
        # retention of unreviewed AI outputs. Idle unless AI and the switch are on.
        ('si_resolution_tick', 'Service Intelligence: Automatic AI Notes and Retention'),
        # Customer 360 (116.9): public DNS / RDAP / certificate discovery of the
        # domains a customer's register opts in, plus domain findings e-mails.
        ('customer360_domain_discovery', 'Customer Domain Discovery and Findings'),
        # Phase 116.22: tickets for missing critical documentation (opt-in per standard).
        ('readiness_missing_doc_tickets', 'Missing Documentation Tickets'),
        # Phase 71.6 / 71.8: the accounting outbox (updates, voids, credit
        # memos, gateway payments and refunds, webhook refreshes).
        ('accounting_queue', 'Accounting Sync Queue (QuickBooks Online / Xero)'),
        # Phase 36.3: recurring over- / under-servicing alerts on agreements.
        ('agreement_usage_alerts', 'Agreement Over- / Under-servicing Alerts'),
        ('identity_tick', 'Access Reviews and Break-glass Alerts'),
        # Uploaded import files and staged migration attachments past
        # retention (imports.retention); imported records stay.
        ('import_staging_cleanup', 'Import Staging File Cleanup'),
        # Phase 118.16: Threat & Exposure score recalculation (threat_exposure.jobs).
        # Does nothing while the module or "Automated scoring" is off.
        ('threat_exposure_recalc', 'Threat & Exposure: Recalculate Changed Customers'),
        ('threat_exposure_recalc_all', 'Threat & Exposure: Daily Recalculation'),
        # Phase 118.17 / 118.18: Threat & Exposure findings and snapshots. Both do
        # nothing while the module (off by default) or their switch is off.
        ('threat_exposure_findings', 'Threat & Exposure: Automated Findings'),
        ('threat_exposure_snapshots', 'Threat & Exposure: Scheduled Snapshots and Retention'),
        ('threat_exposure_ai_adjust', 'Threat & Exposure: AI Score Adjustments (optional AI)'),
        # Phase 118.22: risk decision expiry, expiry and review reminders, assessment expiry.
        ('threat_exposure_maintenance', 'Threat & Exposure: Risk Decision Expiry and Reminders'),
        # Phase 118.24: stored integration data into observations and conflicts (idle while the
        # module or the "Integration adapters" switch is off).
        ('threat_exposure_adapters', 'Threat & Exposure: Integration Adapters'),
        ('threat_exposure_intel', 'Threat & Exposure: Threat Intelligence Correlation'),
        # Phase 158: queued imports (idle while Cryptographic Security is off).
        ('crypto_security_run', 'Cryptographic Security: Queued Work'),
        # Phase 119 (119.2): threat intelligence tasks (threat_exposure.jobs.TI_TASKS). Seeded
        # disabled; each is idle while the module, "Threat intelligence" or its switch is off.
        ('ti_feeds_vuln', 'Threat Intelligence: Vulnerability Feeds'),
        ('ti_feeds_news', 'Threat Intelligence: Security Newsfeeds'),
        ('ti_inventory', 'Threat Intelligence: Technology Inventory'),
        ('ti_correlate', 'Threat Intelligence: Customer Impact Correlation'),
        ('ti_reconcile', 'Threat Intelligence: Daily Reconciliation'),
        ('ti_connectors', 'Threat Intelligence: Generic Connectors'),
        ('ti_alerts', 'Threat Intelligence: Alert Rules'),
        ('ti_briefings', 'Threat Intelligence: Watchlist Briefings'),
        ('ti_retention', 'Threat Intelligence: Retention'),
        # 151.12: expire vault approvals, access grants and checkouts.
        ('vault_grant_sweep', 'Vault Approval, Grant and Checkout Expiry'),
        # Roadmap 151.10: advances vault key rotation / re-encryption jobs that an
        # administrator started (vault.crypto.jobs). Does nothing when none is running.
        ('vault_rotation_tick', 'Vault Key Rotation Jobs'),
        # 151.13: suspicious vault access detection counters older than a day.
        ('vault_detection_prune', 'Vault Detection Counter Cleanup'),
        # 51.98: stored outbound webhook events (vault) delivered with retries.
        ('webhook_outbox', 'Webhook Outbox Delivery'),
        # 59.19: stored push and vault incident notifications; queued Snyk scans.
        ('delivery_outbox', 'Push and Vault Notification Outbox Delivery'),
        ('snyk_scan_queue', 'Queued Snyk Scans (started from the browser)'),
        # 59.24: integration retries a web process did not start or finish.
        ('integration_retry_queue', 'Queued Integration Retries'),
        # 103.5: quote expiry, expiry reminders, acceptance after multi-party signing.
        ('psa_quote_lifecycle', 'Quote Expiry, Reminders and Signed-Document Acceptance'),
    ]

    task_type = models.CharField(max_length=50, choices=TASK_TYPES, unique=True)
    description = models.TextField(blank=True)

    # Schedule configuration
    enabled = models.BooleanField(default=True, help_text='Enable/disable this scheduled task')
    interval_minutes = models.PositiveIntegerField(
        default=5,
        help_text='How often to run this task (in minutes)'
    )

    # Execution tracking
    # Set when a run *starts*, not when it finishes — the stale-run reaper in
    # should_run() measures the age of the claim from it.
    last_run_at = models.DateTimeField(null=True, blank=True, help_text='When the last run started')
    next_run_at = models.DateTimeField(null=True, blank=True, help_text='Next scheduled execution time')
    last_status = models.CharField(
        max_length=20,
        choices=[
            ('failed', 'Failed'),
            ('pending', 'Pending'),
            ('running', 'Running'),
            ('success', 'Success'),
        ],
        default='pending'
    )
    last_error = models.TextField(blank=True, help_text='Last error message if failed')
    run_count = models.PositiveIntegerField(default=0, help_text='Total number of executions')
    # 59.17: which scheduler runner (its lease holder id, host:pid:token) holds
    # the 'running' claim, and when that runner last confirmed it is still
    # working on it (its lease keeper renews this every third of the lease
    # lifetime). A claim whose holder no longer holds a live lease and stopped
    # renewing is taken over after one lease lifetime instead of STALE_RUN_MINUTES.
    claimed_by = models.CharField(
        max_length=200, blank=True, default='',
        help_text='Scheduler runner (lease holder) that claimed the current or last run')
    claim_renewed_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the claiming runner last confirmed it is still running this task')

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'scheduled_tasks'
        ordering = ['task_type']

    # A run still flagged 'running' this long after it started is treated as
    # abandoned and may be re-claimed. Comfortably above the slowest shipped
    # task: the security scan's own stuck-scan cleanup gives Snyk 2 hours.
    STALE_RUN_MINUTES = 360

    def __str__(self):
        return f"{self.get_task_type_display()} (every {self.interval_minutes} min)"

    def is_stale_run(self):
        """True when this task is flagged 'running' but nothing is running it.

        Only a live scheduler process sets that flag, and it clears it in the
        same `handle()` call — so the flag can outlive the work in exactly one
        situation: the process died before it could clear it. A reboot, an OOM
        kill, `systemctl stop` mid-run, a deploy that restarts the box while the
        nightly breach scan is halfway through the vault.

        Nothing else clears the flag. There is no reaper elsewhere, and the
        Settings > Scheduler page offers no reset, so before this check a single
        badly-timed reboot took a task off the schedule permanently and
        silently — the row just sat at 'running' with its next_run_at receding
        into the past, and the only recovery was editing the database by hand.
        """
        if self.last_status != 'running':
            return False
        if not self.last_run_at:
            # Flagged running with no start time recorded: nothing can be
            # measured, and no live run can be in this state.
            return True
        from django.utils import timezone
        from datetime import timedelta
        return timezone.now() - self.last_run_at >= timedelta(minutes=self.STALE_RUN_MINUTES)

    def holder_is_gone(self, now=None):
        """59.17: True when this task is flagged 'running' by a runner that has
        stopped: its lease is no longer live, it has not renewed the claim for
        one lease lifetime, and (when it ran on this host) its process is gone.

        A runner that lost its lease but is still alive keeps renewing the
        claim from its lease keeper, so its task is never taken from it; a
        runner on this host whose process still exists is never declared dead,
        whatever the database says. Rows claimed before 59.17 (no holder
        recorded) keep the STALE_RUN_MINUTES rule."""
        if self.last_status != 'running' or not self.claimed_by:
            return False
        from django.utils import timezone
        from datetime import timedelta
        from core import scheduler_lease
        now = now or timezone.now()
        grace = timedelta(seconds=scheduler_lease.lease_ttl_seconds())
        if self.claim_renewed_at and now - self.claim_renewed_at < grace:
            return False
        if scheduler_lease.holder_has_live_lease(self.claimed_by, now):
            return False
        return not scheduler_lease.holder_process_alive_here(self.claimed_by)

    def should_run(self):
        """Check if this task should run now based on schedule."""
        if not self.enabled:
            return False

        if self.last_status == 'running':
            # Don't overlap a live run. A dead one is a different matter: the
            # work it claimed never happened, so the task is due now regardless
            # of what next_run_at says (which, for a run interrupted on its
            # first execution, is still None).
            return self.is_stale_run() or self.holder_is_gone()

        from django.utils import timezone
        now = timezone.now()

        # Never run: due now, unless a first run was deliberately put in the
        # future. Rows seeded by get_or_create_defaults() get a first run one
        # interval out, so a newly shipped task appears on Settings > Scheduler
        # (where it can be switched off) before it does anything.
        if not self.last_run_at:
            return self.next_run_at is None or now >= self.next_run_at

        # Check if next_run_at is in the past
        if self.next_run_at and now >= self.next_run_at:
            return True

        return False

    def claim(self, holder=''):
        """Take the run lock, returning True only if this process won it.

        A conditional UPDATE rather than a read-then-write, because the timer
        fires every minute and plenty of tasks run longer than that: two
        scheduler processes can hold the same row, both having decided it is
        due. The database settles it — the second UPDATE re-evaluates its WHERE
        against the first one's committed write, matches nothing, and reports 0
        rows, so that process skips the task instead of running it twice.

        The same WHERE is what lets a stale claim be taken over: a 'running' row
        older than STALE_RUN_MINUTES is as claimable as an idle one, and (59.17)
        so is one whose claiming runner is gone (holder_is_gone()): the UPDATE
        re-checks inside itself that the holder recorded on the row is the one
        this process judged dead, that it still has no live lease and that it
        has not renewed the claim since.

        holder: this runner's lease holder id, recorded on the row.
        """
        from django.utils import timezone
        from datetime import timedelta
        from core import scheduler_lease

        now = timezone.now()
        stale_before = now - timedelta(minutes=self.STALE_RUN_MINUTES)
        # 59.12: an idle row must still be due when the UPDATE runs, not only
        # when this process read it. A runner working from an older snapshot
        # (another host's runner, or a lane that read the task list minutes
        # ago) would otherwise re-claim a task the first runner had just
        # finished and rescheduled, and run it a second time. Same rule as
        # should_run(): due once next_run_at has passed; a row that never ran
        # and has no next_run_at is due.
        due = (
            models.Q(next_run_at__lte=now)
            | models.Q(next_run_at__isnull=True, last_run_at__isnull=True)
        )
        claimable = (
            (~models.Q(last_status='running') & due)
            | models.Q(last_status='running', last_run_at__isnull=True)
            | models.Q(last_status='running', last_run_at__lt=stale_before)
        )
        if self.holder_is_gone(now):
            claimable |= scheduler_lease.abandoned_claim_q(self.claimed_by, now)
        won = type(self).objects.filter(pk=self.pk, enabled=True).filter(claimable).update(
            last_status='running', last_run_at=now, claimed_by=holder or '', claim_renewed_at=now,
        )
        if won:
            self.last_status = 'running'
            self.last_run_at = now
            self.claimed_by = holder or ''
            self.claim_renewed_at = now
        return bool(won)

    def calculate_next_run(self):
        """Calculate the next run time based on interval."""
        from django.utils import timezone
        from datetime import timedelta

        now = timezone.now()
        if self.last_run_at:
            self.next_run_at = self.last_run_at + timedelta(minutes=self.interval_minutes)
        else:
            self.next_run_at = now + timedelta(minutes=self.interval_minutes)

    def mark_completed(self, error=None):
        """Mark task as completed (success or failed).

        59.17: when this run recorded its runner on the claim, the row is only
        written while that claim is still ours. If another runner took the
        task over (this runner was cut off from the database for longer than
        a lease lifetime and judged dead), its run owns the row now; this late
        result is logged and dropped instead of clearing the other run's claim.
        Returns False in that case."""

        if error:
            self.last_status = 'failed'
            self.last_error = str(error)
        else:
            self.last_status = 'success'
            self.last_error = ''

        self.run_count += 1
        self.calculate_next_run()
        if not self.claimed_by:
            self.save(update_fields=['last_status', 'last_error', 'run_count', 'next_run_at'])
            return True
        from django.utils import timezone
        written = type(self).objects.filter(pk=self.pk, claimed_by=self.claimed_by).update(
            last_status=self.last_status, last_error=self.last_error, run_count=models.F('run_count') + 1,
            next_run_at=self.next_run_at, updated_at=timezone.now(),
        )
        if not written:
            import logging
            logging.getLogger(__name__).warning(
                'Scheduled task %s finished on %s after another runner had taken it over; '
                'result not recorded', self.task_type, self.claimed_by)
        return bool(written)

    @classmethod
    def get_or_create_defaults(cls):
        """Create default scheduled tasks if they don't exist."""
        defaults = [
            {
                'task_type': 'website_monitoring',
                'description': 'Check website monitor statuses and SSL certificates',
                'interval_minutes': 5,
                'enabled': True,
            },
            {
                'task_type': 'psa_sync',
                'description': 'Synchronize data from PSA integrations',
                'interval_minutes': 60,
                'enabled': False,
            },
            {
                # v3.17.533: appears on Settings > Scheduler with an enable
                # toggle, so an operator can turn the accounting sync on without
                # touching systemd. The shipped timer unit is the alternative,
                # not a prerequisite — both run the same command.
                'task_type': 'accounting_sync',
                'description': 'Two-way sync with QuickBooks Online / Xero '
                               '(customers, payments, invoice state)',
                'interval_minutes': 60,
                'enabled': False,
            },
            {
                'task_type': 'password_breach_scan',
                'description': 'Check all passwords against HaveIBeenPwned breach database',
                'interval_minutes': 1440,  # Once per day (24 hours)
                'enabled': True,
            },
            {
                'task_type': 'vault_password_expiry',
                'description': 'Send email notifications for vault passwords nearing or past their expiration date',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'ssl_expiry_check',
                'description': 'Check for expiring SSL certificates and send notifications',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'domain_expiry_check',
                'description': 'Check for expiring domains and send notifications',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'cleanup_stuck_scans',
                'description': 'Find and mark stuck security scans as timed out (scans running > 2 hours)',
                'interval_minutes': 60,  # Every hour
                'enabled': True,
            },
            {
                'task_type': 'scheduling_alerts',
                'description': 'Send email/SMS alerts for upcoming and overdue scheduled tasks',
                'interval_minutes': 60,  # Every hour
                'enabled': True,
            },
            {
                'task_type': 'security_scan',
                'description': 'Run automated security scan and alert superusers if vulnerabilities are found. '
                               'Switches automatic Snyk scans on too; their frequency is set on the Snyk page',
                'interval_minutes': 1440,  # Once per day
                'enabled': False,  # Opt-in
            },
            {
                'task_type': 'python_dep_scan',
                'description': 'Scan installed Python packages with pip-audit for known CVEs',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'system_warnings_digest',
                'description': 'Email superusers a digest of unresolved system warnings (OS, Python deps, expiring certs, etc.) at most once per cycle per warning',
                'interval_minutes': 1440,  # Once per day
                'enabled': False,  # Opt-in (requires SMTP)
            },
            # Dispatched by run_scheduler for a long time but never seeded, so
            # none of them ran unless someone created the row by hand. Each is
            # a no-op until its feature is configured.
            {
                'task_type': 'prune_monitor_checks',
                'description': 'Trim website and WAN check history to the configured retention window',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                'task_type': 'network_config_backup',
                'description': 'Collect network device configs that are due (per-device cadence applies)',
                'interval_minutes': 60,
                'enabled': True,
            },
            {
                'task_type': 'asset_age_check',
                'description': 'Evaluate asset age warnings (only when asset age warnings are enabled)',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                'task_type': 'firmware_check',
                'description': 'Check network devices for firmware updates (only when firmware checks are enabled)',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                'task_type': 'warranty_check',
                'description': 'Look up warranty expiry via vendor APIs (only when warranty checks are enabled)',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                # clientst0r-rmm-sync.timer is the usual route; this row lets
                # installs without it (Docker) run the sync from here.
                'task_type': 'rmm_sync',
                'description': 'Synchronize devices from RMM integrations',
                'interval_minutes': 60,
                'enabled': False,
            },
        ] + cls.PERIODIC_COMMAND_DEFAULTS

        # One query to find what is missing, instead of a get_or_create per
        # row: run_scheduler calls this every minute.
        existing = set(cls.objects.values_list('task_type', flat=True))
        from django.db import IntegrityError, transaction
        for task_data in defaults:
            if task_data['task_type'] in existing:
                continue
            task = cls(**task_data)
            # Saved, not just computed: an unsaved next_run_at left the first
            # run at "now" for every newly seeded task.
            task.calculate_next_run()
            try:
                with transaction.atomic():
                    task.save()
            except IntegrityError:
                # Another scheduler process or a settings page view seeded it
                # between our read and our write.
                pass

    # v3.17.599: periodic management commands owned by the scheduler. The
    # command each one runs (and its arguments) is in
    # run_scheduler.COMMAND_TASKS; intervals follow the crontab cadences these
    # used to have, or the cadence the command's own docstring asks for.
    PERIODIC_COMMAND_DEFAULTS = [
        {
            'task_type': 'psa_generate_recurring_invoices',
            'description': 'Create draft invoices for contracts whose billing date has come. '
                           'Bills the current period only: a contract more than one period '
                           'behind is skipped and reported here, never back-billed.',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_advance_subscription_lifecycle',
            'description': 'Resume paused contracts, cancel cancel-at-period-end contracts, '
                           'expire contracts past their end date',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_auto_renew_contracts',
            'description': 'Renew ended contracts that have auto-renew on (applies rollover)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # 63.35: opt-in (owner decision 2026-12-24).
            'task_type': 'rmm_warranty_tickets',
            'description': 'Open one staff ticket per asset whose warranty expires within 30 days, '
                           'shared with Rem0te warranty alerts so each asset gets one ticket',
            'interval_minutes': 1440,
            'enabled': False,
        },
        {
            'task_type': 'psa_sla_workflow_tick',
            'description': 'Fire SLA-threshold workflow rules against open tickets',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_escalate_idle_approvals',
            'description': 'Email superusers about approvals pending past their escalation threshold',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'psa_run_recurring_purchases',
            'description': 'Create draft purchase requisitions from recurring purchase templates',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_generate_workflow_suggestions',
            'description': 'Suggest workflow rules from recurring ticket patterns (only when AI features are enabled)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_run_recurring_tickets',
            'description': 'Create tickets from recurring ticket schedules',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'psa_poll_email',
            'description': 'Turn inbound email into tickets and replies',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_send_outbound',
            'description': 'Retry Microsoft Graph outbound emails left queued by a transient failure',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_quote_lifecycle',
            'description': 'Expire sent quotes past their date, queue expiry reminder e-mails and accept '
                           'quotes signed by every party',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'psa_auto_replenish_suggestions',
            'description': 'Log inventory items at or below their minimum stock level',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Opt-in. It has never run on most installs, and switching it on
            # charges a fee on every invoice already past the threshold in one
            # go. That should be an operator's decision, made on this page.
            'task_type': 'psa_apply_late_fees',
            'description': 'Apply late fees to overdue invoices (off by default: the first run '
                           'charges every invoice already past the threshold)',
            'interval_minutes': 1440,
            'enabled': False,
        },
        {
            'task_type': 'psa_count_usage',
            'description': 'Count usage meters from the synced RMM, MDM, backup and licence inventory; '
                           'a difference from billing opens an adjustment request for review (never billed automatically)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Weekly: the command has no per-article de-duplication, so it
            # mails every owner of an overdue article on every run.
            'task_type': 'kb_review_reminders',
            'description': 'Email KB article owners a digest of articles overdue for review',
            'interval_minutes': 10080,
            'enabled': True,
        },
        {
            'task_type': 'auto_document_field_visits',
            'description': 'Start/stop technician time entries from geofence enter/exit',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'prune_technician_locations',
            'description': 'Delete technician GPS pings past their retention date',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'sync_distributors',
            'description': 'Probe distributor connections and record their health',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'run_scheduled_reports',
            'description': 'Generate and email scheduled reports that are due',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'mdm_sync',
            'description': 'Sync device management (MDM) connections that are due and evaluate compliance alerts',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'poll_backup_monitoring',
            'description': 'Poll backup provider connections and evaluate backup alert rules',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'poll_security_alerts',
            'description': 'Poll security vendor connections for new alerts',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'check_incident_sla_breaches',
            'description': 'Record SLA breaches on open security incidents',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'recompute_exposure_scores',
            'description': 'Recompute each organization\'s security exposure score',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'assets_warranty_alerts',
            'description': 'Email org owners about assets whose warranty expires soon',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'assets_capture_baselines',
            'description': 'Snapshot a configuration baseline for every config-monitored asset',
            'interval_minutes': 10080,
            'enabled': True,
        },
        {
            'task_type': 'assets_generate_remediation_suggestions',
            'description': 'Suggest asset remediations (only when AI features are enabled)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'send_compliance_recertifications',
            'description': 'Email compliance recertification reminders that are due',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'sync_network_assets',
            'description': 'Import devices from network controllers set to auto-sync '
                           '(per-connection interval applies)',
            'interval_minutes': 30,
            'enabled': True,
        },
        {
            'task_type': 'update_geoip_db',
            'description': 'Refresh the GeoIP country database when it is over 25 days old',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # v3.17.649: feeds the navbar's "update available" badge.
            'task_type': 'update_check',
            'description': 'Check GitHub for a newer Clientst0r release',
            # v3.17.678: every 15 minutes (was hourly) so the update pill
            # appears soon after a release.
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            # v3.17.617: each WAN has its own interval; this only looks for due ones.
            'task_type': 'check_wans',
            'description': 'Ping monitored WAN connections that are due and alert on down / recovery',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'sync_licenses',
            'description': 'Pull Microsoft 365 and Pax8 license subscriptions into the licensing app '
                           '(does nothing without active connections)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'licensing_alerts',
            'description': 'Email org owners about license renewals within 30/60/90 days and unused or '
                           'over-allocated licenses (each condition is sent once)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'poll_analysis_jobs',
            'description': 'Ask rem0te about unfinished ticket analysis jobs and expire stale ones '
                           '(optional AI; does nothing when no jobs are open)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Fetch / build / apply / rollback of one-customer migration
            # rehearsals run here, never in the web request.
            'task_type': 'run_migration_rehearsals',
            'description': 'Run queued IT Glue / Hudu migration rehearsal work '
                           '(does nothing when nothing is queued)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Opt-in per contact; sends nothing without subscribers, open
            # alerts and SMTP. Contacts mailed in the last six days are skipped.
            'task_type': 'send_security_digests',
            'description': 'E-mail opted-in customer contacts a weekly digest of their unresolved '
                           'security alerts (nothing is sent without subscribers or open alerts)',
            'interval_minutes': 10080,
            'enabled': True,
        },
        {
            'task_type': 'psa_purge_secure_replies',
            'description': 'Erase the text of secure ticket replies whose retention period has ended',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Hourly so a new revision's first notice goes out promptly; each
            # person is still mailed at most once per the agreement's interval.
            'task_type': 'agreement_reminders',
            'description': 'Issue pending agreement revisions and e-mail outstanding signers '
                           '(throttled per person; respects e-mail opt-out)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'kb_link_check',
            'description': 'Find dead links in published KB articles: internal links to missing or '
                           'archived documents, and external links (SSRF-safe HEAD check)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless LDAP sign-in and group mappings are set up.
            'task_type': 'ldap_group_sync',
            'description': 'Re-check mapped LDAP group membership for LDAP users who have not '
                           'signed in again (batch of 100, each user at most hourly; skips and '
                           'reports when the directory is unreachable)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            # Retention is Settings -> Office Documents (default 30 days).
            'task_type': 'office_purge_quarantine',
            'description': 'Delete unaccepted Office editor saves past their retention period and '
                           'expired diagnostics documents; mark expired edit sessions closed',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless pulse checks are on and a repeated check is
            # due; one send per check per period however often it runs.
            'task_type': 'pulse_send_due',
            'description': 'Send repeated (monthly / quarterly) pulse checks that are due this period '
                           '(only while pulse checks are turned on)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Pricing Advisor (Phase 76): recompute findings nightly. Read-only
            # for contracts and prices; one open finding per customer, detector
            # and period, updated in place.
            'task_type': 'run_advisor',
            'description': 'Compute per-customer profitability facts and run the Pricing Advisor detectors '
                           '(creates and updates findings only; never changes contracts or prices)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless a payment connection has autopay turned on;
            # one attempt per invoice per due date and attempt number.
            'task_type': 'run_autopay',
            'description': 'Charge invoices that are due for customers who authorized autopay '
                           '(retries failed charges on the connection\'s schedule; e-mails on final failure)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless Agit8or Connect is on and events are queued.
            'task_type': 'connect_deliver_events',
            'description': 'Deliver queued signed events to connected applications, retrying with '
                           'exponential backoff; give up into the failed list after 12 attempts',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Does nothing unless Agit8or Connect is on and a connection is
            # active or being tested. Loops for at most 50 seconds per run so
            # the 10 s / 30 s reconnection steps happen inside one minute.
            'task_type': 'connect_monitor',
            'description': 'Check connected applications (network, certificate, authentication, permissions), '
                           'reconnect after outages with backoff from 10 seconds to 15 minutes, never after a '
                           'security failure, and deliver queued events in order once a peer is back',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Does nothing unless Agit8or Connect is on and a connection has
            # scheduled customer directory previews. Never applies anything.
            'task_type': 'connect_directory_previews',
            'description': 'Fetch a preview of the companies connected applications share with Clientst0r, '
                           'for connections with scheduled previews; nothing is imported, renamed or linked '
                           'without an administrator',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            # Does nothing unless Agit8or Connect is on and a key is due.
            'task_type': 'connect_rotate_keys',
            'description': 'Rotate connected-application keys that are due (new key validated by the other '
                           'application before use; the old key stays active if it is refused) and retire '
                           'keys whose overlap ended',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Read-only over existing data; stores one snapshot per client per day.
            'task_type': 'compute_health_scores',
            'description': 'Compute and store each active client\'s customer health score snapshot '
                           '(unknown or stale data is never counted as healthy)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless Edit in Microsoft 365 is used. Never imports.
            'task_type': 'm365_edit_sessions',
            'description': 'End Edit in Microsoft 365 sessions whose user lost permission, delete '
                           'working copies the policy says to delete, and remind about (or end, '
                           'when nothing changed) idle sessions; never imports',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless Managed Local ONLYOFFICE is turned on and an
            # operation is queued (or a maintenance-window update is allowed).
            'task_type': 'office_managed_operations',
            'description': 'Advance the queued Managed ONLYOFFICE operation (drain, server '
                           'operation, verification) and start allowed maintenance-window updates',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Every upgrade grooms its own backups; this is the fallback for
            # installs that rarely update.
            'task_type': 'upgrade_backup_prune',
            'description': 'Apply the pre-upgrade backup retention set in Settings -> Updates '
                           '(skipped while an upgrade is running or needs recovery)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless Snyk is enabled and the CLI is installed.
            # Alerts superusers once per new version; never installs anything.
            'task_type': 'snyk_cli_update_check',
            'description': 'Check whether a newer Snyk CLI is available and e-mail superusers once '
                           'per new version (only when Snyk is enabled and the CLI is installed; '
                           'upgrading stays manual in Settings → Snyk)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Sends queued contract e-mail and finalizes signed contracts,
            # with retries. Most jobs already ran inline when queued.
            'task_type': 'contracts_jobs',
            'description': 'Send queued contract invitation and reminder e-mails, finalize signed contracts '
                           '(signed PDF and audit certificate) and send signed copies, retrying failures',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'contracts_maintenance',
            'description': 'Expire contract links and acceptance deadlines, queue reminders, raise renewal and '
                           'expiration alerts, apply contract access-log retention',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Every minute so a rollback window ends on time even when nothing
            # calls the API (an API request also triggers it).
            'task_type': 'api_access_tick',
            'description': 'Undo API access changes whose rollback window ended unkept; delete refused-request '
                           'records past retention and expired webhook replay records',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'events_tick',
            'description': 'Copy security, RMM, Rem0te, backup and website-monitor alerts into the shared event '
                           'layer; apply event retention and the storage quota',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # 151.12: expiry is enforced on every use anyway; the sweep records it
            # (status, revoke reason, check-in, rotation task for overdue checkouts).
            'task_type': 'vault_grant_sweep',
            'description': 'Expire vault reveal approvals, time-limited access grants and overdue checkouts, '
                           'and queue rotation for checkouts that asked for it',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'audit_chain',
            'description': 'Seal new audit log entries into the tamper-evident chain; verify the whole chain '
                           'once a day',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_ticket_reminders',
            'description': 'Mark ticket reminders that have come due as fired, so they show in My Work and the bell',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'vehicles_service_alerts',
            'description': 'Create service alerts for fleet vehicles whose service schedule is coming due '
                           '(by mileage or date), without waiting for someone to open the vehicle',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Checks every 15 minutes whether a backup or verification is due
            # by the schedule set on Settings -> Off-host Backups (default:
            # backup daily, verify weekly). Off until configured there.
            'task_type': 'offhost_backup',
            'description': 'Encrypted backup of the database and uploaded files to the off-host destination, '
                           'and periodic restore verification (does nothing until set up in Settings -> '
                           'Off-host Backups)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'send_email_digests',
            'description': 'Send the hourly, daily and weekly notification digests people chose on their profile',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'si_resolution_tick',
            'description': 'Write queued automatic internal AI notes (OPTIONAL AI) and delete unreviewed AI '
                           'outputs past the Service Intelligence retention period',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            # Each opted-in domain is re-checked once a day (--refresh-hours);
            # the hourly run spreads them out. Nothing to do without domains.
            'task_type': 'customer360_domain_discovery',
            'description': 'Public DNS, RDAP and certificate discovery for registered customer domains '
                           '(opt-in per domain) and DNS checks of their host names, and e-mails for new '
                           'domain / DNS findings',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless a standard has "open tickets" on and a critical requirement.
            'task_type': 'readiness_missing_doc_tickets',
            'description': 'Open a PSA ticket per customer when critical documentation required by a '
                           'documentation standard is missing (opt-in per standard)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing until a connection has sync enabled and something
            # is queued; then posts it with bounded retries.
            'task_type': 'accounting_queue',
            'description': 'Send queued invoice updates, voids, credit memos, gateway payments and refunds '
                           'to QuickBooks Online / Xero, with retries',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            # Phase 36.3: one alert per agreement, pattern and month, so a
            # daily run is enough and re-runs never repeat an alert.
            'task_type': 'agreement_usage_alerts',
            'description': 'Alert account managers when an agreement used under 30% or over 130% of its '
                           'monthly included hours in each of the last 3 complete months',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'identity_tick',
            'description': 'Open access reviews that are due, remind overdue reviews once, and retry '
                           'break-glass alert e-mails that could not be sent at the time of use',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'import_staging_cleanup',
            'description': 'Delete uploaded import files and staged migration attachments once the '
                           'import is finished or after the retention period (default 7 days); '
                           'imported records are kept',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Phase 118.16: queued Threat & Exposure recalculations. Idle while the
            # module or its "Automated scoring" switch is off (threat_exposure.jobs).
            'task_type': 'threat_exposure_recalc',
            'description': 'Recalculate the Threat & Exposure risk score of customers whose answers changed '
                           '(does nothing while the module or Automated scoring is off)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'threat_exposure_recalc_all',
            'description': 'Daily Threat & Exposure recalculation of every assessed customer, so evidence '
                           'ageing and review dates show (does nothing while the module or Automated scoring '
                           'is off)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # 158: idle unless Cryptographic Security is on and not stopped.
            'task_type': 'crypto_security_run',
            'description': 'Cryptographic Security: queued imports, daily assessments and exceptions that end '
                           '(does nothing while the module is off)',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            # 118.17: idle unless Threat & Exposure and "Automated findings" are on.
            'task_type': 'threat_exposure_findings',
            'description': 'Create, update, reopen and clear Threat & Exposure findings from stored '
                           'assessment data (automated tickets only with their own switch)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # 118.18: idle unless Threat & Exposure and "Historical snapshots" are on;
            # each kind is taken at most once a day, so a shorter interval is safe.
            'task_type': 'threat_exposure_snapshots',
            'description': 'Daily, weekly and monthly Threat & Exposure snapshots, then evidence retention',
            'interval_minutes': 360,
            'enabled': True,
        },
        {
            # 118.26 OPTIONAL AI: idle unless Threat & Exposure, psa_ai_enabled and
            # "AI assistance" are on and the adjustment mode is Suggest or Auto-apply.
            'task_type': 'threat_exposure_ai_adjust',
            'description': 'Request OPTIONAL AI score adjustments for new Threat & Exposure results and '
                           'stale adjustments (does nothing while AI or the module is off)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # 118.22: idle while Threat & Exposure is off. Expires risk decisions past their date
            # (reopening the finding), sends expiry and review reminders once per date.
            'task_type': 'threat_exposure_maintenance',
            'description': 'Expire Threat & Exposure risk decisions past their date, send expiry and overdue '
                           'review reminders, expire approved assessments (does nothing while the module is off)',
            'interval_minutes': 360,
            'enabled': True,
        },
        {
            # 118.24: idle unless Threat & Exposure and "Integration adapters" are on. Reads only
            # data the integrations already stored; no outside call.
            'task_type': 'threat_exposure_adapters',
            'description': 'Read stored integration data into Threat & Exposure observations, fill unanswered '
                           'controls and detect conflicts (does nothing while the module or Integration '
                           'adapters is off)',
            'interval_minutes': 180,
            'enabled': True,
        },
        {
            # 118.25: idle unless Threat & Exposure and "Threat intelligence" are on.
            'task_type': 'threat_exposure_intel',
            'description': 'Correlate the advisory store with customer inventory and queue Threat & Exposure '
                           'recalculations (local records only; does nothing while the module or Threat '
                           'intelligence is off)',
            'interval_minutes': 360,
            'enabled': True,
        },
        # 119.2: Phase 119 threat intelligence. Seeded disabled: an administrator enables each
        # task once its feature has shipped; every command is also idle while its switch is off.
        {
            'task_type': 'ti_feeds_vuln',
            'description': 'Fetch due vulnerability feeds (each enabled source keeps its own interval: KEV 6 h, NVD 2 h, EPSS daily) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 60,
            'enabled': False,
        },
        {
            'task_type': 'ti_feeds_news',
            'description': 'Fetch due security newsfeeds (headline, summary, date, link only) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 30,
            'enabled': False,
        },
        {
            'task_type': 'ti_inventory',
            'description': 'Refresh the unified technology inventory from stored integration data (incremental) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 60,
            'enabled': False,
        },
        {
            'task_type': 'ti_correlate',
            'description': 'Correlate changed threats and customers (queued, batched) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 15,
            'enabled': False,
        },
        {
            'task_type': 'ti_reconcile',
            'description': 'Daily full reconciliation of threat intelligence matches (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 1440,
            'enabled': False,
        },
        {
            'task_type': 'ti_connectors',
            'description': 'Run due generic REST connectors (each connector keeps its own schedule) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 15,
            'enabled': False,
        },
        {
            'task_type': 'ti_alerts',
            'description': 'Evaluate intelligence alert rules and deliver alerts (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 5,
            'enabled': False,
        },
        {
            'task_type': 'ti_briefings',
            'description': 'Send due watchlist briefings (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 60,
            'enabled': False,
        },
        {
            'task_type': 'ti_retention',
            'description': 'Apply threat intelligence retention (fetch runs, news, superseded observations) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 1440,
            'enabled': False,
        },
        {
            # Roadmap 151.10: one bounded slice of work per running vault key
            # rotation job. Jobs run only after an administrator started them.
            'task_type': 'vault_rotation_tick',
            'description': 'Advance vault key rotation and re-encryption jobs an administrator started '
                           '(does nothing when no job is running)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'vault_detection_prune',
            'description': 'Delete vault access detection counters older than a day and send the digest of '
                           'repeated incidents (incidents and suspensions are kept)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            # Roadmap 51.98: vault webhook events are stored with the change
            # and delivered from here when the first attempt did not land.
            'task_type': 'webhook_outbox',
            'description': 'Deliver stored webhook events that are due, retrying with backoff '
                           '(does nothing when none is waiting)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Roadmap 59.19: browser and mobile pushes and vault incident
            # notifications are stored with the change and delivered from here
            # when the first attempt did not land.
            'task_type': 'delivery_outbox',
            'description': 'Deliver stored push and vault incident notifications that are due, retrying with '
                           'backoff (does nothing when none is waiting)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Roadmap 59.19: Snyk scans started from the browser that no web
            # process started (or whose worker died mid-scan).
            'task_type': 'snyk_scan_queue',
            'description': 'Run Snyk scans started from the browser that are still queued, or whose worker '
                           'stopped; run the automatic Snyk scans when they are due',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Roadmap 59.24: "Retry now" on the integration health page.
            'task_type': 'integration_retry_queue',
            'description': 'Run integration retries that are still queued, or whose worker stopped '
                           '(does nothing when none is waiting)',
            'interval_minutes': 1,
            'enabled': True,
        },
    ]
