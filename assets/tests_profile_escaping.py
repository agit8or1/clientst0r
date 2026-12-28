"""117.173: recorded values in a generated asset profile are text, never HTML."""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.tests_azure_sso import TEST_MIDDLEWARE
from assets.models import Asset
from core.models import Organization
from docs.models import Document


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ProfileEscapingTests(TestCase):
    def test_values_are_escaped(self):
        org = Organization.objects.create(name='Profile Org', slug='profile-org')
        asset = Asset.objects.create(organization=org, name='SRV <b>1</b>', asset_type='server',
                                     hostname='<i>host</i>', manufacturer='A & B')
        self.client.force_login(User.objects.create_superuser('profile-su', 'p@example.com', 'pw'))
        r = self.client.post(reverse('assets:asset_generate_profile', args=[asset.pk]))
        self.assertEqual(r.status_code, 302)
        body = Document.objects.get(organization=org).body
        for text in ('SRV &lt;b&gt;1&lt;/b&gt;', '&lt;i&gt;host&lt;/i&gt;', 'A &amp; B', '<table'):
            self.assertIn(text, body)
        self.assertNotIn('<i>host', body)
