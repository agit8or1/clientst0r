"""Roadmap 51.88 (SR-08 residual): dated cut-over to required webhook signatures."""
import hashlib
import hmac
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from audit.models import AuditLog
from security_alerts.models import SecurityAlert, SecurityVendorConnection, SIEMWebhookEndpoint
from security_alerts.signature_cutover import AUDIT_EVENT, cutover_state, signature_required
from security_alerts.tests import TEST_MIDDLEWARE, _make_conn, _make_org, _seed_psa


def _sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class CutoverRuleTests(TestCase):
    def test_rule(self):
        today = timezone.localdate()
        self.assertFalse(signature_required(False, None, today))
        self.assertTrue(signature_required(True, None, today))
        self.assertFalse(signature_required(False, today + timedelta(days=1), today))
        self.assertTrue(signature_required(False, today, today))
        self.assertEqual(cutover_state(False, None, today), 'none')
        self.assertEqual(cutover_state(False, today + timedelta(days=3), today), 'scheduled')
        self.assertEqual(cutover_state(False, today - timedelta(days=3), today), 'enforced')
        self.assertEqual(cutover_state(True, None, today), 'always')

    def test_upgrade_default_keeps_token_only(self):
        conn = _make_conn(_make_org(), require_signature=False)
        self.assertIsNone(conn.signature_required_from)
        self.assertFalse(conn.signature_enforced)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CutoverReceiverTests(TestCase):
    def setUp(self):
        _seed_psa()
        self.org = _make_org()
        self.today = timezone.localdate()
        self.conn = _make_conn(self.org, require_signature=False)
        self.token, self.secret = self.conn.issue_webhook_credentials()
        self.conn.save()
        self.ep = SIEMWebhookEndpoint.objects.create(
            organization=self.org, name='Legacy SIEM', expected_format='json', require_hmac=False)
        self.ep_token, self.ep_secret = self.ep.issued_token, self.ep.issued_hmac_secret

    def _vendor(self, body, signed=False):
        extra = {'HTTP_X_CST0R_SIGNATURE': _sign(self.secret, body)} if signed else {}
        return Client().post(f'/security/webhook/{self.token}/', data=body,
                             content_type='application/json', **extra)

    def _siem(self, body, signed=False):
        extra = {'HTTP_X_CST0R_SIGNATURE': _sign(self.ep_secret, body)} if signed else {}
        return Client().post(f'/security/siem/webhook/{self.ep_token}/', data=body,
                             content_type='application/json', **extra)

    def _set(self, obj, d):
        type(obj).objects.filter(pk=obj.pk).update(signature_required_from=d)

    def test_before_the_date_unsigned_is_accepted(self):
        self._set(self.conn, self.today + timedelta(days=7))
        self._set(self.ep, self.today + timedelta(days=7))
        self.assertEqual(self._vendor(b'{"id":"b1","title":"x"}').status_code, 200)
        self.assertEqual(self._siem(b'{"id":"b2","title":"y"}').status_code, 200)
        self.assertEqual(SecurityAlert.objects.count(), 2)

    def test_after_the_date_unsigned_is_refused_and_signed_accepted(self):
        self._set(self.conn, self.today)
        self._set(self.ep, self.today - timedelta(days=1))
        r = self._vendor(b'{"id":"a1","title":"x"}')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.content, b'Invalid or missing signature')  # generic
        r = self._siem(b'{"id":"a2","title":"x"}')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(SecurityAlert.objects.count(), 0)
        self.conn.refresh_from_db()
        self.ep.refresh_from_db()
        self.assertEqual(self.conn.unsigned_refused_count, 1)
        self.assertIsNotNone(self.conn.unsigned_refused_at)
        self.assertEqual(self.ep.unsigned_refused_count, 1)
        body = b'{"id":"a3","title":"signed"}'
        self.assertEqual(self._vendor(body, signed=True).status_code, 200)
        body = b'{"id":"a4","title":"signed siem"}'
        self.assertEqual(self._siem(body, signed=True).status_code, 200)
        self.assertEqual(SecurityAlert.objects.count(), 2)

    def test_overview_drops_cut_over_sources_and_dates_scheduled_ones(self):
        from security_alerts.overview import _alerts_widget
        future = self.today + timedelta(days=10)
        self._set(self.conn, future)
        self._set(self.ep, self.today)
        w = _alerts_widget([self.org], lambda *a, **k: '', timezone.now())
        self.assertEqual(len(w['unsigned']), 1)
        self.assertIn('Test conn (signatures required from', w['unsigned'][0])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CutoverAdminTests(TestCase):
    def setUp(self):
        from accounts.models import Membership
        self.org = _make_org('Cutover Co', 'cutover-co')
        self.admin = User.objects.create_user('sec-admin', password='pw', is_superuser=True, is_staff=True)
        Membership.objects.create(user=self.admin, organization=self.org, is_active=True)
        self.conn = _make_conn(self.org, require_signature=False)
        self.ep = SIEMWebhookEndpoint.objects.create(
            organization=self.org, name='Legacy SIEM', expected_format='json', require_hmac=False)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def _post_conn(self, c, date):
        return c.post(f'/security/connections/{self.conn.pk}/edit/', {
            'name': self.conn.name, 'provider': self.conn.provider, 'is_active': 'on',
            'signature_required_from': date})

    def test_setting_changing_and_clearing_are_audited_and_warned(self):
        c = self._client(self.admin)
        d1 = timezone.localdate() + timedelta(days=30)
        self.assertEqual(self._post_conn(c, d1.isoformat()).status_code, 302)
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.signature_required_from, d1)
        self.assertFalse(self.conn.require_signature)
        row = AuditLog.objects.get(action=AUDIT_EVENT, object_id=self.conn.pk)
        self.assertEqual(row.user, self.admin)
        self.assertEqual(row.extra_data['change'], 'set')
        self.assertEqual(row.extra_data['to'], d1.isoformat())
        page = c.get(f'/security/connections/{self.conn.pk}/edit/')
        self.assertContains(page, 'data-signature-cutover="scheduled"')
        self.assertContains(page, 'Signatures required from')
        self.assertContains(c.get('/security/connections/'), 'data-signature-cutover="scheduled"')

        d2 = d1 + timedelta(days=5)
        self._post_conn(c, d2.isoformat())
        self._post_conn(c, d2.isoformat())  # unchanged: no new row
        self._post_conn(c, '')
        changes = list(AuditLog.objects.filter(action=AUDIT_EVENT, object_id=self.conn.pk)
                       .order_by('pk').values_list('extra_data__change', flat=True))
        self.assertEqual(changes, ['set', 'changed', 'cleared'])

    def test_siem_endpoint_cutover_is_audited_and_warned(self):
        c = self._client(self.admin)
        d = timezone.localdate() + timedelta(days=14)
        r = c.post(f'/security/siem/{self.ep.pk}/edit/', {
            'name': self.ep.name, 'expected_format': 'json', 'default_severity': 'medium',
            'is_active': 'on', 'signature_required_from': d.isoformat()})
        self.assertIn(r.status_code, (200, 302))
        self.ep.refresh_from_db()
        self.assertEqual(self.ep.signature_required_from, d)
        self.assertTrue(AuditLog.objects.filter(action=AUDIT_EVENT, object_id=self.ep.pk,
                                                object_type='security_alerts.SIEMWebhookEndpoint').exists())
        self.assertContains(c.get(f'/security/siem/{self.ep.pk}/edit/'), 'data-signature-cutover="scheduled"')
        self.assertContains(c.get('/security/siem/'), 'data-signature-cutover="scheduled"')

    def test_only_connection_managers_can_set_it(self):
        from accounts.models import RoleTemplate, UserType
        viewer = User.objects.create_user('soc-viewer', password='pw')
        viewer.profile.user_type = UserType.STAFF
        viewer.profile.global_role_template = RoleTemplate.objects.create(
            name='SOC viewer', security_alerts_view=True, security_alerts_manage_connections=False)
        viewer.profile.save()
        c = self._client(viewer)
        d = (timezone.localdate() + timedelta(days=30)).isoformat()
        self.assertEqual(self._post_conn(c, d).status_code, 403)
        r = c.post(f'/security/siem/{self.ep.pk}/edit/', {
            'name': self.ep.name, 'expected_format': 'json', 'default_severity': 'medium',
            'is_active': 'on', 'signature_required_from': d})
        self.assertEqual(r.status_code, 403)
        self.conn.refresh_from_db()
        self.ep.refresh_from_db()
        self.assertIsNone(self.conn.signature_required_from)
        self.assertIsNone(self.ep.signature_required_from)
        self.assertFalse(AuditLog.objects.filter(action=AUDIT_EVENT).exists())
