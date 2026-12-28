"""Exercise the MariaDB runner's package step with no network or privileges."""
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = 'scripts/ci/mariadb_packages.sh'


class PackageSetupTests(unittest.TestCase):
    def setup_run(self, results, install=0):
        # Run the actual step with a private PATH. Only the timeout duration
        # changes for the test, so a hung update exercises GNU timeout.
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name, code in {
                'sudo': """
echo "$*" >> calls
if [ "$1" = timeout ]; then
    [ "$2" = --kill-after=10s ] && [ "$3" = 180s ] || exit 98
    shift 3
    exec /usr/bin/timeout --kill-after=1s 0.25s "$@"
fi
[ "$1" = DEBIAN_FRONTEND=noninteractive ] && shift
exec "$@"
""",
                'sleep': 'exit 0',
                'apt-get': """
case "$1" in
    update)
        read -r result < results
        /usr/bin/tail -n +2 results > rest
        /usr/bin/mv rest results
        [ "$result" != hang ] || exec /usr/bin/sleep 30
        exit "${result:-97}"
        ;;
    install) exit "$INSTALL" ;;
    *) exit 99 ;;
esac
""",
            }.items():
                stub = directory / name
                stub.write_text('#!/bin/bash\n' + code)
                stub.chmod(0o700)
            (directory / 'results').write_text(''.join(f'{x}\n' for x in results))
            run = subprocess.run(
                ['/bin/bash', str(ROOT / SCRIPT)], cwd=tmp, timeout=5,
                env={'PATH': tmp, 'INSTALL': str(install)},
                capture_output=True, text=True,
            )
            return run.returncode, (directory / 'calls').read_text().splitlines()

    def test_workflow_uses_checked_setup(self):
        workflow = (ROOT / '.github/workflows/tests-mariadb.yml').read_text()
        self.assertIn(f'- name: System packages\n        run: bash {SCRIPT}', workflow)

    def test_hung_update_recovers_before_install(self):
        code, calls = self.setup_run(['hang', 0])
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0], calls[1])
        self.assertIn('APT::Update::Error-Mode=any', calls[0])
        self.assertIn('apt-get install', calls[-1])

    def test_failed_updates_stop_before_install(self):
        code, calls = self.setup_run([100, 100, 100, 0])
        self.assertEqual(code, 100)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all('apt-get update' in call for call in calls))

    def test_install_failure_is_not_retried_or_ignored(self):
        code, calls = self.setup_run([0], install=100)
        self.assertEqual(code, 100)
        self.assertEqual(len(calls), 2)
        self.assertIn('apt-get install', calls[-1])
