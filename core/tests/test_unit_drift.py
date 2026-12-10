"""deploy/unit_drift.sh: the update warns about a drifted gunicorn unit only
for real differences, not for the worker count an administrator set with
`clientst0r-root-helper web-workers N`, the Description or comments."""
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'deploy' / 'unit_drift.sh'
SHIPPED = (ROOT / 'deploy' / 'clientst0r-gunicorn.service').read_text()


class UnitDriftTests(SimpleTestCase):
    def _rc(self, installed):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / 'installed.service'
            dest.write_text(installed)
            return subprocess.run(['bash', str(SCRIPT), str(ROOT / 'deploy' / 'clientst0r-gunicorn.service'),
                                   str(dest)], capture_output=True).returncode

    def test_identical_unit_is_not_drift(self):
        self.assertEqual(self._rc(SHIPPED), 0)

    def test_worker_count_description_and_comments_are_not_drift(self):
        self.assertIn('--workers', SHIPPED)
        import re
        tuned = re.sub(r'--workers \d+', '--workers 8', SHIPPED)
        tuned = re.sub(r'(?m)^Description=.*$', 'Description=Clientst0r Gunicorn (renamed)', tuned)
        tuned = '# local note\n' + tuned
        self.assertNotEqual(tuned, SHIPPED)
        self.assertEqual(self._rc(tuned), 0)

    def test_changed_exec_flag_is_drift(self):
        self.assertIn('--timeout', SHIPPED)
        import re
        self.assertEqual(self._rc(re.sub(r'--timeout \d+', '--timeout 180', SHIPPED)), 1)

    def test_update_script_uses_the_checker(self):
        script = (ROOT / 'deploy' / 'update_instructions.sh').read_text()
        self.assertIn('deploy/unit_drift.sh', script)

    def test_usage_error(self):
        self.assertEqual(subprocess.run(['bash', str(SCRIPT)], capture_output=True).returncode, 2)
