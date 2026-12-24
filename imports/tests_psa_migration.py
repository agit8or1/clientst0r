"""PSA migration from an ITFlow export bundle (roadmap Phase 95).

The bundle is the synthetic, schema-faithful fixture in imports/psa_fixtures.py
(ITFlow column names, the documented bundle layout). No test talks to a real
ITFlow instance; the real-instance run is recorded as outstanding on the
roadmap.
"""
from __future__ import annotations

import io
import shutil
import tempfile
import zipfile
from decimal import Decimal
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from assets.models import Asset, Contact, Relationship
from audit.models import AuditLog
from core.models import Organization
from docs.models import Document
from imports import psa_fixtures as fx
from imports.migration import planner
from imports.migration.applier import apply_plan
from imports.migration.planner import build_plan, freeze
from imports.migration.psa_bundle import Bundle, BundleError
from imports.migration.report import build_report, errors_csv
from imports.migration.sources import stager_for
from imports.migration.tasks import run_pending
from imports.migration.undo import rollback_plan
from imports.migration.verification import verify
from imports.models import ImportJob, MigrationPlan, SourceMapping
from locations.models import Location
from psa.models import (BillingQueueDecision, Contract, Invoice, Ticket, TicketAttachment, TicketComment,
                        TicketTimeEntry)
from vault.models import Password

User = get_user_model()

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]

OK_BACKUP = {'ok': True, 'source': 'snapshot', 'taken_at': None, 'path': '/x',
             'detail': 'verified backup taken 2026-12-10 08:00 (test)'}
NO_BACKUP = {'ok': False, 'source': '', 'taken_at': None, 'path': '', 'detail': 'No verified backup (test).'}


class PSAMigrationBase(TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp(prefix='psa-migration-media-')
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

    def make_plan(self, org=None, bundle=None, client='1', account='itflow.example.com'):
        job = ImportJob.objects.create(source_type='itflow', target_organization=org or self.org,
                                       started_by=self.user, dry_run=True)
        plan = MigrationPlan.objects.create(import_job=job, source_account=account,
                                            source_organization_id=client)
        plan.source_bundle.save('b.zip', ContentFile(bundle if bundle is not None else fx.build_bundle()))
        return plan

    def stage(self, plan):
        stager_for(plan).stage()
        build_plan(plan)
        plan.refresh_from_db()
        return plan

    def run_full(self, **kw):
        plan = self.stage(self.make_plan(**kw))
        freeze(plan, self.user)
        counts = apply_plan(plan, self.user)
        plan.refresh_from_db()
        return plan, counts

    def item(self, plan, source_type, source_id):
        return plan.items.get(source_type=source_type, source_id=str(source_id))

    def org_counts(self, org=None):
        org = org or self.org
        return {
            'location': Location.objects.filter(organization=org).count(),
            'contact': Contact.objects.filter(organization=org).count(),
            'asset': Asset.objects.filter(organization=org).count(),
            'password': Password.objects.filter(organization=org).count(),
            'document': Document.objects.filter(organization=org).count(),
            'contract': Contract.objects.filter(client_org=org).count(),
            'ticket': Ticket.objects.filter(organization=org).count(),
            'comment': TicketComment.objects.filter(ticket__organization=org).count(),
            'time': TicketTimeEntry.objects.filter(ticket__organization=org).count(),
            'ticket_attachment': TicketAttachment.objects.filter(ticket__organization=org).count(),
            'decision': BillingQueueDecision.objects.filter(client_org=org).count(),
            'invoice': Invoice.history.filter(client_org=org).count(),  # 95.8 imported history
        }


class BundleReaderTests(TestCase):

    def test_all_table_formats_read_the_same(self):
        for fmt in ('json', 'api', 'csv', 'tsv'):
            with Bundle(io.BytesIO(fx.build_bundle(formats={t: fmt for t in fx.ROWS}))) as b:
                self.assertEqual([c[0] for c in b.clients()], ['1', '2'])
                replies = {str(r['ticket_reply_id']): r for r in b.rows('ticket_replies')}
                self.assertEqual(replies['1002']['ticket_reply_time_worked'], '00:10:20')
                self.assertEqual(b.upload('a1b2c3d4.png')[0], 'uploads/tickets/901/a1b2c3d4.png')

    def test_unsafe_paths_and_non_zip_are_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('../evil.json', '[]')
        with self.assertRaises(BundleError):
            Bundle(io.BytesIO(buf.getvalue()))
        with self.assertRaises(BundleError):
            Bundle(io.BytesIO(b'not a zip'))


class DryRunTests(PSAMigrationBase):

    def test_dry_run_writes_nothing_and_reports_what_would_happen(self):
        before = self.org_counts()
        plan = self.stage(self.make_plan())
        self.assertEqual(self.org_counts(), before)
        self.assertEqual(sum(before.values()), 0)
        self.assertFalse(SourceMapping.objects.exists())
        rows = {r['kind']: r for r in planner.summary(plan)['rows']}
        self.assertEqual(rows['ticket']['create'], 2)
        self.assertEqual(rows['ticket_comment']['create'], 4)
        self.assertEqual(rows['time_entry']['create'], 3)
        self.assertEqual(rows['ticket_attachment']['create'], 2)
        self.assertEqual(rows['ticket_attachment']['unavailable'], 1)  # missing from uploads
        self.assertEqual(rows['contact']['unavailable'], 1)            # archived
        self.assertEqual(rows['invoice']['create'], 2)                 # 95.8: read-only history
        self.assertEqual(rows['attachment']['unavailable'], 1)         # client-level file
        # The bundle is deleted once it has been staged (it can hold credentials).
        self.assertFalse(plan.source_bundle)
        # Only this client's rows were staged.
        self.assertFalse(plan.staged.filter(source_id__in=['999', '1999', '201', '401', '601']).exists())

    def test_encrypted_credentials_are_listed_not_imported(self):
        plan = self.stage(self.make_plan(bundle=fx.build_bundle(manifest={'format': 'itflow'})))
        cred = self.item(plan, 'credential', 501)
        self.assertEqual(cred.category, 'unavailable')
        self.assertIn('encrypted', cred.reason)
        self.assertEqual(plan.staged.get(source_type='credential').secret_data, {})

    def test_secrets_never_in_staging_raw_or_plan(self):
        plan = self.stage(self.make_plan())
        for rec in plan.staged.all():
            self.assertNotIn(fx.CRED_SECRET, str(rec.raw))
        for item in plan.items.all():
            self.assertNotIn(fx.CRED_SECRET, str(item.proposed))


class ApplyTests(PSAMigrationBase):

    def test_apply_creates_records_with_relationships(self):
        plan, counts = self.run_full()
        self.assertEqual(counts['failed'], 0)
        c = self.org_counts()
        self.assertEqual((c['location'], c['contact'], c['asset'], c['password'], c['document'], c['contract']),
                         (1, 2, 2, 1, 1, 1))
        self.assertEqual((c['ticket'], c['comment'], c['time'], c['ticket_attachment']), (2, 4, 3, 2))
        # Nothing of the other client reached either customer.
        self.assertEqual(sum(self.org_counts(self.other).values()), 0)
        self.assertFalse(Ticket.objects.filter(subject='Harbor printer').exists())

        t = Ticket.objects.get(organization=self.org, subject='Server fan alarm')
        self.assertEqual(t.custom_fields['source_reference'], 'TCK-1042')
        self.assertEqual(t.contact.email, 'maria@bluebird.example')
        self.assertEqual(t.related_asset.name, 'BB-DC01')
        self.assertEqual(t.site.name, 'Main office')
        self.assertEqual((t.status.slug, t.priority.code), ('closed', 'P2'))
        self.assertEqual(t.created_at.year, 2025)
        self.assertIn('DC01 fan is loud', t.description)
        self.assertNotIn('<b>', t.description)
        open_ticket = Ticket.objects.get(organization=self.org, subject='New hire laptop')
        self.assertEqual(open_ticket.status.slug, 'new')  # unknown source status, not closed -> new

        comments = list(t.comments.order_by('created_at'))
        self.assertEqual([x.is_internal for x in comments], [True, False, False])
        self.assertEqual(comments[0].author_name, 'Alex Tech')
        self.assertEqual(comments[2].author_name, 'Maria Lopez')

        minutes = sorted(t.time_entries.values_list('duration_minutes', flat=True))
        self.assertEqual(minutes, [10, 90])
        # Billable history is excluded from billing so it is never invoiced twice.
        for entry in t.time_entries.all():
            self.assertTrue(BillingQueueDecision.objects.filter(source='time', source_id=str(entry.pk),
                                                                state='excluded').exists())
        self.assertFalse(BillingQueueDecision.objects.filter(
            source_id__in=[str(e.pk) for e in open_ticket.time_entries.all()]).exists())

        # 95.8: invoices are read-only history, invisible to billing.
        self.assertFalse(Invoice.objects.filter(client_org=self.org).exists())
        paid_inv = Invoice.history.get(client_org=self.org, import_source_id='1301')
        self.assertEqual((paid_inv.status, paid_inv.origin, paid_inv.import_source, paid_inv.import_source_number,
                          paid_inv.import_source_status), ('imported', 'imported', 'itflow', 'INV-77', 'Paid'))
        self.assertEqual((paid_inv.total, paid_inv.amount_paid), (Decimal('312.50'), Decimal('312.50')))
        self.assertTrue(paid_inv.invoice_number.startswith('IMP-'))
        self.assertEqual(paid_inv.import_detail['payments'][0]['amount'], '312.50')
        self.assertFalse(Invoice.history.filter(import_source_id='1399').exists())  # the other client's

        contract = Contract.objects.get(client_org=self.org)
        self.assertEqual((contract.status, contract.contract_type), ('draft', 'managed_services'))
        self.assertEqual(contract.hourly_rate, Decimal('125.00'))
        self.assertEqual(contract.billing_frequency, 'none')

        pw = Password.objects.get(organization=self.org)
        self.assertEqual(pw.get_password(), fx.CRED_SECRET)
        dc = Asset.objects.get(organization=self.org, name='BB-DC01')
        self.assertEqual(dc.primary_contact.email, 'maria@bluebird.example')
        self.assertTrue(Relationship.objects.filter(source_type='asset', source_id=dc.pk,
                                                    target_type='location').exists())

    def test_attachments_and_comments_preserved(self):
        self.run_full()
        t = Ticket.objects.get(organization=self.org, subject='Server fan alarm')
        atts = {a.filename: a for a in t.attachments.all()}
        self.assertEqual(set(atts), {'fan-photo.png', 'dell-quote.pdf'})
        with atts['dell-quote.pdf'].file.open('rb') as fh:
            self.assertEqual(fh.read(), fx.PDF)
        self.assertEqual(atts['dell-quote.pdf'].size_bytes, len(fx.PDF))
        self.assertTrue(atts['dell-quote.pdf'].is_internal)  # attached to an internal reply
        self.assertEqual(atts['fan-photo.png'].comment.body, 'Replaced the fan.')
        self.assertTrue(TicketComment.objects.filter(ticket=t, body__contains='Parts ordered').exists())

    def test_rerun_is_idempotent(self):
        self.run_full()
        before = self.org_counts()
        plan2 = self.stage(self.make_plan())
        cats = set(plan2.items.exclude(category='unavailable').values_list('category', flat=True))
        self.assertEqual(cats, {'unchanged'})
        freeze(plan2, self.user)
        counts = apply_plan(plan2, self.user)
        self.assertEqual(counts['failed'], 0)
        self.assertEqual(self.org_counts(), before)

    def test_source_change_updates_quietly(self):
        self.run_full()
        tables = fx.rows()
        tables['tickets'][1]['ticket_subject'] = 'New hire laptop (Tom)'
        plan2 = self.stage(self.make_plan(bundle=fx.build_bundle(tables=tables)))
        item = self.item(plan2, 'ticket', 902)
        self.assertEqual((item.category, item.changed_fields), ('update', ['subject']))
        freeze(plan2, self.user)
        with mock.patch('psa.workflow_engine.fire') as fire:
            apply_plan(plan2, self.user)
        fire.assert_not_called()
        self.assertTrue(Ticket.objects.filter(subject='New hire laptop (Tom)').exists())

    def test_existing_records_are_matched_not_duplicated(self):
        existing = Contact.objects.create(organization=self.org, first_name='Maria', last_name='Lopez',
                                          email='maria@bluebird.example')
        plan = self.stage(self.make_plan())
        item = self.item(plan, 'contact', 101)
        self.assertEqual((item.category, item.action, item.target_id), ('duplicate', 'link', existing.pk))
        freeze(plan, self.user)
        apply_plan(plan, self.user)
        self.assertEqual(Contact.objects.filter(organization=self.org, email='maria@bluebird.example').count(), 1)
        # A ticket can be created as a new record instead of mapping: operator choice.
        plan.refresh_from_db()
        self.assertEqual(Ticket.objects.get(subject='Server fan alarm').contact_id, existing.pk)

    def test_per_record_failure_does_not_abort_the_batch(self):
        from imports.migration.targets import TicketCommentSpec
        real = TicketCommentSpec.save_new

        def flaky(spec, obj, staged, user):
            if staged.source_id == '1003':
                raise RuntimeError('simulated write failure')
            return real(spec, obj, staged, user)
        plan = self.stage(self.make_plan())
        freeze(plan, self.user)
        with mock.patch.object(TicketCommentSpec, 'save_new', flaky):
            counts = apply_plan(plan, self.user)
        self.assertEqual(counts['failed'], 1)
        # 24 records in the export, 3 not importable (archived contact, client file,
        # missing attachment), one failed: the other 20 were written (95.8: with
        # the two invoices as imported history).
        self.assertEqual(counts['applied'], 20)
        self.assertEqual(self.item(plan, 'ticket_reply', 1003).outcome, 'failed')
        self.assertEqual(TicketComment.objects.filter(ticket__organization=self.org).count(), 3)
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'partially_applied')
        report = build_report(plan)
        err = errors_csv(report)
        self.assertIn('1003', err)
        self.assertIn('simulated write failure', err)
        self.assertNotIn(',1001,', err)


class RollbackTests(PSAMigrationBase):

    def test_rollback_removes_only_batch_records(self):
        pre_contact = Contact.objects.create(organization=self.org, first_name='Maria', last_name='Lopez',
                                             email='maria@bluebird.example')
        from psa.models import Queue, TicketPriority, TicketStatus, TicketType
        pre_ticket = Ticket.objects.create(
            organization=self.org, subject='Pre-existing ticket', status=TicketStatus.objects.get(slug='new'),
            priority=TicketPriority.objects.get(code='P3'), ticket_type=TicketType.objects.get(slug='incident'),
            queue=Queue.objects.get(slug='helpdesk'))
        plan, _ = self.run_full()
        self.assertEqual(Ticket.objects.filter(organization=self.org).count(), 3)
        report = rollback_plan(plan, self.user)
        self.assertTrue(report['complete'], report['kept'])
        self.assertTrue(Contact.objects.filter(pk=pre_contact.pk).exists())
        self.assertTrue(Ticket.objects.filter(pk=pre_ticket.pk).exists())
        c = self.org_counts()
        self.assertEqual((c['ticket'], c['comment'], c['time'], c['ticket_attachment'], c['decision'],
                          c['contract'], c['password'], c['contact'], c['invoice']), (1, 0, 0, 0, 0, 0, 0, 1, 0))
        self.assertFalse(SourceMapping.objects.filter(organization=self.org).exists())

    def test_rollback_keeps_records_edited_after_import(self):
        plan, _ = self.run_full()
        t = Ticket.objects.get(subject='New hire laptop')
        Ticket.objects.filter(pk=t.pk).update(subject='Edited by a technician')
        report = rollback_plan(plan, self.user)
        self.assertFalse(report['complete'])
        self.assertTrue(any('edited after the import' in k for k in report['kept']))
        self.assertTrue(Ticket.objects.filter(pk=t.pk).exists())
        self.assertFalse(Ticket.objects.filter(subject='Server fan alarm').exists())
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'partially_rolled_back')


class ReconciliationTests(PSAMigrationBase):

    def test_reconciliation_numbers_match(self):
        plan, _ = self.run_full()
        report = build_report(plan)
        summary = {r['kind']: r for r in report['summary']}
        self.assertEqual(summary['ticket']['source_records'], 2)
        self.assertEqual(summary['ticket']['reconciled_in_clientst0r'], 2)
        self.assertEqual(summary['time_entry']['applied'], 3)
        totals = {(t['kind'], t['metric']): t for t in report['totals']}
        minutes = totals[('time_entry', 'minutes')]
        self.assertEqual((minutes['source'], minutes['applied'], minutes['in_clientst0r']), (145, 145, 145))
        money = totals[('invoice', 'invoice_amount')]
        self.assertEqual((money['source'], money['unavailable'], money['applied'], money['in_clientst0r']),
                         ('1562.50', 0, '1562.50', '1562.50'))
        paid = totals[('invoice', 'payments_received')]
        self.assertEqual((paid['source'], paid['in_clientst0r']), ('312.50', '312.50'))
        v = verify(plan)
        rows = {r['kind']: r for r in v['rows']}
        self.assertEqual(rows['ticket']['in_clientst0r'], 2)
        self.assertTrue(rows['ticket']['complete'])
        self.assertTrue(any(s['kind'] == 'ticket' and s['records'][0]['url'].startswith('/psa/')
                            for s in v['spot_checks']))
        reasons = {(m['source_type'], m['source_id']): m['reason'] for m in v['not_imported']}
        self.assertIn('archived', reasons[('contact', '103')])
        self.assertIn('not in the export', reasons[('ticket_attachment', '1103')])
        self.assertNotIn(('invoice', '1301'), reasons)  # 95.8: imported as history
        self.assertEqual(rows['invoice']['label'], 'Invoices (imported history)')
        self.assertTrue(rows['invoice']['complete'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WizardViewTests(PSAMigrationBase):

    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.user)

    def upload(self):
        resp = self.client.post(reverse('imports:psa_create'), {
            'source_account': 'itflow.example.com',
            'bundle': SimpleUploadedFile('export.zip', fx.build_bundle(), content_type='application/zip')})
        plan = MigrationPlan.objects.get()
        self.assertRedirects(resp, reverse('imports:psa_choose_client', args=[plan.pk]),
                             fetch_redirect_response=False)
        return plan

    def test_full_wizard_with_confirmation_and_backup_gate(self):
        plan = self.upload()
        page = self.client.get(reverse('imports:psa_choose_client', args=[plan.pk]))
        self.assertContains(page, 'Bluebird Dental (ID 1)')
        self.client.post(reverse('imports:psa_choose_client', args=[plan.pk]),
                         {'source_client': '1', 'target_organization': self.org.pk})
        plan.refresh_from_db()
        self.assertEqual((plan.task_action, plan.task_state), ('stage', 'queued'))
        self.assertEqual(run_pending(), [(plan.pk, 'done')])
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'planned')
        mapping = self.client.get(reverse('imports:rehearsal_mapping', args=[plan.pk]))
        self.assertContains(mapping, 'Waiting for parts')
        self.client.post(reverse('imports:rehearsal_type_override', args=[plan.pk]), {
            'group': 'itflow_ticket_status', 'name': 'Waiting for parts', 'kind': 'waiting-on-vendor',
            'next': 'mapping'})
        run_pending()
        plan.refresh_from_db()
        self.assertEqual(plan.type_overrides['itflow_ticket_status']['Waiting for parts'], 'waiting-on-vendor')
        self.client.post(reverse('imports:rehearsal_freeze', args=[plan.pk]))

        confirm = self.client.get(reverse('imports:rehearsal_apply', args=[plan.pk]))
        self.assertContains(confirm, 'Type <strong>APPLY</strong>')
        # Not confirmed: refused, nothing queued.
        with mock.patch('imports.migration.safety.recent_verified_backup', return_value=OK_BACKUP):
            resp = self.client.post(reverse('imports:rehearsal_apply', args=[plan.pk]), {'confirm_text': 'nope'})
        self.assertEqual(resp.status_code, 400)
        # Confirmed but no verified backup: refused.
        with mock.patch('imports.migration.safety.recent_verified_backup', return_value=NO_BACKUP):
            resp = self.client.post(reverse('imports:rehearsal_apply', args=[plan.pk]),
                                    {'confirm_text': 'APPLY', 'confirm_backup': '1'})
        self.assertEqual(resp.status_code, 400)
        plan.refresh_from_db()
        self.assertEqual(plan.task_action, 'build')
        with mock.patch('imports.migration.safety.recent_verified_backup', return_value=OK_BACKUP):
            self.client.post(reverse('imports:rehearsal_apply', args=[plan.pk]),
                             {'confirm_text': 'apply', 'confirm_backup': '1'})
        plan.refresh_from_db()
        self.assertEqual((plan.task_action, plan.task_state), ('apply', 'queued'))
        run_pending()
        self.assertEqual(Ticket.objects.get(subject='New hire laptop').status.slug, 'waiting-on-vendor')

        verify_page = self.client.get(reverse('imports:rehearsal_verify', args=[plan.pk]))
        self.assertContains(verify_page, 'Verify what came over')
        self.assertContains(verify_page, 'Server fan alarm')
        csv_resp = self.client.get(reverse('imports:rehearsal_verify', args=[plan.pk]) + '?format=csv')
        self.assertIn('archived in the source', csv_resp.content.decode())
        err = self.client.get(reverse('imports:rehearsal_report', args=[plan.pk]) + '?format=errors.csv')
        self.assertEqual(err['Content-Type'], 'text/csv')
        self.assertNotIn(fx.CRED_SECRET, err.content.decode())

        with mock.patch('imports.migration.safety.recent_verified_backup', return_value=OK_BACKUP):
            self.client.post(reverse('imports:rehearsal_rollback', args=[plan.pk]),
                             {'confirm_text': 'ROLL BACK', 'confirm_backup': '1'})
        run_pending()
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'rolled_back')
        for description in ('PSA export bundle uploaded', 'Apply confirmed', 'Rollback confirmed',
                            'Mapping changed'):
            self.assertTrue(AuditLog.objects.filter(object_id=plan.pk, description=description).exists(),
                            description)
        self.assertTrue(AuditLog.objects.filter(object_id=plan.pk, success=False,
                                                description__startswith='Apply refused').exists())

    def test_bad_bundle_is_refused(self):
        resp = self.client.post(reverse('imports:psa_create'), {
            'source_account': 'x', 'bundle': SimpleUploadedFile('x.zip', b'not a zip')})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'not a ZIP file')
        self.assertFalse(MigrationPlan.objects.exists())

    def test_staff_and_customers_cannot_reach_psa_migration(self):
        from accounts.models import UserProfile
        plan = self.make_plan()
        staff = User.objects.create_user('tech', 't@example.com', 'pw')
        profile, _ = UserProfile.objects.get_or_create(user=staff)
        profile.user_type = 'staff'
        profile.save()
        c = Client()
        c.force_login(staff)
        for name, args in (('psa_create', []), ('psa_choose_client', [plan.pk]), ('rehearsal_mapping', [plan.pk]),
                           ('rehearsal_verify', [plan.pk]), ('rehearsal_apply', [plan.pk]),
                           ('rehearsal_rollback', [plan.pk])):
            resp = c.get(reverse(f'imports:{name}', args=args))
            self.assertIn(resp.status_code, (302, 403), name)
            self.assertNotEqual(resp.status_code, 200, name)
        resp = c.post(reverse('imports:psa_create'), {
            'source_account': 'x', 'bundle': SimpleUploadedFile('e.zip', fx.build_bundle())})
        self.assertEqual(MigrationPlan.objects.count(), 1)

    def test_uploaded_bundle_is_never_served(self):
        plan = self.make_plan()
        name = plan.source_bundle.name
        self.assertTrue(name.startswith('imports/staging/bundles/'))
        resp = self.client.get('/media/' + name)
        self.assertIn(resp.status_code, (403, 404))


class TechnicianMatchTests(PSAMigrationBase):
    """95.2: ITFlow technicians are matched to Clientst0r technicians by
    e-mail address: the ticket's assignee and the technician on time entries.
    No single active technician with that address: left unassigned, noted."""

    def _tech(self, username, email):
        from psa.tests._base import _make_msp_tech
        return _make_msp_tech(User.objects.create_user(username, email, 'pw'))

    def test_ticket_and_time_go_to_the_matching_technician(self):
        alex = self._tech('alex', 'Alex@MSP.example')
        plan, counts = self.run_full()
        self.assertEqual(counts['failed'], 0)
        t = Ticket.objects.get(organization=self.org, subject='Server fan alarm')
        self.assertEqual(t.assigned_to, alex)
        self.assertTrue(t.time_entries.exists())
        self.assertIn(alex.pk, set(t.time_entries.values_list('user_id', flat=True)))

    def test_no_match_leaves_unassigned_with_a_note(self):
        plan, counts = self.run_full()
        self.assertEqual(counts['failed'], 0)
        t = Ticket.objects.get(organization=self.org, subject='Server fan alarm')
        self.assertIsNone(t.assigned_to)
        item = self.item(plan, 'ticket', 901)
        self.assertTrue(any('alex@msp.example' in f for f in item.skipped_fields), item.skipped_fields)

    def test_customer_user_or_duplicate_address_is_never_guessed(self):
        User.objects.create_user('alex-portal', 'alex@msp.example', 'pw')  # not MSP staff
        plan, _ = self.run_full()
        self.assertIsNone(Ticket.objects.get(organization=self.org, subject='Server fan alarm').assigned_to)

    def test_two_technicians_with_the_address_is_not_guessed(self):
        self._tech('alex1', 'alex@msp.example')
        self._tech('alex2', 'ALEX@msp.example')
        plan, _ = self.run_full()
        self.assertIsNone(Ticket.objects.get(organization=self.org, subject='Server fan alarm').assigned_to)
