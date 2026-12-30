"""Release files: same bytes for the same commit, and changes are noticed."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import release_files as rf  # noqa: E402


class ReleaseFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / 'repo'
        (self.repo / rf.EXTENSION).mkdir(parents=True)
        (self.repo / rf.EXTENSION / 'manifest.json').write_text('{}')
        (self.repo / 'app.py').write_text('x = 1\n')
        for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c',
                                                    'commit.gpgsign=false', 'commit', '-qm', 'x']):
            subprocess.run(['git', *args], cwd=self.repo, check=True)
        (self.repo / 'untracked-secret.txt').write_text('never packed')

    def made(self, name):
        rf.build('HEAD', '1.2.3', self.tmp / name, self.repo)
        rf.sums(self.tmp / name)
        return self.tmp / name

    def test_two_builds_are_identical_and_hold_tracked_files_only(self):
        a, b = self.made('a'), self.made('b')
        self.assertEqual((a / rf.SUMS).read_text(), (b / rf.SUMS).read_text())
        self.assertEqual(rf.verify(a), [])
        listing = subprocess.run(['tar', '-tzf', a / 'clientst0r-1.2.3-source.tar.gz'], capture_output=True, text=True,
                                 check=True).stdout
        self.assertIn('clientst0r-1.2.3/app.py', listing)
        self.assertNotIn('untracked', listing)

    def test_changed_missing_and_extra_files_are_reported(self):
        a = self.made('a')
        (a / 'commit.txt').write_text('other\n')
        (a / 'clientst0r-1.2.3-browser-extension.zip').unlink()
        (a / 'extra.bin').write_text('x')
        self.assertEqual(len(rf.verify(a)), 3)

    def test_the_version_is_checked(self):
        with self.assertRaises(SystemExit):
            rf.build('HEAD', '../../x', self.tmp / 'c', self.repo)


if __name__ == '__main__':
    unittest.main()
