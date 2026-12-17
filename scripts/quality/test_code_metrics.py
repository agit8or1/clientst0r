"""Tests for scripts/quality/code_metrics.py (roadmap 153.1, 153.2).

Run:  python3 -m unittest scripts/quality/test_code_metrics.py
(also from the Django suite via core.tests.test_quality_metrics, and in security.yml's register job).
"""
import ast
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_metrics as M  # noqa: E402


def _fn(src):
    return ast.parse(textwrap.dedent(src)).body[0]


class CategoryTests(unittest.TestCase):
    def test_categories(self):
        cases = {
            'psa/views.py': 'python', 'psa/tests.py': 'test', 'psa/tests_billing.py': 'test',
            'core/tests/test_x.py': 'test', 'core/tests/_helper.py': 'test', 'vault/tests_js/a.test.js': 'test',
            'psa/migrations/0001_initial.py': 'migration', 'templates/psa/ticket.html': 'template',
            'static/js/dashboard.js': 'js', 'static/css/ui.css': 'css', 'static/vendor/jquery/3.7.0/jquery.js':
            'vendored', 'static/x/lib.min.js': 'vendored', 'docs/dev-status.json': 'generated',
            'requirements-lock.txt': 'generated', 'scripts/ci/scanner-requirements.txt': 'generated',
            'README.md': 'docs', 'docs/ROADMAP.md': 'docs', 'docs/feature-inventory.json': 'docs',
            'docs/views.py': 'python', 'docs/models.py': 'python',  # docs/ is also the documents app
            'scripts/bench/x.py': 'tooling', 'data/equipment.json': 'seed_data',
            'assets/management/commands/seed_vendor_data.py': 'seed_data', 'core/demo_samples/vault.py': 'seed_data',
            'x/fixtures/a.json': 'seed_data', 'static/img/logo.png': 'static_asset', 'Dockerfile': 'other',
            '.github/workflows/security.yml': 'other',
        }
        for path, cat in cases.items():
            self.assertEqual(M.categorize(path), cat, path)


class ComplexityTests(unittest.TestCase):
    def test_straight_line_is_one(self):
        self.assertEqual(M.complexity(_fn('def f(a):\n    return a + 1\n')), 1)

    def test_rule(self):
        f = _fn('''
        def f(a, b):
            if a and b or a:          # if +1, and/or chains: (a and b) +1, (.. or a) +1
                pass
            elif b:                   # +1
                pass
            for x in a:               # +1
                while b:              # +1
                    break
            try:
                pass
            except ValueError:        # +1
                pass
            except Exception:         # +1
                pass
            with open(a) as fh:       # +0
                pass
            y = [i for i in a if i if i > 1]   # comprehension for +1, two ifs +2
            z = 1 if a else 2         # +1
            assert a                  # +1
            match a:
                case 1:               # +1
                    pass
                case _:               # +1
                    pass
            def inner():              # measured on its own
                if a:
                    pass
        ''')
        self.assertEqual(M.complexity(f), 1 + 1 + 2 + 1 + 1 + 1 + 2 + 0 + 3 + 1 + 1 + 2)

    def test_functions_are_qualified_and_nested_ones_listed(self):
        tree = ast.parse('class A:\n    def m(self):\n        def n():\n            pass\n\ndef g():\n    pass\n')
        self.assertEqual(sorted(q for q, _ in M.iter_functions(tree)), ['A.m', 'A.m.n', 'g'])


class StructureTests(unittest.TestCase):
    BODY = '''
    def {name}(request, {arg}):
        """Doc."""
        obj = get_object(request, {arg})
        if obj.{attr} is None:
            return None
        obj.save()
        log({const!r})
        return render(request, obj)
    '''

    def key(self, **kw):
        base = dict(name='f', arg='pk', attr='owner', const='x')
        base.update(kw)
        return M.structure_key(_fn(self.BODY.format(**base)))

    def test_names_and_constants_are_abstracted(self):
        self.assertIsNotNone(self.key())
        self.assertEqual(self.key(), self.key(name='g', arg='slug', const='other message'))

    def test_attributes_and_shape_are_kept(self):
        self.assertNotEqual(self.key(), self.key(attr='created_by'))
        self.assertNotEqual(self.key(), self.key(const=3))  # a different constant type

    def test_small_functions_are_skipped(self):
        self.assertIsNone(M.structure_key(_fn('def f(a):\n    x = a\n    return x\n')))


class ImportGraphTests(unittest.TestCase):
    def test_relative_and_deferred_imports(self):
        tree = ast.parse(textwrap.dedent('''
            from . import views
            from .models import Ticket
            from ..core import utils
            import psa.forms
            from typing import TYPE_CHECKING
            if TYPE_CHECKING:
                from accounts.models import User
            def f():
                from billing import helpers
        '''))
        got = M._module_imports(tree, 'app.sub.mod', False)
        self.assertIn(('app.sub', 'app.sub.views', False), got)
        self.assertIn(('app.sub.models', 'app.sub.models.Ticket', False), got)
        self.assertIn(('app.core', 'app.core.utils', False), got)
        self.assertIn(('psa.forms', None, False), got)
        self.assertIn(('accounts.models', 'accounts.models.User', True), got)
        self.assertIn(('billing', 'billing.helpers', True), got)

    def test_package_relative_import(self):
        got = M._module_imports(ast.parse('from .x import y\n'), 'app', True)
        self.assertEqual(got, [('app.x', 'app.x.y', False)])

    def test_cycles(self):
        g = {'a': {'b'}, 'b': {'c'}, 'c': {'a'}, 'd': {'a'}, 'e': {'e'}, 'f': set()}
        self.assertEqual(M.cycles_of(g), [['a', 'b', 'c']])


class DuplicationTests(unittest.TestCase):
    def test_significant_lines_drop_blank_trivial_and_comments(self):
        text = 'x = compute(a)\n\n    # a comment\n)\n{% endif %}\n</div>\nreturn value\n'
        self.assertEqual(M.significant_lines(text, 'python'), [(1, 'x = compute(a)'), (7, 'return value')])
        self.assertEqual(M.significant_lines('<p>hello there</p>\n{% endfor %}\n', 'template'),
                         [(1, '<p>hello there</p>')])

    def _files(self, a, b):
        return {'a.py': ('python', M.significant_lines(a, 'python')),
                'b.py': ('python', M.significant_lines(b, 'python'))}

    def test_shared_block_is_one_group_with_both_members(self):
        shared = ''.join(f'value_{i} = compute({i})\n' for i in range(8))
        a = 'alpha_unique = 1\n' + shared + 'tail_one = 2\n'
        b = 'beta_unique = 3\nbeta_more = 4\n' + shared
        dup, groups = M.find_duplicates(self._files(a, b))
        self.assertEqual(len(groups), 1)
        g = groups[0]
        self.assertEqual((g['lines'], g['occurrences']), (8, 2))
        self.assertEqual(g['members'], [{'file': 'a.py', 'start': 2, 'end': 9}, {'file': 'b.py', 'start': 3, 'end': 10}])
        self.assertEqual(sorted(dup['a.py']), list(range(2, 10)))
        self.assertEqual(sorted(dup['b.py']), list(range(3, 11)))

    def test_shorter_than_window_is_not_duplication(self):
        shared = ''.join(f'value_{i} = compute({i})\n' for i in range(M.WINDOW - 1))
        dup, groups = M.find_duplicates(self._files('first_file = 1\n' + shared, 'second_file = 2\n' + shared))
        self.assertEqual((dict(dup), groups), ({}, []))

    def test_whitespace_differences_still_match(self):
        shared = [f'value_{i} = compute({i})' for i in range(6)]
        a = '\n'.join(shared) + '\n'
        b = '\n'.join('    ' + s.replace(' = ', '   =   ') for s in shared) + '\n'
        _dup, groups = M.find_duplicates(self._files(a, b))
        self.assertEqual(len(groups), 1)


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text))

    def test_report_is_deterministic_and_counts(self):
        self.write('app/__init__.py', '')
        self.write('app/a.py', '''
            """Module doc."""
            from . import b


            def f(x):
                # comment
                if x:
                    return 1
                return 2
        ''')
        self.write('app/b.py', 'from app import a\n\nclass K:\n    pass\n')
        self.write('app/tests.py', 'def test_x():\n    assert True\n')
        self.write('app/templates/app/x.html', '<p>Hello there</p>\n\n<!-- note -->\n')
        self.write('README.md', '# Title\n\ntext\n')
        self.write('untracked.py', 'x = 1\n')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        subprocess.run(['git', 'add', 'app', 'README.md'], cwd=self.root, check=True)
        r1 = M.analyse(self.root, jobs=1)
        r2 = M.analyse(self.root, jobs=1)
        self.assertEqual(json.dumps(r1, sort_keys=True), json.dumps(r2, sort_keys=True))
        cats = r1['categories']
        self.assertEqual(cats['python']['files'], 3)       # untracked.py is not read
        self.assertEqual(cats['python']['statements'], 8)  # a: import, def, if, 2 returns (doc excluded); b: 3
        self.assertEqual(cats['python']['functions'], 1)
        self.assertEqual(cats['python']['classes'], 1)
        self.assertEqual(cats['python']['comment'], 1)
        self.assertEqual(cats['test']['files'], 1)
        self.assertEqual(cats['template']['comment'], 1)
        self.assertEqual(cats['docs']['lines'], 3)
        self.assertEqual(r1['python']['complexity']['max'], 2)
        self.assertEqual(r1['imports']['cycles'], 1)        # app.a <-> app.b
        self.assertEqual(r1['imports']['cycle_components'][0]['modules'], ['app.a', 'app.b'])
        summary = M.ratchet_summary(r1)
        self.assertEqual(summary['import_cycles'], 1)
        self.assertEqual(summary['complexity_max'], 2)


if __name__ == '__main__':
    unittest.main()
