"""119.5 Unified technology inventory: the writer (catalog resolution, fuzzy
never confirms, append-only supersession, retirement, held connections,
flat query count, never mixing customers), asset consolidation on strong
keys only, the ownership review queue, version conflicts with verification
tasks, the scheduled runner (switches, incremental stamps, per-source
switches, freshness of documentation and synchronized data, disconnected
sources), manual documentation as a first-class source, and the pages
(switch off, permissions, customer isolation, stale shown as stale, no
outbound call). Spec sections 2, 4, 6, 7 and 27.02-27.15; fixture data only.
"""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from core.models import ScheduledTask
from integrations.models import NetworkAssetLink, RMMConnection, RMMDevice, RMMSoftware, UnifiConnection
from mdm.models import MdmConnection, MdmDevice
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import jobs
from threat_exposure.catalog import resolver
from threat_exposure.inventory import collectors, conflicts, identity, manual, ownership, runner, writer
from threat_exposure.models import (AdapterRun, AdapterSetting, AssetIdentity, AssetIdentityLink, ExternalService,
                                    InventoryObservation as IO, OwnershipReview, Product, UnmatchedProduct,
                                    VerificationTask)
from threat_exposure.tests.test_foundation import _Base, make_tech
from threat_exposure.tests.test_ti_foundation import settings_on


def on():
    settings_on(threat_intel_enabled=True, intel_impact_enabled=True)


def rmm(org, provider='ninjaone', status='success', synced_days=0, name=''):
    return RMMConnection.objects.create(
        organization=org, name=name or f'{provider} {org.pk}', provider_type=provider,
        base_url='https://rmm.example.invalid', last_sync_status=status,
        last_sync_at=timezone.now() - timedelta(days=synced_days))


def device(conn, org, ext, **kw):
    kw.setdefault('device_name', ext)
    return RMMDevice.objects.create(organization=org, connection=conn, external_id=ext, **kw)


def software(dev, name, version, vendor='', synced_days=0):
    sw = RMMSoftware.objects.create(organization=dev.organization, connection=dev.connection, device=dev, name=name,
                                    vendor=vendor, version=version)
    if synced_days:
        RMMSoftware.objects.filter(pk=sw.pk).update(last_synced_at=timezone.now() - timedelta(days=synced_days))
    return sw


def item(org, rec='r:1', fp='f', product='Google Chrome', vendor='Google', version='120.0', **kw):
    kw.setdefault('kind', 'software')
    return writer.Item(organization_id=org.pk, source_record_id=rec, fingerprint=fp, vendor=vendor, product=product,
                       version=version, subject_label='PC', **kw)


def current(org, **kw):
    return IO.objects.filter(organization=org, is_current=True, **kw)


class WriterTests(_Base):
    def test_identified_product_is_stored_with_provenance(self):
        s = writer.apply(self.a.pk, 'rmm', [item(self.a, source_label='NinjaOne · Main')])
        self.assertEqual(s['created'], 1)
        o = current(self.a).get()
        self.assertEqual(o.product.name, 'Google Chrome')
        self.assertEqual((o.match_basis, o.normalized_version, o.source_label), ('exact', '120.0', 'NinjaOne · Main'))
        self.assertEqual(o.organization_id, self.a.pk)
        self.assertEqual(o.adapter_key, 'rmm')

    def test_unknown_string_is_kept_unidentified_and_queued_once(self):
        it = item(self.a, product='Zyxx Frobnicator Suite', vendor='Zyxx Labs', version='3.1')
        writer.apply(self.a.pk, 'rmm', [it])
        o = current(self.a).get()
        self.assertIsNone(o.product_id)
        self.assertIn(o.match_basis, ('unmatched', 'fuzzy'))
        self.assertLessEqual(o.confidence, writer.UNMATCHED_CONFIDENCE_CAP)
        u = UnmatchedProduct.objects.get()
        self.assertEqual(u.occurrences, 1)
        writer.apply(self.a.pk, 'rmm', [it])          # unchanged: no second occurrence
        self.assertEqual(UnmatchedProduct.objects.get().occurrences, 1)

    def test_fuzzy_suggestion_never_sets_a_product(self):
        idx = resolver.get_index()
        m = idx.resolve('', 'Chrome Helper Updater Thing', '1.0')
        writer.apply(self.a.pk, 'rmm', [item(self.a, product='Chrome Helper Updater Thing', vendor='')], index=idx)
        o = current(self.a).get()
        if not m.deterministic:
            self.assertIsNone(o.product_id)
            self.assertNotEqual(o.match_basis, 'exact')

    def test_rerun_is_idempotent_and_a_change_supersedes(self):
        writer.apply(self.a.pk, 'rmm', [item(self.a)])
        s = writer.apply(self.a.pk, 'rmm', [item(self.a)])
        self.assertEqual((s['created'], s['unchanged']), (0, 1))
        s = writer.apply(self.a.pk, 'rmm', [item(self.a, version='121.0')])
        self.assertEqual(s['superseded'], 1)
        old = IO.objects.get(organization=self.a, is_current=False)
        new = current(self.a).get()
        self.assertEqual((old.normalized_version, new.normalized_version), ('120.0', '121.0'))
        self.assertEqual(old.superseded_by_id, new.pk)

    def test_link_and_freshness_refresh_in_place(self):
        writer.apply(self.a.pk, 'rmm', [item(self.a)])
        pk = current(self.a).get().pk
        later = timezone.now() + timedelta(days=3)
        s = writer.apply(self.a.pk, 'rmm', [item(self.a, fresh_until=later)])
        self.assertEqual(s['refreshed'], 1)
        self.assertEqual(current(self.a).get().pk, pk)

    def test_fact_no_longer_reported_is_retired_not_deleted(self):
        writer.apply(self.a.pk, 'rmm', [item(self.a), item(self.a, fp='g', product='Mozilla Firefox',
                                                           vendor='Mozilla')])
        s = writer.apply(self.a.pk, 'rmm', [item(self.a)])
        self.assertEqual(s['retired'], 1)
        self.assertEqual(IO.objects.filter(organization=self.a).count(), 2)
        self.assertEqual(current(self.a).count(), 1)

    def test_held_connection_keeps_evidence_and_marks_it_stale(self):
        fresh = timezone.now() + timedelta(days=5)
        writer.apply(self.a.pk, 'rmm', [item(self.a, source_content_type_id=7, source_object_id=3, fresh_until=fresh)])
        s = writer.apply(self.a.pk, 'rmm', [], hold_connections={(7, 3)})
        self.assertEqual((s['retired'], s['held']), (0, 1))
        o = current(self.a).get()
        self.assertTrue(o.is_stale())

    def test_values_are_cleaned_and_truncated(self):
        writer.apply(self.a.pk, 'rmm', [item(self.a, product='Tool\x00 password=hunter2 ' + 'x' * 400)])
        o = current(self.a).get()
        self.assertNotIn('hunter2', o.product_reported)
        self.assertNotIn('\x00', o.product_reported)
        self.assertLessEqual(len(o.product_reported), 300)

    def test_never_mixes_customers(self):
        with self.assertRaises(ValueError):
            writer.apply(self.a.pk, 'rmm', [item(self.b)])
        writer.apply(self.a.pk, 'rmm', [item(self.a)])
        writer.apply(self.b.pk, 'rmm', [])
        self.assertEqual(current(self.a).count(), 1)

    def test_query_count_is_flat(self):
        idx = resolver.get_index()

        def count(n, start):
            items = [item(self.a, rec=f'r:{start + i}', product=f'Unknown Product {start + i}', vendor='Nobody')
                     for i in range(n)] + [item(self.a, rec=f'c:{start + i}') for i in range(n)]
            with CaptureQueriesContext(connection) as ctx:
                writer.apply(self.a.pk, f'w{start}', items, index=idx)
            return len(ctx)
        self.assertEqual(count(3, 0), count(60, 1000))


class IdentityTests(_Base):
    def rec(self, adapter, rid, **kw):
        return identity.record(adapter, rid, **kw)

    def test_strong_keys_and_links_consolidate(self):
        recs = [self.rec('asset', 'asset:1', label='PC-1', serial='ABC12345'),
                self.rec('rmm', 'rmm-device:1', serial='abc-12345'),
                self.rec('mdm', 'mdm-device:1', links=[('rmm', 'rmm-device:1')]),
                self.rec('rmm', 'rmm-device:2', macs=['00:11:22:33:44:55']),
                self.rec('mdm', 'mdm-device:2', macs=['00-11-22-33-44-55'])]
        groups = sorted(sorted(r['record_id'] for r in g) for g in identity.group(recs))
        self.assertEqual(groups, [['asset:1', 'mdm-device:1', 'rmm-device:1'], ['mdm-device:2', 'rmm-device:2']])

    def test_never_on_hostname_ip_or_placeholder_serial(self):
        recs = [self.rec('rmm', 'rmm-device:1', label='PC', serial='To be filled by O.E.M.'),
                self.rec('rmm', 'rmm-device:2', label='PC', serial='To be filled by O.E.M.'),
                self.rec('rmm', 'rmm-device:3', macs=['02:00:00:00:00:01']),     # locally administered
                self.rec('rmm', 'rmm-device:4', macs=['02:00:00:00:00:01'])]
        self.assertEqual(len(identity.group(recs)), 4)

    def test_consolidate_keeps_ids_and_never_crosses_customers(self):
        asset = Asset.objects.create(organization=self.a, name='PC-1', serial_number='SER-1')
        recs = [self.rec('asset', f'asset:{asset.pk}', label='PC-1', serial='SER-1', asset_id=asset.pk),
                self.rec('rmm', 'rmm-device:9', serial='SER-1')]
        first = identity.consolidate(self.a.pk, recs)
        again = identity.consolidate(self.a.pk, recs)
        self.assertEqual(first, again)
        ident = AssetIdentity.objects.get(organization=self.a)
        self.assertEqual(ident.primary_asset_id, asset.pk)
        self.assertEqual(AssetIdentityLink.objects.filter(identity=ident, is_active=True).count(), 2)
        identity.consolidate(self.b.pk, [self.rec('rmm', 'rmm-device:10', serial='SER-1')])
        self.assertEqual(AssetIdentity.objects.filter(organization=self.b).count(), 1)
        self.assertNotEqual(AssetIdentity.objects.get(organization=self.b).pk, ident.pk)
        identity.consolidate(self.a.pk, [])
        ident.refresh_from_db()
        self.assertEqual(ident.status, 'retired')
        self.assertFalse(AssetIdentityLink.objects.filter(identity=ident, is_active=True).exists())

    def test_two_documented_assets_sharing_a_serial_need_review(self):
        recs = [self.rec('asset', 'asset:1', serial='DUP-1', asset_id=None),
                self.rec('asset', 'asset:2', serial='DUP-1')]
        a1 = Asset.objects.create(organization=self.a, name='A1')
        a2 = Asset.objects.create(organization=self.a, name='A2')
        recs[0]['asset_id'], recs[1]['asset_id'] = a1.pk, a2.pk
        identity.consolidate(self.a.pk, recs)
        self.assertEqual(AssetIdentity.objects.get(organization=self.a).status, 'needs_review')


class RunnerBase(_Base):
    def setUp(self):
        super().setUp()
        on()

    def run_job(self, **kw):
        out = StringIO()
        call_command('threat_intel_inventory', stdout=out, **kw)
        return out.getvalue()


class RunnerTests(RunnerBase):
    def test_idle_while_switched_off_and_data_kept(self):
        settings_on(intel_impact_enabled=False)
        Asset.objects.create(organization=self.a, name='Srv', os_name='Windows Server 2016', os_version='1607')
        self.assertIn('skipped', self.run_job())
        self.assertFalse(IO.objects.exists())
        on()
        self.assertIn('Technology inventory', self.run_job())
        settings_on(intel_impact_enabled=False)
        self.run_job()
        self.assertTrue(current(self.a).exists())

    def test_customer_with_no_integrations_uses_documentation(self):
        Asset.objects.create(organization=self.a, name='FW', asset_type='firewall', manufacturer='Fortinet',
                             model='FortiGate 60F', firmware_version='7.2.5')
        Asset.objects.create(organization=self.a, name='Srv', os_name='Windows Server 2016', os_version='10.0.14393')
        ExternalService.objects.create(organization=self.a, name='Portal', app_version='2.1', os_name='Ubuntu',
                                       os_version='22.04')
        self.run_job()
        rows = current(self.a)
        self.assertEqual(set(rows.values_list('source', flat=True)), {'clientst0r_record'})
        self.assertEqual(set(rows.values_list('kind', flat=True)), {'hardware', 'firmware', 'os', 'service'})
        srv = rows.get(kind='os', product_reported='Windows Server 2016')
        self.assertIsNotNone(srv.product_id)
        self.assertIsNotNone(srv.fresh_until)     # documentation is not fresh forever (audit G2)
        self.assertFalse(current(self.b).exists())

    def test_rmm_inventory_with_ownership_and_isolation(self):
        conn = rmm(self.a)
        dev = device(conn, self.a, 'd1', os_version='Windows 11', serial_number='SN-0001', manufacturer='Dell',
                     model='Latitude 5440')
        software(dev, 'Google Chrome', '120.0', vendor='Google')
        lost = device(conn, None, 'd2', ownership_status='unresolved', client_name='Unknown Co')
        software(lost, 'Mozilla Firefox', '115')
        self.run_job()
        rows = current(self.a, adapter_key='rmm')
        self.assertEqual(set(rows.values_list('kind', flat=True)), {'os', 'hardware', 'software'})
        chrome = rows.get(kind='software')
        self.assertEqual((chrome.product.name, chrome.rmm_device_id), ('Google Chrome', str(dev.pk)))
        self.assertEqual(chrome.source_object_id, conn.pk)
        self.assertFalse(IO.objects.filter(product_reported__icontains='firefox').exists())
        review = OwnershipReview.objects.get(status='open')
        self.assertEqual(review.source_record_id, f'rmm-device:{lost.pk}')
        self.assertIsNone(review.organization_id)
        # Resolved in the integration: the review closes with the customer.
        RMMDevice.objects.filter(pk=lost.pk).update(organization=self.b, ownership_status='resolved')
        self.run_job()
        review.refresh_from_db()
        self.assertEqual((review.status, review.organization_id), ('resolved', self.b.pk))
        self.assertTrue(current(self.b, product_reported='Mozilla Firefox').exists())

    def test_stale_rmm_data_is_stale_never_current(self):
        conn = rmm(self.a, synced_days=30)
        dev = device(conn, self.a, 'd1')
        software(dev, 'Google Chrome', '120.0', vendor='Google', synced_days=30)
        self.run_job()
        o = current(self.a, kind='software').get()
        self.assertTrue(o.is_stale())
        run = AdapterRun.objects.get(organization=self.a, adapter_key='inventory.rmm')
        self.assertTrue(run.sources[0]['stale'])

    def test_disconnected_source_keeps_history_and_reads_stale(self):
        conn = rmm(self.a)
        dev = device(conn, self.a, 'd1')
        software(dev, 'Google Chrome', '120.0', vendor='Google')
        self.run_job()
        o = current(self.a, kind='software').get()
        self.assertFalse(o.is_stale())
        RMMConnection.objects.filter(pk=conn.pk).update(last_sync_status='failed')
        RMMSoftware.objects.all().delete()          # nothing stored any more: still never erased
        self.run_job()
        o.refresh_from_db()
        self.assertTrue(o.is_current)
        self.assertTrue(o.is_stale())
        line = AdapterRun.objects.get(organization=self.a, adapter_key='inventory.rmm').sources[0]
        self.assertFalse(line['connected'])

    def test_multiple_providers_one_customer_consolidate_and_conflict(self):
        ninja, datto = rmm(self.a, 'ninjaone'), rmm(self.a, 'datto_rmm')
        d1 = device(ninja, self.a, 'n1', serial_number='SER-777', device_name='PC-7')
        d2 = device(datto, self.a, 't1', serial_number='SER-777', device_name='pc-7')
        software(d1, 'Google Chrome', '120.0', vendor='Google')
        software(d2, 'Google Chrome', '119.0', vendor='Google')
        mconn = MdmConnection.objects.create(organization=self.a, provider='intune', name='Intune',
                                             last_sync_at=timezone.now(), last_sync_status='ok')
        MdmDevice.objects.create(connection=mconn, organization=self.a, provider_id='intune-1', name='PC-7',
                                 serial_number='SER-777', os_name='Windows', os_version='10.0.22631')
        self.run_job()
        ident = AssetIdentity.objects.get(organization=self.a)
        self.assertEqual(AssetIdentityLink.objects.filter(identity=ident, is_active=True).count(), 3)
        self.assertEqual(ident.intune_device_id, 'intune-1')
        chrome = current(self.a, kind='software')
        self.assertEqual(chrome.count(), 2)                       # both sources kept
        self.assertEqual(set(chrome.values_list('verification', flat=True)), {'conflicting'})
        task = VerificationTask.objects.get(organization=self.a, rule_key=conflicts.RULE, status='open')
        self.assertIn('120.0', task.detail)
        self.assertIn('119.0', task.detail)
        # The sources agree again: rows back to unverified, task closed.
        RMMSoftware.objects.filter(device=d2).update(version='120.0', last_synced_at=timezone.now())  # a sync
        self.run_job()
        self.assertEqual(set(current(self.a, kind='software').values_list('verification', flat=True)),
                         {'unverified'})
        task.refresh_from_db()
        self.assertEqual(task.status, 'done')

    def test_technician_verification_settles_a_conflict(self):
        ninja, datto = rmm(self.a, 'ninjaone'), rmm(self.a, 'datto_rmm')
        for conn, ver in ((ninja, '120.0'), (datto, '119.0')):
            software(device(conn, self.a, f'x{conn.pk}', serial_number='SER-9'), 'Google Chrome', ver, 'Google')
        self.run_job()
        o = current(self.a, kind='software', normalized_version='120.0').get()
        manual.verify(o, self.su)
        o.refresh_from_db()
        self.assertEqual(o.verification, 'technician_verified')
        self.assertFalse(VerificationTask.objects.filter(rule_key=conflicts.RULE, status='open').exists())

    def test_different_providers_across_customers_never_merge(self):
        software(device(rmm(self.a, 'atera'), self.a, 'a1', serial_number='SAME-SN'), 'Google Chrome', '1', 'Google')
        software(device(rmm(self.b, 'tactical_rmm'), self.b, 'b1', serial_number='SAME-SN'), 'Google Chrome', '2',
                 'Google')
        self.run_job()
        ia, ib = AssetIdentity.objects.get(organization=self.a), AssetIdentity.objects.get(organization=self.b)
        self.assertNotEqual(ia.pk, ib.pk)
        self.assertFalse(IO.objects.filter(organization=self.a, asset_identity=ib).exists())
        self.assertFalse(VerificationTask.objects.exists())

    def test_incremental_run_skips_unchanged_customers_and_full_rewrites(self):
        Asset.objects.create(organization=self.a, name='Srv', os_name='Windows Server 2016')
        self.run_job()
        ran = AdapterRun.objects.get(organization=self.a, adapter_key='inventory.assets').ran_at
        self.assertIn('0 customer(s) refreshed', self.run_job())
        self.assertEqual(AdapterRun.objects.get(organization=self.a, adapter_key='inventory.assets').ran_at, ran)
        self.assertIn('1 customer(s) refreshed', self.run_job(full=True))

    def test_switched_off_source_writes_nothing_and_ages(self):
        AdapterSetting.objects.create(adapter_key='inventory.assets', enabled=False)
        Asset.objects.create(organization=self.a, name='Srv', os_name='Windows Server 2016')
        out = self.run_job()
        self.assertIn('Switched off: assets', out)
        self.assertFalse(current(self.a, adapter_key='assets').exists())

    def test_missing_firmware_and_patch_information_are_gaps(self):
        from threat_exposure.inventory import queries
        Asset.objects.create(organization=self.a, name='SW', asset_type='switch', manufacturer='Cisco',
                             model='C9200')
        conn = rmm(self.a)
        device(conn, self.a, 'd1', serial_number='SN-55', os_version='Windows 11')
        self.run_job()
        s = queries.customer_summary(self.a.pk)
        self.assertEqual(s['missing_firmware'], 1)
        self.assertGreaterEqual(s['missing_patch'], 1)
        self.assertFalse(current(self.a, kind='firmware').exists())

    def test_network_controller_and_disconnected_firewall_management(self):
        from netconfig.models import BackupTarget, ConfigBackup
        ap = Asset.objects.create(organization=self.a, name='AP-1', asset_type='access_point',
                                  manufacturer='Ubiquiti', model='U6-LR', os_version='6.5.55')
        uc = UnifiConnection.objects.create(organization=self.a, name='Site', host='https://unifi.example.invalid',
                                            last_sync_at=timezone.now(), last_sync_status='success')
        NetworkAssetLink.objects.create(source='unifi', connection_id=uc.pk, device_key='mac:aa', asset=ap,
                                        organization=self.a)
        fw = Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall', manufacturer='Fortinet')
        now = timezone.now()
        t = BackupTarget.objects.create(asset=fw, host='10.0.0.1', username='admin', adapter='fortios',
                                        last_attempt_at=now, last_success_at=now)
        ConfigBackup.objects.create(asset=fw, organization=self.a, body='cfg', content_hash='a' * 64,
                                    captured_at=now, last_seen_at=now, source='ssh', firmware_version='7.2.5')
        self.run_job()
        fwrow = current(self.a, adapter_key='netconfig').get()
        self.assertEqual((fwrow.normalized_version, fwrow.is_stale()), ('7.2.5', False))
        self.assertEqual(current(self.a, adapter_key='network_controllers', kind='firmware').get().normalized_version,
                         '6.5.55')
        BackupTarget.objects.filter(pk=t.pk).update(last_attempt_at=now + timedelta(hours=1),
                                                    last_error='authentication failed')
        self.run_job()
        fwrow.refresh_from_db()
        self.assertTrue(fwrow.is_current and fwrow.is_stale())
        lines = AdapterRun.objects.get(organization=self.a, adapter_key='inventory.netconfig').sources
        self.assertFalse(lines[0]['connected'])

    def test_customer_with_imported_inventory_is_a_first_class_source(self):
        # Generic imports (119.20) write through the same writer with source "import".
        writer.apply(self.a.pk, 'import_csv', [item(self.a, source='import')])
        self.assertEqual(current(self.a).get().source, 'import')

    def test_refresh_request_queues_the_task_only(self):
        ScheduledTask.objects.update_or_create(task_type='ti_inventory', defaults={'enabled': False})
        queued, msg = runner.request_refresh()
        self.assertFalse(queued)
        ScheduledTask.objects.filter(task_type='ti_inventory').update(enabled=True, next_run_at=None)
        queued, _msg = runner.request_refresh()
        self.assertTrue(queued)
        self.assertIsNotNone(ScheduledTask.objects.get(task_type='ti_inventory').next_run_at)
        self.assertFalse(IO.objects.exists())

    def test_runner_registered(self):
        # 119.16: the inventory runner, then documentation gap detection.
        self.assertEqual(jobs.TI_RUNNERS['ti_inventory'], 'threat_exposure.workflows.gaps:run_with_inventory')
        self.assertEqual(set(collectors.BY_KEY), {'assets', 'external_services', 'business_apps', 'cloud_services',
                                                  'rmm', 'mdm', 'network_controllers', 'netconfig',
                                                  # 119.24: protection already stored by existing integrations.
                                                  'endpoint_protection', 'backup_systems',
                                                  # 119.24: Entra ID devices from Microsoft 365.
                                                  'm365_devices'})


class ManualTests(RunnerBase):
    def test_manual_documentation_is_first_class_and_audited(self):
        asset = Asset.objects.create(organization=self.a, name='Kiosk')
        o = manual.add(self.a, self.su, kind='software', product='Google Chrome', vendor='Google', version='118',
                       asset=asset)
        self.assertEqual((o.source, o.adapter_key, o.product.name), ('manual', '', 'Google Chrome'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_inventory_added').exists())
        self.run_job(full=True)                        # writers never retire manual facts
        o.refresh_from_db()
        self.assertTrue(o.is_current)
        manual.retire(o, self.su)
        o.refresh_from_db()
        self.assertFalse(o.is_current)

    def test_permission_and_customer_checks(self):
        from django.core.exceptions import PermissionDenied, ValidationError
        auditor = make_tech('inv-auditor', role_key='auditor')
        with self.assertRaises(PermissionDenied):
            manual.add(self.a, auditor, kind='software', product='X', subject_label='Y')
        other = Asset.objects.create(organization=self.b, name='B-PC')
        with self.assertRaises(ValidationError):
            manual.add(self.a, self.su, kind='software', product='X', asset=other)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PageTests(RunnerBase):
    def setUp(self):
        super().setUp()
        conn = rmm(self.a)
        dev = device(conn, self.a, 'd1', serial_number='SN-PAGE-1', mac_address='00:11:22:33:44:66')
        software(dev, 'Google Chrome', '120.0', vendor='Google', synced_days=30)
        RMMConnection.objects.filter(pk=conn.pk).update(last_sync_at=timezone.now() - timedelta(days=30))
        Asset.objects.create(organization=self.b, name='B-Srv', os_name='Windows Server 2016')
        self.run_job()
        self.chrome = Product.objects.get(normalized_name='google chrome')

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        return c

    def urls(self, org):
        return [reverse('threat_exposure:ti_inventory'),
                reverse('threat_exposure:ti_inventory_customer', args=[org.pk]),
                reverse('threat_exposure:ti_inventory_assets', args=[org.pk]),
                reverse('threat_exposure:ti_inventory_product', args=[org.pk, self.chrome.pk])]

    def test_pages_render_and_show_stale_as_stale(self):
        c = self.client_for(self.su)
        for url in self.urls(self.a):
            self.assertEqual(c.get(url).status_code, 200, url)
        page = c.get(reverse('threat_exposure:ti_inventory_product', args=[self.a.pk, self.chrome.pk]))
        self.assertContains(page, 'Stale since')
        self.assertNotContains(page, 'Current until')

    def test_switch_off_is_404_and_keeps_data(self):
        settings_on(intel_impact_enabled=False)
        c = self.client_for(self.su)
        for url in self.urls(self.a):
            self.assertEqual(c.get(url).status_code, 404, url)
        self.assertTrue(IO.objects.exists())

    def test_permission_denied_without_the_key(self):
        c = self.client_for(make_tech('inv-sales', role_key='sales_rep'))
        self.assertEqual(c.get(reverse('threat_exposure:ti_inventory')).status_code, 403)
        self.assertEqual(c.get(reverse('threat_exposure:ti_inventory_customer', args=[self.a.pk])).status_code,
                         404)

    def test_scoped_technician_never_sees_another_customer(self):
        c = self.client_for(make_tech('inv-a', role_key='tech_l1', orgs=[self.a]))
        for url in self.urls(self.b)[1:]:
            self.assertEqual(c.get(url).status_code, 404, url)
        page = c.get(reverse('threat_exposure:ti_inventory'))
        self.assertContains(page, self.a.name)
        self.assertNotContains(page, self.b.name)
        # Serials and MAC addresses need "View restricted technical evidence".
        assets = c.get(reverse('threat_exposure:ti_inventory_assets', args=[self.a.pk]))
        self.assertNotContains(assets, 'SNPAGE1')
        self.assertContains(self.client_for(self.su).get(
            reverse('threat_exposure:ti_inventory_assets', args=[self.a.pk])), 'SNPAGE1')

    def test_add_verify_and_remove_need_the_evidence_permission(self):
        url = reverse('threat_exposure:ti_inventory_add', args=[self.a.pk])
        data = {'kind': 'software', 'product': 'Google Chrome', 'vendor': 'Google', 'version': '1',
                'subject_label': 'Reception PC'}
        self.assertEqual(self.client_for(make_tech('inv-aud', role_key='auditor')).post(url, data).status_code, 404)
        self.assertFalse(IO.objects.filter(source='manual').exists())
        tech = self.client_for(make_tech('inv-l1', role_key='tech_l1', orgs=[self.a]))
        self.assertEqual(tech.post(url, data).status_code, 302)
        o = IO.objects.get(source='manual')
        r = tech.post(reverse('threat_exposure:ti_inventory_observation', args=[self.a.pk, o.pk, 'verify']))
        self.assertEqual(r.status_code, 302)
        o.refresh_from_db()
        self.assertEqual(o.verification, 'technician_verified')
        tech.post(reverse('threat_exposure:ti_inventory_observation', args=[self.a.pk, o.pk, 'remove']))
        o.refresh_from_db()
        self.assertFalse(o.is_current)
        # Another customer's observation is not reachable through this customer.
        b_obs = IO.objects.filter(organization=self.b).first()
        self.assertEqual(self.client_for(self.su).post(reverse(
            'threat_exposure:ti_inventory_observation', args=[self.a.pk, b_obs.pk, 'verify'])).status_code, 404)

    def test_writer_switch_and_refresh_are_install_wide_and_audited(self):
        tech = self.client_for(make_tech('inv-l1b', role_key='tech_l1'))
        url = reverse('threat_exposure:ti_inventory_writer', args=['rmm'])
        self.assertEqual(tech.post(url, {'enabled': '0'}).status_code, 403)
        self.assertEqual(self.client_for(self.su).post(url, {'enabled': '0'}).status_code, 302)
        self.assertFalse(AdapterSetting.objects.get(adapter_key='inventory.rmm').enabled)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_inventory_writer_toggled').exists())
        self.assertEqual(tech.post(reverse('threat_exposure:ti_inventory_refresh')).status_code, 403)

    def test_no_outbound_call_during_a_request(self):
        from core import safe_http
        c = self.client_for(self.su)
        with mock.patch.object(safe_http, 'build_guarded_session', side_effect=AssertionError('outbound')), \
                mock.patch('threat_exposure.http.fetch', side_effect=AssertionError('outbound'), create=True):
            for url in self.urls(self.a):
                self.assertEqual(c.get(url).status_code, 200, url)


class OwnershipTests(_Base):
    def test_unmapped_mdm_device_enters_the_queue_and_closes_when_removed(self):
        conn = MdmConnection.objects.create(provider='jamf', name='Jamf', last_sync_at=timezone.now(),
                                            last_sync_status='ok')
        d = MdmDevice.objects.create(connection=conn, organization=None, provider_id='j1', name='Mac-1')
        self.assertEqual(ownership.sync()['opened'], 1)
        self.assertEqual(ownership.sync()['opened'], 0)
        MdmDevice.objects.filter(pk=d.pk).update(removed_at=timezone.now())
        self.assertEqual(ownership.sync()['closed'], 1)
        self.assertFalse(OwnershipReview.objects.filter(status='open').exists())
