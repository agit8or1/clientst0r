"""51.91: security alerts, incidents, the overviews and the pickers follow the
alert's customer (`client_org`, else the owning tenant), not the owning
tenant alone.

Customers: the MSP's own tenant (owner of an MSP-wide vendor connection), A
and B. Alerts and incidents on that connection for A, for B and for the MSP
itself (no customer). Technicians: one who reaches every customer, one
limited to A, and one limited to the MSP tenant (who, before, saw every
customer's alerts on the MSP's connections).
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, UserType
from accounts.tests_access_groups import bare_role
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from security_alerts.models import (SecurityAlert, SecurityAlertRule, SecurityIncident,
                                    SecurityVendorConnection, SIEMWebhookEndpoint)

FLAGS = dict(security_alerts_view=True, security_alerts_acknowledge=True,
             security_alerts_manage_connections=True, security_alerts_create_rules=True,
             reports_view_dashboards=True)


def _staff(username, role, scope='all', scope_orgs=()):
    u = User.objects.create_user(username, f'{username}@msp.test', 'pw-Strong-123')
    p = u.profile
    p.user_type = UserType.STAFF
    p.global_role_template = role
    p.client_scope = scope
    p.save()
    if scope_orgs:
        p.scope_organizations.set(scope_orgs)
    return User.objects.get(pk=u.pk)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.m = Organization.objects.create(name='Scope MSP', slug='s5191-msp')
        self.a = Organization.objects.create(name='Scope Alpha', slug='s5191-a')
        self.b = Organization.objects.create(name='Scope Bravo', slug='s5191-b')
        self.conn = SecurityVendorConnection.objects.create(
            organization=self.m, name='MSP Defender', provider='defender', category='edr')
        self.alerts = {}
        self.incidents = {}
        for key, client in (('a', self.a), ('b', self.b), ('m', None)):
            self.alerts[key] = SecurityAlert.objects.create(
                connection=self.conn, organization=self.m, client_org=client, external_id=f'x-{key}',
                severity='critical', title=f'ALERT-{key.upper()}-5191')
            self.incidents[key] = SecurityIncident.objects.create(
                organization=self.m, client_org=client, title=f'INCIDENT-{key.upper()}-5191', severity='high')
        role = bare_role('Scope 51.91 security', **FLAGS)
        self.full = _staff('s5191-full', role)
        self.only_a = _staff('s5191-a', role, 'selected', [self.a])
        self.only_m = _staff('s5191-m', role, 'selected', [self.m])

    def login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.save()
        return c

    @staticmethod
    def keys(text, kind='ALERT'):
        return {k for k in ('a', 'b', 'm') if f'{kind}-{k.upper()}-5191' in text}


class AlertAndIncidentCustomerScopeTests(_Base):
    EXPECTED = {'full': {'a', 'b', 'm'}, 'only_a': {'a'}, 'only_m': {'m'}}

    def test_lists_follow_the_alert_customer(self):
        for name, want in self.EXPECTED.items():
            c = self.login(getattr(self, name))
            with self.subTest(actor=name):
                alerts = c.get(reverse('security_alerts:alert_list')).content.decode()
                self.assertEqual(self.keys(alerts), want)
                incidents = c.get(reverse('security_alerts:incident_list')).content.decode()
                self.assertEqual(self.keys(incidents, 'INCIDENT'), want)

    def test_detail_pages_and_actions(self):
        c = self.login(self.only_a)
        self.assertEqual(c.get(reverse('security_alerts:alert_detail', args=[self.alerts['a'].pk])).status_code, 200)
        for key in ('b', 'm'):
            self.assertEqual(
                c.get(reverse('security_alerts:alert_detail', args=[self.alerts[key].pk])).status_code, 404)
            self.assertEqual(
                c.get(reverse('security_alerts:incident_detail', args=[self.incidents[key].pk])).status_code, 404)
        self.assertEqual(c.post(reverse('security_alerts:alert_decide', args=[self.alerts['b'].pk]),
                                {'decision': 'dismiss'}).status_code, 404)
        c.post(reverse('security_alerts:alert_bulk_decide'),
               {'decision': 'resolve', 'alert_ids': [self.alerts['a'].pk, self.alerts['b'].pk]})
        self.alerts['a'].refresh_from_db()
        self.alerts['b'].refresh_from_db()
        self.assertEqual(self.alerts['a'].status, 'resolved')
        self.assertEqual(self.alerts['b'].status, 'new')
        # The unrestricted technician still opens every customer's alert.
        full = self.login(self.full)
        self.assertEqual(
            full.get(reverse('security_alerts:alert_detail', args=[self.alerts['b'].pk])).status_code, 200)

    def test_overviews_count_by_customer(self):
        for name, want in self.EXPECTED.items():
            c = self.login(getattr(self, name))
            with self.subTest(actor=name):
                ov = c.get(reverse('security_alerts:overview'))
                self.assertEqual(ov.status_code, 200)
                self.assertEqual(ov.context['alerts']['counts']['total'], len(want))
                self.assertEqual(ov.context['incidents']['counts']['open'], len(want))
                threat = c.get(reverse('security_alerts:threat_overview'))
                self.assertEqual(threat.context['open_alert_counts']['critical'], len(want))
                self.assertEqual(threat.context['total_open_incidents'], len(want))

    def test_report_widgets_count_by_customer(self):
        from reports.widget_sources import get_widget_data, viewer_for
        for name, want in self.EXPECTED.items():
            with self.subTest(actor=name):
                data = get_widget_data('security_alerts_open_critical', {'category': 'all_open'},
                                       viewer_for(getattr(self, name), True))
                self.assertEqual(data['value'], str(len(want)))


class ConfigRowsAndPickerTests(_Base):

    def setUp(self):
        super().setUp()
        self.conn_b = SecurityVendorConnection.objects.create(
            organization=self.m, client_org=self.b, name='B pinned feed', provider='defender', category='edr')
        self.endpoint_b = SIEMWebhookEndpoint.objects.create(organization=self.m, client_org=self.b,
                                                             name='B pinned SIEM')
        self.rule_b = SecurityAlertRule.objects.create(organization=self.m, match_client_org=self.b,
                                                       name='B pinned rule')

    def test_customer_pinned_records_follow_the_customer(self):
        c = self.login(self.only_m)
        self.assertNotIn('B pinned feed', c.get(reverse('security_alerts:connection_list')).content.decode())
        self.assertNotIn('B pinned SIEM', c.get(reverse('security_alerts:siem_endpoint_list')).content.decode())
        self.assertNotIn('B pinned rule', c.get(reverse('security_alerts:rule_list')).content.decode())
        self.assertEqual(c.get(reverse('security_alerts:connection_edit', args=[self.conn_b.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('security_alerts:siem_endpoint_edit', args=[self.endpoint_b.pk])).status_code,
                         404)
        self.assertEqual(c.get(reverse('security_alerts:rule_edit', args=[self.rule_b.pk])).status_code, 404)
        full = self.login(self.full)
        self.assertIn('B pinned feed', full.get(reverse('security_alerts:connection_list')).content.decode())
        self.assertEqual(full.get(reverse('security_alerts:connection_edit', args=[self.conn_b.pk])).status_code,
                         200)

    def test_pickers_list_only_customers_in_reach(self):
        c = self.login(self.only_a)
        for url_name, field in (('security_alerts:siem_endpoint_create', 'client_org'),
                                ('security_alerts:rule_create', 'match_client_org')):
            with self.subTest(url=url_name):
                form = c.get(reverse(url_name)).context['form']
                self.assertEqual(set(form.fields[field].queryset), {self.a})
                self.assertEqual(set(form.fields['owner'].queryset), {self.a})
                # The only customer in reach is offered as the owner.
                self.assertEqual(form.fields['owner'].initial, self.a.pk)
        form = c.get(reverse('security_alerts:connection_provider_new', args=['defender'])).context['form']
        self.assertEqual(set(form.fields['client_org'].queryset), {self.a})
        full_form = self.login(self.full).get(reverse('security_alerts:rule_create')).context['form']
        self.assertTrue({self.a, self.b, self.m} <= set(full_form.fields['match_client_org'].queryset))

    def test_restricted_technician_cannot_file_for_another_customer(self):
        c = self.login(self.only_a)
        before = SIEMWebhookEndpoint.objects.count()
        r = c.post(reverse('security_alerts:siem_endpoint_create'),
                   {'name': 'Sneaky', 'expected_format': 'json', 'client_org': self.b.pk,
                    'owner': self.b.pk, 'default_severity': 'medium', 'is_active': 'on'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SIEMWebhookEndpoint.objects.count(), before)
        r = c.post(reverse('security_alerts:rule_create'),
                   {'name': 'Mine', 'priority': 100, 'match_client_org': self.a.pk, 'action': 'create_ticket',
                    'match_severity_min': 'high'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(SecurityAlertRule.objects.get(name='Mine').organization, self.a)

    def test_owner_is_chosen_not_guessed(self):
        """A technician without a membership who reaches several customers
        has to choose the owner; nothing is filed under the first row."""
        c = self.login(self.full)
        data = {'name': 'Unowned rule', 'priority': 100, 'action': 'create_ticket', 'match_severity_min': 'high'}
        r = c.post(reverse('security_alerts:rule_create'), data)
        self.assertEqual(r.status_code, 200)
        self.assertIn('owner', r.context['form'].errors)
        self.assertFalse(SecurityAlertRule.objects.filter(name='Unowned rule').exists())
        r = c.post(reverse('security_alerts:rule_create'), {**data, 'owner': self.m.pk})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(SecurityAlertRule.objects.get(name='Unowned rule').organization, self.m)

    def test_membership_is_the_default_owner(self):
        Membership.objects.create(user=self.full, organization=self.m, role=Role.ADMIN, is_active=True)
        c = self.login(self.full)
        r = c.post(reverse('security_alerts:rule_create'),
                   {'name': 'Default owner', 'priority': 100, 'action': 'create_ticket',
                    'match_severity_min': 'high'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(SecurityAlertRule.objects.get(name='Default owner').organization, self.m)
