"""116.28: CSV import (stage, preview, commit, rollback), bulk edit and the
write endpoints on /api/customer360/ (customer360.data_ops, api_write)."""
import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from accounts.models import Role
from api.models import APIKey, APIKeyScope
from assets.models import Contact, Vendor
from audit.models import AuditLog
from customer360.models import (ContactRole, CustomerDomain, CustomerVendorAccount, DeletedRecord, ImportBatch,
                                RecordChange)
from psa.tests._base import TEST_MIDDLEWARE
from vault.models import Password

from .test_governance import EDIT, C360GovBase, make_tech, web

DOMAINS_CSV = (b'Name,Registrar,Expires on,Auto renew,Notes\n'
               b'alpha.example.test,Registrar One,2027-05-01,yes,first\n'
               b'beta.example.test,,,no,\n'
               b'not a domain!!,,,,\n'
               b'existing.example.test,,,,\n'
               b'alpha.example.test,,,,\n')


def key_client(user, org, role=Role.OWNER, scope=APIKeyScope.ALL):
    _, raw = APIKey.create_key(organization=org, user=user, name='c360w', role=role, scope=scope)
    return Client(HTTP_AUTHORIZATION=f'Bearer {raw}')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360ImportTests(C360GovBase):

    def upload(self, user, segment, content, org=None):
        org = org or self.org
        return web(user, self.org).post(reverse('customer360:import_start', args=[org.pk]), {
            'record_type': segment, 'skip_duplicates': '1',
            'file': SimpleUploadedFile('data.csv', content, content_type='text/csv')})

    def test_stage_preview_commit_and_rollback(self):
        CustomerDomain.objects.create(organization=self.org, name='existing.example.test')
        r = self.upload(self.tech, 'domains', DOMAINS_CSV)
        batch = ImportBatch.objects.get(organization=self.org)
        self.assertRedirects(r, reverse('customer360:import_preview', args=[self.org.pk, batch.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(batch.mapping['Name'], 'name')
        self.assertEqual(batch.mapping['Expires on'], 'expires_on')
        self.assertEqual([e['status'] for e in batch.results],
                         ['valid', 'valid', 'error', 'duplicate', 'duplicate'])
        self.assertFalse(CustomerDomain.objects.filter(name='alpha.example.test').exists())   # preview only
        page = web(self.tech, self.org).get(reverse('customer360:import_preview', args=[self.org.pk, batch.pk]))
        self.assertContains(page, '2 ready')
        web(self.tech, self.org).post(reverse('customer360:import_commit', args=[self.org.pk, batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.STATUS_COMMITTED)
        alpha = CustomerDomain.objects.get(organization=self.org, name='alpha.example.test')
        self.assertTrue(alpha.auto_renew)
        self.assertEqual(str(alpha.expires_on), '2027-05-01')
        self.assertEqual(len(batch.created_ids), 2)
        self.assertEqual(RecordChange.objects.filter(record_key='customer360.customerdomain', action='create',
                                                     source='import').count(), 2)
        web(self.tech, self.org).post(reverse('customer360:import_rollback', args=[self.org.pk, batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.STATUS_ROLLED_BACK)
        self.assertFalse(CustomerDomain.objects.filter(name='alpha.example.test').exists())
        self.assertTrue(CustomerDomain.objects.filter(name='existing.example.test').exists())
        self.assertEqual(DeletedRecord.objects.filter(record_key='customer360.customerdomain').count(), 2)
        self.assertTrue(AuditLog.objects.filter(object_type='import', organization=self.org).exists())

    def test_contact_roles_by_email_and_label(self):
        contact = Contact.objects.create(organization=self.org, first_name='Pat', last_name='Lee',
                                         email='pat@acme.test')
        Contact.objects.create(organization=self.other, first_name='Out', last_name='Side', email='out@x.test')
        csv_body = b'contact,role\npat@acme.test,Billing\nout@x.test,Billing\n'
        self.upload(self.tech, 'contact-roles', csv_body)
        batch = ImportBatch.objects.get(organization=self.org)
        self.assertEqual([e['status'] for e in batch.results], ['valid', 'error'])
        web(self.tech, self.org).post(reverse('customer360:import_commit', args=[self.org.pk, batch.pk]))
        self.assertEqual(list(ContactRole.objects.filter(organization=self.org).values_list('contact_id', 'role')),
                         [(contact.pk, ContactRole.BILLING)])

    def test_vault_fields_are_never_importable(self):
        from customer360 import record_types
        rt = record_types.get('vendor-accounts')
        form = record_types.form_for(rt, self.org, self.tech)
        self.assertNotIn('credential', record_types.importable_fields(form))

    def test_permissions_and_customer_boundaries(self):
        url = reverse('customer360:import_start', args=[self.org.pk])
        self.assertEqual(web(self.viewer, self.org).get(url).status_code, 403)
        self.assertEqual(web(self.customer, self.org).get(url).status_code, 404)
        self.assertEqual(web(self.tech, self.org).get(reverse('customer360:import_start',
                                                              args=[self.other.pk])).status_code, 404)
        no_monitoring_edit = make_tech('c360imp-nomon', self.org, dict(EDIT, monitoring_edit=False))
        self.assertEqual(self.upload(no_monitoring_edit, 'domains', DOMAINS_CSV).status_code, 403)
        self.assertFalse(ImportBatch.objects.exists())
        self.upload(self.tech, 'domains', DOMAINS_CSV)
        batch = ImportBatch.objects.get()
        other_tech = make_tech('c360imp-other', self.other, EDIT)
        self.assertEqual(web(other_tech, self.other).get(
            reverse('customer360:import_preview', args=[self.org.pk, batch.pk])).status_code, 404)

    def test_template_download(self):
        r = web(self.tech, self.org).get(reverse('customer360:import_template', args=[self.org.pk, 'domains']))
        self.assertEqual(r.status_code, 200)
        self.assertIn('name', r.content.decode().splitlines()[0].split(','))
        self.assertNotIn('credential', r.content.decode())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360BulkEditTests(C360GovBase):

    def test_set_field_archive_and_delete(self):
        a = CustomerDomain.objects.create(organization=self.org, name='a.example.test')
        b = CustomerDomain.objects.create(organization=self.org, name='b.example.test')
        foreign = CustomerDomain.objects.create(organization=self.other, name='f.example.test')
        url = reverse('customer360:bulk_edit', args=[self.org.pk, 'domains'])
        self.assertContains(web(self.tech, self.org).get(url), 'a.example.test')
        web(self.tech, self.org).post(url, {'ids': [a.pk, b.pk, foreign.pk], 'op': 'set', 'field': 'auto_renew',
                                            'value': 'yes'})
        a.refresh_from_db()
        foreign.refresh_from_db()
        self.assertTrue(a.auto_renew)
        self.assertFalse(foreign.auto_renew)
        self.assertEqual(RecordChange.objects.filter(source='bulk', record_id=a.pk).count(), 1)
        web(self.tech, self.org).post(url, {'ids': [a.pk], 'op': 'archive'})
        a.refresh_from_db()
        self.assertTrue(a.is_archived)
        web(self.tech, self.org).post(url, {'ids': [b.pk], 'op': 'delete'})
        self.assertFalse(CustomerDomain.objects.filter(pk=b.pk).exists())
        self.assertTrue(DeletedRecord.objects.filter(record_id=b.pk, source='bulk').exists())
        self.assertTrue(AuditLog.objects.filter(object_type='bulk_edit', organization=self.org).exists())

    def test_only_simple_fields_and_permissions(self):
        url = reverse('customer360:bulk_edit', args=[self.org.pk, 'domains'])
        d = CustomerDomain.objects.create(organization=self.org, name='c.example.test')
        web(self.tech, self.org).post(url, {'ids': [d.pk], 'op': 'set', 'field': 'credential', 'value': '1'})
        self.assertIsNone(CustomerDomain.objects.get(pk=d.pk).credential_id)
        self.assertEqual(web(self.viewer, self.org).post(url, {'ids': [d.pk], 'op': 'delete'}).status_code, 403)
        self.assertEqual(web(self.customer, self.org).get(url).status_code, 404)
        self.assertTrue(CustomerDomain.objects.filter(pk=d.pk).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360APIWriteTests(C360GovBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.vendor = Vendor.objects.get_or_create(name='C360 Write Vendor', slug='c360-write-vendor')[0]

    def url(self, segment, pk=None, extra=''):
        return f'/api/customer360/{segment}/' + (f'{pk}/' if pk else '') + extra

    def post(self, client, segment, body, pk=None, method='post', extra=''):
        return getattr(client, method)(self.url(segment, pk, extra), data=json.dumps(body),
                                       content_type='application/json')

    def test_create_update_archive_delete(self):
        api = key_client(self.tech, self.org)
        r = self.post(api, 'domains', {'organization': self.org.pk, 'name': 'api.example.test',
                                       'registrar': 'Reg', 'auto_renew': True})
        self.assertEqual(r.status_code, 201, r.content)
        pk = r.json()['id']
        dom = CustomerDomain.objects.get(pk=pk)
        self.assertEqual(dom.organization, self.org)
        self.assertTrue(dom.auto_renew)
        r = self.post(api, 'domains', {'registrar': 'Other registrar'}, pk=pk, method='patch')
        self.assertEqual(r.status_code, 200, r.content)
        dom.refresh_from_db()
        self.assertEqual(dom.registrar, 'Other registrar')
        self.assertTrue(dom.auto_renew)    # untouched by a partial update
        change = RecordChange.objects.filter(record_id=pk, action='update').latest('pk')
        self.assertEqual(change.source, 'api')
        self.assertEqual(change.changes['registrar'], ['Reg', 'Other registrar'])
        r = self.post(api, 'domains', {'archived': True}, pk=pk, extra='archive/')
        self.assertEqual(r.status_code, 200, r.content)
        dom.refresh_from_db()
        self.assertTrue(dom.is_archived)
        r = self.post(api, 'domains', {'archived': False}, pk=pk, extra='archive/')
        r = api.delete(self.url('domains', pk))
        self.assertEqual(r.status_code, 204)
        self.assertFalse(CustomerDomain.objects.filter(pk=pk).exists())
        self.assertTrue(DeletedRecord.objects.filter(record_id=pk, source='api').exists())

    def test_validation_uses_the_record_form(self):
        api = key_client(self.tech, self.org)
        r = self.post(api, 'vendor-accounts', {'organization': self.org.pk, 'vendor': self.vendor.pk,
                                               'contract_start': '2027-01-01', 'contract_end': '2026-01-01'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('contract_end', r.json())
        r = self.post(api, 'vendor-accounts', {'organization': self.org.pk, 'vendor': 'C360 Write Vendor',
                                               'account_number': 'A-1'})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(CustomerVendorAccount.objects.get(pk=r.json()['id']).vendor, self.vendor)
        r = self.post(api, 'domains', {'organization': self.org.pk, 'name': 'x.example.test', 'bogus': 1})
        self.assertEqual(r.status_code, 400)

    def test_vault_references_cannot_be_written(self):
        pw = Password.objects.create(organization=self.org, title='Registrar login', username='u')
        api = key_client(self.tech, self.org)
        r = self.post(api, 'domains', {'organization': self.org.pk, 'name': 'v.example.test', 'credential': pw.pk})
        self.assertEqual(r.status_code, 400)
        self.assertIn('credential', r.json())
        self.assertFalse(CustomerDomain.objects.filter(name='v.example.test').exists())

    def test_stricter_than_reads(self):
        body = {'organization': self.org.pk, 'name': 'strict.example.test'}
        # Read-only key level, even for an owner who may edit.
        self.assertEqual(self.post(key_client(self.tech, self.org, role=Role.READONLY), 'domains', body).status_code,
                         403)
        # A user who may read but not edit.
        self.assertEqual(self.post(key_client(self.viewer, self.org), 'domains', body).status_code, 403)
        # Another customer than the user's reach.
        r = self.post(key_client(self.tech, self.org), 'domains', {**body, 'organization': self.other.pk})
        self.assertIn(r.status_code, (403, 404))
        # A single-customer key used for another customer.
        r = self.post(key_client(self.tech, self.org, scope=APIKeyScope.SINGLE), 'domains',
                      {**body, 'organization': self.other.pk})
        self.assertIn(r.status_code, (403, 404))
        # A customer user's key.
        self.assertEqual(self.post(key_client(self.customer, self.org), 'domains', body).status_code, 403)
        self.assertFalse(CustomerDomain.objects.filter(name='strict.example.test').exists())
        # Another customer's record is not addressable.
        foreign = CustomerDomain.objects.create(organization=self.other, name='foreign.example.test')
        r = self.post(key_client(self.tech, self.org), 'domains', {'registrar': 'x'}, pk=foreign.pk, method='patch')
        self.assertIn(r.status_code, (403, 404))
        self.assertEqual(key_client(self.tech, self.org).delete(self.url('domains', foreign.pk)).status_code, 404)
        self.assertTrue(CustomerDomain.objects.filter(pk=foreign.pk).exists())

    def test_read_only_types_stay_read_only(self):
        r = self.post(key_client(self.tech, self.org), 'security-controls', {'organization': self.org.pk})
        self.assertEqual(r.status_code, 405)

