"""The outbound connection list, its page and the drift scanner (scripts/security/outbound_*.py).

The scanner is tested on small made-up files; the last class runs it on this repository, so a new host or call site
without a review fails here as well as in the command.
"""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / 'security' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


scan = _load('outbound_scan')
page = _load('outbound_doc')
observe = _load('outbound_observe')


def _quiet(function, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = function(*args)
    return code, out.getvalue()


class PythonScanTests(SimpleTestCase):
    def _scan(self, text, path='app/part.py'):
        return scan.scan_python(path, text)

    def test_literal_and_formatted_hosts(self):
        found = self._scan("A = 'https://one.vendor.com/x'\nB = f'https://{region}.two.vendor.com/{x}'\n")
        self.assertEqual(found['hosts'], {'one.vendor.com', '*.two.vendor.com'})

    def test_host_without_a_scheme(self):
        self.assertEqual(self._scan("HOST = 'api.vendor.io'\n")['hosts'], {'api.vendor.io'})

    def test_docstrings_reserved_names_and_addresses_are_not_hosts(self):
        text = '"""See https://docs.vendor.com"""\nA = "https://example.com"\nB = "http://127.0.0.1:1/"\nC = "x.test"\n'
        self.assertEqual(self._scan(text)['hosts'], set())

    def test_imports_that_can_connect(self):
        found = self._scan('import requests\nfrom urllib import request\ndef f():\n    import twilio.rest\n')
        self.assertEqual(found['primitives'], {'requests', 'urllib.request', 'twilio'})

    def test_project_clients_absolute_and_relative(self):
        self.assertEqual(self._scan('from core.sms import send_sms\n')['primitives'], {'wrapper:core.sms'})
        self.assertEqual(self._scan('from .http import get\n', 'oidc_sso/new.py')['primitives'], {'wrapper:oidc_sso.http'})

    def test_programs(self):
        found = self._scan("import subprocess\nsubprocess.run(['git', '-C', p, 'fetch'])\nsubprocess.run(['/usr/bin/curl', u])\n"
                           "git('ls-remote', 'origin')\nCHOICES = ('push', 'Push')\n")
        self.assertEqual(found['primitives'], {'subprocess', 'command:git fetch', 'command:curl', 'command:git ls-remote'})


class WebAndShellScanTests(SimpleTestCase):
    def test_browser_loads_are_told_from_links(self):
        text = ('<a href="https://link.vendor.com/">x</a><script src="https://load.vendor.com/a.js"></script>'
                '<img src="//relative.vendor.com/a.png"><script>fetch(`https://call.vendor.com/${x}`)</script>')
        found = scan.scan_web('page.html', text)
        self.assertEqual(found['loads'], {'load.vendor.com', 'relative.vendor.com', 'call.vendor.com'})
        self.assertIn('link.vendor.com', found['hosts'])

    def test_comments_are_ignored(self):
        self.assertEqual(scan.scan_web('a.js', '/* https://a.vendor.com */\n// https://b.vendor.com\n')['hosts'], set())

    def test_shell(self):
        found = scan.scan_shell('a.sh', '# curl https://no.vendor.com\ncurl -s https://yes.vendor.com/x\ngit -C x fetch origin\n')
        self.assertEqual((found['hosts'], found['primitives']), ({'yes.vendor.com'}, {'command:curl', 'command:git fetch'}))


class DriftTests(SimpleTestCase):
    """A small repository with one reviewed call site."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        self.allow = {'hosts': {'api.vendor.com': {'connections': ['vendor']}, 'docs.vendor.com': {'reason': 'link'}},
                      'callSites': {'app/a.py': {'connections': ['vendor'], 'primitives': ['requests'],
                                                 'hosts': ['api.vendor.com']}}}
        self._write('app/a.py', "import requests\nURL = 'https://api.vendor.com'\n")
        self._write('page.html', '<a href="https://docs.vendor.com">x</a>')
        self._write(scan.CONNECTIONS, json.dumps([{'id': 'vendor'}]))

    def _write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')

    def _run(self):
        self._write(scan.ALLOWLIST, json.dumps(self.allow))
        subprocess.run(['git', '-C', str(self.root), 'add', '.'], check=True)
        return _quiet(scan.main, ['--root', str(self.root)])

    def test_reviewed_source_passes(self):
        code, out = self._run()
        self.assertEqual(code, 0, out)

    def test_new_host_fails(self):
        self._write('page.html', '<a href="https://new.vendor.com">x</a>')
        code, out = self._run()
        self.assertEqual(code, 1)
        self.assertIn('page.html: new external host new.vendor.com', out)

    def test_new_call_site_and_new_primitive_fail(self):
        self._write('app/b.py', 'import httpx\n')
        self._write('app/a.py', "import requests, socket\nURL = 'https://api.vendor.com'\n")
        code, out = self._run()
        self.assertEqual(code, 1)
        self.assertIn('app/b.py: new network call site (httpx)', out)
        self.assertIn('app/a.py: new network primitive socket', out)

    def test_known_host_in_another_call_site_fails(self):
        self._write('app/a.py', "import requests\nURL = 'https://docs.vendor.com'\n")
        code, out = self._run()
        self.assertEqual(code, 1)
        self.assertIn('host docs.vendor.com is new in this call site', out)

    def test_link_that_becomes_a_browser_load_fails(self):
        self._write('page.html', '<script src="https://docs.vendor.com/a.js"></script>')
        code, out = self._run()
        self.assertEqual(code, 1)
        self.assertIn('the browser loads from docs.vendor.com', out)

    def test_entry_needs_a_known_connection_or_a_reason(self):
        self.allow['hosts']['api.vendor.com'] = {'connections': ['nobody']}
        self.allow['hosts']['docs.vendor.com'] = {}
        code, out = self._run()
        self.assertEqual(code, 1)
        self.assertIn('unknown connection id "nobody"', out)
        self.assertIn('needs a connection id or a reason', out)

    def test_unreadable_source_is_not_a_pass(self):
        self._write('app/broken.py', 'def (\n')
        code, out = self._run()
        self.assertEqual(code, 2)
        self.assertIn('UNAVAILABLE', out)

    def test_missing_allow_list_is_not_a_pass(self):
        code, out = _quiet(scan.main, ['--root', str(self.root)])
        self.assertEqual(code, 2)
        self.assertIn('UNAVAILABLE', out)

    def test_left_over_entry_is_a_warning(self):
        self.allow['hosts']['old.vendor.com'] = {'reason': 'link'}
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertIn('WARNING  host old.vendor.com', out)


class ObservationReaderTests(SimpleTestCase):
    def test_names_addresses_and_programs(self):
        found = observe.read_trace(
            '1 execve("/usr/bin/git", ["git"], 0x0) = 0\n'
            '1 connect(3, {sa_family=AF_INET, sin_port=htons(53), sin_addr=inet_addr("127.0.0.53")}, 16) = 0\n'
            '1 sendmmsg(3, [{msg_hdr={msg_iov=[{iov_base="\\330\\213\\1 \\0\\1\\0\\0\\0\\0\\0\\1\\3api\\6vendor\\3com\\0\\0\\1\\0\\1", '
            'iov_len=40}]}}], 1, 0) = -1 ENETUNREACH (INJECTED)\n'
            '1 connect(4, {sa_family=AF_INET, sin_port=htons(443), sin_addr=inet_addr("192.0.2.7")}, 16) = -1\n')
        self.assertEqual(found, {'names': ['api.vendor.com'], 'addresses': ['192.0.2.7:443'], 'programs': ['git']})

    def test_search_suffix_is_dropped(self):
        self.assertEqual(observe.without_search_suffix(['a.com', 'a.com.lan.home'], ['lan.home']), ['a.com'])


class PageTests(SimpleTestCase):
    def test_check_fails_when_the_page_is_old_or_missing_its_input(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(_quiet(page.main, ['--check', '--root', folder])[0], 2)
            for path in (page.CONNECTIONS, page.OBSERVATION):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text((ROOT / path).read_text(encoding='utf-8'), encoding='utf-8')
            self.assertEqual(_quiet(page.main, ['--check', '--root', folder])[0], 1)
            self.assertEqual(_quiet(page.main, ['--root', folder])[0], 0)
            self.assertEqual(_quiet(page.main, ['--check', '--root', folder])[0], 0)


class RepositoryTests(SimpleTestCase):
    def test_no_unreviewed_destination(self):
        code, out = _quiet(scan.main, [])
        if code == 2 and 'CalledProcessError' in out:
            self.skipTest('not a git checkout')
        self.assertEqual(code, 0, out)

    def test_page_is_current(self):
        code, out = _quiet(page.main, ['--check'])
        self.assertEqual(code, 0, out)

    def test_every_connection_has_a_call_site_or_host(self):
        ids = {c['id'] for c in json.loads((ROOT / scan.CONNECTIONS).read_text(encoding='utf-8'))}
        allow = json.loads((ROOT / scan.ALLOWLIST).read_text(encoding='utf-8'))
        linked = {c for kind in ('hosts', 'callSites') for e in allow[kind].values() for c in e.get('connections', ())}
        # Not visible to the scanner: the extension and the app call an address the user enters; the database and
        # Redis are Django settings; the online country lookup and the rest are found through their hosts.
        self.assertEqual(ids - linked, {'browser-extension', 'mobile-app', 'local-services'})
