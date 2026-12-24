"""95.9: whole-MSP migration run over the synthetic ConnectWise PSA / Autotask
fixtures (``psa_vendor_fixtures``). No real account, tenant or export."""
from __future__ import annotations

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse

from assets.models import Contact
from core.models import Organization
from imports.migration import run as runs
from imports.migration.transport import SourceUnavailable
from imports.models import MigrationPlan, MigrationRun, MigrationRunCustomer
from imports.psa_vendor_fixtures import at_routes, cw_routes
from imports.tests_psa_vendors import SECRET, SOURCES, TEST_MIDDLEWARE, VendorBase
from imports.tests_rehearsal import FakeTransport
from psa.models import Ticket

User = get_user_model()


class RunBase(VendorBase):

    def make_run(self, system='connectwise', create_missing=False):
        url, key, settings, _ = SOURCES[system]
        return MigrationRun.objects.create(name='Acme MSP move', source_type=system, source_url=url,
                                           source_api_key=key, source_account=f'{system}.test',
                                           settings=dict(settings), created_by=self.user,
                                           create_missing_customers=create_missing)

    def cust(self, run, sid):
        return run.customers.get(source_id=str(sid))

    def mapped_run(self, system='connectwise'):
        """A run with both source customers explicitly mapped and selected, dry run built."""
        run = self.make_run(system)
        runs.discover(run, FakeTransport(SOURCES[system][3]()))
        a = self.cust(run, 501)
        b = self.cust(run, 502)
        runs.map_customer(a, org=self.org)
        runs.map_customer(b, org=self.other)
        return run


class CustomerMatchingTests(RunBase):

    def test_matches_only_by_strong_key_never_by_name(self):
        site = Organization.objects.create(name='Bluebird Dental Inc', slug='bluebird-inc',
                                           website='https://www.bluebird.test/')
        # Same name as source customer 502 (suffix aside), no shared key.
        self.other.delete()
        Organization.objects.create(name='Harbor Freight Lines LLC', slug='harbor-llc')
        run = self.make_run()
        runs.discover(run, FakeTransport(cw_routes()))
        a, b = self.cust(run, 501), self.cust(run, 502)
        self.assertEqual((a.match_basis, a.target_organization_id), ('website', site.pk))
        self.assertEqual((b.match_basis, b.target_organization_id), ('unmatched', None))
        self.assertEqual(b.suggestion.name, 'Harbor Freight Lines LLC')
        with self.assertRaises(runs.RunError):
            runs.select(b)  # a similar name is not a mapping
        self.assertFalse(b.selected)

    def test_ambiguous_website_is_not_a_match(self):
        Organization.objects.create(name='Bluebird One', slug='bb1', website='https://bluebird.test')
        Organization.objects.create(name='Bluebird Two', slug='bb2', website='http://www.bluebird.test/x')
        run = self.make_run()
        runs.discover(run, FakeTransport(cw_routes()))
        a = self.cust(run, 501)
        self.assertEqual((a.match_basis, a.target_organization_id), ('unmatched', None))

    def test_tax_id_match_ignores_punctuation(self):
        org = Organization.objects.create(name='Totally Different Name', slug='tdn', tax_id='123456789')
        run = self.make_run('autotask')
        runs.discover(run, FakeTransport(at_routes()))
        a = self.cust(run, 501)
        self.assertEqual((a.match_basis, a.target_organization_id), ('tax_id', org.pk))

    def test_earlier_import_of_the_same_source_customer_is_a_match(self):
        earlier = self.mapped_run()
        runs.select(self.cust(earlier, 501))
        runs.stage_all(earlier, FakeTransport(cw_routes()))
        runs.freeze_all(earlier, self.user)
        runs.apply_all(earlier, self.user)
        later = self.make_run()
        runs.discover(later, FakeTransport(cw_routes()))
        a = self.cust(later, 501)
        self.assertEqual((a.match_basis, a.target_organization_id), ('prior_import', self.org.pk))
        # A different source account does not count as the same customer.
        other_account = self.make_run()
        other_account.source_account = 'another.account'
        other_account.save()
        runs.discover(other_account, FakeTransport(cw_routes()))
        self.assertEqual(self.cust(other_account, 501).match_basis, 'unmatched')

    def test_explicit_mapping_and_creating_customers_on_request(self):
        run = self.make_run(create_missing=False)
        runs.discover(run, FakeTransport(cw_routes()))
        a = self.cust(run, 501)
        with self.assertRaises(runs.RunError):
            runs.map_customer(a, create=True)  # the run does not allow creating customers
        run.create_missing_customers = True
        run.save()
        a = self.cust(run, 501)
        runs.map_customer(a, create=True)
        runs.map_customer(self.cust(run, 502), org=self.other)
        before = Organization.objects.count()
        runs.stage_all(run, FakeTransport(cw_routes()))
        self.assertEqual(Organization.objects.count(), before + 1)
        a.refresh_from_db()
        self.assertNotEqual(a.plan.organization.pk, self.org.pk)  # a new customer, never the same-named one
        self.assertTrue(a.plan.organization.name.startswith('Bluebird Dental'))

    def test_rediscovery_keeps_operator_choices(self):
        run = self.make_run()
        runs.discover(run, FakeTransport(cw_routes()))
        runs.map_customer(self.cust(run, 502), org=self.other)
        runs.discover(run, FakeTransport(cw_routes()))
        b = self.cust(run, 502)
        self.assertEqual((b.match_basis, b.target_organization_id, b.selected), ('explicit', self.other.pk, True))
        self.assertEqual(run.customers.count(), 2)


class RunFlowTests(RunBase):

    def test_dry_run_report_covers_every_selected_customer_and_writes_nothing(self):
        run = self.mapped_run()
        before = (self.counts(self.org), self.counts(self.other))
        failed = runs.stage_all(run, FakeTransport(cw_routes()))
        self.assertEqual(failed, {'failed': []})
        report = runs.dry_run_report(run)
        self.assertEqual({c['customer'] for c in report['customers']}, {'Bluebird Dental', 'Harbor Freight Lines'})
        self.assertEqual(report['blockers'], [])
        self.assertGreater(report['totals']['create'], 0)
        self.assertEqual((self.counts(self.org), self.counts(self.other)), before)
        self.assertEqual(Ticket.objects.count(), 0)

    def test_unselected_customers_are_left_out(self):
        run = self.mapped_run()
        runs.select(self.cust(run, 502), False)
        runs.stage_all(run, FakeTransport(cw_routes()))
        report = runs.dry_run_report(run)
        self.assertEqual([c['customer'] for c in report['customers']], ['Bluebird Dental'])
        self.assertEqual(report['skipped_unselected'], 1)
        self.assertIsNone(self.cust(run, 502).plan)

    def test_apply_lands_each_customer_in_its_own_customer_and_reconciles(self):
        run = self.mapped_run()
        runs.stage_all(run, FakeTransport(cw_routes()))
        runs.freeze_all(run, self.user)
        self.assertEqual(run.status, 'reviewed')
        self.assertEqual(runs.apply_all(run, self.user), 'applied')
        self.assertEqual(self.counts(self.org), (2, 1, 1, 2, 2, 2, 1))
        self.assertEqual(self.counts(self.other)[1], 1)  # Ana Reyes, only in the Harbor customer
        self.assertFalse(Contact.objects.filter(organization=self.org, email='ana@harbor.test').exists())
        self.assertFalse(Contact.objects.filter(organization=self.other, email='jane@bluebird.test').exists())
        rec = runs.reconciliation(run)
        self.assertEqual([c['status'] for c in rec['customers']], ['applied', 'applied'])
        first = rec['customers'][0]['verification']
        self.assertTrue(first['complete'])
        self.assertEqual(first['not_imported'], 0)
        self.assertEqual(first['types']['ticket']['imported'], 2)

    def test_apply_before_review_is_refused_and_edited_staging_blocks_review(self):
        run = self.mapped_run()
        runs.stage_all(run, FakeTransport(cw_routes()))
        with self.assertRaises(runs.RunError):
            runs.apply_all(run, self.user)
        runs.freeze_all(run, self.user)
        rc = self.cust(run, 501)
        # Tampering with staged data after review is caught by the plan's own hash check.
        staged = rc.plan.staged.filter(source_type='ticket').first()
        staged.raw = dict(staged.raw, summary='tampered')
        staged.save()
        runs.apply_all(run, self.user)
        rc.refresh_from_db()
        self.assertIn('changed after review', rc.error)
        self.assertEqual(Ticket.objects.filter(organization=self.org).count(), 0)

    def test_one_customer_failing_to_stage_does_not_stop_the_others_and_resume_skips_staged(self):
        run = self.mapped_run()
        routes = cw_routes()
        routes['/company/companies/502'] = SourceUnavailable('error', 'HTTP 500', status=500)
        transport = FakeTransport(routes)
        result = runs.stage_all(run, transport)
        self.assertEqual(result, {'failed': ['Harbor Freight Lines']})
        self.assertTrue(self.cust(run, 501).plan.staged.exists())
        self.assertIn('HTTP 500', self.cust(run, 502).error)
        with self.assertRaises(runs.RunError):
            runs.freeze_all(run, self.user)  # one problem blocks the whole review
        # Fixed: only the failed customer is fetched again.
        fixed = FakeTransport(cw_routes())
        self.assertEqual(runs.stage_all(run, fixed), {'failed': []})
        fetched = [c[1] for c in fixed.calls]
        self.assertNotIn('/company/companies/501', fetched)
        self.assertIn('/company/companies/502', fetched)
        runs.freeze_all(run, self.user)

    def test_resume_after_a_failed_customer_applies_only_what_is_missing(self):
        run = self.mapped_run()
        runs.stage_all(run, FakeTransport(cw_routes()))
        runs.freeze_all(run, self.user)
        real = runs.apply_plan
        calls = []

        def flaky(plan, user, *a, **kw):
            calls.append(plan.pk)
            if plan.source_organization_id == '502' and len(calls) == 2:
                raise RuntimeError('database went away')
            return real(plan, user, *a, **kw)
        with mock.patch.object(runs, 'apply_plan', flaky):
            self.assertEqual(runs.apply_all(run, self.user), 'partially_applied')
        self.assertIn('database went away', self.cust(run, 502).error)
        first = self.cust(run, 501).plan
        first.refresh_from_db()
        self.assertEqual((first.status, first.apply_attempts), ('applied', 1))
        self.assertEqual(runs.apply_all(run, self.user), 'applied')
        first.refresh_from_db()
        self.assertEqual(first.apply_attempts, 1)  # the finished customer was not touched again
        self.assertEqual(self.cust(run, 502).error, '')

    def test_rerunning_the_whole_run_is_idempotent(self):
        run = self.mapped_run()
        runs.stage_all(run, FakeTransport(cw_routes()))
        runs.freeze_all(run, self.user)
        runs.apply_all(run, self.user)
        before = (self.counts(self.org), self.counts(self.other))
        again = self.make_run()
        runs.discover(again, FakeTransport(cw_routes()))
        self.assertEqual(self.cust(again, 501).match_basis, 'prior_import')
        runs.select(self.cust(again, 501))
        runs.map_customer(self.cust(again, 502), org=self.other)
        runs.stage_all(again, FakeTransport(cw_routes()))
        for rc in again.customers.all():
            self.assertEqual(set(rc.plan.items.values_list('category', flat=True)), {'unchanged'})
        runs.freeze_all(again, self.user)
        runs.apply_all(again, self.user)
        self.assertEqual((self.counts(self.org), self.counts(self.other)), before)

    def test_rollback_all_restores_every_customer(self):
        run = self.mapped_run()
        runs.stage_all(run, FakeTransport(cw_routes()))
        runs.freeze_all(run, self.user)
        runs.apply_all(run, self.user)
        out = runs.rollback_all(run, self.user)
        self.assertTrue(all(r['complete'] for r in out.values()))
        self.assertEqual(self.counts(self.org), (0,) * 7)
        self.assertEqual(self.counts(self.other), (0,) * 7)
        run.refresh_from_db()
        self.assertEqual(run.status, 'rolled_back')

    def test_selected_but_unmapped_customer_blocks_staging(self):
        run = self.make_run()
        runs.discover(run, FakeTransport(cw_routes()))
        rc = self.cust(run, 502)
        MigrationRunCustomer.objects.filter(pk=rc.pk).update(selected=True)  # bypass the guard
        with self.assertRaises(runs.RunError):
            runs.stage_all(run, FakeTransport(cw_routes()))
        self.assertFalse(MigrationPlan.objects.exists())

    def test_run_key_is_encrypted_and_copied_to_each_job(self):
        run = self.mapped_run()
        runs.prepare_plans(run)
        for rc in run.customers.all():
            self.assertEqual(rc.plan.import_job.source_api_key, SOURCES['connectwise'][1])
            self.assertEqual(rc.plan.import_job.field_mappings, {'client_id': 'client-guid-1'})
        from django.db import connection
        with connection.cursor() as cur:
            cur.execute('SELECT source_api_key FROM import_migration_runs WHERE id = %s', [run.pk])
            self.assertNotIn(SECRET, cur.fetchone()[0])

    def test_autotask_run_end_to_end(self):
        run = self.make_run('autotask')
        runs.discover(run, FakeTransport(at_routes()))
        a = self.cust(run, 501)
        runs.map_customer(a, org=self.org)
        runs.stage_all(run, FakeTransport(at_routes()))
        runs.freeze_all(run, self.user)
        self.assertEqual(runs.apply_all(run, self.user), 'applied')
        self.assertEqual(self.counts(self.org), (2, 2, 1, 2, 2, 2, 1))

    def test_atera_customers_are_listed_with_their_domain_key(self):
        from imports.tests_psa_api_sources import _page
        Organization.objects.create(name='Unrelated', slug='unrelated', website='https://bluebird.test')
        run = MigrationRun.objects.create(name='a', source_type='atera', source_url='https://app.atera.com',
                                          source_api_key=SECRET, source_account='atera.test')
        runs.discover(run, FakeTransport({'/api/v3/customers': _page([
            {'CustomerID': 501, 'CustomerName': 'Bluebird Dental', 'Domain': 'bluebird.test'}])}))
        rc = self.cust(run, 501)
        self.assertEqual((rc.match_basis, rc.source_keys), ('website', {'website': 'bluebird.test'}))

    def test_unsupported_source_is_refused(self):
        run = MigrationRun.objects.create(name='x', source_type='itflow', source_account='a')
        with self.assertRaises(runs.RunError):
            runs.discover(run)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RunViewTests(RunBase):

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_create_discover_map_and_dry_run(self):
        c = self.client_for(self.user)
        resp = c.post(reverse('imports:run_create'), {
            'name': 'Acme move', 'source_type': 'connectwise', 'source_api_key': SECRET, 'client_id': 'guid-1'})
        run = MigrationRun.objects.get()
        self.assertRedirects(resp, reverse('imports:run_detail', args=[run.pk]), fetch_redirect_response=False)
        self.assertEqual(run.settings, {'client_id': 'guid-1'})
        stager = mock.Mock()
        stager.list_customers.return_value = [
            {'id': '501', 'name': 'Bluebird Dental', 'keys': {}}, {'id': '502', 'name': 'Harbor', 'keys': {}}]
        with mock.patch('imports.migration.run.stager_for', return_value=stager):
            c.post(reverse('imports:run_discover', args=[run.pk]))
        self.assertEqual(run.customers.count(), 2)
        rc = run.customers.get(source_id='501')
        c.post(reverse('imports:run_customer', args=[run.pk, rc.pk]), {'action': 'select'})  # unmapped: refused
        rc.refresh_from_db()
        self.assertFalse(rc.selected)
        c.post(reverse('imports:run_customer', args=[run.pk, rc.pk]), {'action': 'map', 'organization': self.org.pk})
        rc.refresh_from_db()
        self.assertEqual((rc.selected, rc.target_organization_id, rc.match_basis), (True, self.org.pk, 'explicit'))
        with mock.patch('imports.run_views.enqueue', return_value=True) as enq:
            c.post(reverse('imports:run_stage', args=[run.pk]))
        self.assertEqual(enq.call_count, 1)
        page = c.get(reverse('imports:run_detail', args=[run.pk]))
        self.assertContains(page, 'Bluebird Dental')
        self.assertNotContains(page, SECRET)
        self.assertEqual(c.get(reverse('imports:run_list')).status_code, 200)

    def test_apply_needs_confirmation_and_backup(self):
        run = self.mapped_run()
        runs.stage_all(run, FakeTransport(cw_routes()))
        runs.freeze_all(run, self.user)
        c = self.client_for(self.user)
        self.assertEqual(c.get(reverse('imports:run_apply', args=[run.pk])).status_code, 200)
        with mock.patch('imports.run_views.enqueue', return_value=True) as enq:
            bad = c.post(reverse('imports:run_apply', args=[run.pk]), {'confirm_text': 'APPLY'})
            self.assertEqual(bad.status_code, 400)  # backup not confirmed
            enq.assert_not_called()
            with mock.patch('imports.migration.safety.recent_verified_backup',
                            return_value={'ok': True, 'detail': 'verified'}):
                ok = c.post(reverse('imports:run_apply', args=[run.pk]), {'confirm_text': 'APPLY',
                                                                          'confirm_backup': '1'})
            self.assertEqual(ok.status_code, 302)
            self.assertEqual(enq.call_count, 2)
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(object_type='migration_run', object_id=run.pk).exists())

    def test_non_superuser_is_refused_everywhere(self):
        run = self.mapped_run()
        from accounts.models import UserProfile
        staff = User.objects.create_user('tech', 't@example.com', 'pw')
        profile, _ = UserProfile.objects.get_or_create(user=staff)
        profile.user_type = 'staff'
        profile.save()
        c = self.client_for(staff)
        for name, args in (('run_list', []), ('run_detail', [run.pk]), ('run_apply', [run.pk])):
            self.assertNotEqual(c.get(reverse(f'imports:{name}', args=args)).status_code, 200, name)
        for name in ('run_discover', 'run_stage', 'run_freeze', 'run_apply', 'run_rollback'):
            self.assertNotEqual(c.post(reverse(f'imports:{name}', args=[run.pk])).status_code, 200, name)
        self.assertEqual(MigrationPlan.objects.count(), 0)

    def test_get_does_not_change_state(self):
        run = self.mapped_run()
        c = self.client_for(self.user)
        for name in ('run_discover', 'run_stage', 'run_freeze'):
            self.assertEqual(c.get(reverse(f'imports:{name}', args=[run.pk])).status_code, 405, name)
