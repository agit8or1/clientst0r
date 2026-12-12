"""Threat & Exposure maintenance, scheduled by the core scheduler
(`threat_exposure_maintenance` task, 118.22):

* decisions in force (accepted risk, temporary exception, declined,
  deferred, transferred) past their expiry date become Expired: audited,
  the finding reopens, a control flag is cleared, a recalculation is queued
  and the expiry is recorded in the history (threat_exposure.acceptance);
* reminders for decisions expiring within 14 days and for overdue reviews,
  each sent once per date, through the existing e-mail notification
  settings (only while "Risk acceptance" is on);
* approved assessments past their expiry date become Expired (118.15).

Does nothing while the module is off. Expiring keeps the row (exceptions are
never deleted). It never changes a technical score: the expired decision
simply stops being listed as in force.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from threat_exposure import access, acceptance


class Command(BaseCommand):
    help = ('Threat & Exposure maintenance: expire risk decisions past their date, send expiry and review '
            'reminders, expire approved assessments.')

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        if not access.module_enabled():
            self.stdout.write('Threat & Exposure Assessment is off; nothing to do.')
            return
        today = timezone.localdate()
        due = acceptance.expire_due(today, dry_run=opts['dry_run'])
        verb = 'would expire' if opts['dry_run'] else 'expired'
        self.stdout.write(f'{len(due)} exception(s) {verb}.')
        if opts['dry_run']:
            return
        if acceptance.enabled():
            sent = acceptance.send_reminders(today)
            self.stdout.write(f"{sent['expiry']} expiry reminder(s), {sent['review']} review reminder(s).")
        # 118.15: approved assessments past their expiry date become Expired.
        from threat_exposure.wizard.service import expire_due
        self.stdout.write(f'{expire_due(today)} assessment(s) expired.')
