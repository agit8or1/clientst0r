from datetime import timedelta
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from crypto_security import exceptions, findings, jobs, readiness
from crypto_security.engine.readiness import Use, status_of
from crypto_security.ingest import Fact, store
from crypto_security.models import CryptoException, Finding, FindingEvent, ScopeSwitch
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_views import PageTests


def use(quantum='hybrid', state='enabled', reliable=True, outcome='compliant', plan=''):
    return Use(quantum, state, reliable, outcome, plan)


class StatusTests(SimpleTestCase):
    def test_capability_configuration_and_observation_stay_apart(self):
        for state, expected in (('observed', 'verified'), ('enabled', 'hybrid_enabled'), ('disabled', 'disabled'),
                                ('supported', 'hybrid_supported'), ('unknown', 'unknown')):
            self.assertEqual(status_of([use(state=state)]), expected)
        self.assertEqual(status_of([use('resistant')]), 'pq_enabled')

    def test_observed_without_a_policy_result_is_not_verified(self):
        self.assertEqual(status_of([use(state='observed', outcome='unknown')]), 'hybrid_enabled')

    def test_unreliable_evidence_proves_nothing(self):
        self.assertEqual(status_of([use(state='observed', reliable=False)]), 'unknown')
        self.assertEqual(status_of([use('vulnerable', reliable=False)]), 'unknown')

    def test_vulnerable_only(self):
        self.assertEqual(status_of([use('vulnerable')]), 'vendor')
        self.assertEqual(status_of([use('vulnerable', plan='scheduled')]), 'scheduled')
        self.assertEqual(status_of([use('vulnerable', plan='exception'), use('vulnerable', plan='scheduled')]),
                         'exception')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReadinessTests(TestCase):
    draft, approved, url = PageTests.draft, PageTests.approved, PageTests.url

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        self.client.force_login(self.root)

    def put(self, algorithm, state, component='Portal', purpose='key_establishment'):
        self.assertFalse(store(self.org, [Fact('vpn', algorithm, purpose, state, 'high', self.asset, component)],
                               source='import').refused)

    def test_figures_are_separate_and_a_fallback_still_counts_as_work(self):
        self.put('ML-KEM-768', 'observed')
        self.put('ECDHE P-256', 'enabled')          # the same place still offers the old one
        self.put('RSA-2048', 'enabled', 'Tunnel')
        got = readiness.report(self.org)
        self.assertEqual(got['metrics'], {'places': 2, 'capable': 1, 'deployed': 1, 'verified': 1, 'unknown': 0,
                                          'remaining': 2})
        self.assertEqual(got['coverage'], {'covered': 1, 'assets': 2, 'without': 1})
        later = readiness.report(self.org, now=timezone.now() + timedelta(days=400))
        self.assertEqual((later['metrics']['verified'], later['metrics']['unknown'], later['coverage']['covered']),
                         (0, 2, 0))

    def test_page(self):
        self.put('RSA-2048', 'enabled')
        page = self.client.get(self.url('readiness', self.org.pk))
        self.assertContains(page, 'Vendor assessment required')
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url('readiness', self.org.pk)).status_code, 404)

    def test_scheduled_run_assesses_once_a_day_and_ends_exceptions(self):
        self.put('RSA-1024', 'enabled', purpose='signature')
        call_command('crypto_security_run', verbosity=0)
        row = Finding.objects.get()
        call_command('crypto_security_run', verbosity=0)
        self.assertEqual(FindingEvent.objects.count(), 1)
        made = exceptions.ask(row, self.asker, justification='x', risk_description='y', responsible_owner='z',
                              expires_on=timezone.localdate() + timedelta(days=5))
        exceptions.decide(made, self.boss, True)
        CryptoException.objects.update(expires_on=timezone.localdate())
        call_command('crypto_security_run', verbosity=0)
        self.assertEqual(Finding.objects.get().status, 'under_review')

    def test_scheduled_assessment_needs_its_switch(self):
        turn_on(scheduled_assessments_enabled=False)
        self.put('RSA-1024', 'enabled', purpose='signature')
        call_command('crypto_security_run', verbosity=0)
        self.assertFalse(Finding.objects.exists())
        self.assertEqual(findings.refresh(self.org).created, 1)

    def test_a_failed_run_is_not_shown_as_done_and_does_not_hold_up_others(self):
        ScopeSwitch.objects.create(organization=self.other, enabled=True)
        real = findings.refresh

        def broken(organization, now=None):
            if organization == self.org:
                raise RuntimeError('broken')
            return real(organization, now)
        with mock.patch.object(findings, 'refresh', broken), self.assertLogs('crypto_security.jobs', 'ERROR'):
            self.assertEqual(jobs.assess_due(), 1)
        self.assertIsNone(ScopeSwitch.objects.get(organization=self.org).assessed_at)
        self.assertIsNotNone(ScopeSwitch.objects.get(organization=self.other).assessed_at)
        self.assertEqual(jobs.assess_due(), 0)
