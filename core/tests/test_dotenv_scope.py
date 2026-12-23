"""Settings read only the checkout's own .env, never one in a parent directory (51.163).

A bare ``load_dotenv()`` searches every parent directory of ``config/``, so a development worktree or scratch copy
inside an install loaded that install's .env (database, upload root, keys, feature switches) during tests.
"""
import base64
import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_PROBE = r'''
import json, sys
import dotenv
calls = []
def record(*args, **kwargs):
    calls.append({"args": [str(a) for a in args], "override": kwargs.get("override")})
    return False
dotenv.load_dotenv = record
import config.settings as s
print(json.dumps({"calls": calls, "path": str(s.DOTENV_PATH), "base": str(s.BASE_DIR)}))
'''


class DotenvScopeTests(SimpleTestCase):
    def test_dotenv_path_is_the_checkouts_own_file(self):
        self.assertEqual(Path(settings.DOTENV_PATH), Path(settings.BASE_DIR) / '.env')

    def test_settings_pass_an_explicit_path_and_never_search_parents(self):
        env = {k: v for k, v in os.environ.items() if k != 'DJANGO_SETTINGS_MODULE'}
        env.update({'SECRET_KEY': secrets.token_urlsafe(48), 'API_KEY_SECRET': secrets.token_urlsafe(48),
                    'APP_MASTER_KEY': base64.urlsafe_b64encode(os.urandom(32)).decode(),
                    'PYTHONPATH': os.pathsep.join(filter(None, [str(settings.BASE_DIR),
                                                                os.environ.get('PYTHONPATH')]))})
        with tempfile.TemporaryDirectory() as cwd:
            # A .env in the working directory must not be read either.
            Path(cwd, '.env').write_text('DOTENV_SCOPE_LEAK=1\n')
            out = subprocess.run([sys.executable, '-c', _PROBE], cwd=cwd, env=env,
                                 capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        data = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(len(data['calls']), 1, data)
        call = data['calls'][0]
        self.assertEqual(call['args'], [str(Path(data['base']) / '.env')])
        self.assertTrue(call['override'])
        self.assertEqual(data['path'], call['args'][0])
