"""Demo builders must not print record values or touch another database."""
import ast
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

DEMO = Path(__file__).resolve().parents[2] / 'scripts' / 'demo'


def source(filename):
    return ast.parse((DEMO / filename).read_text(encoding='utf-8'))


class DemoSeedSafetyTests(TestCase):
    def test_portal_and_sensitive_steps_print_only_fixed_messages(self):
        script = source('seed_demo.py')
        steps = {'seed_secure_link', 'seed_superuser_approval', 'seed_rmm_fixture',
                 'seed_rmm_pairing', 'seed_billing_queue', 'seed_contract_esign'}
        blocks = {f.name: f for f in script.body if isinstance(f, ast.FunctionDef) and f.name in steps}
        self.assertEqual(set(blocks), steps)
        blocks['portal'] = source('seed_portal.py')
        for name, block in blocks.items():
            for node in ast.walk(block):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'print':
                    with self.subTest(step=name, line=node.lineno):
                        self.assertFalse(node.keywords)
                        self.assertTrue(all(isinstance(a, ast.Constant) and isinstance(a.value, str)
                                            for a in node.args))

    def test_database_checked_before_migration_or_model_use(self):
        for filename in ('setup_demo.py', 'seed_demo.py', 'seed_portal.py'):
            with self.subTest(file=filename):
                tree = source(filename)
                guard = [s.lineno for s in tree.body if isinstance(s, ast.Expr)
                         and isinstance(s.value, ast.Call) and isinstance(s.value.func, ast.Name)
                         and s.value.func.id == 'require_demo_database']
                self.assertEqual(len(guard), 1)
                writes = [s.lineno for s in ast.walk(tree) if isinstance(s, ast.Call)
                          and (isinstance(s.func, ast.Name) and s.func.id == 'call_command'
                               or isinstance(s.func, ast.Attribute) and isinstance(s.func.value, ast.Attribute)
                               and s.func.value.attr == 'objects')]
                self.assertLess(guard[0], min(writes))

    def test_only_the_demo_database_and_key_directory_are_allowed(self):
        from scripts.demo.demo_guard import require_demo_database, require_demo_key_dir

        with TemporaryDirectory() as folder:
            root = Path(folder) / 'demo'
            root.mkdir()
            db = {'ENGINE': 'django.db.backends.sqlite3', 'NAME': str(root / 'demo.sqlite3')}
            with mock.patch.dict(os.environ, DEMO_DIR=str(root)):
                require_demo_database(db)
                require_demo_key_dir(root / 'ai-gateway')
                for other in (dict(db, ENGINE='django.db.backends.mysql'), {},
                              dict(db, NAME=str(root / 'other.sqlite3')),
                              dict(db, NAME=str(root.parent / 'demo-copy' / 'demo.sqlite3'))):
                    with self.assertRaises(SystemExit) as failure:
                        require_demo_database(other)
                    self.assertNotIn(folder, str(failure.exception))
                with self.assertRaises(SystemExit):
                    require_demo_key_dir(root.parent / 'demo-copy' / 'ai-gateway')
                (root / 'demo.sqlite3').symlink_to(root.parent / 'outside.sqlite3')
                (root / 'ai-gateway').symlink_to(root.parent, target_is_directory=True)
                with self.assertRaises(SystemExit):
                    require_demo_database(db)
                with self.assertRaises(SystemExit):
                    require_demo_key_dir(root / 'ai-gateway')
            with mock.patch.dict(os.environ, DEMO_DIR=''):
                with self.assertRaises(SystemExit):
                    require_demo_database(db)
