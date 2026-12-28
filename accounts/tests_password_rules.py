"""117.173: the password rules of Settings → Security apply wherever a sign-in password is set."""
from io import StringIO

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.forms import UserCreateForm, UserPasswordResetForm
from accounts.models import UserProfile
from accounts.tests_azure_sso import TEST_MIDDLEWARE

STRONG = 'Copper-Lantern-48!'
WEAK = ('short-1!', '123456789012', 'nospecialcharacter1')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PasswordRuleTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('rules-admin', 'ra@example.com', STRONG)
        self.user = User.objects.create_user('jordan.miller', 'jordan@example.com', STRONG)

    def _create(self, password, username='casey.woods'):
        return UserCreateForm({'username': username, 'email': 'c@example.com', 'user_type': 'org_user',
                               'password1': password, 'password2': password})

    def test_creating_a_user_applies_the_rules(self):
        for weak in (*WEAK, 'casey.woods!!'):
            self.assertIn('password1', self._create(weak).errors, weak)
        self.assertNotIn('password1', self._create(STRONG).errors)

    def test_an_administrator_reset_applies_the_rules(self):
        self.client.force_login(self.admin)
        url = reverse('accounts:user_password_reset', args=[self.user.pk])
        for weak in (*WEAK, 'jordan.miller!'):
            self.assertFalse(UserPasswordResetForm({'password1': weak, 'password2': weak}, user=self.user).is_valid())
            self.assertEqual(self.client.post(url, {'password1': weak, 'password2': weak}).status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(STRONG))
        new = 'Velvet-Harbor-92?'
        self.assertEqual(self.client.post(url, {'password1': new, 'password2': new}).status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new))

    def test_a_portal_invitation_applies_the_rules(self):
        UserProfile.objects.update_or_create(user=self.user, defaults={'user_type': 'org_user'})
        user = User.objects.get(pk=self.user.pk)
        url = '/portal/set-password/{}/{}/'.format(urlsafe_base64_encode(force_bytes(user.pk)),
                                                   default_token_generator.make_token(user))
        for weak in WEAK:
            r = self.client.post(url, {'password1': weak, 'password2': weak})
            self.assertEqual(r.status_code, 200, weak)
        user.refresh_from_db()
        self.assertTrue(user.check_password(STRONG))
        new = 'Velvet-Harbor-92?'
        self.assertEqual(self.client.post(url, {'password1': new, 'password2': new}).status_code, 302)


class DemoSeedPasswordTests(TestCase):
    def test_the_demo_administrator_gets_a_random_password(self):
        out = StringIO()
        call_command('seed_demo', stdout=out)
        admin = User.objects.get(username='admin')
        self.assertFalse(admin.check_password('admin'))
        shown = out.getvalue().split('(created, password: ')[1].split(')')[0]
        self.assertTrue(admin.check_password(shown))
