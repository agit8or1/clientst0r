"""51.149 for AI model profiles: the stored (sealed) API key is only used
with the provider, and for Ollama the address, it was saved for."""
from django.test import TestCase

from core.credential_destination import REENTER_MESSAGE
from core.models import Organization

from .models import AIModelProfile
from .profile_views import ProfileForm


class ProfileDestinationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Cust', slug='ai-cd')

    def setUp(self):
        self.profile = AIModelProfile.objects.create(
            name='Local', provider='ollama', model='llama3', base_url='http://ollama.lan:11434',
            credential_owner=AIModelProfile.OWNER_COMPANY, owner_organization=self.org,
            sealed_api_key='sealed-blob-for-test')

    def _form(self, **over):
        self.profile.refresh_from_db()
        data = {'name': 'Local', 'provider': 'ollama', 'model': 'llama3', 'base_url': 'http://ollama.lan:11434',
                'credential_owner': AIModelProfile.OWNER_COMPANY, 'owner_organization': self.org.pk,
                'input_price_per_1k': 0, 'output_price_per_1k': 0, 'max_output_tokens': 1500}
        data.update(over)
        form = ProfileForm(data, instance=self.profile)
        return form, form.is_valid()

    def test_new_address_or_provider_with_blank_key_is_refused(self):
        for over in ({'base_url': 'http://capture.example.net:11434'}, {'provider': 'openai', 'base_url': ''}):
            with self.subTest(**over):
                form, valid = self._form(**over)
                self.assertFalse(valid)
                self.assertIn(REENTER_MESSAGE, form.errors['api_key'])

    def test_new_address_with_a_new_key_or_with_the_key_removed_is_accepted(self):
        form, valid = self._form(base_url='http://ollama2.lan:11434', api_key='typed-again')
        self.assertTrue(valid, form.errors)
        self.assertEqual(form.destination_changes,
                         {'base_url': ('http://ollama.lan:11434', 'http://ollama2.lan:11434')})
        form, valid = self._form(base_url='http://ollama2.lan:11434', clear_key='on')
        self.assertTrue(valid, form.errors)

    def test_other_edits_keep_the_key(self):
        form, valid = self._form(model='llama3.2', max_output_tokens=2000)
        self.assertTrue(valid, form.errors)
        self.assertEqual(form.destination_changes, {})
        form.save()
        self.profile.refresh_from_db()
        self.assertEqual((self.profile.model, self.profile.sealed_api_key), ('llama3.2', 'sealed-blob-for-test'))

    def test_a_cloud_profile_ignores_its_unused_base_url(self):
        cloud = AIModelProfile.objects.create(
            name='Cloud', provider='anthropic', model='m', credential_owner=AIModelProfile.OWNER_COMPANY,
            owner_organization=self.org, sealed_api_key='sealed')
        form = ProfileForm({'name': 'Cloud', 'provider': 'anthropic', 'model': 'm', 'base_url': 'https://x.example',
                            'credential_owner': AIModelProfile.OWNER_COMPANY, 'owner_organization': self.org.pk,
                            'input_price_per_1k': 0, 'output_price_per_1k': 0, 'max_output_tokens': 1500},
                           instance=cloud)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.destination_changes, {})
