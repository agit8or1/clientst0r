"""95.11: generic JSON import through the plan-based importer.

The files are SYNTHETIC examples of the documented format
(docs/importing-json.md). Covers file-level refusal (malformed, oversize,
wrong version, unknown references), per-record validation, duplicate
detection, the dry run writing nothing, apply, rollback, customer isolation
and permission denial.
"""
from __future__ import annotations

import copy
import io
import json
import shutil
import tempfile
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from assets.models import Asset, Contact
from audit.models import AuditLog
from core.models import Organization
from docs.models import Document
from imports.migration.applier import apply_plan
from imports.migration.planner import build_plan, freeze
from imports.migration.report import build_report, errors_csv
from imports.migration.sources import stager_for
from imports.migration.tasks import run_pending
from imports.migration.undo import rollback_plan
from imports.models import ImportJob, MigrationPlan
from imports.services.json_import import JSONImportError, parse
from psa.models import Ticket, TicketComment

User = get_user_model()

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

OK_BACKUP = {'ok': True, 'source': 'snapshot', 'taken_at': None, 'path': '/x',
             'detail': 'verified backup taken 2026-12-20 08:00 (test)'}

EXAMPLE = {
    'format': 'clientst0r-import',
    'version': 1,
    'source': 'legacy helpdesk (synthetic example)',
    'customers': [{'id': 'C1', 'name': 'Bluebird Dental'}, {'id': 'C2', 'name': 'Harbor Freight Lines'}],
    'contacts': [
        {'id': 'P1', 'customer_id': 'C1', 'first_name': 'Jane', 'last_name': 'Doe', 'email': 'jane@bluebird.test',
         'phone': '555-0100', 'title': 'Office Manager'},
        {'id': 'P2', 'customer_id': 'C1', 'name': 'Bob Stone', 'email': 'not-an-address'},
        {'id': 'P3', 'customer_id': 'C2', 'first_name': 'Ana', 'last_name': 'Reyes', 'email': 'ana@harbor.test'},
    ],
    'assets': [
        {'id': 'A1', 'customer_id': 'C1', 'name': 'BB-FRONTDESK', 'asset_type': 'desktop', 'serial_number': 'SN-1',
         'ip_address': '10.1.0.21', 'contact_id': 'P1', 'warranty_vendor': 'not in the format'},
        {'id': 'A2', 'customer_id': 'C1', 'name': '', 'hostname': ''},
    ],
    'tickets': [
        {'id': 'T1', 'customer_id': 'C1', 'reference': 'HD-1001', 'subject': 'Printer offline',
         'description': 'Front desk printer shows offline.', 'status': 'Open', 'priority': 'High',
         'category': 'Hardware', 'created_at': '2026-11-02T09:15:00Z', 'contact_id': 'P1', 'asset_id': 'A1',
         'comments': [
             {'id': '1', 'body': 'Restarted the spooler.', 'internal': True, 'author_name': 'Tess Tech',
              'created_at': '2026-11-02T09:40:00Z'},
             {'id': '2', 'body': 'Working again, thanks!', 'author_email': 'jane@bluebird.test'}]},
        {'id': 'T2', 'customer_id': 'C1', 'subject': 'Bad date', 'created_at': 'yesterday'},
    ],
    'documents': [
        {'id': 'D1', 'customer_id': 'C1', 'title': 'Backup runbook', 'body': '# Backups\n\nNightly at 2am.',
         'format': 'markdown'},
    ],
}


def as_bytes(data=None):
    return json.dumps(EXAMPLE if data is None else data).encode()


class JSONImportBase(TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp(prefix='json-import-media-')
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        call_command('psa_seed_defaults', stdout=io.StringIO())
        self.user = User.objects.create_user('migrator', 'm@example.com', 'pw', is_superuser=True)
        self.org = Organization.objects.create(name='Bluebird Dental', slug='bluebird-dental')
        self.other = Organization.objects.create(name='Harbor Freight Lines', slug='harbor-freight')

    def make_plan(self, data=None, customer='C1', org=None):
        job = ImportJob.objects.create(source_type='json', target_organization=org or self.org,
                                       started_by=self.user, dry_run=True)
        plan = MigrationPlan.objects.create(import_job=job, source_account='legacy-helpdesk',
                                            source_organization_id=customer)
        plan.source_bundle.save('import.json', ContentFile(as_bytes(data)))
        return plan

    def stage(self, plan):
        stager_for(plan).stage()
        build_plan(plan)
        plan.refresh_from_db()
        return plan

    def item(self, plan, source_type, source_id):
        return plan.items.get(source_type=source_type, source_id=source_id)

    def counts(self, org=None):
        org = org or self.org
        return (Contact.objects.filter(organization=org).count(), Asset.objects.filter(organization=org).count(),
                Ticket.objects.filter(organization=org).count(),
                TicketComment.objects.filter(ticket__organization=org).count(),
                Document.objects.filter(organization=org).count())


class JSONFileValidationTests(TestCase):

    def refused(self, content, fragment):
        with self.assertRaises(JSONImportError) as ctx:
            parse(content)
        self.assertIn(fragment, str(ctx.exception))

    def test_example_is_valid(self):
        self.assertEqual(parse(as_bytes())['version'], 1)

    def test_malformed_and_unsafe_files_are_refused(self):
        self.refused(b'{"format": "clientst0r-import", ', 'not valid JSON')
        self.refused(b'\xff\xfe\x00junk', 'not UTF-8')
        self.refused(b'[1, 2, 3]', 'one JSON object')
        self.refused(b'{"format": "clientst0r-import", "version": 1, "customers": [{"id": 1, "x": NaN}]}', 'NaN')
        self.refused(b'[' * 100000 + b']' * 100000, '')  # nesting: refused, never a crash

    def test_oversize_file_is_refused(self):
        with override_settings(IMPORT_JSON_MAX_BYTES=100):
            self.refused(as_bytes(), 'larger than the import limit')

    def test_structure_problems_are_listed(self):
        self.refused(as_bytes(dict(EXAMPLE, version=2)), 'unsupported "version"')
        self.refused(as_bytes(dict(EXAMPLE, format='other')), '"format" must be')
        self.refused(as_bytes(dict(EXAMPLE, customers=[])), 'non-empty list')
        bad = copy.deepcopy(EXAMPLE)
        bad['contacts'].append({'id': 'P1', 'customer_id': 'C1', 'name': 'Again'})
        bad['assets'].append({'id': 'A9', 'customer_id': 'NOPE', 'name': 'x'})
        bad['tickets'][0]['comments'].append({'id': '1', 'body': 'dup'})
        bad['extra'] = []
        with self.assertRaises(JSONImportError) as ctx:
            parse(as_bytes(bad))
        message = str(ctx.exception)
        for fragment in ('contacts: id P1 appears 2 times', "customer_id 'NOPE'", 'comments: id 1 appears 2 times',
                         'unknown top-level key "extra"'):
            self.assertIn(fragment, message)

    def test_record_limit(self):
        with override_settings(IMPORT_JSON_MAX_RECORDS=3):
            self.refused(as_bytes(), 'the limit is 3')


class JSONPlanTests(JSONImportBase):

    def test_dry_run_writes_nothing_and_reports_per_record_errors(self):
        before = (self.counts(), self.counts(self.other))
        plan = self.stage(self.make_plan())
        self.assertEqual((self.counts(), self.counts(self.other)), before)
        self.assertFalse(plan.source_bundle)  # deleted once staged
        # Only the chosen customer's records are staged.
        self.assertFalse(plan.staged.filter(source_id='P3').exists())
        bad_contact = self.item(plan, 'contact', 'P2')
        self.assertEqual(bad_contact.category, 'unavailable')
        self.assertIn('not a valid e-mail address', bad_contact.reason)
        self.assertIn('needs a name or a hostname', self.item(plan, 'asset', 'A2').reason)
        self.assertIn('created_at "yesterday" is not an ISO 8601', self.item(plan, 'ticket', 'T2').reason)
        self.assertIn('warranty_vendor (not part of the import format)', self.item(plan, 'asset', 'A1').skipped_fields)
        self.assertEqual(self.item(plan, 'ticket', 'T1').category, 'create')
        report = build_report(plan)
        errors = errors_csv(report)
        self.assertIn('P2', errors)
        self.assertIn('not a valid e-mail address', errors)

    def test_apply_then_rollback(self):
        plan = self.stage(self.make_plan())
        freeze(plan, self.user)
        counts = apply_plan(plan, self.user)
        self.assertEqual(counts['failed'], 0, counts)
        contact = Contact.objects.get(organization=self.org, email='jane@bluebird.test')
        asset = Asset.objects.get(organization=self.org, name='BB-FRONTDESK')
        self.assertEqual((asset.primary_contact_id, asset.asset_type, asset.serial_number),
                         (contact.pk, 'desktop', 'SN-1'))
        ticket = Ticket.objects.get(organization=self.org)
        self.assertEqual((ticket.subject, ticket.priority.code, ticket.contact_id, ticket.related_asset_id),
                         ('Printer offline', 'P2', contact.pk, asset.pk))
        self.assertEqual(ticket.custom_fields['source_reference'], 'HD-1001')
        self.assertEqual(ticket.created_at.isoformat()[:16], '2026-11-02T09:15')
        self.assertEqual(sorted(TicketComment.objects.filter(ticket=ticket).values_list('is_internal', flat=True)),
                         [False, True])
        doc = Document.objects.get(organization=self.org)
        self.assertEqual((doc.title, doc.content_type), ('Backup runbook', 'markdown'))
        self.assertEqual(self.counts(self.other), (0, 0, 0, 0, 0))

        report = rollback_plan(plan, self.user)
        self.assertTrue(report['complete'], report['kept'])
        self.assertEqual(self.counts(), (0, 0, 0, 0, 0))

    def test_rerun_is_idempotent(self):
        plan = self.stage(self.make_plan())
        freeze(plan, self.user)
        apply_plan(plan, self.user)
        again = self.stage(self.make_plan())
        for st, sid in (('contact', 'P1'), ('asset', 'A1'), ('ticket', 'T1'), ('document', 'D1'),
                        ('ticket_comment', 'T1:1')):
            self.assertEqual(self.item(again, st, sid).category, 'unchanged', (st, sid))

    def test_existing_records_are_duplicates_not_copies(self):
        existing = Contact.objects.create(organization=self.org, first_name='J', last_name='Doe',
                                          email='Jane@Bluebird.test')
        doc = Document.objects.create(organization=self.org, title='Backup runbook', slug='backup-runbook',
                                      body='old')
        Contact.objects.create(organization=self.other, first_name='Jane', email='jane@bluebird.test')
        plan = self.stage(self.make_plan())
        self.assertEqual((self.item(plan, 'contact', 'P1').category, self.item(plan, 'contact', 'P1').target_id),
                         ('duplicate', existing.pk))
        self.assertEqual(self.item(plan, 'document', 'D1').target_id, doc.pk)
        freeze(plan, self.user)
        apply_plan(plan, self.user)
        self.assertEqual(Contact.objects.filter(organization=self.org).count(), 1)
        self.assertEqual(Document.objects.get(pk=doc.pk).body, 'old')  # linked, not overwritten


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class JSONImportViewTests(JSONImportBase):

    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.user)

    def upload(self, content=None, name='export.json'):
        return self.client.post(reverse('imports:json_create'), {
            'source_account': 'Legacy-Helpdesk',
            'file': SimpleUploadedFile(name, as_bytes() if content is None else content,
                                       content_type='application/json')})

    def test_full_flow_with_confirmation_and_audit(self):
        resp = self.upload()
        plan = MigrationPlan.objects.get()
        self.assertRedirects(resp, reverse('imports:json_choose_customer', args=[plan.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(plan.source_account, 'legacy-helpdesk')
        page = self.client.get(reverse('imports:json_choose_customer', args=[plan.pk]))
        self.assertContains(page, 'Bluebird Dental (ID C1)')
        self.client.post(reverse('imports:json_choose_customer', args=[plan.pk]),
                         {'source_customer': 'C1', 'target_organization': self.org.pk})
        self.assertEqual(run_pending(), [(plan.pk, 'done')])
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'planned')
        self.assertEqual(self.counts(), (0, 0, 0, 0, 0))  # the plan is the dry run
        detail = self.client.get(reverse('imports:rehearsal_detail', args=[plan.pk]))
        self.assertContains(detail, reverse('imports:rehearsal_mapping', args=[plan.pk]))
        mapping = self.client.get(reverse('imports:rehearsal_mapping', args=[plan.pk]))
        self.assertContains(mapping, 'Hardware')
        self.client.post(reverse('imports:rehearsal_freeze', args=[plan.pk]))
        with mock.patch('imports.migration.safety.recent_verified_backup', return_value=OK_BACKUP):
            resp = self.client.post(reverse('imports:rehearsal_apply', args=[plan.pk]), {'confirm_text': 'nope'})
            self.assertEqual(resp.status_code, 400)
            self.client.post(reverse('imports:rehearsal_apply', args=[plan.pk]),
                             {'confirm_text': 'APPLY', 'confirm_backup': '1'})
        run_pending()
        self.assertEqual(Ticket.objects.filter(organization=self.org).count(), 1)
        with mock.patch('imports.migration.safety.recent_verified_backup', return_value=OK_BACKUP):
            self.client.post(reverse('imports:rehearsal_rollback', args=[plan.pk]),
                             {'confirm_text': 'ROLL BACK', 'confirm_backup': '1'})
        run_pending()
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'rolled_back')
        self.assertEqual(self.counts(), (0, 0, 0, 0, 0))
        for description in ('JSON import file uploaded', 'Apply confirmed', 'Rollback confirmed'):
            self.assertTrue(AuditLog.objects.filter(object_id=plan.pk, description=description).exists(),
                            description)

    def test_bad_files_are_refused_and_audited(self):
        resp = self.upload(b'{not json')
        self.assertContains(resp, 'not valid JSON')
        with override_settings(IMPORT_JSON_MAX_BYTES=50):
            resp = self.upload()
        self.assertContains(resp, 'larger than the import limit')
        self.assertFalse(MigrationPlan.objects.exists())
        self.assertFalse(ImportJob.objects.exists())
        self.assertEqual(AuditLog.objects.filter(description__startswith='JSON import refused',
                                                 success=False).count(), 2)

    def test_only_customers_the_importer_may_manage(self):
        self.upload()
        plan = MigrationPlan.objects.get()
        plan.import_job.target_organization = self.org  # reachable to the restricted request
        plan.import_job.save()
        with mock.patch('imports.rehearsal_views.accessible_org_ids', return_value={self.org.pk}):
            page = self.client.get(reverse('imports:json_choose_customer', args=[plan.pk]))
            self.assertNotContains(page, 'Harbor Freight Lines</option>')
            resp = self.client.post(reverse('imports:json_choose_customer', args=[plan.pk]),
                                    {'source_customer': 'C1', 'target_organization': self.other.pk})
        self.assertEqual(resp.status_code, 400)
        plan.refresh_from_db()
        self.assertEqual(plan.import_job.target_organization, self.org)
        self.assertEqual(plan.task_state, 'idle')
        self.assertTrue(AuditLog.objects.filter(description='JSON import customer choice refused').exists())
        # A plan of a customer outside the request's reach is not found at all.
        plan.import_job.target_organization = self.other
        plan.import_job.save()
        with mock.patch('imports.rehearsal_views.accessible_org_ids', return_value={self.org.pk}):
            self.assertEqual(self.client.get(reverse('imports:rehearsal_detail', args=[plan.pk])).status_code, 404)

    def test_staff_and_anonymous_are_denied(self):
        from accounts.models import UserProfile
        self.upload()
        plan = MigrationPlan.objects.get()
        staff = User.objects.create_user('tech', 't@example.com', 'pw')
        profile, _ = UserProfile.objects.get_or_create(user=staff)
        profile.user_type = 'staff'
        profile.save()
        for client in (Client(), None):
            if client is None:
                client = Client()
                client.force_login(staff)
            for name, args in (('json_create', []), ('json_choose_customer', [plan.pk])):
                resp = client.get(reverse(f'imports:{name}', args=args))
                self.assertIn(resp.status_code, (302, 403), name)
            resp = client.post(reverse('imports:json_choose_customer', args=[plan.pk]),
                               {'source_customer': 'C1', 'target_organization': self.org.pk})
            self.assertIn(resp.status_code, (302, 403))
            resp = client.post(reverse('imports:json_upload_again', args=[plan.pk]),
                               {'file': SimpleUploadedFile('x.json', as_bytes())})
            self.assertIn(resp.status_code, (302, 403))
        plan.refresh_from_db()
        self.assertEqual(plan.task_state, 'idle')
        self.assertEqual(MigrationPlan.objects.count(), 1)

    def test_upload_again_rebuilds_from_the_new_file(self):
        self.upload()
        plan = MigrationPlan.objects.get()
        self.client.post(reverse('imports:json_choose_customer', args=[plan.pk]),
                         {'source_customer': 'C1', 'target_organization': self.org.pk})
        run_pending()
        changed = copy.deepcopy(EXAMPLE)
        changed['contacts'][0]['title'] = 'Practice Manager'
        self.client.post(reverse('imports:json_upload_again', args=[plan.pk]),
                         {'file': SimpleUploadedFile('v2.json', as_bytes(changed))})
        run_pending()
        plan.refresh_from_db()
        self.assertEqual(self.item(plan, 'contact', 'P1').proposed['title'], 'Practice Manager')
        missing = copy.deepcopy(EXAMPLE)
        missing['customers'] = [{'id': 'C2', 'name': 'Harbor'}]
        for key in ('contacts', 'assets', 'tickets', 'documents'):
            missing[key] = [r for r in missing[key] if r['customer_id'] == 'C2']
        resp = self.client.post(reverse('imports:json_upload_again', args=[plan.pk]),
                                {'file': SimpleUploadedFile('v3.json', as_bytes(missing))}, follow=True)
        self.assertContains(resp, 'Customer C1 is not in this file')
