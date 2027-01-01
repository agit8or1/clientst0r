"""
Management command to run the task scheduler.
This command should be called every minute by systemd timer or cron.
It checks all scheduled tasks and runs them if they're due.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone
from core.feature_gates import task_allowed
from core import scheduler_lease
from core.models import ScheduledTask


# v3.17.599: periodic management commands run by this scheduler, keyed by
# ScheduledTask.task_type: (command name, positional args).
#
# Until this release these ran from a crontab that deploy/update_instructions.sh
# appended to (install.sh and Docker installed none), or from nothing at all —
# psa_generate_recurring_invoices, psa_sla_workflow_tick, kb_review_reminders
# and others were written "for cron" and never scheduled anywhere. The update
# script now removes those crontab lines, so this table is the one place they
# are scheduled. Default intervals live in ScheduledTask.PERIODIC_COMMAND_DEFAULTS.
COMMAND_TASKS = {
    # --no-catch-up: bill the current period only. This job had never run on
    # most installs, so contracts can be months behind; a scheduled run must
    # not back-bill those. They are skipped and the run fails with the list,
    # which the Scheduled Tasks page shows. See the command's docstring.
    'psa_generate_recurring_invoices': ('psa_generate_recurring_invoices', ['--no-catch-up']),
    'psa_advance_subscription_lifecycle': ('psa_advance_subscription_lifecycle', []),
    'psa_auto_renew_contracts': ('psa_auto_renew_contracts', []),
    'rmm_warranty_tickets': ('rmm_warranty_tickets', []),
    'psa_sla_workflow_tick': ('psa_sla_workflow_tick', []),
    'psa_escalate_idle_approvals': ('psa_escalate_idle_approvals', []),
    'psa_run_recurring_purchases': ('psa_run_recurring_purchases', []),
    'psa_generate_workflow_suggestions': ('psa_generate_workflow_suggestions', []),
    'psa_run_recurring_tickets': ('psa_run_recurring_tickets', []),
    'psa_poll_email': ('psa_poll_email', []),
    'psa_send_outbound': ('psa_send_outbound', []),
    'psa_auto_replenish_suggestions': ('psa_auto_replenish_suggestions', []),
    'psa_apply_late_fees': ('psa_apply_late_fees', []),
    'psa_count_usage': ('psa_count_usage', []),
    'psa_quote_lifecycle': ('psa_quote_lifecycle', []),
    'kb_review_reminders': ('kb_review_reminders', []),
    'auto_document_field_visits': ('auto_document_field_visits', []),
    'prune_technician_locations': ('prune_technician_locations', []),
    'sync_distributors': ('sync_distributors', []),
    'accounting_queue': ('accounting_queue', []),
    'run_scheduled_reports': ('run_scheduled_reports', []),
    'poll_security_alerts': ('poll_security_alerts', []),
    'poll_backup_monitoring': ('poll_backup_monitoring', []),
    'mdm_sync': ('mdm_sync', []),
    'check_incident_sla_breaches': ('check_incident_sla_breaches', []),
    'recompute_exposure_scores': ('recompute_exposure_scores', []),
    'assets_warranty_alerts': ('assets_warranty_alerts', []),
    'sync_licenses': ('sync_licenses', []),
    'licensing_alerts': ('licensing_alerts', []),
    'assets_capture_baselines': ('assets_capture_baselines', []),
    'assets_generate_remediation_suggestions': ('assets_generate_remediation_suggestions', []),
    'send_compliance_recertifications': ('send_compliance_recertifications', []),
    'sync_network_assets': ('sync_network_assets', []),
    'check_wans': ('check_wans', []),
    # Only downloads when the file is missing or older than 25 days; the
    # update script runs the same check, but Docker installs never run that.
    'update_geoip_db': ('update_geoip_db', ['--max-age-days', '25']),
    'rmm_sync': ('sync_rmm', []),
    'poll_analysis_jobs': ('poll_analysis_jobs', []),
    'run_migration_rehearsals': ('run_migration_rehearsals', []),
    'customer360_domain_discovery': ('customer360_discover_domains', []),
    'readiness_missing_doc_tickets': ('readiness_missing_doc_tickets', []),
    'agreement_usage_alerts': ('agreement_usage_alerts', []),
    'identity_tick': ('identity_tick', []),
    'send_security_digests': ('send_security_digests', []),
    'psa_purge_secure_replies': ('psa_purge_secure_replies', []),
    'agreement_reminders': ('agreement_reminders', []),
    'kb_link_check': ('kb_link_check', []),
    'ldap_group_sync': ('ldap_group_sync', []),
    'office_purge_quarantine': ('office_purge_quarantine', []),
    'office_managed_operations': ('office_managed', ['--run-pending']),
    'upgrade_backup_prune': ('upgrade_backup', ['--prune', '--trigger', 'scheduler']),
    'snyk_cli_update_check': ('check_snyk_cli_update', []),
    'contracts_jobs': ('contracts_jobs', []),
    'contracts_maintenance': ('contracts_maintenance', []),
    'si_resolution_tick': ('si_resolution_tick', []),
    'm365_edit_sessions': ('m365_edit_sessions', []),
    'pulse_send_due': ('pulse_send_due', []),
    'run_advisor': ('run_advisor', []),
    'api_access_tick': ('api_access_tick', []),
    'events_tick': ('events_tick', []),
    'audit_chain': ('audit_chain', ['tick']),
    'run_autopay': ('run_autopay', []),
    'connect_deliver_events': ('connect_deliver_events', []),
    'connect_rotate_keys': ('connect_rotate_keys', []),
    'connect_monitor': ('connect_monitor', []),
    'connect_directory_previews': ('connect_directory_previews', []),
    'compute_health_scores': ('compute_health_scores', []),
    'psa_ticket_reminders': ('psa_ticket_reminders', []),
    'vehicles_service_alerts': ('vehicles_service_alerts', []),
    # Phase 94.3 / SR-17: does nothing until set up in Settings -> Off-host Backups.
    'offhost_backup': ('offhost_backup', ['tick']),
    # Roadmap 52.25: hourly/daily/weekly notification digests.
    'send_email_digests': ('send_email_digests', []),
    # Import staging retention (imports.retention).
    'import_staging_cleanup': ('purge_import_staging', []),
    # Phase 118.16: Threat & Exposure recalculation (threat_exposure.jobs.SCHEDULED_TASKS);
    # the command does nothing while the module or "Automated scoring" is off.
    'threat_exposure_recalc': ('threat_exposure_recalculate', []),
    'threat_exposure_recalc_all': ('threat_exposure_recalculate', ['--all']),
    # Phase 118.17 / 118.18 (each command checks the module and its switch).
    'threat_exposure_findings': ('threat_exposure_findings', []),
    'threat_exposure_snapshots': ('threat_exposure_snapshots', []),
    # 118.26 OPTIONAL AI: does nothing unless the module, psa_ai_enabled and AI assistance are on.
    'threat_exposure_ai_adjust': ('threat_exposure_ai_adjust', []),
    # 118.22: risk decision expiry and reminders (does nothing while the module is off).
    'threat_exposure_maintenance': ('threat_exposure_maintenance', []),
    # 118.24: integration adapters (does nothing while the module or its switch is off).
    'threat_exposure_adapters': ('threat_exposure_adapters', []),
    # 118.25: threat intelligence correlation (does nothing while the module or its switch is off).
    'threat_exposure_intel': ('threat_exposure_intel', []),
    # 158: queued imports (does nothing while Cryptographic Security is off or stopped).
    'crypto_security_run': ('crypto_security_run', []),
    # 119.2: Phase 119 threat intelligence (threat_exposure.jobs.TI_TASKS; each idle while switched off).
    'ti_feeds_vuln': ('threat_intel_feeds', ['--kind', 'vuln']),
    'ti_feeds_news': ('threat_intel_feeds', ['--kind', 'news']),
    'ti_inventory': ('threat_intel_inventory', []),
    'ti_correlate': ('threat_intel_correlate', []),
    'ti_reconcile': ('threat_intel_correlate', ['--reconcile']),
    'ti_connectors': ('threat_intel_connectors', []),
    'ti_alerts': ('threat_intel_alerts', []),
    'ti_briefings': ('threat_intel_briefings', []),
    'ti_retention': ('threat_intel_retention', []),
    # 151.12: vault approval, grant and checkout expiry.
    'vault_grant_sweep': ('vault_grant_sweep', []),
    # Roadmap 151.10: vault key rotation jobs an administrator started.
    'vault_rotation_tick': ('vault_rotation_tick', []),
    # 151.13: vault detection counter cleanup.
    'vault_detection_prune': ('vault_detection_prune', []),
    # 51.98: stored vault webhook events, retried with backoff.
    'webhook_outbox': ('webhook_outbox', []),
    # 59.19: stored push and vault incident notifications; queued Snyk scans.
    'delivery_outbox': ('delivery_outbox', []),
    'snyk_scan_queue': ('snyk_scan_queue', []),
    # 59.24: integration retries a web process did not start or finish.
    'integration_retry_queue': ('integration_retry_queue', []),
}


# 153.85 (RUN-13): tasks that can run for a long time. The scheduler runs due
# tasks one after another, so one of these used to hold up everything behind it
# (outbound mail, SLA ticks) until it finished. With two units, `--lane short`
# (every minute) leaves them to `--lane long` (clientst0r-scheduler-long). The
# short lane only leaves them while the long lane is alive (it ran within
# LONG_LANE_ALIVE_SECONDS); an install without the long unit keeps running them
# in the one scheduler, as before. ScheduledTask.claim() keeps the two lanes from
# running one task twice.
LONG_TASKS = frozenset({'password_breach_scan', 'security_scan', 'python_dep_scan', 'snyk_scan_queue',
                        'integration_retry_queue'})
LONG_LANE_HEARTBEAT_KEY = 'scheduler:long-lane:alive'
LONG_LANE_ALIVE_SECONDS = 15 * 60


def _heartbeat_cache():
    # The file-based cache every process on the host shares (core.proxy_headers).
    from core.proxy_headers import shared_counter_cache
    return shared_counter_cache()


def long_lane_alive():
    try:
        return bool(_heartbeat_cache().get(LONG_LANE_HEARTBEAT_KEY))
    except Exception:
        # Unknown means the short lane runs everything: a long task is late,
        # never skipped.
        return False


def mark_long_lane_alive():
    try:
        _heartbeat_cache().set(LONG_LANE_HEARTBEAT_KEY, timezone.now().isoformat(),
                               LONG_LANE_ALIVE_SECONDS)
    except Exception:
        pass


def _track(keeper, task_id):
    track = getattr(keeper, 'track', None)
    if track:
        track(task_id)


class Command(BaseCommand):
    help = 'Run the task scheduler - checks and executes due scheduled tasks'

    def add_arguments(self, parser):
        parser.add_argument(
            '--lane', choices=['all', 'short', 'long'], default='all',
            help='all (default): every due task. short: all but the long scans, '
                 'while a long lane is running. long: only the long scans.')

    def handle(self, *args, **options):
        self.stdout.write(f"[{timezone.now()}] Task Scheduler starting...")
        lane = options.get('lane') or 'all'
        # 59.12: one runner per lane across every host. A process that does
        # not get the lease stands by; it takes over on a later tick once the
        # holder stops renewing (core/scheduler_lease.py).
        lease_name = scheduler_lease.lease_name_for_lane(lane)
        holder = scheduler_lease.new_holder_id()
        # 59.18: every host's scheduler (runner or standby) says it is running,
        # so the updater can tell whether other application hosts are up.
        from core.upgrade import coordination
        coordination.record_heartbeat()
        if not scheduler_lease.acquire(lease_name, holder):
            held = scheduler_lease.current(lease_name)
            self.stdout.write(
                f"Standby: scheduler lease '{lease_name}' is held by "
                f"{held.holder if held else 'another runner'} until "
                f"{held.expires_at.isoformat() if held and held.expires_at else 'it is released'}"
            )
            return
        self.stdout.write(f"  Lease '{lease_name}' held by {holder}")
        keeper = scheduler_lease.LeaseKeeper(lease_name, holder)
        keeper.start()
        try:
            self._run_lane(lane, keeper, holder)
        finally:
            keeper.stop()
            scheduler_lease.release(lease_name, holder)

    def _run_lane(self, lane, keeper, holder=''):

        # Seed rows for task types added since this install last ran: a new
        # periodic job must not depend on someone opening Settings > Scheduler
        # first. Idempotent and one query when nothing is missing; new rows get
        # their first run one interval out, so they are never due right here.
        ScheduledTask.get_or_create_defaults()

        if lane == 'long':
            mark_long_lane_alive()
        leave_long = lane == 'short' and long_lane_alive()

        # Get all tasks that should run
        tasks = ScheduledTask.objects.all()
        ran_count = 0
        skipped_count = 0
        reclaimed_count = 0

        for task in tasks:
            if keeper.lost.is_set():
                self.stdout.write(self.style.WARNING(
                    "  Stopping: the scheduler lease was lost; the runner that took it over runs the rest"))
                break
            if lane == 'long':
                if task.task_type not in LONG_TASKS:
                    continue
                mark_long_lane_alive()   # still alive between long tasks
            if leave_long and task.task_type in LONG_TASKS:
                continue
            if task.should_run() and not task_allowed(task.task_type):
                # Settings → Modules: the job's module is turned off. Not
                # claimed, so it runs on the first tick after the module is
                # turned back on.
                skipped_count += 1
                self.stdout.write(f"  Skipped: {task.get_task_type_display()} (module turned off)")
                continue
            if task.should_run():
                outcome = self._claim_and_run(task, keeper, holder)
                if outcome == 'skipped':
                    skipped_count += 1
                    continue
                reclaimed_count += outcome.endswith('-reclaimed')
                ran_count += outcome.startswith('ran')
            else:
                skipped_count += 1
                if not task.enabled:
                    reason = "disabled"
                elif task.last_status == 'running':
                    reason = "already running"
                elif task.next_run_at:
                    reason = f"not due until {task.next_run_at.strftime('%H:%M:%S')}"
                else:
                    reason = "unknown"
                self.stdout.write(f"  Skipped: {task.get_task_type_display()} ({reason})")

        summary = f"Scheduler completed: {ran_count} tasks run, {skipped_count} tasks skipped"
        if reclaimed_count:
            summary += f", {reclaimed_count} stale run(s) reclaimed"
        self.stdout.write(self.style.SUCCESS(summary))

    def _claim_and_run(self, task, keeper, holder):
        """Claim one due task and run it. Returns 'skipped', or 'ran' / 'failed'
        with '-reclaimed' appended when a stale or abandoned claim was taken over."""
        # Captured before claim() overwrites them: a task that was sitting at
        # 'running' got here only by being stale (or, 59.17, by its runner
        # being gone), and the operator wants to know that happened.
        was_stale = task.last_status == 'running'
        stale_since = task.last_run_at
        dead_holder = task.claimed_by if was_stale and task.holder_is_gone() else ''

        if not task.claim(holder):
            # Another scheduler process took it between our read and our
            # write. Its run is the real one; ours would be a duplicate.
            self.stdout.write(
                f"  Skipped: {task.get_task_type_display()} (claimed by another scheduler run)"
            )
            return 'skipped'

        suffix = ''
        if was_stale:
            since = stale_since.isoformat() if stale_since else "an unrecorded time"
            by = (f"by runner {dead_holder}, whose lease expired and which stopped renewing "
                  "its claim" if dead_holder else "by a process that did not finish")
            self.stdout.write(self.style.WARNING(
                f"  Reclaimed: {task.get_task_type_display()} was left 'running' since {since} {by}"
            ))
            suffix = '-reclaimed'

        self.stdout.write(f"  Running: {task.get_task_type_display()}")
        # 59.17: the keeper renews this task's claim while it runs.
        _track(keeper, task.pk)
        try:
            self.run_task(task)
            task.mark_completed()
            self.stdout.write(self.style.SUCCESS(f"  ✓ Completed: {task.get_task_type_display()}"))
            return 'ran' + suffix
        except Exception as e:
            task.mark_completed(error=str(e))
            self.stdout.write(self.style.ERROR(f"  ✗ Failed: {task.get_task_type_display()} - {e}"))
            return 'failed' + suffix
        finally:
            _track(keeper, None)

    def run_task(self, task):
        """Execute the actual task based on its type.

        These methods let their exceptions out on purpose. Nine of them used
        to wrap the `call_command` in `try/except Exception` and write the
        failure to stdout, which meant `run_task` returned normally, `handle`
        called `task.mark_completed()` with no error, and the task recorded
        `last_status='success'`. A nightly job could fail every night while
        the Scheduled Tasks page showed a green tick for it; the only trace
        was a line in the systemd journal that nobody reads.

        The caller in `handle` already does the right thing with an exception
        — `mark_completed(error=...)` records `failed` and the message — so
        the guards were not adding protection, only hiding the outcome.

        A task that legitimately has nothing to do should return quietly, the
        way `run_asset_age_check` does when its feature is switched off. That
        is different from failing, and is still reported as success.
        """
        if task.task_type == 'website_monitoring':
            self.run_website_monitoring()
        elif task.task_type == 'psa_sync':
            self.run_psa_sync()
        elif task.task_type == 'accounting_sync':
            self.run_accounting_sync()
        elif task.task_type == 'password_breach_scan':
            self.run_password_breach_scan()
        elif task.task_type == 'equipment_catalog_update':
            self.run_equipment_catalog_update()
        elif task.task_type == 'ssl_expiry_check':
            self.run_ssl_expiry_check()
        elif task.task_type == 'domain_expiry_check':
            self.run_domain_expiry_check()
        elif task.task_type == 'update_check':
            self.run_update_check()
        elif task.task_type == 'cleanup_stuck_scans':
            self.run_cleanup_stuck_scans()
        elif task.task_type == 'scheduling_alerts':
            self.run_scheduling_alerts()
        elif task.task_type == 'security_scan':
            self.run_security_scan()
        elif task.task_type == 'asset_age_check':
            self.run_asset_age_check()
        elif task.task_type == 'firmware_check':
            self.run_firmware_check()
        elif task.task_type == 'warranty_check':
            self.run_warranty_check()
        elif task.task_type == 'vault_password_expiry':
            self.run_vault_password_expiry()
        elif task.task_type == 'python_dep_scan':
            self.run_python_dep_scan()
        elif task.task_type == 'system_warnings_digest':
            self.run_system_warnings_digest()
        elif task.task_type == 'prune_monitor_checks':
            self.run_prune_monitor_checks()
        elif task.task_type == 'network_config_backup':
            self.run_network_config_backup()
        elif task.task_type in COMMAND_TASKS:
            self.run_command_task(task.task_type)
        else:
            raise ValueError(f"Unknown task type: {task.task_type}")

    def run_command_task(self, task_type):
        """Run one of the COMMAND_TASKS management commands.

        Exceptions propagate (see run_task): a CommandError or crash is
        recorded on the task as `failed` with its message in `last_error`.
        """
        from django.core.management import call_command
        command, args = COMMAND_TASKS[task_type]
        call_command(command, *args, verbosity=0)

    def run_website_monitoring(self):
        """Run website monitoring checks."""
        from django.core.management import call_command
        call_command('check_websites', verbosity=0)

    def run_prune_monitor_checks(self):
        """Phase 40.1 (v3.17.538): trim website check history to the retention
        window. Delegates to the management command so the in-app scheduler and
        a hand-run prune take exactly the same path."""
        from django.core.management import call_command
        call_command('prune_monitor_checks', verbosity=0)

    def run_network_config_backup(self):
        """Phase 34.2 (v3.17.545): collect device configs that are due.

        Only targets past their own cadence are touched, so scheduling this
        more often than daily costs nothing extra per device.
        """
        from django.core.management import call_command
        call_command('backup_network_configs', verbosity=0)

    def run_psa_sync(self):
        """Run PSA synchronization."""
        from django.core.management import call_command
        call_command('sync_psa', verbosity=0)

    def run_accounting_sync(self):
        """Phase 44.3 (v3.17.531): two-way accounting sync.

        Delegates to the management command so the systemd timer and the in-app
        scheduler run exactly the same code path.
        """
        from django.core.management import call_command
        call_command('accounting_sync', verbosity=0)

    def run_password_breach_scan(self):
        """Check all passwords against HaveIBeenPwned breach database."""
        from django.core.management import call_command
        call_command('check_password_breaches', verbosity=1)

    def run_equipment_catalog_update(self):
        """Update equipment catalog with new hardware releases."""
        from django.core.management import call_command
        call_command('update_equipment_catalog', verbosity=1)

    def run_ssl_expiry_check(self):
        """Email about SSL certificates that are expiring, or have expired."""
        from core.models import SystemSetting
        from monitoring.expiry_notifications import check_ssl_expiry

        counts = check_ssl_expiry(SystemSetting.get_settings(), log=self.stdout.write)
        self.stdout.write(
            f"    SSL expiry check: {counts['due']} within warning window, "
            f"{counts['notified']} notified, {counts['skipped']} already sent"
        )

    def run_domain_expiry_check(self):
        """Email about domain registrations that are expiring, or have expired."""
        from core.models import SystemSetting
        from monitoring.expiry_notifications import check_domain_expiry

        settings = SystemSetting.get_settings()
        counts = check_domain_expiry(settings, log=self.stdout.write)
        self.stdout.write(
            f"    Domain expiry check: {counts['due']} within warning window, "
            f"{counts['notified']} notified, {counts['skipped']} already sent"
        )
        # 116.5: Customer 360 vendor contract renewals ride on this task; each
        # account sets its own warning window.
        from monitoring.expiry_notifications import check_vendor_contract_expiry
        counts = check_vendor_contract_expiry(settings, log=self.stdout.write)
        self.stdout.write(
            f"    Vendor contract renewals: {counts['due']} within warning window, "
            f"{counts['notified']} notified, {counts['skipped']} already sent"
        )
        # 116.15: Customer 360 cloud service renewals ride on the same task.
        from monitoring.expiry_notifications import check_cloud_service_renewals
        counts = check_cloud_service_renewals(settings, log=self.stdout.write)
        self.stdout.write(
            f"    Cloud service renewals: {counts['due']} within warning window, "
            f"{counts['notified']} notified, {counts['skipped']} already sent"
        )
        # 116.37: Customer 360 hosting service renewals ride on the same task.
        from monitoring.expiry_notifications import check_hosting_renewals
        counts = check_hosting_renewals(settings, log=self.stdout.write)
        self.stdout.write(
            f"    Hosting renewals: {counts['due']} within warning window, "
            f"{counts['notified']} notified, {counts['skipped']} already sent"
        )

    def run_vault_password_expiry(self):
        """Check for expiring vault passwords and send email notifications."""
        from vault.models import Password
        from core.models import SystemSetting
        from core.mailer import (
            brand_name, default_from_email, get_smtp_connection,
            notification_recipients, send_to_recipients, site_url,
        )
        from django.utils import timezone
        from datetime import timedelta

        settings = SystemSetting.get_settings()
        if not settings.notify_on_password_expiry:
            self.stdout.write('    Vault password expiry notifications disabled — skipping')
            return

        warning_days = settings.password_expiry_warning_days
        now = timezone.now()
        threshold = now + timedelta(days=warning_days)

        # Passwords expiring within the warning window (not yet notified)
        expiring = Password.objects.filter(
            expires_at__isnull=False,
            expires_at__gte=now,
            expires_at__lte=threshold,
            expiry_notification_sent=False,
        ).select_related('organization')

        # Passwords already expired but not yet notified
        expired = Password.objects.filter(
            expires_at__isnull=False,
            expires_at__lt=now,
            expiry_notification_sent=False,
        ).select_related('organization')

        all_due = list(expiring) + list(expired)

        if not all_due:
            self.stdout.write('    No vault passwords need expiry notifications')
            return

        self.stdout.write(f'    Found {len(all_due)} vault password(s) needing expiry notification')

        connection = get_smtp_connection(settings)
        if connection is None:
            self.stdout.write('    SMTP not configured — skipping vault password expiry emails')
            return

        base_url = site_url(settings)
        from_email = default_from_email(settings)

        # Group passwords by organisation so we can notify org-specific admins
        from collections import defaultdict
        by_org = defaultdict(list)
        for pw in all_due:
            if pw.is_personal:
                # Personal (My Vault) entries go to their owner only, never
                # to the customer's administrators (51.147).
                by_org[('personal', pw.personal_owner_id)].append(pw)
            else:
                by_org[pw.organization_id].append(pw)

        notified_count = 0
        for org_id, passwords in by_org.items():
            if isinstance(org_id, tuple):
                owner = passwords[0].personal_owner
                recipients = [owner.email] if owner is not None and owner.is_active and owner.email else []
            else:
                recipients = notification_recipients(org_id)

            if not recipients:
                self.stdout.write(f'    No recipients for org {org_id} — marking as notified anyway')
                Password.objects.filter(pk__in=[p.pk for p in passwords]).update(expiry_notification_sent=True)
                continue

            # Build email body
            lines = []
            for pw in passwords:
                if pw.expires_at < now:
                    status = 'EXPIRED'
                else:
                    days = (pw.expires_at - now).days
                    status = f'expires in {days} day{"s" if days != 1 else ""}'
                detail_url = f'{base_url}/vault/{pw.pk}/' if base_url else f'/vault/{pw.pk}/'
                lines.append(f'  • {pw.title} ({status}): {detail_url}')

            org_name = passwords[0].organization.name if passwords[0].organization else 'Global'
            subject = f'[{brand_name(settings)}] Vault password expiry alert — {org_name}'
            body = (
                f'The following vault password{"s" if len(passwords) > 1 else ""} '
                f'{"are" if len(passwords) > 1 else "is"} expiring or have expired:\n\n'
                + '\n'.join(lines)
                + f'\n\nLog in to review and update: {base_url}/vault/'
            )

            sent = send_to_recipients(connection, from_email, recipients, subject, body)

            if sent > 0:
                Password.objects.filter(pk__in=[p.pk for p in passwords]).update(expiry_notification_sent=True)
                notified_count += len(passwords)
                self.stdout.write(f'    Notified {sent} recipient(s) about {len(passwords)} password(s) for {org_name}')

        self.stdout.write(f'    Vault password expiry check complete — {notified_count} password(s) notified')

    def run_python_dep_scan(self):
        """Scan installed Python packages for known CVEs (pip-audit)."""
        from django.core.management import call_command
        call_command('scan_python_packages', '--save', verbosity=0)
        self.stdout.write('    Python dep scan complete')

    def run_system_warnings_digest(self):
        """Email superusers a digest of unresolved system warnings."""
        from core.models import SystemSetting, SystemWarningNotification
        from core.system_warnings import collect_system_warnings, severity_summary, worst_severity
        from core.mailer import (
            brand_name, default_from_email, get_smtp_connection,
            notification_recipients, send_to_recipients, site_url,
        )

        settings = SystemSetting.get_settings()
        if not settings.smtp_enabled or not settings.smtp_host:
            self.stdout.write('    SMTP not configured — skipping system warnings digest')
            return

        # Pull all warnings at info+ severity
        all_warnings = collect_system_warnings(min_severity='info')
        if not all_warnings:
            self.stdout.write('    No system warnings — nothing to send')
            return

        # Filter out warnings already notified (by stable warning_id)
        already_notified_ids = set(
            SystemWarningNotification.objects.values_list('warning_id', flat=True)
        )
        new_warnings = [w for w in all_warnings if w['id'] not in already_notified_ids]
        if not new_warnings:
            self.stdout.write(f'    All {len(all_warnings)} warning(s) already notified — nothing new')
            return

        # Recipients: active superusers with email
        recipients = notification_recipients()
        if not recipients:
            self.stdout.write('    No superuser recipients — marking warnings as notified anyway')
            for w in new_warnings:
                SystemWarningNotification.objects.update_or_create(
                    warning_id=w['id'],
                    defaults={'severity': w['severity'], 'title': w['title'], 'recipients_count': 0},
                )
            return

        connection = get_smtp_connection(settings)
        if connection is None:
            self.stdout.write('    SMTP connection failed — skipping system warnings digest')
            return

        from_email = default_from_email(settings)
        base_url = site_url(settings)
        brand = brand_name(settings)
        worst = worst_severity(new_warnings) or 'info'
        summary = severity_summary(new_warnings)

        subject = f'[{brand}] System warnings digest — {len(new_warnings)} new ({worst})'

        body_lines = [
            f'New system warnings detected on {brand}.',
            '',
            f'Summary: {summary["critical"]} critical, {summary["high"]} high, '
            f'{summary["medium"]} medium, {summary["low"]} low, {summary["info"]} info.',
            '',
            'Warnings:',
        ]
        for w in new_warnings:
            url = (base_url + w['action_url']) if (base_url and w['action_url']) else w['action_url']
            body_lines.append(f'  • [{w["severity"].upper()}] {w["title"]}')
            body_lines.append(f'      {w["detail"]}')
            if url:
                body_lines.append(f'      → {url}')
            body_lines.append('')
        body_lines.append(f'Review all warnings: {base_url}/core/security/')
        body = '\n'.join(body_lines)

        sent_to = send_to_recipients(connection, from_email, recipients, subject, body)

        if sent_to > 0:
            for w in new_warnings:
                SystemWarningNotification.objects.update_or_create(
                    warning_id=w['id'],
                    defaults={
                        'severity': w['severity'],
                        'title': w['title'][:500],
                        'recipients_count': sent_to,
                    },
                )
            self.stdout.write(
                f'    System warnings digest sent to {sent_to} recipient(s) '
                f'covering {len(new_warnings)} new warning(s)'
            )
        else:
            self.stdout.write('    Digest not delivered — no recipients accepted the message')

    def run_update_check(self):
        """Check for system updates from GitHub."""
        from django.core.management import call_command
        call_command('check_updates', verbosity=1)
        # Optional (off by default): rehearse the update just found on a copy
        # of the database, in its own background process (51.153). Never
        # fails the update check.
        from core.upgrade import rehearsal
        did = rehearsal.after_update_check()
        if did not in ('off', 'nothing to rehearse', 'already rehearsed'):
            self.stdout.write(f'    Upgrade rehearsal: {did}')

    def run_cleanup_stuck_scans(self):
        """Cleanup stuck security scans (Snyk scans running > 2 hours)."""
        from django.core.management import call_command
        call_command('cleanup_stuck_scans', verbosity=1)

    def run_scheduling_alerts(self):
        """Send email/SMS alerts for upcoming and overdue scheduled tasks."""
        from django.core.management import call_command
        call_command('check_scheduled_task_alerts', verbosity=1)

    def run_security_scan(self):
        """Scan the OS packages and alert superusers on findings. The Snyk part has
        its own frequency and runs from `snyk_scan_queue` (core.snyk_schedule)."""
        from django.core.management import call_command
        call_command('run_security_scan', os_only=True, verbosity=1)

    def run_asset_age_check(self):
        """Evaluate asset age warnings against configured thresholds."""
        from core.models import SystemSetting
        settings = SystemSetting.get_settings()
        if not settings.asset_age_warnings_enabled:
            self.stdout.write("    Asset age warnings disabled — skipping")
            return
        from assets.health import AssetAgeService
        counts = AssetAgeService(settings).check_all()
        self.stdout.write(f"    Asset age check: {counts['warning']} warning, {counts['critical']} critical")

    def run_firmware_check(self):
        """Check for firmware updates on network devices."""
        from core.models import SystemSetting
        settings = SystemSetting.get_settings()
        if not settings.firmware_checks_enabled:
            self.stdout.write("    Firmware checks disabled — skipping")
            return
        from assets.health import FirmwareCheckService
        updated = FirmwareCheckService(settings).check_all()
        self.stdout.write(f"    Firmware check: {updated} assets updated")

    def run_warranty_check(self):
        """Check warranty expiry for PCs and servers via vendor APIs."""
        from core.models import SystemSetting
        settings = SystemSetting.get_settings()
        if not settings.warranty_checks_enabled:
            self.stdout.write("    Warranty checks disabled — skipping")
            return
        from assets.health import WarrantyCheckService
        updated = WarrantyCheckService(settings).check_all()
        self.stdout.write(f"    Warranty check: {updated} assets updated")
