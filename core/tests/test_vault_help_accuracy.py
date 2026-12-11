"""Roadmap 117.76: the Password Vault help page describes what the vault
actually does — server-side AES-256-GCM encryption with keys derived from the
install's master key, not a zero-knowledge design — and claims no feature the
code does not have (per-customer master passwords, password-reuse detection,
breach notifications, pronounceable or passphrase generation, direct
LastPass / 1Password import, vault export)."""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from core.help_views import HELP_INDEX
from core.tests._r681_fixture import TEST_MIDDLEWARE

OVERSTATED = ('Zero-Knowledge Architecture', 'zero knowledge', 'Master Password', 'Organization-level encryption',
              'Reuse Detection', 'duplicate passwords', 'Military-grade', 'Immediate notification',
              'Pronounceable', 'Passphrase Generator', 'LastPass Import', '1Password Import', 'Secure Export')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VaultHelpAccuracyTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_superuser('vh_root', 'vh@x.test', 'pw')
        self.client.force_login(self.user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def test_page_states_the_real_design(self):
        r = self.client.get(reverse('core:help_vault'))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        for claim in OVERSTATED:
            self.assertNotIn(claim, html, claim)
        for fact in ('AES-256-GCM', 'HKDF', 'APP_MASTER_KEY', 'not a zero-knowledge design',
                     'Reveal approval and break-glass', 'rotate_encryption_key'):
            self.assertIn(fact, html, fact)

    def test_search_index_does_not_promise_zero_knowledge(self):
        vault = [e for e in HELP_INDEX if e.get('url_name') == 'core:help_vault']
        self.assertTrue(vault)
        text = ' '.join(e['text'] for e in vault).lower()
        for word in ('zero knowledge', 'master password', 'reuse'):
            self.assertNotIn(word, text)
