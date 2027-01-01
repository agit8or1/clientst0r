from datetime import UTC, date, datetime, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from audit.models import AuditLog
from crypto_security import exceptions, findings, switches
from crypto_security.engine import risk
from crypto_security.engine.policy import Result
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    BusinessContext,
    CryptoException,
    CryptoRecord,
    CryptoSecuritySettings,
    Finding,
    ScoringConfig,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests

TODAY = date(2027, 1, 1)
WORST = risk.Context('internet', 'critical', 'regulated', 'indefinite', True, True, 50)


class RiskTests(SimpleTestCase):
    def rate(self, outcome, context=None, purpose='key_establishment', next_date=None):
        return risk.classify(Result(outcome, 'rule', next_date=next_date), context or risk.Context(), purpose, TODAY)

    def test_the_policy_sets_the_class(self):
        for outcome, level in (('disallowed', 'high'), ('deprecated', 'medium'), ('unknown', 'unknown'),
                               ('compliant', 'compliant'), ('not_in_use', 'informational')):
            self.assertEqual(self.rate(outcome).level, level)
        self.assertEqual(self.rate('compliant', next_date=date(2033, 1, 1)).level, 'low')

    def test_factors_raise_but_critical_needs_a_policy_that_forbids_it(self):
        self.assertEqual(self.rate('disallowed', WORST).level, 'critical')
        self.assertEqual(self.rate('deprecated', WORST).level, 'high')
        self.assertEqual(self.rate('compliant', WORST, next_date=date(2033, 1, 1)).level, 'medium')

    def test_a_policy_date_within_a_year_raises_the_class(self):
        self.assertEqual(self.rate('deprecated', next_date=TODAY + timedelta(days=366)).level, 'medium')
        self.assertEqual(self.rate('deprecated', next_date=TODAY + timedelta(days=365)).level, 'high')

    def test_unknown_stays_unknown_and_never_scores_as_fine(self):
        one = self.rate('unknown', WORST)
        self.assertEqual(one.level, 'unknown')
        self.assertGreater(risk.RANK['unknown'], risk.RANK['compliant'])
        self.assertEqual(len(self.rate('unknown').missing), 3)

    def test_long_lived_data_counts_for_key_establishment_only(self):
        context = risk.Context(lifetime='gt20')
        self.assertGreater(self.rate('deprecated', context).points, self.rate('deprecated', context, 'signature').points)

    def test_weights_are_checked(self):
        for bad in ({}, {**risk.DEFAULT_WEIGHTS, 'internet': -1}, {**risk.DEFAULT_WEIGHTS, 'internet': True},
                    {**risk.DEFAULT_WEIGHTS, 'extra': 1}, {**risk.DEFAULT_WEIGHTS, 'internet': 51}):
            with self.assertRaises(ValueError):
                risk.check_weights(bad)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FindingTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        self.client.force_login(self.root)

    def put(self, algorithm, state='enabled', asset=None, component='Tunnel', **kwargs):
        fact = Fact('vpn', algorithm, 'signature', state, 'high', asset or self.asset, component)
        out = store(self.org, [fact], source='import', **kwargs)
        self.assertFalse(out.refused)

    def one(self, **kwargs):
        return Finding.objects.get(organization=self.org, **kwargs)

    def test_one_cause_gives_one_finding_with_every_asset(self):
        self.put('RSA-1024')
        self.put('RSA-1024', asset=self.asset2)
        self.put('AES-256-GCM')
        self.assertEqual(findings.refresh(self.org).created, 2)
        row = self.one(algorithm_key='rsa')
        self.assertEqual((row.level, row.impacts.count(), row.status), ('high', 2, 'new'))
        again = findings.refresh(self.org)
        self.assertEqual((again.created, again.reopened, again.resolved), (0, 0, 0))

    def test_only_evidence_resolves_and_it_reopens(self):
        self.put('RSA-1024')
        findings.refresh(self.org)
        with self.assertRaises(ValidationError):
            findings.set_status(self.one(), 'resolved', self.root)
        later = timezone.now() + timedelta(days=400)
        self.assertEqual(findings.refresh(self.org, now=later).resolved, 0)      # old evidence settles nothing
        self.assertEqual(self.one().level, 'unknown')
        self.put('RSA-1024', 'disabled')
        self.assertEqual(findings.refresh(self.org).resolved, 1)
        self.assertEqual(self.one().status, 'resolved')
        self.put('RSA-1024', 'enabled')
        self.assertEqual(findings.refresh(self.org).reopened, 1)
        self.assertEqual(self.one().status, 'reopened')

    def test_a_false_positive_needs_a_reason_and_comes_back_with_a_new_asset(self):
        self.put('RSA-1024')
        findings.refresh(self.org)
        with self.assertRaises(ValidationError):
            findings.set_status(self.one(), 'false_positive', self.root)
        findings.set_status(self.one(), 'false_positive', self.root, 'Test device')
        findings.refresh(self.org)
        self.assertEqual(self.one().status, 'false_positive')
        self.put('RSA-1024', asset=self.asset2)
        findings.refresh(self.org)
        self.assertEqual(self.one().status, 'reopened')

    def test_business_facts_raise_the_class_and_the_change_is_kept(self):
        self.put('RSA-1024')
        findings.refresh(self.org)
        BusinessContext.objects.create(organization=self.org, asset=self.asset, exposure='internet',
                                       criticality='critical')
        findings.refresh(self.org)
        self.assertEqual(self.one().level, 'critical')
        event = self.one().events.get(kind='classified')
        self.assertEqual((event.before, event.after), ('high', 'critical'))

    def test_nothing_runs_while_off_or_stopped_or_for_another_customer(self):
        with self.assertRaises(findings.NotAllowed):
            findings.refresh(self.other)
        CryptoSecuritySettings.objects.update(suspended_at=timezone.now())
        with self.assertRaises(findings.NotAllowed):
            findings.refresh(self.org)
        self.assertTrue(switches.suspended())

    def ask(self, **kwargs):
        fields = {'justification': 'Replacement ordered', 'risk_description': 'Weak signature',
                  'responsible_owner': 'Sam', 'expires_on': timezone.localdate() + timedelta(days=30), **kwargs}
        return exceptions.ask(self.one(), self.asker, **fields)

    def test_exception_needs_a_second_person_and_ends_by_itself(self):
        self.put('RSA-1024')
        findings.refresh(self.org)
        for days in (0, 400):
            with self.assertRaises(ValidationError):
                self.ask(expires_on=timezone.localdate() + timedelta(days=days))
        row = self.ask()
        with self.assertRaises(PermissionDenied):
            exceptions.decide(row, self.asker, True)
        exceptions.decide(row, self.boss, True)
        self.assertEqual((self.one().status, self.one().level), ('accepted_risk', 'high'))
        high = next(r for r in findings.exposure(self.org) if r['key'] == 'high')
        self.assertEqual((high['all'], high['accepted']), (1, 1))
        with self.assertRaises(ValidationError):
            findings.set_status(self.one(), 'confirmed', self.root)
        self.assertEqual(exceptions.end_due(row.expires_on), 1)
        self.assertEqual((self.one().status, CryptoException.objects.get().status), ('under_review', 'expired'))

    def test_pages(self):
        self.put('RSA-1024')
        self.client.post(self.url('assess_now', self.org.pk))
        row = self.one()
        for name, args in (('finding_list', ()), ('finding_detail', (row.number,)), ('exception_new', (row.number,)),
                           ('context_list', ()), ('context_edit', (0,)), ('context_edit', (self.asset.pk,)),
                           ('customer', ())):
            self.assertEqual(self.client.get(self.url(name, self.org.pk, *args)).status_code, 200, name)
        self.assertEqual(self.client.get(self.url('finding_detail', self.other.pk, row.number)).status_code, 404)
        self.assertEqual(self.client.get(self.url('context_edit', self.org.pk, self.foreign.pk)).status_code, 404)
        self.client.post(self.url('finding_status', self.org.pk, row.number),
                         {'status': 'confirmed', 'assignee': self.root.pk})
        self.assertEqual((self.one().status, self.one().assignee), ('confirmed', self.root))
        self.client.post(self.url('finding_status', self.org.pk, row.number),
                         {'status': '', 'assignee': self.plain.pk})
        self.assertEqual(self.one().assignee, self.root)

    def test_the_list_starts_with_the_most_urgent(self):
        for name in ('RSA-2048', 'Mystery', 'ECDSA P-256', 'RSA-1024'):      # low, unknown, medium, high
            self.put(name, component=name)
        # A fixed day: a policy date less than a year away raises the class, so P-256 is high from 2027-01-01.
        findings.refresh(self.org, now=datetime(2026, 12, 15, 12, tzinfo=UTC))
        page = self.client.get(self.url('finding_list', self.org.pk)).context['page']
        self.assertEqual([row.level for row in page], ['high', 'medium', 'low', 'unknown'])

    def test_two_algorithms_under_one_rule_have_different_titles(self):
        self.put('Ed25519')
        self.put('ECDSA P-256')
        findings.refresh(self.org)
        titles = set(Finding.objects.values_list('title', flat=True))
        self.assertEqual(len(titles), 2)
        self.assertTrue(any('P-256' in title for title in titles))

    def test_exception_pages_need_the_password(self):
        self.put('RSA-1024')
        findings.refresh(self.org)
        self.client.post(self.url('exception_new', self.org.pk, self.one().number), {
            'justification': 'x', 'risk_description': 'y', 'responsible_owner': 'z',
            'expires_on': timezone.localdate() + timedelta(days=30)})
        row = CryptoException.objects.get()
        CryptoException.objects.update(requested_by=self.asker)
        url = self.url('exception_decide', self.org.pk, row.pk)
        self.client.post(url, {'action': 'approve'})
        self.assertEqual(CryptoException.objects.get().status, 'pending')
        self.client.post(url, {'action': 'approve', 'confirm_password': 'pw-root-1'})
        self.assertEqual(CryptoException.objects.get().status, 'approved')
        self.assertEqual(AuditLog.objects.filter(object_type='crypto_security.CryptoException').count(), 2)

    def test_weights_make_a_new_version(self):
        self.assertEqual(self.client.get(self.url('weights')).status_code, 200)
        self.client.post(self.url('weights'), {**risk.DEFAULT_WEIGHTS, 'internet': 7, 'note': 'Agreed in review'})
        self.assertEqual(ScoringConfig.current()[1]['internet'], 7)
        self.client.post(self.url('weights'), {**risk.DEFAULT_WEIGHTS, 'internet': 99, 'note': 'x'})
        self.assertEqual(ScoringConfig.objects.count(), 1)

    def queries(self):
        with CaptureQueriesContext(connection) as got:
            findings.refresh(self.org)
        return len(got)

    def test_queries_do_not_grow_with_records(self):
        counts = []
        for size in (5, 25):
            for n in range(size):
                self.put('RSA-1024', component=f'c{n}')
            findings.refresh(self.org)
            counts.append(self.queries())
        self.assertEqual(counts[0], counts[1])
        self.assertEqual(CryptoRecord.objects.count(), 25)
