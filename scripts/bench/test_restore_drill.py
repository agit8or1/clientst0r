"""Tests for scripts/bench/restore_drill_guard.py and the report of restore_drill.py (roadmap 59.13).

Run:  python3 -m unittest scripts/bench/test_restore_drill.py
(also from the Django suite via core.tests.test_quality_metrics).
"""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restore_drill_guard as G  # noqa: E402


class RestoreDrillGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.roots = (self.root,)
        self.prod = self.root / 'prod'
        self.prod.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, path, **kw):
        kw.setdefault('confirmed', True)
        return G.check_drill_dir(path, allowed_roots=self.roots, prod_root=self.prod, **kw)

    def test_requires_confirmation(self):
        with self.assertRaisesRegex(G.Refused, '--disposable'):
            self.check(self.root / 'd', confirmed=False, create=True)

    def test_refuses_production_and_its_parents_and_children(self):
        for p in (self.prod, self.prod / 'media', self.root):
            with self.subTest(p=p), self.assertRaisesRegex(G.Refused, 'production'):
                self.check(p, create=True)

    def test_refuses_outside_allowed_roots(self):
        with self.assertRaisesRegex(G.Refused, 'allowed location'):
            G.check_drill_dir('/home/someone/drill', confirmed=True, create=True, allowed_roots=self.roots,
                              prod_root=self.prod)

    def test_refuses_directory_that_looks_like_an_install(self):
        d = self.root / 'install'
        d.mkdir()
        (d / 'db.sqlite3').write_bytes(b'x')
        with self.assertRaisesRegex(G.Refused, 'real install'):
            self.check(d, create=True)

    def test_refuses_non_empty_unmarked_and_unmarked_without_create(self):
        d = self.root / 'busy'
        d.mkdir()
        (d / 'file').write_text('x')
        with self.assertRaisesRegex(G.Refused, 'not empty'):
            self.check(d, create=True)
        with self.assertRaisesRegex(G.Refused, 'missing'):
            self.check(self.root / 'new')

    def test_creates_marks_and_reuses(self):
        d = self.check(self.root / 'drill', create=True)
        self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
        self.assertEqual(json.loads((d / G.MARKER_NAME).read_text())['kind'], G.MARKER_KIND)
        (d / 'leftover').write_text('x')
        self.assertEqual(self.check(d), d)   # marked: reusable even when not empty

    def test_refuses_forged_marker(self):
        d = self.root / 'forged'
        d.mkdir()
        (d / G.MARKER_NAME).write_text(json.dumps({'kind': 'something-else'}))
        with self.assertRaisesRegex(G.Refused, 'not a restore drill marker'):
            self.check(d)

    def test_install_dir_must_be_source_or_target_in_marked_drill(self):
        d = self.check(self.root / 'drill', create=True)
        kw = dict(allowed_roots=self.roots, prod_root=self.prod)
        self.assertEqual(G.check_install_dir(str(d / 'target'), **kw), d / 'target')
        with self.assertRaisesRegex(G.Refused, 'not a drill install'):
            G.check_install_dir(str(d / 'other'), **kw)
        with self.assertRaisesRegex(G.Refused, 'missing'):
            G.check_install_dir(str(self.root / 'unmarked' / 'source'), **kw)
        with self.assertRaisesRegex(G.Refused, 'not set'):
            G.check_install_dir('', **kw)

    def test_template_must_be_an_existing_non_production_file(self):
        kw = dict(allowed_roots=self.roots, prod_root=self.prod)
        t = self.root / 'migrated.template'
        t.write_bytes(b'SQLite format 3\0')
        self.assertEqual(G.check_template(t, **kw), t)
        (self.prod / 'x.template').write_bytes(b'x')
        for bad in (self.prod / 'x.template', self.root / 'db.sqlite3', self.root / 'absent'):
            with self.subTest(bad=bad), self.assertRaises(G.Refused):
                G.check_template(bad, **kw)

    def test_scratch_mysql_names_and_hosts(self):
        self.assertEqual(G.check_scratch_mysql('scale_drill_src500', '127.0.0.1'), 'scale_drill_src500')
        for name, host in (('clientst0r', '127.0.0.1'), ('itdocs', 'localhost'), ('scale_x', 'db.example')):
            with self.subTest(name=name, host=host), self.assertRaises(G.Refused):
                G.check_scratch_mysql(name, host)


class RestoreDrillFileHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_env_file_round_trip_is_private(self):
        p = G.write_env_file(self.dir / 'install.env', {'A': '1', 'APP_MASTER_KEY': 'k=='})
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        p.write_text(p.read_text() + '# comment\n\nB = two\n')
        self.assertEqual(G.read_env_file(p), {'A': '1', 'APP_MASTER_KEY': 'k==', 'B': 'two'})

    def test_checksums_detect_missing_changed_and_extra(self):
        a, b = self.dir / 'a', self.dir / 'b'
        for root in (a, b):
            (root / 'x').mkdir(parents=True)
            (root / 'x' / 'same.bin').write_bytes(b'same')
            (root / 'changed.bin').write_bytes(b'one' if root is a else b'two')
        (a / 'gone.bin').write_bytes(b'g')
        (b / 'new.bin').write_bytes(b'n')
        os.symlink(a / 'gone.bin', b / 'link.bin')   # symlinks are not counted
        missing, changed, extra = G.compare_checksums(G.tree_checksums(a), G.tree_checksums(b))
        self.assertEqual((missing, changed, extra), (['gone.bin'], ['changed.bin'], ['new.bin']))
        self.assertEqual(G.dir_size(a), 4 + 3 + 1)

    def test_compare_counts(self):
        self.assertEqual(G.compare_counts({'t1': 5, 't2': 3}, {'t1': 5, 't2': 4}), [('t2', 3, 4)])
        self.assertEqual(G.compare_counts({'t1': 5}, {}), [('t1', 5, None)])


class RestoreDrillReportTests(unittest.TestCase):
    def test_markdown_states_failure_and_recovery_phases(self):
        import restore_drill as R
        doc = {'meta': {'tier': '60', 'requested': {'customers': 60, 'assets': 1200}, 'database': 'SQLite 3',
                        'date': '2026-12-21', 'commit': 'abcdef1234', 'app_version': '3.17.0', 'cpu': None,
                        'cpus': 4, 'ram_gb': 8, 'platform': 'Linux', 'load_average_start': [1, 1, 1],
                        'load_average_end': [1, 1, 1], 'python': '3.12', 'clean_host': 'new directory',
                        'dataset': None},
               'phases': {'backup': 10.0, 'transfer': 1.0, 'restore_database': 2.0, 'verify': 3.0},
               'sizes': {'archive_bytes': 2_000_000}, 'recovery_seconds': 3.0,
               'verification': {'ok': False, 'vault': {'ok': False, 'failures': ['1: InvalidToken']}},
               'notes': ['a note']}
        md = R.render_markdown(doc)
        self.assertIn('**FAIL**', md)
        self.assertIn('| transfer | 1.0 | yes |', md)
        self.assertIn('| backup | 10.0 | no |', md)
        self.assertIn('vault: FAILED', md)
        self.assertIn('| archive_bytes | 2.0 MB |', md)


if __name__ == '__main__':
    unittest.main()
