"""In-place editing of simple Customer 360 profile fields (116.27,
customer360.views.profile_field + templates/customer360/_inline_field.html)."""
from django.test import override_settings
from django.urls import reverse

from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from customer360.models import CustomerProfile
from psa.tests._base import TEST_MIDDLEWARE

from .test_foundation import Base, _pane


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class InlineProfileEditTests(Base):

    def post(self, user, org, **data):
        self.login(user, org)
        return self.client.post(reverse('customer360:profile_field', args=[org.pk]), data)

    def test_editor_sees_inline_forms(self):
        html = self.workspace(self.su, self.a, 'profile').content.decode()
        self.assertIn('class="c360-inline"', html)
        self.assertIn(reverse('customer360:profile_field', args=[self.a.pk]), html)
        for name in ('dba', 'industry', 'business_type', 'account_manager', 'employee_count',
                     'special_instructions'):
            self.assertIn(f'name="field" value="{name}"', html)
        self.assertIn('name="expected" value="Acme Co"', html)

    def test_read_only_user_sees_no_inline_forms(self):
        html = self.workspace(self.viewer, self.a, 'profile').content.decode()
        self.assertNotIn('c360-inline', html)

    def test_saves_one_field_and_audits(self):
        r = self.post(self.su, self.a, field='industry', expected='Legal', industry='Accounting')
        self.assertRedirects(r, reverse('accounts:organization_detail', args=[self.a.pk])
                             + '?tab=profile#c360-profile', fetch_redirect_response=False)
        p = CustomerProfile.objects.get(organization=self.a)
        self.assertEqual(p.industry, 'Accounting')
        self.assertEqual(p.dba, 'Acme Co')  # untouched
        self.assertEqual(p.updated_by, self.su)
        log = AuditLog.objects.filter(organization=self.a, object_type='customer_profile').latest('id')
        self.assertEqual(log.extra_data['fields'], ['industry'])
        self.assertTrue(log.extra_data['inline'])

    def test_multiline_instructions_with_crlf(self):
        CustomerProfile.objects.filter(pk=self.profile_a.pk).update(special_instructions='Line 1\nLine 2')
        r = self.post(self.su, self.a, field='special_instructions', expected='Line 1\r\nLine 2',
                      special_instructions='Call first\r\nThen visit')
        self.assertEqual(r.status_code, 302)
        self.assertIn('Then visit', CustomerProfile.objects.get(pk=self.profile_a.pk).special_instructions)

    def test_stale_value_is_refused(self):
        r = self.post(self.su, self.a, field='industry', expected='Retail', industry='Accounting')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CustomerProfile.objects.get(pk=self.profile_a.pk).industry, 'Legal')

    def test_invalid_value_is_refused(self):
        self.post(self.su, self.a, field='employee_count', expected='', employee_count='-3')
        self.assertIsNone(CustomerProfile.objects.get(pk=self.profile_a.pk).employee_count)
        self.post(self.su, self.a, field='business_type', expected='', business_type='not-a-choice')
        self.assertEqual(CustomerProfile.objects.get(pk=self.profile_a.pk).business_type, '')

    def test_unknown_field_is_404(self):
        r = self.post(self.su, self.a, field='organization', expected='', organization=str(self.b.pk))
        self.assertEqual(r.status_code, 404)

    def test_read_only_user_is_refused(self):
        r = self.post(self.viewer, self.a, field='industry', expected='Legal', industry='X')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(CustomerProfile.objects.get(pk=self.profile_a.pk).industry, 'Legal')

    def test_out_of_reach_and_customer_users_get_404(self):
        r = self.post(self.editor, self.b, field='dba', expected='Beta Co', dba='Hacked')
        self.assertEqual(r.status_code, 404)
        r = self.post(self.customer, self.a, field='dba', expected='Acme Co', dba='Hacked')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(CustomerProfile.objects.get(pk=self.profile_b.pk).dba, 'Beta Co')
        self.assertEqual(CustomerProfile.objects.get(pk=self.profile_a.pk).dba, 'Acme Co')

    def test_get_not_allowed(self):
        self.login(self.su, self.a)
        r = self.client.get(reverse('customer360:profile_field', args=[self.a.pk]))
        self.assertEqual(r.status_code, 405)

    def test_profile_tab_accessible(self):
        html = self.workspace(self.su, self.a, 'profile').content.decode()
        problems = check_html(_pane(html))
        self.assertEqual(problems, [], summarize(problems))
