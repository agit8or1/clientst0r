"""Compute and store today's customer health snapshot for every active client
(registered with the scheduler as `compute_health_scores`, nightly)."""
from django.core.management.base import BaseCommand

from core.models import Organization
from health_score import scoring


class Command(BaseCommand):
    help = 'Compute customer health snapshots (all active clients, or --client ID).'

    def add_arguments(self, parser):
        parser.add_argument('--client', type=int, action='append', help='Only this organization id (repeatable).')
        parser.add_argument('--fill-variants', action='store_true',
                            help="Only add the dashboard's headline figures (152.73) to each client's latest stored "
                                 'snapshot that has none, from its stored signals; nothing is recomputed.')

    def handle(self, *args, **options):
        qs = Organization.objects.filter(is_active=True)
        if options.get('client'):
            qs = qs.filter(pk__in=options['client'])
        if options.get('fill_variants'):
            return self._fill_variants(qs)
        done = failed = 0
        for client in qs.iterator():
            try:
                scoring.compute_and_save(client)
                done += 1
            except Exception as exc:  # noqa: BLE001 - one client must not stop the run
                failed += 1
                self.stderr.write(f'{client.pk} {client.name}: {exc}')
        self.stdout.write(f'Health snapshots computed: {done}, failed: {failed}')

    def _fill_variants(self, clients):
        from health_score.models import CustomerHealthSnapshot
        from health_score.present import variants
        filled = 0
        for client in clients.iterator():
            snap = CustomerHealthSnapshot.objects.filter(client=client).order_by('-date', '-computed_at').first()
            if snap is None or snap.variants:
                continue
            CustomerHealthSnapshot.objects.filter(pk=snap.pk).update(variants=variants(snap.dimensions))
            filled += 1
        self.stdout.write(f'Snapshots given headline figures: {filled}')
