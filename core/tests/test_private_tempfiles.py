"""Files that feed a privileged step are written to a private temporary
directory, never to a fixed name in the shared /tmp (117.14)."""
import inspect
import os
import stat
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase


class PackageScannerSudoersTempFileTests(SimpleTestCase):
    def test_sudoers_draft_is_private_and_removed(self):
        seen = []

        def fake_run(cmd, *a, **kw):
            if cmd[0] == 'visudo':
                path = Path(cmd[-1])
                st = os.lstat(path)
                seen.append((path, stat.S_IMODE(st.st_mode), stat.S_IMODE(os.stat(path.parent).st_mode)))
            return mock.Mock(returncode=0, stderr='', stdout='')

        with mock.patch.dict(os.environ, {'USER': 'svcuser'}), \
                mock.patch('subprocess.run', side_effect=fake_run):
            call_command('setup_package_scanner_sudo', stdout=StringIO())
        self.assertEqual(len(seen), 1)
        path, file_mode, dir_mode = seen[0]
        self.assertNotEqual(str(path), '/tmp/clientst0r-package-scanner-sudoers')
        self.assertEqual(file_mode, 0o600)
        self.assertEqual(dir_mode, 0o700)
        self.assertFalse(path.exists())
        self.assertFalse(path.parent.exists())

    def test_unusual_user_name_is_refused(self):
        out = StringIO()
        with mock.patch.dict(os.environ, {'USER': 'x ALL=(ALL) NOPASSWD: ALL'}), \
                mock.patch('subprocess.run') as run:
            call_command('setup_package_scanner_sudo', stdout=out)
        run.assert_not_called()
        self.assertIn('Refusing', out.getvalue())


class MobileBuildNodeSetupTests(SimpleTestCase):
    def test_node_setup_script_not_written_to_fixed_tmp_name(self):
        from core.management.commands import build_mobile_app
        import ast
        tree = ast.parse(inspect.getsource(build_mobile_app))
        literals = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertFalse([v for v in literals if v.startswith('/tmp/')], literals)
        self.assertIn('TemporaryDirectory', inspect.getsource(build_mobile_app))
