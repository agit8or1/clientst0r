"""Phase 42.3, 42.7 and 42.8 — the Docker development override, the Makefile
targets and the configuration reference stay complete: every environment
variable the settings or the compose file read is listed in .env.example,
and the Docker guide keeps its operating sections."""
import re
from pathlib import Path

import yaml
from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)

# Set by a launcher, never by an operator.
INTERNAL = {
    'CLIENTST0R_PROCESS_ROLE': 'set by the AI gateway worker launcher to mark its process',
}


def _example_names():
    text = (ROOT / '.env.example').read_text()
    return set(re.findall(r'^#?\s*([A-Z][A-Z0-9_]+)=', text, re.M))


class EnvExampleTests(SimpleTestCase):

    def test_every_settings_variable_is_documented(self):
        source = (ROOT / 'config' / 'settings.py').read_text()
        read = set(re.findall(
            r"(?:os\.getenv|os\.environ\.get|config)\(\s*['\"]([A-Z][A-Z0-9_]+)['\"]", source))
        read |= set(re.findall(r"os\.environ\[\s*['\"]([A-Z][A-Z0-9_]+)['\"]\s*\]", source))
        self.assertGreater(len(read), 50)
        missing = sorted(read - _example_names() - set(INTERNAL))
        self.assertEqual(missing, [], 'Add these to .env.example with their default and a comment')

    def test_every_compose_variable_is_documented(self):
        for name in ('docker-compose.yml', 'docker-compose.dev.yml'):
            used = set(re.findall(r'\$\{([A-Z][A-Z0-9_]+)', (ROOT / name).read_text()))
            with self.subTest(file=name):
                self.assertEqual(sorted(used - _example_names()), [])

    def test_docker_guide_keeps_its_sections(self):
        text = (ROOT / 'docs' / 'docker.md').read_text()
        for heading in ('## Configuration', '## Backups', '## Upgrading', '## Profiles',
                        '## Local development with Docker', '## Troubleshooting'):
            with self.subTest(heading=heading):
                self.assertIn(heading, text)


class DevOverrideTests(SimpleTestCase):

    def test_dev_override_mounts_source_and_reloads(self):
        compose = yaml.safe_load((ROOT / 'docker-compose.dev.yml').read_text())
        app = compose['services']['app']
        self.assertIn('./:/app', app['volumes'])
        self.assertIn('--reload', app['command'])
        self.assertEqual(app['environment']['DB_ENGINE'], 'sqlite3')
        self.assertEqual(app['environment']['DEBUG'], 'True')

    def test_production_compose_never_reloads(self):
        compose = yaml.safe_load((ROOT / 'docker-compose.yml').read_text())
        command = str(compose['services']['app'].get('command', ''))
        self.assertNotIn('--reload', command)
        self.assertNotEqual(str(compose['services']['app'].get('environment', {}).get('DEBUG', '')), 'True')


class MakefileTests(SimpleTestCase):

    def test_documented_targets_exist(self):
        text = (ROOT / 'Makefile').read_text()
        targets = dict(re.findall(r'^([a-z][a-z0-9-]*):.*?## (.+)$', text, re.M))
        for name in ('docker-up', 'docker-down', 'docker-logs', 'docker-shell', 'docker-migrate',
                     'dev-up', 'dev-down', 'backup', 'restore'):
            with self.subTest(target=name):
                self.assertIn(name, targets)
        declared = set(re.findall(r'^([a-z][a-z0-9-]*):', text, re.M))
        self.assertEqual(sorted(declared - set(targets)), [], 'every target has a ## help line')
