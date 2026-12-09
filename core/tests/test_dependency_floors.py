"""Dependency floors (roadmap 51.50): the update flow keeps any package that
still meets its range, so a security fix only reaches existing installs when
the minimum version is raised. These floors must stay at or above the fixed
releases, and the packages removed with the unused scanner stay removed."""
from __future__ import annotations

from importlib import metadata
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from packaging.requirements import Requirement
from packaging.version import Version

FLOORS = {
    'django': '6.0.11',          # v3.17.NEXT: 6.0.10 and 6.0.11 security releases (was 6.0.8)
    'djangorestframework': '3.18.2',
    'urllib3': '2.8.0',
    'filelock': '4.3.0',         # v3.17.NEXT: 30 advisories against 4.2.x
    'dnspython': '2.9.2',        # v3.17.NEXT: one advisory against 2.9.0-2.9.1
}
REMOVED = {'authlib', 'nltk'}


def _requirements():
    reqs = {}
    for line in (Path(settings.BASE_DIR) / 'requirements.txt').read_text().splitlines():
        line = line.split('#', 1)[0].strip()
        if not line or line.startswith('-'):
            continue
        req = Requirement(line)
        reqs[req.name.lower()] = req
    return reqs


def _minimum(req):
    lows = [Version(s.version) for s in req.specifier if s.operator in ('>=', '==', '~=', '>')
            and '*' not in s.version]
    return max(lows) if lows else None


class DependencyFloorTests(SimpleTestCase):
    def test_floors_at_or_above_fixed_releases(self):
        reqs = _requirements()
        for name, fixed in FLOORS.items():
            with self.subTest(package=name):
                self.assertIn(name, reqs)
                low = _minimum(reqs[name])
                self.assertIsNotNone(low, f'{name} has no minimum version')
                self.assertGreaterEqual(low, Version(fixed))

    def test_fixed_release_is_allowed(self):
        reqs = _requirements()
        for name, fixed in FLOORS.items():
            self.assertTrue(reqs[name].specifier.contains(fixed), name)

    def test_unused_scanner_packages_stay_removed(self):
        self.assertFalse(REMOVED & set(_requirements()))

    def test_installed_versions_meet_floors(self):
        for name, fixed in FLOORS.items():
            try:
                installed = metadata.version(name)
            except metadata.PackageNotFoundError:
                self.skipTest(f'{name} not installed')
            self.assertGreaterEqual(Version(installed), Version(fixed), name)
