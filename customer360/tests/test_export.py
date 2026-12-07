"""116.28: per-customer export of the Customer 360 records (customer360.export)."""
import json

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from customer360.api import ROUTES
from psa.tests._base import TEST_MIDDLEWARE

from .test_api import ALL_FLAGS, FORBIDDEN_KEYS, SECRETS, USERNAME, C360APIBase, _tech, _walk_keys


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360ExportTests(C360APIBase):

    def web(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = (org or self.org).pk
        s.save()
        return c

    def export(self, user, org=None, **params):
        return self.web(user).get(reverse('customer360:export', args=[(org or self.org).pk]), params)

    def test_exports_every_record_type_of_this_customer_only_without_secrets(self):
        r = self.export(self.tech)
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment;', r['Content-Disposition'])
        self.assertEqual(r['Cache-Control'], 'no-store')
        data = json.loads(r.content)
        self.assertEqual(data['organization']['id'], self.org.pk)
        self.assertEqual(data['omitted'], [])
        for segment, _v, _b in ROUTES:
            with self.subTest(segment=segment):
                ids = {row['id'] for row in data['records'][segment]}
                self.assertIn(self.ids[segment], ids)
                self.assertNotIn(self.other_ids[segment], ids)
        text = r.content.decode()
        for secret in SECRETS.values():
            self.assertNotIn(secret, text)
        self.assertNotIn(USERNAME, text)
        self.assertFalse(FORBIDDEN_KEYS & set(_walk_keys(data)))
        log = AuditLog.objects.get(action='export', organization=self.org)
        self.assertEqual(log.extra_data['counts']['domains'], 1)

    def test_record_types_without_permission_are_omitted(self):
        limited = RoleTemplate.objects.create(name='c360 export limited',
                                              **{**ALL_FLAGS, 'security_alerts_view': False,
                                                 'view_backup_status': False, 'monitoring_view': False})
        user = _tech('c360export-limited', self.org, limited)
        data = json.loads(self.export(user).content)
        self.assertIn('security-controls', data['omitted'])
        self.assertIn('backup-plans', data['omitted'])
        self.assertNotIn('security-controls', data['records'])
        self.assertIn('profiles', data['records'])

    def test_customer_users_and_customers_out_of_reach_get_404(self):
        self.assertEqual(self.export(self.tech, org=self.other).status_code, 404)
        customer = User.objects.create_user('c360export-cust', 'c@x.test', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.assertEqual(self.export(customer).status_code, 404)
        self.assertFalse(AuditLog.objects.filter(action='export').exists())
