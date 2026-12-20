"""119.6: CVE List baseline archive import (administrator-supplied local
file; nothing is downloaded). Archives are built in a temporary directory
from the CVE JSON 5 fixtures of fixtures/ti/core/."""
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command

from audit.models import AuditLog
from threat_exposure.feeds import cvelist_baseline as B
from threat_exposure.models import Advisory, IntelFetchRun, Threat
from threat_exposure.tests.test_ti_core_feeds import FeedBase

FIX = Path(__file__).resolve().parent / 'fixtures' / 'ti' / 'core'
GOOD = ('CVE-2099-0001', 'CVE-2099-0005', 'CVE-2099-0007')


def member(cve):
    year, num = cve.split('-')[1:]
    return f'cvelistV5-main/cves/{year}/{int(num) // 1000}xxx/{cve}.json'


class BaselineBase(FeedBase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def archive(self, entries, name='archive.zip', nested=False):
        """entries: {member name: bytes}. nested=True wraps them in cves.zip
        inside the outer archive (the daily release asset layout)."""
        path = os.path.join(self.tmp.name, name)
        inner = io.BytesIO()
        with zipfile.ZipFile(inner if nested else path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for n, body in entries.items():
                zf.writestr(n, body)
        if nested:
            with zipfile.ZipFile(path, 'w') as zf:
                zf.writestr('cves.zip', inner.getvalue())
        return path

    def fixture_entries(self, cves=GOOD):
        return {member(c): (FIX / f'{c}.json').read_bytes() for c in cves}


class CveListBaselineTests(BaselineBase):
    def test_flat_archive_imports_through_the_store(self):
        src = self.source('cvelist')
        entries = self.fixture_entries()
        entries['cvelistV5-main/README.md'] = b'not a record'
        entries[member('CVE-2099-0009')] = b'{not json'
        result, stored = B.import_archive(src, self.archive(entries))
        self.assertEqual((result.records_read, result.failed, result.skipped), (3, 1, 1))
        self.assertTrue(stored.ok)
        self.assertEqual(stored.new, 3)
        adv = Advisory.objects.get(intel_source=src, key='CVE-2099-0001')
        self.assertEqual(adv.title, 'Path traversal in Examplesoft Gateway web interface')
        self.assertTrue(Threat.objects.get(canonical_key='CVE-2099-0007').rejected)
        run = IntelFetchRun.objects.get(source=src)
        self.assertEqual((run.trigger, run.ok, run.records_in, run.records_new, run.records_failed),
                         ('backfill', True, 3, 3, 1))
        src.refresh_from_db()
        self.assertNotIn('since', src.checkpoint or {})     # the delta-log fetcher is left alone
        # Replay is idempotent.
        _r, again = B.import_archive(src, self.archive(entries, 'again.zip'))
        self.assertEqual(again.new, 0)
        self.assertEqual(Advisory.objects.filter(intel_source=src).count(), 3)

    def test_nested_release_asset(self):
        src = self.source('cvelist')
        result, stored = B.import_archive(src, self.archive(self.fixture_entries(), nested=True))
        self.assertEqual((result.records_read, stored.new), (3, 3))

    def test_name_and_record_id_must_agree(self):
        src = self.source('cvelist')
        body = (FIX / 'CVE-2099-0001.json').read_bytes()
        result, stored = B.import_archive(src, self.archive({member('CVE-2099-0002'): body}))
        self.assertEqual((result.records_read, result.failed, stored.new), (0, 1, 0))

    def test_caps_refuse_the_archive(self):
        path = self.archive(self.fixture_entries())
        with self.assertRaisesMessage(B.BaselineError, 'more than 2 members'):
            list(B.iter_records(path, B.BaselineResult(), max_members=2))
        with self.assertRaisesMessage(B.BaselineError, 'expands beyond'):
            list(B.iter_records(path, B.BaselineResult(), max_total=100))
        with self.assertRaisesMessage(B.BaselineError, 'larger than allowed'):
            list(B.iter_records(path, B.BaselineResult(), archive_max_bytes=10))
        bad = os.path.join(self.tmp.name, 'bad.zip')
        Path(bad).write_bytes(b'PK not really')
        with self.assertRaisesMessage(B.BaselineError, 'Not a readable zip'):
            list(B.iter_records(bad, B.BaselineResult()))

    def test_member_bomb_is_one_failure(self):
        src = self.source('cvelist')
        entries = self.fixture_entries(('CVE-2099-0001',))
        entries[member('CVE-2099-0003')] = b'{"a": "' + b'0' * (B.RECORD_MAX_BYTES + 10) + b'"}'
        result, stored = B.import_archive(src, self.archive(entries))
        self.assertEqual((result.records_read, result.failed, stored.new), (1, 1, 1))
        self.assertIn('CVE-2099-0003', result.errors[0])

    def test_traversal_names_never_reach_the_filesystem(self):
        entries = {'../../etc/cves/2099/0xxx/CVE-2099-0001.json': (FIX / 'CVE-2099-0001.json').read_bytes()}
        before = set(os.listdir(self.tmp.name))
        result = B.BaselineResult()
        recs = list(B.iter_records(self.archive(entries), result))
        self.assertEqual(len(recs), 1)          # read from the archive, never extracted
        self.assertEqual(set(os.listdir(self.tmp.name)) - before, {'archive.zip'})

    def test_max_records_and_dry_run(self):
        src = self.source('cvelist')
        result, stored = B.import_archive(src, self.archive(self.fixture_entries()), max_records=2, dry_run=True)
        self.assertIsNone(stored)
        self.assertEqual((result.records_read, result.truncated), (2, True))
        self.assertFalse(Advisory.objects.filter(intel_source=src).exists())
        self.assertFalse(IntelFetchRun.objects.filter(source=src).exists())


class CveListBaselineCommandTests(BaselineBase):
    def test_command_imports_and_audits(self):
        self.source('cvelist')
        out = io.StringIO()
        call_command('threat_intel_cvelist_baseline', self.archive(self.fixture_entries()), stdout=out, stderr=io.StringIO())
        self.assertIn('3 record(s) read', out.getvalue())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='ti_cvelist_baseline_import').exists())

    def test_command_refuses_disabled_or_wrong_source_and_bad_archives(self):
        src = self.source('cvelist', enabled=False)
        path = self.archive(self.fixture_entries())
        with self.assertRaisesMessage(CommandError, 'disabled'):
            call_command('threat_intel_cvelist_baseline', path)
        call_command('threat_intel_cvelist_baseline', path, '--dry-run', stdout=io.StringIO())
        self.assertFalse(Advisory.objects.filter(intel_source=src).exists())
        self.source('cisa_kev')
        with self.assertRaisesMessage(CommandError, 'not served by the CVE List fetcher'):
            call_command('threat_intel_cvelist_baseline', path, '--source', 'cisa_kev')
        with self.assertRaisesMessage(CommandError, 'No intelligence source'):
            call_command('threat_intel_cvelist_baseline', path, '--source', 'nope')
        src.enabled = True
        src.save()
        with self.assertRaisesMessage(CommandError, 'Archive refused'):
            call_command('threat_intel_cvelist_baseline', os.path.join(self.tmp.name, 'missing.zip'))
        with mock.patch.object(B, 'MAX_MEMBERS', 1), self.assertRaisesMessage(CommandError, 'more than 1 members'):
            call_command('threat_intel_cvelist_baseline', path)
        run = IntelFetchRun.objects.filter(source=src).latest('pk')
        self.assertFalse(run.ok)
