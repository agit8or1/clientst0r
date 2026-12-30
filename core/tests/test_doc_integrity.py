"""Documentation integrity (51.43, 55.8, 63.33, 117.149).

Every image and every relative link in the README, FEATURES, SECURITY and the
guides under docs/ points at a file that exists, so a renamed screenshot or a
moved guide fails here instead of showing a broken picture on GitHub and in
Clientst0r Docs. The hardware guide keeps its light and dark screenshots.
Every RMM provider that can be added has a setup section and a row in the
customer/site table of the integration guide.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from core import guides

ROOT = Path(settings.BASE_DIR)
TOP_LEVEL = ('README.md', 'FEATURES.md', 'SECURITY.md')
_FENCE = re.compile(r'```.*?```', re.S)
_INLINE_CODE = re.compile(r'`[^`\n]*`')
_IMAGE = re.compile(r'!\[[^\]]*\]\(([^)\s]+)')
_LINK = re.compile(r'(?<!!)\[[^\]]*\]\(([^)\s]+)')
_SCHEME = re.compile(r'[a-zA-Z][a-zA-Z0-9+.-]*:')


def _documents():
    return [ROOT / name for name in TOP_LEVEL] + sorted((ROOT / 'docs').glob('*.md'))


def _relative_targets(path, pattern):
    text = _INLINE_CODE.sub('', _FENCE.sub('', path.read_text(errors='ignore')))
    for match in pattern.finditer(text):
        url = match.group(1)
        if _SCHEME.match(url) or url.startswith(('#', '/', '<')):
            continue    # external, in-page or app URLs
        yield url, (path.parent / url.split('#')[0].split('?')[0]).resolve()


class DocumentReferenceTests(SimpleTestCase):

    def test_top_level_documents_exist(self):
        self.assertEqual([n for n in TOP_LEVEL if not (ROOT / n).is_file()], [])

    def test_every_image_exists(self):
        missing, seen = [], 0
        for doc in _documents():
            for url, target in _relative_targets(doc, _IMAGE):
                seen += 1
                if not target.is_file():
                    missing.append(f'{doc.relative_to(ROOT)}: {url}')
        self.assertGreater(seen, 100)
        self.assertEqual(missing, [])

    def test_every_relative_link_resolves(self):
        broken, seen = [], 0
        for doc in _documents():
            for url, target in _relative_targets(doc, _LINK):
                seen += 1
                if not target.exists():
                    broken.append(f'{doc.relative_to(ROOT)}: {url}')
        self.assertGreater(seen, 100)
        self.assertEqual(broken, [])

    def test_images_stay_inside_the_repository(self):
        outside = [f'{doc.relative_to(ROOT)}: {url}' for doc in _documents()
                   for url, target in _relative_targets(doc, _IMAGE) if ROOT.resolve() not in target.parents]
        self.assertEqual(outside, [])


class HardwareGuideMediaTests(SimpleTestCase):
    """55.8: the hardware guide is listed in Clientst0r Docs and shows the
    hardware screens in the light and the dark theme."""

    def test_guide_is_listed(self):
        self.assertIn('docs/HARDWARE_INVENTORY.md', [g.path for g in guides.GUIDES])

    def test_light_and_dark_screenshots(self):
        shots = sorted((ROOT / 'docs' / 'images' / 'github').glob('hardware-*.png'))
        self.assertGreaterEqual(len(shots), 10)
        names = [p.name for p in shots]
        self.assertTrue(any(n.endswith('-light.png') for n in names))
        self.assertTrue(any(n.endswith('-dark.png') for n in names))
        used = [url for url, _ in _relative_targets(ROOT / 'docs' / 'HARDWARE_INVENTORY.md', _IMAGE)]
        self.assertTrue(any('hardware-' in u for u in used))


class RMMProviderGuideTests(SimpleTestCase):
    """63.33: every RMM provider on the Integrations picker is documented in
    the integration setup guide (its own section and a row in the customer,
    site and device-link table), and the read-only providers say plainly that
    they have not been confirmed against a live account."""

    GUIDE = ROOT / 'docs' / 'INTEGRATION_SETUP_GUIDE.md'

    def _providers(self):
        from integrations.provider_catalog import RMM
        return [p for p in RMM.providers if p.available]

    def test_every_available_provider_has_a_section_and_a_table_row(self):
        text = self.GUIDE.read_text()
        headings = [line[4:].strip() for line in text.splitlines() if line.startswith('### ')]
        rows = [line for line in text.splitlines() if line.startswith('| ')]
        providers = self._providers()
        self.assertGreaterEqual(len(providers), 13)
        missing_section = [p.label for p in providers if not any(h.startswith(p.label) for h in headings)]
        missing_row = [p.label for p in providers if not any(r.startswith(f'| {p.label} |') for r in rows)]
        self.assertEqual(missing_section, [])
        self.assertEqual(missing_row, [])

    def test_new_read_only_providers_state_their_verification_and_limits(self):
        text = self.GUIDE.read_text()
        self.assertIn('has yet been confirmed against a live account', text)
        for label in ('Syncro RMM', 'N-able N-central', 'N-able N-sight', 'Kaseya VSA 10', 'ConnectWise RMM',
                      'Pulseway', 'MeshCentral'):
            section = text.split(f'\n### {label}\n', 1)[1].split('\n### ', 1)[0]
            self.assertIn('**Least privilege:**', section, label)
            self.assertIn('**Limits:**', section, label)
        self.assertIn('No alerts: the platform API', text)
        self.assertIn('at most 1,000 devices per sync', text)
        self.assertIn('certificate must be trusted', text)
        self.assertIn('60 calls a minute', text)


class SecurityStatementTests(SimpleTestCase):
    """117.149: the public "Security & Code Quality" statement names only practices this repository performs.

    It never claims a certification, a penetration test, freedom from vulnerabilities or an ExploitHound scan
    (not configured: the prepared wording lives only in the standards appendix, marked as not yet published), and
    it never publishes scan schedules or exception details."""

    FORBIDDEN = ('exploithound', 'soc 2', 'soc2', 'iso 27001', 'iso/iec 27001', 'penetration test', 'pentest',
                 'vulnerability-free', 'free of vulnerabilities.', 'certified', 'utc', 'every monday', 'weekly at')

    def _section(self, text, heading):
        start = text.index(heading)
        nxt = text.find('\n## ', start + len(heading))
        return text[start:nxt if nxt != -1 else None]

    def test_readme_statement_exists_and_makes_no_unverified_claim(self):
        section = self._section((ROOT / 'README.md').read_text(), '## Security & Code Quality').lower()
        for practice in ('routine security reviews', 'vulnerability and cve monitoring', 'automated code analysis',
                         'credential and secret protection', 'ai-assisted code review', 'responsible vulnerability'):
            self.assertIn(practice, section)
        self.assertIn('no software can be guaranteed free of vulnerabilities', section)
        found = [w for w in self.FORBIDDEN if w in section.replace('guaranteed free of vulnerabilities', '')]
        self.assertEqual(found, [])

    def test_statement_links_resolve(self):
        section = self._section((ROOT / 'README.md').read_text(), '## Security & Code Quality')
        targets = [u for u in _LINK.findall(section) if not _SCHEME.match(u)]
        self.assertIn('SECURITY.md', targets)
        self.assertEqual([u for u in targets if not (ROOT / u.split('#')[0]).exists()], [])

    def test_badges_point_at_real_workflows(self):
        head = (ROOT / 'README.md').read_text()[:4000]
        names = set(re.findall(r'actions/workflows/([\w.-]+\.yml)/badge\.svg', head))
        self.assertTrue({'docker-image.yml', 'tests-mariadb.yml', 'security.yml', 'codeql.yml'} <= names)
        self.assertEqual(sorted(n for n in names if not (ROOT / '.github' / 'workflows' / n).is_file()), [])
        self.assertNotIn('coverage-', head.lower())   # no static or unmeasured coverage badge

    def test_exploithound_wording_is_held_until_configured(self):
        std = (ROOT / 'docs' / 'standards' / 'ENGINEERING_STANDARDS.md').read_text()
        held = std[std.index('Prepared wording'):]
        self.assertIn('not published until ExploitHound repository scanning is configured', held)
        for doc in ('README.md', 'SECURITY.md', 'CONTRIBUTING.md', 'docs/TESTING.md', 'templates/core/about.html'):
            self.assertNotIn('exploithound', (ROOT / doc).read_text().lower(), doc)

    def test_security_policy_shows_only_variables_and_workflows_that_exist(self):
        """An example for a setting nothing reads (database TLS, until 2026-12) suggests protection that is missing."""
        text = (ROOT / 'SECURITY.md').read_text()
        settings_code = ''.join((ROOT / 'config' / name).read_text() for name in ('settings.py', 'db_tls.py'))
        shown = {name for block in _FENCE.findall(text)
                 for name in re.findall(r'^(?:# ?)?([A-Z][A-Z0-9_]+)=', block, re.M)}
        self.assertIn('APP_MASTER_KEY', shown)
        self.assertEqual(sorted(n for n in shown if f"'{n}'" not in settings_code), [])
        workflows = set(re.findall(r'\.github/workflows/([\w.-]+\.yml)', text))
        self.assertEqual(sorted(w for w in workflows if not (ROOT / '.github' / 'workflows' / w).is_file()), [])
