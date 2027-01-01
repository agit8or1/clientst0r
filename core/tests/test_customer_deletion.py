"""Roadmap 117.75: deleting a customer never removes finalized financial
records or its audit trail.

A customer with sent, paid or void invoices, payments, online payment
attempts, prepaid-hours ledger postings, credits or invoiced charges cannot
be deleted by any path (Delete page, merge, Django admin, admin bulk action,
integration clean-up, `cleanup_imported_orgs`, import rollback, a plain
`.delete()`): it is deactivated instead. Draft invoices and uninvoiced
charges still go with the customer. Audit entries of a deleted customer stay,
unchanged, so the tamper-evident chain still verifies.
"""
from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from audit import chain
from audit.models import AuditLog
from core.customer_deletion import CustomerHasFinancialRecords, finalized_financial_records
from core.models import Organization
from core.tests._r681_fixture import TEST_MIDDLEWARE
from psa.models import Charge, Contract, Invoice, Payment, PrepaidPosting


def _invoice(org, status='sent', **kw):
    return Invoice.objects.create(**dict(dict(
        organization=org, client_org=org, title='Monthly services', status=status,
        invoice_date=date(2026, 11, 1), total=Decimal('100.00')), **kw))


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()


class GuardTests(TestCase):
    """The rule itself and the pre_delete backstop (any `.delete()`)."""

    def setUp(self):
        self.org = Organization.objects.create(name='Keep Books Co', slug='keep-books-co')

    def assert_refused(self, delete):
        with self.assertRaises(CustomerHasFinancialRecords) as ctx, transaction.atomic():
            delete()
        self.assertTrue(Organization.objects.filter(pk=self.org.pk).exists())
        self.assertIn('Deactivate the customer instead', str(ctx.exception.args[0]))
        return ctx.exception

    def test_customer_without_records_is_deleted_with_its_drafts(self):
        draft = _invoice(self.org, status='draft')
        Charge.objects.create(organization=self.org, client_org=self.org, description='Cable',
                              amount=Decimal('5'), charge_date=date(2026, 11, 2))
        self.assertEqual(finalized_financial_records(self.org), [])
        self.org.delete()
        self.assertFalse(Organization.objects.filter(pk=self.org.pk).exists())
        self.assertFalse(Invoice.objects.filter(pk=draft.pk).exists())

    def test_sent_invoice_blocks_delete_and_is_kept(self):
        inv = _invoice(self.org)
        exc = self.assert_refused(self.org.delete)
        self.assertEqual(exc.records, [('sent, paid or void invoices', 1)])
        self.assertTrue(Invoice.objects.filter(pk=inv.pk).exists())

    def test_queryset_delete_is_refused_too(self):
        _invoice(self.org, status='paid')
        self.assert_refused(lambda: Organization.objects.filter(pk=self.org.pk).delete())

    def test_void_invoice_blocks_delete(self):
        _invoice(self.org, status='void')
        self.assert_refused(self.org.delete)

    def test_invoice_as_client_org_blocks_delete(self):
        msp = Organization.objects.create(name='MSP Itself', slug='msp-itself')
        _invoice(msp, client_org=self.org)
        self.assert_refused(self.org.delete)

    def test_payment_blocks_delete(self):
        inv = _invoice(self.org, status='partial')
        Payment.objects.create(invoice=inv, amount=Decimal('50.00'), paid_on=date(2026, 11, 3), method='ach')
        exc = self.assert_refused(self.org.delete)
        self.assertIn(('payments', 1), exc.records)

    def test_credit_blocks_delete(self):
        Charge.objects.create(organization=self.org, client_org=self.org, description='Goodwill credit',
                              amount=Decimal('25'), charge_date=date(2026, 11, 2), is_credit=True)
        exc = self.assert_refused(self.org.delete)
        self.assertEqual(exc.records, [('credits and invoiced charges', 1)])

    def test_prepaid_ledger_posting_blocks_delete(self):
        contract = Contract.objects.create(
            organization=self.org, client_org=self.org, name='Block hours', contract_type='managed_services',
            status='active', start_date=date(2026, 1, 1), billing_frequency='monthly',
            recurring_amount=Decimal('0'), next_billing_date=date(2026, 12, 1))
        PrepaidPosting.objects.create(
            organization=self.org, client_org=self.org, contract=contract, kind=PrepaidPosting.KIND_CHOICES[0][0],
            hours=Decimal('10'), effective_date=date(2026, 11, 1), idempotency_key='keep-books-1')
        exc = self.assert_refused(self.org.delete)
        self.assertEqual(exc.records, [('prepaid-hours ledger entries', 1)])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DeletePageTests(TestCase):
    """The customer Delete page (accounts:organization_delete)."""

    def setUp(self):
        self.su = User.objects.create_superuser('cd_root', 'cd@x.test', 'pw')
        self.org = Organization.objects.create(name='Delete Page Co', slug='delete-page-co')
        _login(self.client, self.su, self.org)
        self.url = reverse('accounts:organization_delete', kwargs={'org_id': self.org.pk})

    def test_page_explains_and_offers_no_delete_form(self):
        _invoice(self.org)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('id="financialRecordsBlock"', html)
        self.assertIn('1 sent, paid or void invoices', html)
        self.assertNotIn('id="deleteForm"', html)
        self.assertIn(reverse('accounts:organization_edit', kwargs={'org_id': self.org.pk}), html)

    def test_post_is_refused(self):
        inv = _invoice(self.org)
        r = self.client.post(self.url)
        self.assertRedirects(r, reverse('accounts:organization_detail', kwargs={'org_id': self.org.pk}),
                             fetch_redirect_response=False)
        self.assertTrue(Organization.objects.filter(pk=self.org.pk).exists())
        self.assertTrue(Invoice.objects.filter(pk=inv.pk).exists())

    def test_without_records_the_confirmation_stays_and_delete_works(self):
        _invoice(self.org, status='draft')
        html = self.client.get(self.url).content.decode()
        self.assertIn('id="deleteForm"', html)
        self.assertIn('id="confirmDelete"', html)
        self.assertNotIn('id="financialRecordsBlock"', html)
        self.client.post(self.url)
        self.assertFalse(Organization.objects.filter(pk=self.org.pk).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MergeTests(TestCase):
    """Customer merge deletes each source customer."""

    def setUp(self):
        self.su = User.objects.create_superuser('cd_merge', 'cm@x.test', 'pw')
        self.target = Organization.objects.create(name='Merge Target', slug='merge-target')
        self.source = Organization.objects.create(name='Merge Source', slug='merge-source')
        _login(self.client, self.su, self.target)
        self.url = reverse('accounts:organization_merge')

    def post(self):
        return self.client.post(self.url, {'source_orgs': [str(self.source.pk)], 'target_org': str(self.target.pk)})

    def test_source_with_finalized_invoice_is_not_merged(self):
        inv = _invoice(self.source)
        self.post()
        self.assertTrue(Organization.objects.filter(pk=self.source.pk).exists())
        inv.refresh_from_db()
        self.assertEqual(inv.client_org_id, self.source.pk)

    def test_source_without_records_is_merged(self):
        self.post()
        self.assertFalse(Organization.objects.filter(pk=self.source.pk).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AdminTests(TestCase):
    """Django admin: the delete page and the bulk delete action."""

    def setUp(self):
        self.su = User.objects.create_superuser('cd_admin', 'ca@x.test', 'pw')
        self.org = Organization.objects.create(name='Admin Books Co', slug='admin-books-co')
        _login(self.client, self.su, self.org)

    def test_delete_page_lists_protection_and_post_keeps_customer(self):
        _invoice(self.org)
        url = reverse('admin:core_organization_delete', args=[self.org.pk])
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'has finalized billing records')
        r = self.client.post(url, {'post': 'yes'})
        self.assertIn(r.status_code, (200, 403))
        self.assertTrue(Organization.objects.filter(pk=self.org.pk).exists())

    def test_bulk_delete_action_keeps_customer(self):
        _invoice(self.org)
        r = self.client.post(reverse('admin:core_organization_changelist'), {
            'action': 'delete_selected', '_selected_action': [str(self.org.pk)], 'post': 'yes'})
        self.assertIn(r.status_code, (200, 302))
        self.assertTrue(Organization.objects.filter(pk=self.org.pk).exists())

    def test_admin_delete_without_records_works(self):
        url = reverse('admin:core_organization_delete', args=[self.org.pk])
        self.client.post(url, {'post': 'yes'})
        self.assertFalse(Organization.objects.filter(pk=self.org.pk).exists())


class _ImportedCustomerBase(TestCase):

    def setUp(self):
        from integrations.models import RMMConnection, RMMDevice
        self.msp = Organization.objects.create(name='Cleanup MSP', slug='cleanup-msp')
        self.conn = RMMConnection.objects.create(organization=self.msp, name='Cleanup RMM',
                                                 provider_type='tactical_rmm', base_url='https://rmm.cleanup.test')
        self.imported = Organization.objects.create(name='Imported Site', slug='imported-site')
        RMMDevice.objects.create(organization=self.imported, connection=self.conn, external_id='d-9',
                                 device_name='SITE-01')

    def psa_connection(self):
        from django.contrib.contenttypes.models import ContentType
        from integrations.models import ExternalObjectMap, PSAConnection
        psa = PSAConnection.objects.create(organization=self.msp, provider_type='connectwise', name='Cleanup PSA',
                                           base_url='https://psa.cleanup.test', encrypted_credentials='dummy')
        ExternalObjectMap.objects.create(
            organization=self.imported, connection_type=ContentType.objects.get_for_model(PSAConnection),
            connection_id=psa.pk, external_id='c-1', external_type='company', local_type='organization',
            local_id=self.imported.pk)
        return psa


class IntegrationCleanupTests(_ImportedCustomerBase):
    """`cleanup_imported_orgs`, the one explicit way to remove imported-only
    customers, never removes one with finalized billing records."""

    def test_cleanup_command_force_keeps_customer_with_finalized_invoice(self):
        _invoice(self.imported)
        out = StringIO()
        call_command('cleanup_imported_orgs', '--rmm', '--force', stdout=out)
        self.assertTrue(Organization.objects.filter(pk=self.imported.pk).exists())
        self.assertIn('finalized billing records', out.getvalue())

    def test_cleanup_command_still_removes_imported_only_customer(self):
        self.conn.org_name_prefix = 'Imported'
        self.conn.save()
        call_command('cleanup_imported_orgs', '--rmm', stdout=StringIO())
        self.assertFalse(Organization.objects.filter(pk=self.imported.pk).exists())


class CleanupWithoutOptionsTests(_ImportedCustomerBase):
    """51.168: the command runs without --rmm again, and a customer that holds
    anything of its own stays."""

    def setUp(self):
        super().setUp()
        self.psa = self.psa_connection()
        self.psa.org_name_prefix = self.conn.org_name_prefix = 'Imported'
        self.psa.save()
        self.conn.save()

    def run_it(self, *args):
        out = StringIO()
        call_command('cleanup_imported_orgs', *args, stdout=out)
        return Organization.objects.filter(pk=self.imported.pk).exists(), out.getvalue()

    def test_dry_run_deletes_nothing(self):
        kept, out = self.run_it('--dry-run')
        self.assertTrue(kept)
        self.assertIn('WOULD DELETE', out)

    def test_an_imported_only_customer_is_removed(self):
        for args in ((), ('--psa',)):
            with self.subTest(args=args), transaction.atomic():
                self.assertFalse(self.run_it(*args)[0])
                transaction.set_rollback(True)

    def test_a_customer_with_its_own_records_stays(self):
        from assets.models import Contact
        from psa.tests._base import _setup_seed
        _setup_seed()
        makers = {
            'contacts': lambda: Contact.objects.create(organization=self.imported, first_name='A', last_name='B'),
            'contracts': lambda: Contract.objects.create(
                organization=self.msp, client_org=self.imported, name='Care', start_date=date(2026, 1, 1)),
            'draft invoices': lambda: _invoice(self.imported, status='draft'),
        }
        for what, make in makers.items():
            for args in ((), ('--psa',), ('--rmm',)):
                with self.subTest(what=what, args=args), transaction.atomic():
                    make()
                    kept, out = self.run_it(*args)
                    self.assertTrue(kept)
                    self.assertIn('has data of its own', out)
                    transaction.set_rollback(True)

    def test_a_customer_that_was_only_linked_stays(self):
        self.imported.name = 'Our Own Customer'
        self.imported.save()
        kept, out = self.run_it()
        self.assertTrue(kept)
        self.assertIn('may be manually created', out)

    def test_finalized_records_and_other_links_stay(self):
        _invoice(self.imported)
        self.assertTrue(self.run_it('--force')[0])

    def test_psa_option_ignores_customers_linked_to_an_rmm_only(self):
        from django.contrib.contenttypes.models import ContentType
        from integrations.models import ExternalObjectMap, RMMConnection
        ExternalObjectMap.objects.update(connection_type=ContentType.objects.get_for_model(RMMConnection),
                                         connection_id=self.conn.pk)
        self.assertTrue(self.run_it('--psa', '--force')[0])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class IntegrationRemovalKeepsCustomersTests(_ImportedCustomerBase):
    """Roadmap 117.77: removing an RMM or PSA connection never deletes a
    customer, not even one it imported that holds nothing else."""

    def setUp(self):
        super().setUp()
        from psa.tests._base import _enable_psa_global, _setup_seed
        _setup_seed()
        _enable_psa_global()
        self.su = User.objects.create_superuser('cd_integ', 'ci@x.test', 'pw')
        _login(self.client, self.su, self.msp)

    def test_rmm_connection_delete_keeps_imported_only_customer(self):
        self.assertEqual([o.pk for o in self.conn.imported_organizations()], [self.imported.pk])
        self.conn.delete()
        self.assertTrue(Organization.objects.filter(pk=self.imported.pk).exists())

    def test_rmm_connection_delete_keeps_customer_with_finalized_invoice(self):
        inv = _invoice(self.imported)
        self.conn.delete()
        self.assertTrue(Organization.objects.filter(pk=self.imported.pk).exists())
        self.assertTrue(Invoice.objects.filter(pk=inv.pk).exists())

    def test_psa_connection_delete_keeps_customer_and_unlinks_mappings(self):
        from integrations.models import ExternalObjectMap
        psa = self.psa_connection()
        psa_pk = psa.pk
        psa.delete()
        self.assertTrue(Organization.objects.filter(pk=self.imported.pk).exists())
        self.assertFalse(ExternalObjectMap.objects.filter(connection_id=psa_pk, external_id='c-1').exists())

    def test_rmm_delete_page_says_customers_are_kept_and_post_keeps_them(self):
        url = reverse('integrations:rmm_delete', args=[self.conn.pk])
        html = self.client.get(url).content.decode()
        self.assertIn('data-customers-kept', html)
        self.assertIn('Customers are never removed', html)
        self.assertNotIn('are removed too', html)
        self.client.post(url)
        from integrations.models import RMMConnection
        self.assertFalse(RMMConnection.objects.filter(pk=self.conn.pk).exists())
        self.assertTrue(Organization.objects.filter(pk=self.imported.pk).exists())

    def test_psa_delete_page_says_customers_are_kept_and_post_keeps_them(self):
        from integrations.models import PSAConnection
        psa = self.psa_connection()
        url = reverse('integrations:integration_delete', args=[psa.pk])
        html = self.client.get(url).content.decode()
        self.assertIn('data-customers-kept', html)
        self.client.post(url)
        self.assertFalse(PSAConnection.objects.filter(pk=psa.pk).exists())
        self.assertTrue(Organization.objects.filter(pk=self.imported.pk).exists())


class AuditTrailTests(TestCase):
    """The audit entries of a deleted customer stay and still verify."""

    def test_entries_kept_unchanged_and_chain_verifies(self):
        org = Organization.objects.create(name='Gone Co', slug='gone-co')
        rows = [AuditLog.objects.create(action='update', username='u', organization=org, description=f'e{i}')
                for i in range(3)]
        chain.seal()
        org_id = org.pk
        org.delete()
        kept = AuditLog.objects.filter(pk__in=[r.pk for r in rows])
        self.assertEqual(kept.count(), 3)
        self.assertEqual(set(kept.values_list('organization_id', flat=True)), {org_id})
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)
        # A dangling customer reads as "no customer", never an error.
        self.assertIsNone(AuditLog.objects.select_related('organization').get(pk=rows[0].pk).organization)

    def test_hard_deleted_user_entries_kept_unchanged_and_chain_verifies(self):
        user = User.objects.create_user('gone_user', 'g@x.test', 'pw')
        rows = [AuditLog.objects.create(action='update', user=user, description=f'u{i}') for i in range(3)]
        self.assertEqual(rows[0].username, 'gone_user')
        chain.seal()
        user_id = user.pk
        user.delete()
        kept = AuditLog.objects.filter(pk__in=[r.pk for r in rows])
        self.assertEqual(kept.count(), 3)
        self.assertEqual(set(kept.values_list('user_id', flat=True)), {user_id})
        self.assertEqual(set(kept.values_list('username', flat=True)), {'gone_user'})
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)
        self.assertIsNone(AuditLog.objects.select_related('user').get(pk=rows[0].pk).user)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AuditTrailPagesTests(TestCase):
    """Audit pages and the admin show entries whose user or customer was
    deleted, without an error."""

    def setUp(self):
        self.su = User.objects.create_superuser('cd_audit', 'au@x.test', 'pw')
        self.org = Organization.objects.create(name='Audit Page Co', slug='audit-page-co')
        gone = User.objects.create_user('gone_tech', 'gt@x.test', 'pw')
        self.row = AuditLog.objects.create(action='update', user=gone, organization=self.org, description='kept')
        gone.delete()
        _login(self.client, self.su, self.org)

    def test_detail_list_and_admin_render(self):
        r = self.client.get(reverse('audit:audit_log_detail', args=[self.row.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'gone_tech')
        r = self.client.get(reverse('audit:audit_log_list'))
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse('admin:audit_auditlog_change', args=[self.row.pk]))
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse('admin:audit_auditlog_changelist'))
        self.assertEqual(r.status_code, 200)

    def test_entries_of_deleted_customer_render_in_admin(self):
        gone_org = Organization.objects.create(name='Gone Org', slug='gone-org')
        row = AuditLog.objects.create(action='update', username='x', organization=gone_org, description='kept')
        gone_org.delete()
        r = self.client.get(reverse('admin:audit_auditlog_change', args=[row.pk]))
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse('admin:audit_auditlog_changelist'))
        self.assertEqual(r.status_code, 200)


try:
    from imports.tests_importers import _ImporterTestBase
except ImportError:  # pragma: no cover - imports app absent
    _ImporterTestBase = None

if _ImporterTestBase is not None:
    class ImportRollbackTests(_ImporterTestBase):
        """Rolling back an import keeps a customer it created that now holds
        finalized billing records."""

        def test_created_customer_with_finalized_invoice_is_kept(self):
            job = self.run_job(self.make_job())
            globex = Organization.objects.get(name='Globex Logistics')
            inv = _invoice(globex)
            stats = job.rollback(self.user)
            self.assertTrue(Organization.objects.filter(pk=globex.pk).exists())
            self.assertTrue(Invoice.objects.filter(pk=inv.pk).exists())
            self.assertTrue(any('finalized billing records' in k for k in stats['kept_organizations']),
                            stats['kept_organizations'])
