"""Roadmap 78.6 — the customer's health summary in the portal."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization, SystemSetting
from health_score.models import CustomerHealthSnapshot
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


def _dim(key, value, status, signals=None):
    return {'key': key, 'label': key, 'weight': 1, 'value': value, 'status': status,
            'signals': signals or [{'key': f'{key}_sig', 'label': f'SECRET-{key}-signal', 'value': value,
                                    'status': status, 'weight': 1, 'requires': '',
                                    'records': [{'label': f'SECRET-{key}-record'}]}]}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalHealthTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from psa.models import ClientPSASettings
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.client_health_enabled = True
        s.save()
        cls.org = Organization.objects.create(name='Acme', slug='ph-acme')
        cls.other = Organization.objects.create(name='Other', slug='ph-other')
        for o in (cls.org, cls.other):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
        cls.pat = User.objects.create_user('ph-pat', 'pat@acme.test', 'pw')
        Membership.objects.create(user=cls.pat, organization=cls.org, role=Role.READONLY, is_active=True)
        commercial_signals = [
            {'key': 'overdue', 'label': 'SECRET-overdue', 'value': 0, 'status': 'critical', 'weight': 1,
             'requires': 'billing', 'records': []}]
        CustomerHealthSnapshot.objects.create(
            client=cls.org, overall=50, status='warn', known_dimensions=3, total_dimensions=6,
            dimensions={
                'technical': _dim('technical', 90, 'ok'),
                'security': _dim('security', 70, 'warn'),
                'backup': _dim('backup', None, 'unknown'),
                'service_delivery': {**_dim('service_delivery', 40, 'critical'),
                                     'signals': _dim('service_delivery', 80, 'ok')['signals'] + [
                                         {'key': 'margin', 'label': 'SECRET-margin', 'value': 0,
                                          'status': 'critical', 'weight': 1, 'requires': 'profitability',
                                          'records': []}]},
                'commercial': {**_dim('commercial', 0, 'critical'), 'signals': commercial_signals},
                'satisfaction': _dim('satisfaction', 10, 'critical'),
            })
        CustomerHealthSnapshot.objects.create(client=cls.other, overall=99, status='ok',
                                              dimensions={'technical': _dim('technical', 11, 'critical')})

    def _on(self, value=True):
        s = SystemSetting.get_settings()
        s.portal_health_enabled = value
        s.save()

    def test_off_by_default_no_link_and_404(self):
        c = _login(self.pat)
        self.assertNotContains(c.get('/portal/kb/'), '/portal/health/')
        self.assertEqual(c.get('/portal/health/').status_code, 404)

    def test_needs_customer_health_module(self):
        self._on()
        s = SystemSetting.get_settings()
        s.client_health_enabled = False
        s.save()
        self.assertEqual(_login(self.pat).get('/portal/health/').status_code, 404)

    def test_shows_only_safe_dimensions_recomputed(self):
        self._on()
        c = _login(self.pat)
        self.assertContains(c.get('/portal/kb/'), '/portal/health/')
        r = c.get('/portal/health/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Cache-Control'], 'no-store, private')
        for label in ('Technical', 'Security', 'Backup', 'Service delivery'):
            self.assertContains(r, label)
        for hidden in ('Commercial', 'Satisfaction', 'SECRET'):
            self.assertNotContains(r, hidden)
        rows = {row['label']: row for row in r.context['summary']['rows']}
        # The profitability signal is stripped, so service delivery is recomputed from the visible one.
        self.assertEqual(rows['Service delivery']['value'], 80)
        self.assertEqual(rows['Backup']['status_label'], 'Unknown')
        # Overall from the visible dimensions only: (90 + 70 + 80) / 3.
        self.assertEqual(r.context['summary']['overall'], 80.0)
        self.assertEqual(r.context['summary']['total'], 4)

    def test_only_own_customer_and_stale_flagged(self):
        self._on()
        CustomerHealthSnapshot.objects.filter(client=self.org).update(
            computed_at=timezone.now() - timedelta(days=5))
        r = _login(self.pat).get('/portal/health/')
        self.assertNotContains(r, '>11<')
        self.assertTrue(r.context['summary']['stale'])
        self.assertContains(r, 'may be out of date')

    def test_no_snapshot_message(self):
        self._on()
        CustomerHealthSnapshot.objects.filter(client=self.org).delete()
        r = _login(self.pat).get('/portal/health/')
        self.assertContains(r, 'No health summary')

    def test_staff_user_without_portal_membership_gets_404(self):
        self._on()
        staff = User.objects.create_superuser('ph-admin', 'a@x.test', 'pw')
        self.assertEqual(_login(staff).get('/portal/health/').status_code, 404)
