"""About page: Security & Code Quality section (roadmap 117.150).

The section describes practices only. It must never show a pass/fail status,
score, finding count, scanner name or schedule, and its outbound links open in
a new tab without passing the opener or referrer.
"""
import re

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

LINKS = (
    'https://github.com/agit8or1/clientst0r/blob/main/SECURITY.md',
    'https://github.com/agit8or1/clientst0r/security/advisories/new',
    'https://github.com/agit8or1/clientst0r',
    'https://github.com/agit8or1/clientst0r/actions',
)
LABELS = (
    'Automated Security Analysis', 'CVE & Dependency Monitoring', 'Code Quality Reviews',
    'Credential Protection', 'Regression Testing', 'Performance Reviews', 'Routine Security Audits',
    'AI-Assisted Code Review',
)
# Words that would turn the description into a status report or a claim.
FORBIDDEN = (
    'passing', 'passed', 'failing', 'failed', 'score', 'badge', 'grade', 'findings:', 'vulnerability-free',
    'certified', 'certification', 'penetration', 'exploithound', 'codeql', 'semgrep', 'bandit', 'ruff',
    'gitleaks', 'pip-audit', 'dependabot', 'weekly', 'monday', 'daily', 'nightly',
)


def section(html):
    start = html.index('<section id="security-quality"')
    return html[start:html.index('</section>', start)]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AboutSecurityQualityTests(TestCase):
    def _get(self, user=None):
        if user:
            self.client.force_login(user)
        resp = self.client.get(reverse('core:about'))
        self.assertEqual(resp.status_code, 200)
        return section(resp.content.decode())

    def test_section_renders_for_anonymous_member_and_superuser(self):
        users = (None,
                 User.objects.create_user('sq_member', 'm@x.test', 'pw-sq-123!'),
                 User.objects.create_superuser('sq_admin', 'a@x.test', 'pw-sq-123!'))
        for user in users:
            with self.subTest(user=getattr(user, 'username', 'anonymous')):
                self.client.logout()
                html = self._get(user)
                self.assertIn('Security & Code Quality', html)
                self.assertIn('built into our development process', html)
                self.assertIn('No software can be guaranteed free of vulnerabilities', html)
                for label in LABELS:
                    self.assertIn(label, html)

    def test_links_open_in_new_tab_with_safe_rel(self):
        html = self._get()
        anchors = re.findall(r'<a\b[^>]*>', html)
        hrefs = {}
        for a in anchors:
            href = re.search(r'href="([^"]+)"', a).group(1)
            hrefs[href] = a
        self.assertEqual(set(hrefs), set(LINKS))
        for href, a in hrefs.items():
            with self.subTest(href=href):
                self.assertIn('target="_blank"', a)
                rel = re.search(r'rel="([^"]+)"', a).group(1).split()
                self.assertIn('noopener', rel)
                self.assertIn('noreferrer', rel)

    def test_no_status_scores_tools_or_schedules(self):
        text = self._get().lower()
        for word in FORBIDDEN:
            with self.subTest(word=word):
                self.assertNotIn(word, text)
        self.assertIsNone(re.search(r'\d{3,}', re.sub(r'<[^>]+>', ' ', text)), 'no counts in the section')

    def test_no_inline_styles_and_headings_in_order(self):
        html = self._get()
        self.assertNotIn('style=', html)
        levels = [int(n) for n in re.findall(r'<h([1-6])\b', html)]
        self.assertEqual(levels[0], 3)
        self.assertTrue(all(n == 4 for n in levels[1:]))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SecurityFeaturesPointerTests(TestCase):
    def test_security_features_page_links_to_the_section(self):
        self.client.force_login(User.objects.create_superuser('sq_su', 's@x.test', 'pw-sq-123!'))
        resp = self.client.get(reverse('core:security_features'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn(reverse('core:about') + '#security-quality', resp.content.decode())
