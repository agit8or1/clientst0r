"""Bulk-action previews (113.11) on the security alert list: the alerts a
bulk decision would change, scoped to the customers where the user holds the
acknowledge flag, before anything changes."""
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from security_alerts.models import SecurityAlert


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AlertBulkPreviewTests(TestCase):
    def setUp(self):
        self.a = Organization.objects.create(name='Prev A', slug='bp-sec-a')
        self.b = Organization.objects.create(name='Prev B', slug='bp-sec-b')
        viewer = RoleTemplate.objects.create(name='bp viewer', security_alerts_view=True,
                                             security_alerts_acknowledge=False)
        acker = RoleTemplate.objects.create(name='bp acker', security_alerts_view=True,
                                            security_alerts_acknowledge=True)
        # MSP technician whose global role acknowledges everywhere.
        self.tech = _make_msp_tech(User.objects.create_user('bp-sec-tech', password='pw'))
        self.tech.profile.global_role_template = acker
        self.tech.profile.save()
        # A technician whose global role only views: an acknowledge flag on a
        # membership at A does not widen it (tests_authz_tech), so no alert is
        # in reach for a bulk decision.
        self.limited = _make_msp_tech(User.objects.create_user('bp-sec-limited', password='pw'))
        self.limited.profile.global_role_template = viewer
        self.limited.profile.save()
        Membership.objects.create(user=self.limited, organization=self.a, role=Role.EDITOR,
                                  role_template=acker)
        mk = SecurityAlert.objects.create
        self.open_a = mk(organization=self.a, external_id='a1', severity='high', title='Open alpha alert')
        self.done_a = mk(organization=self.a, external_id='a2', severity='low', title='Done alpha alert',
                         status='resolved')
        self.open_b = mk(organization=self.b, external_id='b1', severity='high', title='Bravo secret alert')
        self.c = Client()
        self.c.force_login(self.tech)
        s = self.c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.a.id
        s.save()
        self.url = reverse('security_alerts:alert_bulk_decide')

    def test_list_form_asks_for_preview(self):
        self.assertContains(self.c.get(reverse('security_alerts:alert_list')),
                            'name="bulk_step" value="preview"')

    def test_preview_lists_only_changeable_alerts(self):
        ids = [self.open_a.pk, self.done_a.pk, self.open_b.pk]
        r = self.c.post(self.url, {'decision': 'resolve', 'alert_ids': ids, 'bulk_step': 'preview'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Open alpha alert')
        self.assertContains(r, 'Bravo secret alert')
        self.assertNotContains(r, 'Done alpha alert')
        self.assertContains(r, '1 selected item will be left')
        self.assertContains(r, 'value="resolve"')
        for a in (self.open_a, self.open_b):
            a.refresh_from_db()
            self.assertEqual(a.status, 'new')

    def test_confirm_applies_the_decision(self):
        self.c.post(self.url, {'decision': 'dismiss', 'alert_ids': [self.open_a.pk]})
        self.open_a.refresh_from_db(); self.open_b.refresh_from_db()
        self.assertEqual(self.open_a.status, 'dismissed')
        self.assertEqual(self.open_b.status, 'new')

    def test_out_of_reach_alerts_are_not_listed(self):
        c = Client()
        c.force_login(self.limited)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.a.id
        s.save()
        r = c.post(self.url, {'decision': 'resolve', 'alert_ids': [self.open_a.pk, self.open_b.pk],
                              'bulk_step': 'preview'})
        self.assertNotContains(r, 'Bravo secret alert', status_code=r.status_code)
        self.assertNotContains(r, 'bulkPreviewConfirm', status_code=r.status_code)
        self.open_b.refresh_from_db()
        self.assertEqual(self.open_b.status, 'new')

    def test_nothing_to_change_has_no_confirm_button(self):
        r = self.c.post(self.url, {'decision': 'resolve', 'alert_ids': [self.done_a.pk],
                                   'bulk_step': 'preview'})
        self.assertContains(r, 'Nothing you selected would change')
        self.assertNotContains(r, 'bulkPreviewConfirm')

    def test_without_acknowledge_flag_refused(self):
        u = _make_msp_tech(User.objects.create_user('bp-sec-viewer', password='pw'))
        u.profile.global_role_template = RoleTemplate.objects.get(name='bp viewer')
        u.profile.save()
        c = Client()
        c.force_login(u)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        r = c.post(self.url, {'decision': 'resolve', 'alert_ids': [self.open_a.pk], 'bulk_step': 'preview'})
        self.assertNotContains(r, 'Open alpha alert', status_code=r.status_code)
