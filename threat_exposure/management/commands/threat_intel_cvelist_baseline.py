"""Import a CVE List baseline archive the administrator placed on the server
(119.6; see threat_exposure.feeds.cvelist_baseline). Nothing is downloaded.

    manage.py threat_intel_cvelist_baseline /path/2026-12-20_all_CVEs_at_midnight.zip [--dry-run]
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Threat intelligence: import a local CVE List (CVE JSON 5) baseline archive into the CVE List source.'

    def add_arguments(self, parser):
        parser.add_argument('archive', help='Path of the zip archive on this server.')
        parser.add_argument('--source', default='cvelist',
                            help='IntelSource key (the built-in cvelist source or a custom CVE List mirror).')
        parser.add_argument('--max-records', type=int, default=None, help='Stop after this many records.')
        parser.add_argument('--dry-run', action='store_true', help='Read and count only; store nothing.')

    @staticmethod
    def _source(options, IntelSource, sources_registry):
        source = IntelSource.objects.filter(key=options['source']).first()
        if source is None:
            raise CommandError(f'No intelligence source with key {options["source"]!r}.')
        fetcher = sources_registry.fetcher_for(source)
        if getattr(fetcher, 'key', None) != 'cvelist':
            raise CommandError('The source is not served by the CVE List fetcher.')
        if not source.enabled and not options['dry_run']:
            raise CommandError('The source is disabled: enable it first (or use --dry-run).')
        return source

    @staticmethod
    def _summary(result, stored, source, audit):
        msg = (f'{result.records_read} record(s) read, {result.failed} unreadable, {result.skipped} other member(s)'
               + (', stopped at --max-records' if result.truncated else ''))
        if stored is not None:
            msg += f'; {stored.new} new, {stored.updated} updated, {stored.failed} refused by the store'
            if not stored.ok:
                msg += f'; the store stopped: {stored.error}'
            audit.record(None, 'update', source, f'CVE List baseline archive imported: {msg}'[:500],
                         event='ti_cvelist_baseline_import',
                         extra={'records_read': result.records_read, 'new': stored.new, 'updated': stored.updated,
                                'failed': result.failed + stored.failed})
        return msg

    def handle(self, *args, **options):
        from threat_exposure import audit
        from threat_exposure.feeds import cvelist_baseline, registry
        from threat_exposure.models import IntelSource
        from threat_exposure.sources import registry as sources_registry

        registry.register()
        source = self._source(options, IntelSource, sources_registry)
        max_records = options['max_records']
        if max_records is not None and max_records < 1:
            raise CommandError('--max-records must be at least 1.')
        try:
            result, stored = cvelist_baseline.import_archive(source, options['archive'], max_records=max_records,
                                                             dry_run=options['dry_run'])
        except cvelist_baseline.BaselineError as exc:
            raise CommandError(f'Archive refused: {exc}') from None
        msg = self._summary(result, stored, source, audit)
        for err in result.errors[:10]:
            self.stderr.write(err)
        self.stdout.write(('Dry run: ' if stored is None else '') + msg + '.')
        if stored is not None and not stored.ok:
            raise CommandError('The import stopped early; earlier batches are stored.')
