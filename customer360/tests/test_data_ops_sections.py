"""116.28: write endpoints on /api/customer360/ for the security, backup & DR,
physical security and profile records, and the standards import (customer
standards and their products) on the shared import / bulk edit framework
(customer360.record_types, record_forms, api_write, data_ops)."""
import json
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from accounts.models import Role
from assets.models import Asset
from customer360 import data_ops, record_types
from customer360.models import (AccessControlSystem, AccessDoor, BackupPlan, Camera, CustomerGovernance,
                                CustomerProfile, DeletedRecord, ImportBatch, PendingChange, RecordChange,
                                SecurityControl, StandardEntry, TechnologyCategory, TechnologyStandard,
                                VideoSurveillanceSystem)
from psa.tests._base import TEST_MIDDLEWARE
from vault.models import Password

from .test_data_ops import key_client
from .test_governance import EDIT, C360GovBase, make_tech, web

BACKUP_EDIT = dict(EDIT, manage_backup_integrations=True)


def _post(client, segment, body, pk=None, method='post', extra=''):
    url = f'/api/customer360/{segment}/' + (f'{pk}/' if pk else '') + extra
    return getattr(client, method)(url, data=json.dumps(body), content_type='application/json')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360SectionWriteTests(C360GovBase):
    """Security, backup & DR, physical security and profile writes."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.backup_tech = make_tech('c360sw-backup', cls.org, BACKUP_EDIT)
        cls.no_security = make_tech('c360sw-nosec', cls.org, dict(EDIT, security_alerts_view=False))

    def test_security_control_create_validate_update_and_history(self):
        api = key_client(self.tech, self.org)
        body = {'organization': self.org.pk, 'area': 'mfa', 'requirement': 'Required',
                'configured_state': 'configured'}
        r = _post(api, 'security-controls', body)
        self.assertEqual(r.status_code, 400)          # the page's rule: say where the configured state comes from
        self.assertIn('configured_source', r.json())
        r = _post(api, 'security-controls', {**body, 'configured_source': 'msp_configured'})
        self.assertEqual(r.status_code, 201, r.content)
        ctl = SecurityControl.objects.get(pk=r.json()['id'])
        self.assertEqual((ctl.organization, ctl.area, ctl.requirement), (self.org, 'mfa', 'required'))
        self.assertEqual(ctl.configured_by, self.tech)
        self.assertIsNotNone(ctl.configured_at)
        # One control per area.
        r = _post(api, 'security-controls', {'organization': self.org.pk, 'area': 'mfa'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('area', r.json())
        # Verified compliance is not writable here (it needs evidence on its own page).
        r = _post(api, 'security-controls', {'verification_result': 'compliant'}, pk=ctl.pk, method='patch')
        self.assertEqual(r.status_code, 400)
        r = _post(api, 'security-controls', {'notes': 'Reviewed'}, pk=ctl.pk, method='patch')
        self.assertEqual(r.status_code, 200, r.content)
        change = RecordChange.objects.filter(record_key='customer360.securitycontrol', record_id=ctl.pk,
                                             action='update').latest('pk')
        self.assertEqual((change.source, change.user), ('api', self.tech))
        self.assertEqual(change.changes['notes'], ['', 'Reviewed'])

    def test_security_needs_the_security_read_flag(self):
        r = _post(key_client(self.no_security, self.org), 'security-controls',
                  {'organization': self.org.pk, 'area': 'edr_av'})
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(SecurityControl.objects.filter(area='edr_av').exists())

    def test_security_field_protection_applies(self):
        CustomerGovernance.objects.create(organization=self.org, protect_security=True,
                                          security_perm='org_manage_settings')
        r = _post(key_client(self.tech, self.org), 'security-controls', {'organization': self.org.pk,
                                                                         'area': 'firewall'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(SecurityControl.objects.filter(organization=self.org).exists())
        r = _post(key_client(self.manager, self.org), 'security-controls', {'organization': self.org.pk,
                                                                            'area': 'firewall'})
        self.assertEqual(r.status_code, 201, r.content)

    def test_backup_plans_use_the_backup_flags(self):
        body = {'organization': self.org.pk, 'name': 'Nightly', 'expected_frequency_hours': 26,
                'offsite': True, 'provider_name': 'Example Backup'}
        r = _post(key_client(self.tech, self.org), 'backup-plans', body)   # no manage_backup_integrations
        self.assertEqual(r.status_code, 403)
        asset = Asset.objects.create(organization=self.org, name='SRV1')
        foreign = Asset.objects.create(organization=self.other, name='GLOBEX-SRV')
        api = key_client(self.backup_tech, self.org)
        r = _post(api, 'backup-plans', {**body, 'protected_assets': [foreign.pk]})
        self.assertEqual(r.status_code, 400)             # another customer's asset is not a choice
        self.assertIn('protected_assets', r.json())
        r = _post(api, 'backup-plans', {**body, 'protected_assets': ['SRV1'], 'expected_frequency_hours': 0})
        self.assertEqual(r.status_code, 400)
        r = _post(api, 'backup-plans', {**body, 'protected_assets': ['SRV1']})
        self.assertEqual(r.status_code, 201, r.content)
        plan = BackupPlan.objects.get(pk=r.json()['id'])
        self.assertEqual(list(plan.protected_assets.all()), [asset])
        self.assertTrue(plan.offsite)
        r = _post(api, 'dr-plans', {'organization': self.org.pk, 'name': 'DR', 'dr_location': 'Azure East'})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(api.delete(f'/api/customer360/backup-plans/{plan.pk}/').status_code, 204)
        self.assertTrue(DeletedRecord.objects.filter(record_key='customer360.backupplan', record_id=plan.pk,
                                                     source='api').exists())

    def test_physical_security_records_and_customer_scoping(self):
        api = key_client(self.tech, self.org)
        r = _post(api, 'access-control-systems', {'organization': self.org.pk, 'name': 'Badges',
                                                  'uses_cards': True})
        self.assertEqual(r.status_code, 201, r.content)
        system = AccessControlSystem.objects.get(pk=r.json()['id'])
        r = _post(api, 'access-doors', {'organization': self.org.pk, 'system': 'Badges', 'name': 'Front door'})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(AccessDoor.objects.get(pk=r.json()['id']).system, system)
        other_video = VideoSurveillanceSystem.objects.create(organization=self.other, name='Globex NVR')
        r = _post(api, 'cameras', {'organization': self.org.pk, 'system': other_video.pk, 'name': 'Lobby'})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Camera.objects.filter(name='Lobby').exists())
        pw = Password.objects.create(organization=self.org, title='Panel admin', username='admin')
        r = _post(api, 'access-control-systems', {'admin_credential': pw.pk}, pk=system.pk, method='patch')
        self.assertEqual(r.status_code, 400)
        self.assertIn('admin_credential', r.json())
        r = _post(api, 'alarm-systems', {'organization': self.org.pk, 'name': 'Alarm', 'passcode': pw.pk})
        self.assertEqual(r.status_code, 400)
        # Another customer's record answers 404 and stays as it was.
        r = _post(api, 'video-systems', {'name': 'Mine now'}, pk=other_video.pk, method='patch')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(api.delete(f'/api/customer360/video-systems/{other_video.pk}/').status_code, 404)
        other_video.refresh_from_db()
        self.assertEqual(other_video.name, 'Globex NVR')
        # Read-only key levels and customer users never write.
        self.assertEqual(_post(key_client(self.tech, self.org, role=Role.READONLY), 'access-control-systems',
                               {'organization': self.org.pk, 'name': 'RO'}).status_code, 403)
        self.assertEqual(_post(key_client(self.viewer, self.org), 'access-control-systems',
                               {'organization': self.org.pk, 'name': 'Viewer'}).status_code, 403)
        self.assertEqual(_post(key_client(self.customer, self.org), 'access-control-systems',
                               {'organization': self.org.pk, 'name': 'Cust'}).status_code, 403)

    def test_profile_one_per_customer(self):
        api = key_client(self.tech, self.org)
        r = _post(api, 'profiles', {'organization': self.org.pk, 'industry': 'Logistics',
                                    'business_type': 'LLC', 'employee_count': 40})
        self.assertEqual(r.status_code, 201, r.content)
        profile = CustomerProfile.objects.get(organization=self.org)
        self.assertEqual((profile.business_type, profile.updated_by), ('llc', self.tech))
        r = _post(api, 'profiles', {'organization': self.org.pk, 'industry': 'Other'})
        self.assertEqual(r.status_code, 400)
        r = _post(api, 'profiles', {'industry': 'Freight'}, pk=profile.pk, method='patch')
        self.assertEqual(r.status_code, 200, r.content)
        profile.refresh_from_db()
        self.assertEqual((profile.industry, profile.employee_count), ('Freight', 40))

    def test_verified_critical_record_goes_through_approval(self):
        from customer360.verification import verify
        profile = CustomerProfile.objects.create(organization=self.org, industry='Retail')
        CustomerGovernance.objects.create(organization=self.org, require_change_approval=True)
        verify(profile, self.manager)
        r = _post(key_client(self.tech, self.org), 'profiles',
                  {'industry': 'Wholesale', 'change_reason': 'Customer changed business'}, pk=profile.pk,
                  method='patch')
        self.assertEqual(r.status_code, 202, r.content)
        body = r.json()
        self.assertEqual(body['status'], 'pending_approval')
        self.assertEqual(body['fields'], ['industry'])
        profile.refresh_from_db()
        self.assertEqual(profile.industry, 'Retail')            # not applied around the approval
        pending = PendingChange.objects.get(pk=body['change_request'])
        self.assertEqual(pending.changes['industry'], ['Retail', 'Wholesale'])
        self.assertEqual(pending.reason, 'Customer changed business')
        self.assertEqual(pending.approval.object_type, 'customer360.PendingChange')
        # Deleting a verified critical record cannot be requested: refused.
        self.assertEqual(key_client(self.tech, self.org).delete(f'/api/customer360/profiles/{profile.pk}/')
                         .status_code, 403)
        self.assertTrue(CustomerProfile.objects.filter(pk=profile.pk).exists())
        # The approver applies it directly.
        r = _post(key_client(self.manager, self.org), 'profiles', {'industry': 'Wholesale'}, pk=profile.pk,
                  method='patch')
        self.assertEqual(r.status_code, 200, r.content)
        profile.refresh_from_db()
        self.assertEqual(profile.industry, 'Wholesale')

    @override_settings(WEBHOOK_DELIVERY_ASYNC=False)
    def test_webhook_event_for_an_api_write(self):
        from core.models import SystemSetting, Webhook
        s = SystemSetting.get_settings()
        s.webhooks_enabled = True
        s.save()
        Webhook.objects.create(organization=self.org, name='c360', url='https://hooks.example.test/x',
                               events=['customer360.record.created'])
        with mock.patch('core.webhook_sender.deliver_webhook') as deliver:
            with self.captureOnCommitCallbacks(execute=True):
                r = _post(key_client(self.tech, self.org), 'access-control-systems',
                          {'organization': self.org.pk, 'name': 'Hooked badges'})
        self.assertEqual(r.status_code, 201, r.content)
        events = [c.args[1] for c in deliver.call_args_list]
        self.assertEqual(events, ['customer360.record.created'])
        payload = deliver.call_args_list[0].args[2]
        self.assertEqual((payload['record_type'], payload['source']), ('customer360.accesscontrolsystem', 'api'))

    def test_new_types_are_offered_for_import_and_bulk_edit(self):
        segments = {rt.segment for rt in record_types.writable()}
        self.assertLessEqual({'profiles', 'security-controls', 'backup-plans', 'dr-plans', 'access-control-systems',
                              'access-doors', 'video-systems', 'cameras', 'alarm-systems', 'standards',
                              'standard-entries'}, segments)
        page = web(self.backup_tech, self.org).get(reverse('customer360:import_start', args=[self.org.pk]))
        self.assertContains(page, 'Backup plans')
        self.assertContains(page, 'Technology standards')
        page = web(self.tech, self.org).get(reverse('customer360:import_start', args=[self.org.pk]))
        self.assertNotContains(page, 'Backup plans')       # no backup edit flag
        r = web(self.tech, self.org).get(reverse('customer360:bulk_edit', args=[self.org.pk, 'backup-plans']))
        self.assertEqual(r.status_code, 403)
        r = web(self.backup_tech, self.org).get(reverse('customer360:bulk_edit', args=[self.org.pk,
                                                                                      'backup-plans']))
        self.assertEqual(r.status_code, 200)


STANDARDS_CSV = (b'Category,Minimum specifications,Warranty (years),Approval requirement\n'
                 b'C360T Laptops,16 GB RAM,3,Manager approval for exceptions\n'
                 b'c360t-firewalls,,5,\n'
                 b'No such category,,,\n'
                 b'C360T Laptops,,,\n')

ENTRIES_CSV = (b'category,kind,manufacturer_name,product_name,reason\n'
               b'C360T Laptops,Preferred,Lenovo,T14,\n'
               b'C360T Laptops,Prohibited,Acer,,\n'
               b'C360T Laptops,Approved exception,Apple,MacBook Air,\n'
               b'C360T Laptops,Preferred,Dell,Latitude 5440,\n')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360StandardsImportTests(C360GovBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.laptops = TechnologyCategory.objects.create(slug='c360t-laptops', name='C360T Laptops')
        cls.firewalls = TechnologyCategory.objects.create(slug='c360t-firewalls', name='C360T Firewalls')
        cls.default = TechnologyStandard.objects.create(category=cls.laptops, warranty_years=3)
        StandardEntry.objects.create(standard=cls.default, kind='preferred', manufacturer_name='Dell',
                                     product_name='Latitude 5440')

    def upload(self, user, segment, content, org=None):
        org = org or self.org
        return web(user, org).post(reverse('customer360:import_start', args=[org.pk]), {
            'record_type': segment, 'skip_duplicates': '1',
            'file': SimpleUploadedFile('standards.csv', content, content_type='text/csv')})

    def test_standards_import_preview_commit_and_rollback(self):
        TechnologyStandard.objects.create(category=self.firewalls, organization=self.other)   # other customer
        r = self.upload(self.tech, 'standards', STANDARDS_CSV)
        batch = ImportBatch.objects.get(organization=self.org, record_type='standards')
        self.assertRedirects(r, reverse('customer360:import_preview', args=[self.org.pk, batch.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(batch.mapping['Category'], 'category')
        self.assertEqual(batch.mapping['Warranty (years)'], 'warranty_years')
        self.assertEqual([e['status'] for e in batch.results], ['valid', 'valid', 'error', 'duplicate'])
        self.assertFalse(TechnologyStandard.objects.filter(organization=self.org).exists())   # preview only
        web(self.tech, self.org).post(reverse('customer360:import_commit', args=[self.org.pk, batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.STATUS_COMMITTED)
        laptops = TechnologyStandard.objects.get(organization=self.org, category=self.laptops)
        self.assertEqual((laptops.minimum_specifications, laptops.warranty_years, laptops.approval_requirement),
                         ('16 GB RAM', 3, 'manager'))
        # A new customer standard starts with the install default's products, as "Customize" does.
        self.assertEqual([e.product_name for e in laptops.entries.all()], ['Latitude 5440'])
        self.assertEqual(RecordChange.objects.filter(record_key='customer360.technologystandard', action='create',
                                                     source='import').count(), 2)
        # Running it again finds both as duplicates.
        self.upload(self.tech, 'standards', STANDARDS_CSV)
        again = ImportBatch.objects.filter(record_type='standards').latest('pk')
        self.assertEqual([e['status'] for e in again.results], ['duplicate', 'duplicate', 'error', 'duplicate'])
        web(self.tech, self.org).post(reverse('customer360:import_rollback', args=[self.org.pk, batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.STATUS_ROLLED_BACK)
        self.assertFalse(TechnologyStandard.objects.filter(organization=self.org).exists())
        self.assertTrue(TechnologyStandard.objects.filter(organization=self.other).exists())
        self.assertTrue(TechnologyStandard.objects.filter(pk=self.default.pk).exists())
        self.assertEqual(DeletedRecord.objects.filter(record_key='customer360.technologystandard',
                                                      source='import').count(), 2)

    def test_standard_products_import(self):
        self.upload(self.tech, 'standard-entries', ENTRIES_CSV)
        batch = ImportBatch.objects.get(organization=self.org, record_type='standard-entries')
        # The exception has no reason (the page's rule); Dell is already on the default the customer inherits.
        self.assertEqual([e['status'] for e in batch.results], ['valid', 'valid', 'error', 'duplicate'])
        web(self.tech, self.org).post(reverse('customer360:import_commit', args=[self.org.pk, batch.pk]))
        std = TechnologyStandard.objects.get(organization=self.org, category=self.laptops)
        self.assertEqual(sorted((e.kind, e.manufacturer_name) for e in std.entries.all()),
                         [('preferred', 'Dell'), ('preferred', 'Lenovo'), ('prohibited', 'Acer')])
        self.assertEqual(self.default.entries.count(), 1)                 # the install default is untouched
        self.assertEqual(RecordChange.objects.filter(record_key='customer360.standardentry', source='import',
                                                     action='create').count(), 2)
        batch.refresh_from_db()
        data_ops.rollback(batch, record_types.get('standard-entries'), self.tech)
        self.assertEqual(sorted(e.manufacturer_name for e in std.entries.all()), ['Dell'])

    def test_standards_import_permissions_and_boundaries(self):
        self.assertEqual(self.upload(self.viewer, 'standards', STANDARDS_CSV).status_code, 403)
        self.assertEqual(self.upload(self.customer, 'standards', STANDARDS_CSV).status_code, 404)
        r = web(self.tech, self.org).post(reverse('customer360:import_start', args=[self.other.pk]), {
            'record_type': 'standards', 'file': SimpleUploadedFile('s.csv', STANDARDS_CSV, content_type='text/csv')})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(ImportBatch.objects.exists())

    def test_bulk_edit_standards(self):
        std = TechnologyStandard.objects.create(category=self.laptops, organization=self.org)
        foreign = TechnologyStandard.objects.create(category=self.laptops, organization=self.other)
        url = reverse('customer360:bulk_edit', args=[self.org.pk, 'standards'])
        web(self.tech, self.org).post(url, {'ids': [std.pk, foreign.pk], 'op': 'set', 'field': 'warranty_years',
                                            'value': '4'})
        std.refresh_from_db()
        foreign.refresh_from_db()
        self.assertEqual((std.warranty_years, foreign.warranty_years), (4, None))
        self.assertTrue(RecordChange.objects.filter(record_key='customer360.technologystandard', record_id=std.pk,
                                                    source='bulk').exists())

    def test_template_lists_the_category_column(self):
        r = web(self.tech, self.org).get(reverse('customer360:import_template',
                                                 args=[self.org.pk, 'standard-entries']))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content.decode().splitlines()[0].split(',')[0], 'category')


