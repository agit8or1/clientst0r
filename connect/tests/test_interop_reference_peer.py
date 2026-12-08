"""Integration: Clientst0r against the PUBLIC reference peer of the agit8or-connect repository
(scripts/connect_interop/reference_peer_run.py, roadmap 79.23), over real HTTPS on 127.0.0.1 with a per-run
test CA, plus the public TypeScript SDK as the peer's calling side when Node >= 22.18 is installed.

The run is skipped unless CONNECT_INTEROP=1 and a checkout of the public repository is found
(AGIT8OR_CONNECT_PUBLIC, default: agit8or-connect-public next to this repository):

    CONNECT_INTEROP=1 AGIT8OR_CONNECT_PUBLIC=/path/to/agit8or-connect-public DB_ENGINE=sqlite3 \\
        venv/bin/python manage.py test connect.tests.test_interop_reference_peer

The fast test below checks the worker wrapper's source-address binding on its own.
"""
import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

from django.conf import settings
from django.test import SimpleTestCase

HARNESS = os.path.join(settings.BASE_DIR, 'scripts', 'connect_interop')
PUBLIC = os.environ.get('AGIT8OR_CONNECT_PUBLIC') or os.path.join(os.path.dirname(str(settings.BASE_DIR)),
                                                                  'agit8or-connect-public')


class WorkerSourceBindingTests(SimpleTestCase):
    """The reference peer's outbound connections to 127.0.0.1 leave from its own loopback alias, so the
    harness NAT reports the peer's simulated address to Clientst0r's source policy."""

    def test_connections_leave_from_the_alias(self):
        real = socket.create_connection
        self.addCleanup(setattr, socket, 'create_connection', real)
        os.environ['INTEROP_SOURCE'] = '127.0.0.14'
        self.addCleanup(os.environ.pop, 'INTEROP_SOURCE', None)
        spec = importlib.util.spec_from_file_location('_refpeer_worker_test', os.path.join(HARNESS,
                                                                                           'refpeer_worker.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        srv = socket.socket()
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        seen = {}

        def accept():
            c, addr = srv.accept()
            seen['addr'] = addr
            c.close()
        t = threading.Thread(target=accept)
        t.start()
        s = socket.create_connection(('127.0.0.1', srv.getsockname()[1]), 5)
        s.close()
        t.join(5)
        self.assertEqual(seen['addr'][0], '127.0.0.14')
        self.assertIs(mod._real_create_connection, real)


@unittest.skipUnless(os.environ.get('CONNECT_INTEROP') == '1', 'set CONNECT_INTEROP=1 to run the reference-peer '
                                                                'interoperability run (several minutes)')
@unittest.skipUnless(os.path.isdir(os.path.join(PUBLIC, 'python', 'agit8or_connect', 'harness')),
                     f'public agit8or-connect checkout not found at {PUBLIC} (set AGIT8OR_CONNECT_PUBLIC)')
class ReferencePeerInterop(SimpleTestCase):
    def test_reference_peer_run_passes(self):
        out = tempfile.mkdtemp(prefix='refpeer-report-')
        env = dict(os.environ, AGIT8OR_CONNECT_PUBLIC=PUBLIC)
        r = subprocess.run([sys.executable, os.path.join(HARNESS, 'reference_peer_run.py'), '--out', out],
                           cwd=str(settings.BASE_DIR), capture_output=True, text=True, timeout=3600, env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-4000:])
