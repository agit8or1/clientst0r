"""Record one live or sandbox validation run (59.14), for scripted harnesses.

    manage.py record_validation_run --integration rmm:tactical_rmm --kind sandbox \
        --provider-version 0.19.4 --result passed --by ci-harness --notes "s14 cross-peer"
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from integrations import validation as vr


class Command(BaseCommand):
    help = 'Append a validation run to the integration validation register.'

    def add_arguments(self, p):
        p.add_argument('--integration', required=True, help="catalogue key such as 'rmm:rem0te'")
        p.add_argument('--kind', required=True, choices=['live', 'sandbox'])
        p.add_argument('--provider-version', required=True, help='provider or product version')
        p.add_argument('--result', required=True, choices=['passed', 'partial', 'failed'])
        p.add_argument('--by', required=True, help='who or what ran it (recorded as a name)')
        p.add_argument('--date', default='', help='YYYY-MM-DD (default today)')
        p.add_argument('--notes', default='')
        p.add_argument('--evidence-url', default='')
        p.add_argument('--evidence-reference', default='')
        p.add_argument('--list', action='store_true', help='print catalogue keys and exit')

    def handle(self, *a, **o):
        if o['list']:
            for e in vr.catalogue():
                self.stdout.write(e.key)
            return
        try:
            run_date = date.fromisoformat(o['date']) if o['date'] else timezone.localdate()
            run = vr.record_run(
                integration_key=o['integration'], kind=o['kind'], run_date=run_date,
                provider_version=o['provider_version'], result=o['result'], user=None, recorded_by_name=o['by'],
                notes=o['notes'], evidence_url=o['evidence_url'], evidence_reference=o['evidence_reference'])
        except (vr.ValidationError, ValueError) as exc:
            raise CommandError(str(exc))
        self.stdout.write(f'Recorded run {run.pk}: {run}')
