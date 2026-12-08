"""Phase 36.3: alert account managers about recurring over- / under-servicing.

Looks at the last complete months of every active agreement with included
hours (reports.agreement_usage) and raises one alert per agreement, pattern
and month, so running it daily (the scheduler's `agreement_usage_alerts`
task) or by hand any number of times tells each person once.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Alert account managers about agreements consistently under or over their included hours.'

    def add_arguments(self, parser):
        parser.add_argument('--as-of', help='Evaluate as on this date (YYYY-MM-DD); default today.')
        parser.add_argument('--no-email', action='store_true', help='In-app notices only.')

    def handle(self, *args, **opts):
        from reports.agreement_usage import raise_alerts
        as_of = None
        if opts.get('as_of'):
            try:
                as_of = date.fromisoformat(opts['as_of'])
            except ValueError as e:
                raise CommandError(f'--as-of: {e}')
        stats = raise_alerts(as_of, email=not opts.get('no_email'))
        self.stdout.write(
            f"checked {stats['checked']} agreements, {stats['patterns']} with a pattern, "
            f"{stats['created']} new alerts, {stats['notified']} people notified, {stats['emailed']} e-mailed")
