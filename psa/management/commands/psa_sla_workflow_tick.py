"""
Phase 14 v3 (v3.17.286): SLA-driven workflow automation tick.

Wire to a 5-minute systemd timer. For each open ticket whose
`resolution_due_at` is set, fires the workflow engine with the new
`sla_threshold_crossed` trigger. Rules using `sla_pct_at_least` in
their conditions and `fire_once_per_ticket=True` will land their
actions exactly once per ticket per crossing.

Closed / terminal-status tickets are skipped — there's no SLA to chase.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db.models import Q

from psa.models import Ticket
from psa.sla import refresh_breach_flags
from psa.workflow_engine import fire


class Command(BaseCommand):
    help = 'Fire SLA-threshold workflow rules against open tickets.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--limit', type=int, default=5000,
                            help='Cap on tickets evaluated per tick.')

    def handle(self, *args, **options):
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'psa_sla_workflow_tick'):
            return
        dry = options['dry_run']
        limit = options['limit']

        # Open tickets only — terminal statuses are excluded so we don't
        # alert on closed work.
        qs = (Ticket.objects
              .filter(resolution_due_at__isnull=False)
              .filter(~Q(status__is_terminal=True))
              .select_related('status', 'priority')
              .order_by('pk')[:limit])

        evaluated = 0
        fired_total = 0
        flagged = 0
        for ticket in qs:
            evaluated += 1
            if dry:
                continue

            # v3.17.563 — persist breach state here as well as on save. A
            # ticket that simply runs out of time is never saved, so nothing
            # else would ever notice it had breached, and the breach report
            # reads these columns rather than recomputing.
            try:
                if refresh_breach_flags(ticket):
                    flagged += 1
            except Exception as exc:
                self.stdout.write(self.style.ERROR(
                    f'{ticket.ticket_number}: breach flag refresh failed: {exc}'))

            try:
                n = fire('sla_threshold_crossed', ticket)
                fired_total += n
            except Exception as exc:  # pragma: no cover — engine catches per-rule
                self.stdout.write(self.style.ERROR(
                    f'{ticket.ticket_number}: {exc}'))

            # Optional ticket routing: one reroute per ticket per SLA
            # threshold when configured. No-op while routing is Off.
            try:
                from psa.routing.service import on_sla_tick
                on_sla_tick(ticket)
            except Exception as exc:  # pragma: no cover — service catches its own
                self.stdout.write(self.style.ERROR(
                    f'{ticket.ticket_number}: routing: {exc}'))

        # Optional alert policy: release held alerts that are due, apply the
        # policy when maintenance windows end, escalate unanswered alerts;
        # then track support-workflow approvals and outcomes. Both no-ops
        # while switched off.
        if not dry:
            try:
                from psa.routing.alert_policy import tick as alert_tick
                stats = alert_tick()
                if any(stats.values()):
                    self.stdout.write(f'Alert policy: {stats}')
            except Exception as exc:  # pragma: no cover
                self.stdout.write(self.style.ERROR(f'alert policy: {exc}'))
            try:
                from psa.support_workflows.engine import tick as workflow_tick
                n = workflow_tick()
                if n:
                    self.stdout.write(f'Support workflows updated: {n}')
            except Exception as exc:  # pragma: no cover
                self.stdout.write(self.style.ERROR(f'support workflows: {exc}'))
            # Customer follow-up and confirm-or-close (roadmap 52.24). A no-op
            # until switched on in PSA settings.
            try:
                from psa.followup import run as followup_run
                stats = followup_run()
                if any(stats.values()):
                    self.stdout.write(f'Customer follow-up: {stats}')
            except Exception as exc:  # pragma: no cover
                self.stdout.write(self.style.ERROR(f'customer follow-up: {exc}'))
            # Roadmap 91.6 / 91.7: delayed, waiting, approved and retried
            # workflow steps that are due, then the time-based triggers.
            try:
                from psa.workflow_pending import tick as pending_tick
                stats = pending_tick()
                if stats.get('due') or stats.get('pruned'):
                    self.stdout.write(f'Workflow pending steps: {stats}')
            except Exception as exc:  # noqa: BLE001 - pragma: no cover; reported, the tick goes on
                self.stdout.write(self.style.ERROR(f'workflow pending steps: {exc}'))
            try:
                from psa.workflow_timers import tick as timer_tick
                stats = timer_tick()
                if any(stats.values()):
                    self.stdout.write(f'Workflow time-based rules fired: {stats}')
            except Exception as exc:  # noqa: BLE001 - pragma: no cover; reported, the tick goes on
                self.stdout.write(self.style.ERROR(f'workflow timers: {exc}'))
            # Workflow rule execution log retention (roadmap 91.2): runs older
            # than PSA_WORKFLOW_RUN_RETENTION_DAYS (30) and beyond
            # PSA_WORKFLOW_RUNS_PER_RULE (500) per rule; at most hourly.
            try:
                from psa.workflow_runs import prune_if_due
                n = prune_if_due()
                if n:
                    self.stdout.write(f'Workflow run log: {n} old run(s) removed')
            except Exception as exc:  # pragma: no cover
                self.stdout.write(self.style.ERROR(f'workflow run log prune: {exc}'))

        self.stdout.write(self.style.SUCCESS(
            f'{"[dry] " if dry else ""}Evaluated {evaluated} ticket(s); '
            f'{fired_total} rule(s) fired; {flagged} breach flag(s) updated.'
        ))
