"""The CI type check (roadmap 117.138): its config, its hash lock and its workflow job."""
import configparser
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'scripts' / 'ci' / 'mypy.ini'
LOCK = ROOT / 'scripts' / 'ci' / 'typecheck-requirements.txt'
# The modules checked when the type check came in (2026-12-20). The list is a ratchet: modules are added, and
# one leaves it only with a recorded reason (update this set in the same commit).
BASELINE_MODULES = {
    'contracts/sanitize.py', 'psa/email_parsing.py', 'core/management/commands/scan_python_packages.py',
    'core/csv_safe.py', 'core/authz_inventory/registry.py', 'integrations/portal_links.py',
    'integrations/status_strip.py', 'scripts/check_requirements_lock.py', 'scripts/ci/audit_report.py',
    'scripts/quality/quality_ratchet.py',
}


def _files():
    cp = configparser.ConfigParser()
    cp.read(CONFIG)
    return [f.strip() for f in cp['mypy']['files'].replace('\n', ' ').split(',') if f.strip()]


class TypecheckConfigTests(unittest.TestCase):
    def test_listed_modules_exist_and_keep_the_baseline(self):
        files = _files()
        self.assertEqual(len(files), len(set(files)), 'a module is listed twice')
        for f in files:
            self.assertTrue((ROOT / f).is_file(), f'{f} is listed in mypy.ini but does not exist')
        self.assertLessEqual(BASELINE_MODULES, set(files), 'a module left the type check without a reason')

    def test_only_listed_files_are_reported(self):
        cp = configparser.ConfigParser()
        cp.read(CONFIG)
        self.assertEqual(cp['mypy']['follow_imports'], 'silent')

    def test_lock_is_hashed_and_pins_mypy(self):
        text = LOCK.read_text()
        entries = re.findall(r'^([A-Za-z0-9_.-]+)==(\S+) \\$', text, re.M)
        self.assertIn('mypy', {n for n, _ in entries})
        for block in re.split(r'\n(?=[A-Za-z0-9])', text):
            if re.match(r'^[A-Za-z0-9_.-]+==', block):
                self.assertIn('--hash=sha256:', block, block.splitlines()[0])

    def test_workflow_installs_from_the_lock_and_never_into_the_app(self):
        wf = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        job = wf.split('\n  type-check:\n', 1)[1].split('\n  code-scanning:\n', 1)[0]
        self.assertIn('--require-hashes --no-deps -r scripts/ci/typecheck-requirements.txt', job)
        self.assertIn('mypy --config-file scripts/ci/mypy.ini', job)
        for req in ('requirements.txt', 'requirements-lock.txt'):
            self.assertNotIn('mypy', (ROOT / req).read_text().lower())


if __name__ == '__main__':
    unittest.main()
