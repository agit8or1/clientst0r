"""Audit 2026-12-15 item 2: SHA-256 inventory fingerprints and match keys, the
backward-compatible transition from the SHA-1 keys (writer and correlation
self-healing, the batched re-keying command, rollback and finalise), and the
catalog index stamp rewritten without string-built SQL (item 1, S608).

Rows "written before the change" are created with the SHA-1 values exactly as
the earlier code produced them (reference implementation below)."""
import hashlib
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from threat_exposure import ti_impact
from threat_exposure.catalog import resolver
from threat_exposure.catalog.normalize import norm
from threat_exposure.inventory import collectors, fingerprints as FPS, rekey, writer
from threat_exposure.models import AdvisoryMatch, InventoryObservation as IO, Manufacturer
from threat_exposure.models.gaps import VerificationTask
from threat_exposure.tests.test_foundation import _Base
from threat_exposure.tests.test_ti_engine import advisory, obs, on


def old_sha1_fingerprint(*parts):
    """The writer's fingerprint() up to v3.17.906, verbatim."""
    raw = '|'.join(norm(str(p or '')) for p in parts)
    return hashlib.sha1(raw.encode('utf-8'), usedforsecurity=False).hexdigest()[:20]


def old_sha1_match_key(adapter, rec, kind, fp_or_pk):
    raw = f'{adapter}|{rec}|{kind}|{fp_or_pk}'
    return 'inv:' + hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:32]


def item(org, fp, legacy='', rec='dev:1', product='Mozilla Firefox', vendor='Mozilla', version='120.0', **kw):
    return writer.Item(organization_id=org.pk, source_record_id=rec, kind='software', fingerprint=fp,
                       legacy_fingerprint=legacy, vendor=vendor, product=product, version=version,
                       subject_label='PC-1', **kw)


def legacy_row(org, vendor='Mozilla', product='Mozilla Firefox', rec='dev:1', adapter='rmm', fp=None, **kw):
    """A current observation as the SHA-1 writer stored it."""
    now = timezone.now()
    return IO.objects.create(
        organization=org, adapter_key=adapter, source_record_id=rec, kind='software',
        fingerprint=fp or old_sha1_fingerprint(vendor, product), vendor_reported=vendor, product_reported=product,
        version_reported='120.0', normalized_version='120.0', subject_label='PC-1', source='integration',
        observed_at=now, last_sync_at=now, confidence=70, **kw)


class FingerprintFormatTests(SimpleTestCase):
    def test_sha256_and_stable(self):
        raw = '|'.join(norm(p) for p in ('Mozilla', 'Mozilla Firefox')).encode()
        fp = FPS.fingerprint('Mozilla', 'Mozilla Firefox')
        self.assertEqual(fp, hashlib.sha256(raw).hexdigest()[:32])
        self.assertEqual(fp, writer.fingerprint('  MOZILLA ', 'mozilla firefox'))   # normalized like before
        self.assertNotEqual(fp, FPS.fingerprint('Mozilla', 'Thunderbird'))

    def test_legacy_reproduces_the_old_key_exactly(self):
        self.assertEqual(writer.legacy_fingerprint('Google', 'Chrome'), old_sha1_fingerprint('Google', 'Chrome'))
        self.assertEqual(FPS.legacy_match_key('rmm', 'r', 'software', 'abc'),
                         old_sha1_match_key('rmm', 'r', 'software', 'abc'))

    def test_shapes_never_overlap(self):
        n, legacy = FPS.fingerprint('a', 'b'), FPS.legacy_fingerprint('a', 'b')
        new_values = [n, FPS.with_version(n, '1'), FPS.protection(n), FPS.with_version(FPS.protection(n), '1')]
        old_values = [legacy, FPS.legacy_with_version(legacy, '1'), FPS.legacy_protection(legacy),
                      FPS.legacy_with_version(FPS.legacy_protection(legacy), '1')]
        for v in new_values:
            self.assertRegex(v, FPS.NEW_SHAPE)
            self.assertFalse(FPS.is_legacy(v), v)
            self.assertLessEqual(len(v), 64)
        for v in old_values:
            self.assertTrue(FPS.is_legacy(v), v)
            self.assertNotRegex(v, FPS.NEW_SHAPE)
        for fixed in ('os', 'hardware', 'app', 'asset:12', 'kb:KB5034441', ''):
            self.assertFalse(FPS.is_legacy(fixed))
        self.assertTrue(FPS.match_key('rmm', 'r', 'software', n).startswith('inv2:'))
        self.assertLessEqual(len(FPS.match_key('rmm', 'r', 'software', n)), 80)

    def test_software_items_carry_both_keys(self):
        items = collectors._software_items({'organization_id': 1, 'source_record_id': 'dev:1', 'observed_at': None},
                                           [('Mozilla', 'Firefox', '120', None), ('Mozilla', 'Firefox', '121', None)])
        self.assertEqual(items[0].fingerprint, FPS.fingerprint('Mozilla', 'Firefox'))
        self.assertEqual(items[0].legacy_fingerprint, old_sha1_fingerprint('Mozilla', 'Firefox'))
        # The second install of the same product: version-qualified, both formats.
        self.assertEqual(items[1].fingerprint, FPS.with_version(items[0].fingerprint, '121'))
        old = old_sha1_fingerprint('Mozilla', 'Firefox')
        self.assertEqual(items[1].legacy_fingerprint, f'{old[:11]}:{old_sha1_fingerprint("121")[:8]}')


class WriterTransitionTests(_Base):
    def setUp(self):
        super().setUp()
        resolver.invalidate()
        self.new = FPS.fingerprint('Mozilla', 'Mozilla Firefox')
        self.old = old_sha1_fingerprint('Mozilla', 'Mozilla Firefox')

    def test_legacy_row_is_rekeyed_in_place(self):
        writer.apply(self.a.pk, 'rmm', [item(self.a, self.old)])      # as the SHA-1 writer stored it
        row = IO.objects.get(organization=self.a, is_current=True)
        IO.objects.filter(pk=row.pk).update(verification='technician_verified')
        s = writer.apply(self.a.pk, 'rmm', [item(self.a, self.new, legacy=self.old)])
        self.assertEqual((s['created'], s['superseded'], s['retired'], s['rekeyed']), (0, 0, 0, 1))
        again = IO.objects.get(organization=self.a, is_current=True)
        self.assertEqual(again.pk, row.pk)                               # same row: links and history stay
        self.assertEqual((again.fingerprint, again.legacy_fingerprint), (self.new, self.old))
        self.assertEqual(again.verification, 'technician_verified')
        self.assertEqual(IO.objects.filter(organization=self.a).count(), 1)
        s = writer.apply(self.a.pk, 'rmm', [item(self.a, self.new, legacy=self.old)])   # idempotent
        self.assertEqual((s['created'], s['rekeyed'], s['unchanged']), (0, 0, 1))

    def test_rekey_and_change_in_one_run_supersedes_without_duplicates(self):
        writer.apply(self.a.pk, 'rmm', [item(self.a, self.old)])
        writer.apply(self.a.pk, 'rmm', [item(self.a, self.new, legacy=self.old, version='121.0')])
        cur = IO.objects.get(organization=self.a, is_current=True)
        prev = IO.objects.get(organization=self.a, is_current=False)
        self.assertEqual((cur.fingerprint, cur.normalized_version), (self.new, '121.0'))
        self.assertEqual(prev.superseded_by_id, cur.pk)

    def test_duplicate_pair_is_merged(self):
        writer.apply(self.a.pk, 'rmm', [item(self.a, self.old)])
        old_row = IO.objects.get(organization=self.a, is_current=True)
        IO.objects.filter(pk=old_row.pk).update(verification='technician_verified')
        # A run that wrote the same fact under both keys (both rows current).
        writer.apply(self.a.pk, 'rmm', [item(self.a, self.new), item(self.a, self.old)])
        self.assertEqual(IO.objects.filter(organization=self.a, is_current=True).count(), 2)
        new_row = IO.objects.get(organization=self.a, is_current=True, fingerprint=self.new)
        adv = advisory('CVE-2026-7001', product_text='Mozilla Firefox', vendor='Mozilla')
        m = AdvisoryMatch.objects.create(organization=self.a, advisory=adv, match_key='x', inventory_kind='inventory',
                                         inventory_label='l', computed_status='requires_verification',
                                         status='requires_verification')
        m.inventory_observations.add(old_row)
        task = VerificationTask.objects.create(organization=self.a, inventory_observation=old_row, title='check',
                                               rule_key='s1')
        s = writer.apply(self.a.pk, 'rmm', [item(self.a, self.new, legacy=self.old)])
        self.assertEqual(s['merged'], 1)
        old_row.refresh_from_db()
        new_row.refresh_from_db()
        self.assertEqual((old_row.is_current, old_row.superseded_by_id), (False, new_row.pk))
        self.assertEqual(new_row.verification, 'technician_verified')
        self.assertEqual(list(m.inventory_observations.values_list('pk', flat=True)), [new_row.pk])
        task.refresh_from_db()
        self.assertEqual(task.inventory_observation_id, new_row.pk)
        self.assertEqual(IO.objects.filter(organization=self.a, is_current=True).count(), 1)

    def test_other_customer_untouched(self):
        other = legacy_row(self.b)
        writer.apply(self.a.pk, 'rmm', [item(self.a, self.new, legacy=self.old)])
        other.refresh_from_db()
        self.assertEqual((other.fingerprint, other.is_current), (self.old, True))


class RekeyCommandTests(_Base):
    def setUp(self):
        super().setUp()
        self.rows = [legacy_row(self.a, product=f'Product {i}', rec=f'dev:{i}') for i in range(5)]
        # Not reproducible from the stored columns (e.g. raw values truncated or redacted): left for the source.
        self.opaque = legacy_row(self.a, product='Opaque', rec='dev:x', fp='0123456789abcdef0123')
        self.fixed = legacy_row(self.a, product='Windows', rec='dev:os', fp='os')

    def test_rekeys_provable_rows_only_and_is_idempotent(self):
        out = rekey.rekey_observations(batch=2)
        self.assertEqual((out['rekeyed'], out['pending_sync'], out['merged']), (5, 1, 0))
        for r in self.rows:
            r.refresh_from_db()
            self.assertEqual(r.fingerprint, FPS.fingerprint('Mozilla', r.product_reported))
            self.assertEqual(r.legacy_fingerprint, old_sha1_fingerprint('Mozilla', r.product_reported))
            self.assertTrue(r.is_current)
        self.opaque.refresh_from_db()
        self.fixed.refresh_from_db()
        self.assertEqual((self.opaque.fingerprint, self.opaque.legacy_fingerprint), ('0123456789abcdef0123', None))
        self.assertEqual(self.fixed.fingerprint, 'os')
        again = rekey.rekey_observations(batch=2)
        self.assertEqual((again['rekeyed'], again['merged']), (0, 0))
        self.assertEqual(IO.objects.filter(organization=self.a).count(), 7)

    def test_dry_run_changes_nothing(self):
        out = rekey.rekey_observations(dry_run=True)
        self.assertEqual(out['rekeyed'], 5)
        self.assertEqual(IO.objects.filter(legacy_fingerprint__isnull=False).count(), 0)

    def test_stopped_run_resumes(self):
        first = rekey.rekey_observations(batch=2, max_batches=1)
        self.assertTrue(first['stopped_early'])
        self.assertEqual(first['rekeyed'], 2)
        rest = rekey.rekey_observations(batch=2)
        self.assertEqual(rest['rekeyed'], 3)
        self.assertEqual(IO.objects.filter(legacy_fingerprint__isnull=False).count(), 5)

    def test_crash_inside_a_batch_rolls_that_batch_back_and_a_rerun_finishes(self):
        # Queries per batch: the read, then per row a twin lookup and the update. The 5th call is the second
        # row's update: the first row's update in the same batch must be rolled back with it.
        calls = {'n': 0}
        original_filter = IO.objects.filter

        def boom(*a, **kw):
            calls['n'] += 1
            if calls['n'] == 5:
                raise RuntimeError('killed')
            return original_filter(*a, **kw)

        with mock.patch.object(IO.objects, 'filter', side_effect=boom):
            with self.assertRaises(RuntimeError):
                rekey.rekey_observations(batch=10)
        self.assertEqual(calls['n'], 5)
        self.assertEqual(IO.objects.filter(legacy_fingerprint__isnull=False).count(), 0)   # batch rolled back
        out = rekey.rekey_observations(batch=10)
        self.assertEqual(out['rekeyed'], 5)
        self.assertEqual(IO.objects.filter(organization=self.a, is_current=True).count(), 7)

    def test_existing_sha256_twin_is_merged_not_duplicated(self):
        r = self.rows[0]
        twin = legacy_row(self.a, product=r.product_reported, rec=r.source_record_id,
                          fp=FPS.fingerprint('Mozilla', r.product_reported))
        out = rekey.rekey_observations()
        self.assertEqual(out['merged'], 1)
        r.refresh_from_db()
        self.assertEqual((r.is_current, r.superseded_by_id), (False, twin.pk))
        self.assertEqual(IO.objects.filter(organization=self.a, is_current=True,
                                           source_record_id=r.source_record_id).count(), 1)

    def test_rollback_and_finalise(self):
        rekey.rekey_observations()
        with self.assertRaises(ValueError):
            rekey.finalise()                       # the opaque row still carries a SHA-1 key
        out = rekey.rollback()
        self.assertEqual(out['observations'], 5)
        for r in self.rows:
            r.refresh_from_db()
            self.assertEqual((r.fingerprint, r.legacy_fingerprint),
                             (old_sha1_fingerprint('Mozilla', r.product_reported), None))
        rekey.rekey_observations()
        done = rekey.finalise(force=True)
        self.assertEqual(done['observations'], 5)
        self.assertEqual(IO.objects.filter(legacy_fingerprint__isnull=False).count(), 0)
        self.assertEqual(rekey.rollback()['observations'], 0)

    def test_command(self):
        out = StringIO()
        call_command('threat_intel_inventory_rekey', '--status', stdout=out)
        self.assertIn('"observations_legacy_current": 6', out.getvalue())
        out = StringIO()
        call_command('threat_intel_inventory_rekey', '--batch', '2', '--sleep', '0', stdout=out)
        self.assertIn('"rekeyed": 5', out.getvalue())
        with self.assertRaises(CommandError):
            call_command('threat_intel_inventory_rekey', '--finalise', stdout=StringIO())


class MatchTransitionTests(_Base):
    def setUp(self):
        super().setUp()
        on()
        resolver.invalidate()

    def _one(self):
        advisory('CVE-2026-2001', 'Google Chrome', ranges=[{'introduced': '0', 'fixed': '120.0.6099.71'}])
        o = obs(self.a, 'Google Chrome', version='119.0.6045.199', rec='dev:chrome')
        ti_impact.correlate_customer(self.a)
        m = AdvisoryMatch.objects.get(organization=self.a, is_current=True)
        self.assertEqual(m.match_key, FPS.match_key(o.adapter_key, o.source_record_id, o.kind, o.fingerprint))
        return o, m

    def test_correlation_adopts_a_sha1_keyed_match_with_its_manual_status(self):
        o, m = self._one()
        legacy = old_sha1_match_key(o.adapter_key, o.source_record_id, o.kind, o.fingerprint)
        AdvisoryMatch.objects.filter(pk=m.pk).update(match_key=legacy, manual_status='not_affected',
                                                     manual_note='checked by hand', manual_version=m.detected_version)
        res = ti_impact.correlate_customer(self.a)
        self.assertEqual(res['created'], 0)
        rows = list(AdvisoryMatch.objects.filter(organization=self.a))
        self.assertEqual(len(rows), 1)
        m2 = rows[0]
        self.assertEqual(m2.pk, m.pk)
        self.assertEqual((m2.match_key, m2.legacy_match_key), (m.match_key, legacy))
        self.assertEqual((m2.manual_status, m2.status, m2.is_current), ('not_affected', 'not_affected', True))
        self.assertEqual(list(m2.inventory_observations.values_list('pk', flat=True)), [o.pk])

    def test_twin_rows_keep_the_people_decisions(self):
        o, m = self._one()
        legacy = old_sha1_match_key(o.adapter_key, o.source_record_id, o.kind, o.fingerprint)
        old = AdvisoryMatch.objects.create(
            organization=self.a, advisory=m.advisory, threat=m.threat, match_key=legacy, inventory_kind='inventory',
            inventory_label='old', computed_status=m.computed_status, status='not_affected',
            manual_status='not_affected', manual_version=m.detected_version, manual_note='by hand',
            dismissed_reason='')
        ti_impact.correlate_customer(self.a)
        m.refresh_from_db()
        old.refresh_from_db()
        self.assertEqual((m.manual_status, m.manual_note), ('not_affected', 'by hand'))
        self.assertFalse(old.is_current)

    def test_rekey_command_moves_match_keys(self):
        o, m = self._one()
        legacy = old_sha1_match_key(o.adapter_key, o.source_record_id, o.kind, o.fingerprint)
        AdvisoryMatch.objects.filter(pk=m.pk).update(match_key=legacy, manual_status='not_affected')
        out = rekey.rekey_matches()
        self.assertEqual((out['rekeyed'], out['unresolved']), (1, 0))
        m.refresh_from_db()
        self.assertEqual((m.match_key, m.legacy_match_key, m.manual_status),
                         (FPS.match_key(o.adapter_key, o.source_record_id, o.kind, o.fingerprint), legacy,
                          'not_affected'))
        self.assertEqual(rekey.rekey_matches()['rekeyed'], 0)          # idempotent
        self.assertEqual(rekey.rollback()['matches'], 1)
        m.refresh_from_db()
        self.assertEqual((m.match_key, m.legacy_match_key), (legacy, None))


class CatalogStampTests(_Base):
    def test_one_query_and_it_changes_with_the_catalog(self):
        with CaptureQueriesContext(connection) as ctx:
            a = resolver._stamp()
        self.assertEqual(len(ctx.captured_queries), 1)
        self.assertIn('UNION ALL', ctx.captured_queries[0]['sql'])
        self.assertEqual(len(a), 6)
        self.assertEqual([row[0] for row in a], [str(i) for i in range(6)])
        self.assertEqual(resolver._stamp(), a)
        Manufacturer.objects.create(name='Stamp Test Vendor S1', normalized_name='stamp test vendor s1')
        self.assertNotEqual(resolver._stamp(), a)
