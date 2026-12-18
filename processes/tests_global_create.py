"""Creating a global process (superuser) works (153: found by the frontend review 2026-12-17).

global_process_create passed is_global=True to ProcessForm, which did not accept it: every request, GET or POST,
ended in a TypeError (HTTP 500).
"""
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.models import Organization
from processes.models import Process
from psa.tests._base import TEST_MIDDLEWARE


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class GlobalProcessCreateTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        Organization.objects.create(name='Any Co', slug='any-co-gp')
        cls.su = User.objects.create_superuser('gp-admin', 'gp@example.test', 'x-Unused-9')

    def setUp(self):
        self.client.force_login(self.su)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def test_form_opens(self):
        r = self.client.get(reverse('processes:global_process_create'))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('tags', r.context['form'].fields)
        self.assertNotIn('linked_diagram', r.context['form'].fields)

    def test_create_saves_a_global_process(self):
        data = {'title': 'Laptop rollout', 'category': Process.CATEGORY_CHOICES[0][0], 'description': 'Steps',
                'is_published': 'on',
                'stages-TOTAL_FORMS': '1', 'stages-INITIAL_FORMS': '0',
                'stages-MIN_NUM_FORMS': '0', 'stages-MAX_NUM_FORMS': '1000',
                'stages-0-order': '1', 'stages-0-title': 'Image the laptop', 'stages-0-description': ''}
        r = self.client.post(reverse('processes:global_process_create'), data)
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        p = Process.objects.get(title='Laptop rollout')
        self.assertTrue(p.is_global)
        self.assertEqual(p.stages.count(), 1)


class DocumentFormLoggingTests(SimpleTestCase):
    """The document editor printed the first 200 characters of the document to the browser console (153.63)."""

    def test_document_form_does_not_log_to_the_console(self):
        from pathlib import Path
        from django.conf import settings
        text = (Path(settings.BASE_DIR) / 'templates' / 'docs' / 'document_form.html').read_text()
        self.assertNotIn('console.log', text)
