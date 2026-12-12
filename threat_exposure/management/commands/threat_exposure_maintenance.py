"""Expire accepted risks and temporary exceptions past their expiry date
(118.2; 118.22 schedules it and adds the review reminders), and approved
assessments past their expiry date (118.15).

Does nothing while the module is off. Expiring keeps the row (exceptions are
never deleted) and is audited. It never changes a technical score: the
expired exception simply stops being listed as accepted.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from threat_exposure import access, audit

EXPIRING = ('accepted_risk', 'temporary_exception')


class Command(BaseCommand):
    help = 'Threat & Exposure maintenance: expire accepted risks and temporary exceptions past their date.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        if not access.module_enabled():
            self.stdout.write('Threat & Exposure Assessment is off; nothing to do.')
            return
        from threat_exposure.models import ControlAssessment, RiskException
        today = timezone.localdate()
        due = RiskException.objects.filter(decision__in=EXPIRING, expires_on__lt=today, revoked_at__isnull=True)
        count = 0
        for exc in due.order_by('pk'):
            count += 1
            if opts['dry_run']:
                continue
            with transaction.atomic():
                before = exc.decision
                RiskException.objects.filter(pk=exc.pk).update(decision='expired', updated_at=timezone.now())
                ControlAssessment.objects.filter(exception=exc, accepted_risk=True).update(
                    accepted_risk=False, updated_at=timezone.now())
                exc.decision = 'expired'
                audit.record(None, 'update', exc, f'Risk exception expired on {exc.expires_on}',
                             event='threat_exception_expired',
                             changes={'decision': {'from': before, 'to': 'expired'}})
        verb = 'would expire' if opts['dry_run'] else 'expired'
        self.stdout.write(f'{count} exception(s) {verb}.')
        if not opts['dry_run']:
            # 118.15: approved assessments past their expiry date become Expired.
            from threat_exposure.wizard.service import expire_due
            self.stdout.write(f'{expire_due(today)} assessment(s) expired.')
