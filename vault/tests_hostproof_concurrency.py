"""High-security vault under concurrency, across worker processes — roadmap 151.23.

Real separate processes (= gunicorn workers), each with real threads on their
own connections, on one file SQLite database with the production connection
options (WAL, BEGIN IMMEDIATE, busy timeout): a copy of the migrated test
database made with the sqlite3 backup API, as in
vault.tests_lockdown.MultiProcessLockdownTests (whose worker harness this
reuses). Everything goes through the real views and the real audit.

* one approved single-use "open high-security entry" request, eight fetches at
  the same instant from two workers (four threads each): exactly one gets the
  ciphertext, exactly one disclosure audit row, the others 403;
* M-of-N recovery: the requester collects the released shares from two
  workers at once: they are delivered exactly once;
* the metadata policy (151.17) changed in one worker applies to the next write
  in another worker without a restart (the policy generation).

MySQL / MariaDB is not run here (CI only: .github/workflows with the MariaDB
service); SQLite serialises writers with BEGIN IMMEDIATE, MariaDB with row
locks (select_for_update), which these tests do not exercise.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import textwrap
import time

from django.db import connections
from django.test import SimpleTestCase

from vault.tests_lockdown import _SETTINGS, WORKTREE, _Worker

_WORKER = textwrap.dedent(r'''
    import json, os, sys, threading, time
    os.environ['DJANGO_SETTINGS_MODULE'] = 'wp10_worker_settings'
    sys.path.insert(0, os.environ['WP10_WORKTREE'])
    import django
    django.setup()
    from django.contrib.auth.models import User
    from django.db import connection
    from django.test import Client
    from django.urls import reverse
    from django.utils import timezone
    from datetime import timedelta
    import hashlib

    from accounts.models import Membership, Role, RoleTemplate
    from audit.models import AuditLog
    from core.models import Organization
    from vault import raw_columns
    from vault.models import Password, VaultRevealRequest
    from vault.models_hostproof import VaultRecoveryShareRelease
    from vault.tests_hostproof import BrowserKey, _post_json, encrypt_item, open_sealed, seal

    SECRET = 'synthetic-151-23-worker-secret'
    PW = 'pw-151-23-worker!'

    def client(username):
        c = Client()
        c.force_login(User.objects.get(username=username))
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = Organization.objects.get(slug='c15123').pk
        s['tech_access_reauth_at'] = int(timezone.now().timestamp())
        s.save()
        return c

    def ok(r):
        assert r.status_code == 200, (r.status_code, r.content[:300])
        return r.json() if r['Content-Type'].startswith('application/json') else None

    def setup():
        org = Organization.objects.create(name='C 151.23', slug='c15123')
        tpl = RoleTemplate.objects.create(name='c15123', vault_view=True, vault_view_password=True,
                                          vault_create=True, vault_edit=True)
        users = {}
        for n in ('alice', 'bob'):
            users[n] = User.objects.create_user('c15123-' + n, password=PW)
            Membership.objects.create(user=users[n], organization=org, role=Role.ADMIN, role_template=tpl)
        for n in ('admin', 'admin2'):
            users[n] = User.objects.create_superuser('c15123-' + n, 'c15123-%s@example.test' % n, PW)
        keys = {}
        for n, u in users.items():
            keys[n] = BrowserKey(u)
            ok(_post_json(client(u.username), reverse('vault:hp_enrol'), {**keys[n].record, 'acknowledge_loss': True}))
        entry = Password(organization=org, title='c15123 entry')
        entry.set_password(SECRET)
        entry.save()
        ik = os.urandom(32)
        ca = client('c15123-alice')
        body = {**encrypt_item({'password': SECRET}, ik, org.pk, entry.record_uuid, 1), 'protected_metadata': [],
                'wraps': [keys[n].wrap_item_key(ik, entry.record_uuid, 1) for n in ('alice', 'bob')]}
        ok(_post_json(ca, reverse('vault:hp_protect', args=[entry.pk]), body))
        got = ok(ca.post(reverse('vault:hp_fetch', args=[entry.pk])))
        ok(_post_json(ca, reverse('vault:hp_confirm', args=[entry.pk]),
                      {'verified': True, 'ciphertext_sha256': hashlib.sha256(got['ciphertext'].encode()).hexdigest()}))
        Password.objects.filter(pk=entry.pk).update(requires_reveal_approval=True,
                                                    policy_overrides={'approval_required': True})
        VaultRevealRequest.objects.create(
            password=entry, requester=users['bob'], organization=org, justification='synthetic 151.23 race',
            status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1),
            approvals_received=1, approvals_required=1, channel='web', action='hp_fetch')
        # M-of-N recovery key, 2 of 2 (admin, admin2); Alice opted in; admin asks, admin2 releases.
        rk = BrowserKey(users['admin'])
        shares = []
        for i, n in enumerate(('admin', 'admin2'), start=1):
            k, u = keys[n], users[n]
            aad = 'cs0r-hp-share-1|1|%s|%s|%s|2|2' % (rk.fingerprint, u.pk, k.fingerprint)
            shares.append({'user_id': u.pk, 'fingerprint': k.fingerprint, 'index': i,
                           'sealed_share': seal(bytes([i]) + os.urandom(64), k.public_b64, aad)})
        cad = client('c15123-admin')
        ok(_post_json(cad, reverse('vault:hp_recovery_key_create'),
                      {'mode': 'split', 'version': 1, 'public_key': rk.public_b64, 'fingerprint': rk.fingerprint,
                       'threshold': 2, 'share_count': 2, 'shares': shares, 'custodians_informed': True}))
        a = users['alice']
        wrap = seal(keys['alice'].pkcs8(), rk.public_b64, 'cs0r-hp-rec-1|%s|1|%s' % (a.pk, rk.fingerprint))
        ok(_post_json(ca, reverse('vault:hp_rewrap'), {'version': 1, 'recovery_wrapped_private_key': wrap,
                                                      'recovery_key_fingerprint': rk.fingerprint}))
        rid = ok(_post_json(cad, reverse('vault:hp_recovery_request'),
                            {'target_user_id': a.pk, 'reason': 'synthetic 151.23 forgotten passphrase'}))['id']
        c2 = client('c15123-admin2')
        m = ok(c2.get(reverse('vault:hp_recovery_request_material', args=[rid])))
        k2 = keys['admin2']
        share = open_sealed(m['share']['sealed_share'], k2.private, k2.public_b64,
                            'cs0r-hp-share-1|1|%s|%s|%s|2|2' % (rk.fingerprint, users['admin2'].pk, k2.fingerprint))
        req_fp = keys['admin'].fingerprint
        sealed = seal(share, keys['admin'].public_b64, 'cs0r-hp-release-1|%s|%s|%s|%s|%s' % (
            rid, rk.fingerprint, users['admin2'].pk, users['admin'].pk, req_fp))
        ok(_post_json(c2, reverse('vault:hp_recovery_request_release', args=[rid]),
                      {'sealed_for_requester': sealed, 'requester_fingerprint': req_fp}))
        plain = Password(organization=org, title='c15123 plain', username='c15123-user')
        plain.set_password('x')
        plain.save()
        return {'entry': entry.pk, 'request': rid, 'plain': plain.pk}

    def at(t):
        delay = float(t) - time.time()
        if delay > 0:
            time.sleep(delay)

    def fetch_threads(n, t, pk):
        clients = [client('c15123-bob') for _ in range(n)]
        out = [None] * n
        sent = [None] * n
        def run(i):
            try:
                at(t)
                sent[i] = time.time()
                out[i] = clients[i].post(reverse('vault:hp_fetch', args=[pk])).status_code
            except Exception as e:
                out[i] = 'error %s' % type(e).__name__
            finally:
                connection.close()
        ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        for x in ts: x.start()
        for x in ts: x.join(120)
        return out, sent

    for line in sys.stdin:
        cmd = line.split()
        if not cmd:
            continue
        out = {}
        if cmd[0] == 'setup':
            out = setup()
        elif cmd[0] == 'ready':
            out['users'] = User.objects.filter(username__startswith='c15123-').count()
        elif cmd[0] == 'fetch':
            out['statuses'], out['sent'] = fetch_threads(int(cmd[1]), cmd[2], int(cmd[3]))
            out['late'] = time.time() > float(cmd[2]) + 60
        elif cmd[0] == 'collect':
            c = client('c15123-admin')
            at(cmd[1])
            r = _post_json(c, reverse('vault:hp_recovery_request_collect', args=[int(cmd[2])]), {})
            out['status'] = r.status_code
            out['releases'] = len(r.json().get('releases', [])) if r.status_code == 200 else 0
            out['sealed'] = sum(1 for x in r.json().get('releases', []) if x.get('sealed')) if r.status_code == 200 else 0
        elif cmd[0] == 'policy':
            from vault.models_metadata import VaultMetadataPolicy
            from vault.generation import bump_policy_generation
            VaultMetadataPolicy.objects.update_or_create(pk=1, defaults={'encrypted_fields': cmd[1:]})
            bump_policy_generation()
        elif cmd[0] == 'save_plain':
            p = Password.objects.get(pk=int(cmd[1]))
            p.username = 'c15123-user'
            p.save()
            raw = raw_columns.stored_value(Password, p.pk, 'username')
            out['sealed'] = raw.startswith('enc2$')
            out['bidx'] = bool(Password.objects.get(pk=p.pk).username_bidx)
        elif cmd[0] == 'counts':
            out['disclosures'] = AuditLog.objects.filter(extra_data__operation='credential_disclosure',
                                                         object_id=int(cmd[1])).count()
            out['delivered'] = VaultRecoveryShareRelease.objects.filter(delivered_at__isnull=False).count()
            out['undelivered'] = VaultRecoveryShareRelease.objects.exclude(sealed_for_requester='').count()
        print(json.dumps(out), flush=True)
''')


class MultiWorkerHostProofTests(SimpleTestCase):
    databases = {'default'}

    def setUp(self):
        if connections['default'].vendor != 'sqlite':
            self.skipTest('multi-process copy of a SQLite file database (SQLite-specific); MariaDB runs in CI')
        self.tmp = tempfile.mkdtemp(prefix='hp-15123-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        db = os.path.join(self.tmp, 'workers.sqlite3')
        conn = connections['default']
        conn.ensure_connection()
        dst = sqlite3.connect(db)
        conn.connection.backup(dst)
        dst.execute('PRAGMA journal_mode=WAL')
        dst.close()
        with open(os.path.join(self.tmp, 'wp10_worker_settings.py'), 'w') as fh:
            fh.write(_SETTINGS)
        script = os.path.join(self.tmp, 'worker.py')
        with open(script, 'w') as fh:
            fh.write(_WORKER)
        env = dict(os.environ)
        env.update({'WP10_DB': db, 'WP10_SCRIPT': script, 'WP10_TMP': self.tmp, 'WP10_WORKTREE': WORKTREE,
                    'WP10_SECRET': 'unused',
                    'PYTHONPATH': os.pathsep.join([self.tmp, WORKTREE] + [p for p in sys.path if p])})
        env.pop('DJANGO_SETTINGS_MODULE', None)
        self.env = env
        self.w1, self.w2 = _Worker(env), _Worker(env)
        self.addCleanup(self.w2.close)
        self.addCleanup(self.w1.close)
        self.ids = self.w1.ask('setup', timeout=600)
        self.assertEqual(self.w2.ask('ready')['users'], 4)

    def _both(self, line1, line2, timeout=300):
        """Send one command to each worker and collect both answers (they run at once)."""
        import threading
        box = {}
        t = threading.Thread(target=lambda: box.update(a=self.w1.ask(line1, timeout)))
        t.start()
        box['b'] = self.w2.ask(line2, timeout)
        t.join(timeout)
        return box['a'], box['b']

    def test_single_use_open_is_claimed_once_across_workers_and_threads(self):
        start = time.time() + 25
        pk = self.ids['entry']
        a, b = self._both(f'fetch 4 {start} {pk}', f'fetch 4 {start} {pk}')
        statuses = a['statuses'] + b['statuses']
        # every fetch was sent after the common start time (none fell behind it)
        self.assertTrue(all(t >= start - 0.05 for t in a['sent'] + b['sent']), (start, a['sent'], b['sent']))
        self.assertEqual(len(statuses), 8)
        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertEqual(statuses.count(403), 7, statuses)
        self.assertEqual(self.w1.ask(f'counts {pk}')['disclosures'], 2, 'one at protect-verify, one race winner')

    def test_released_shares_are_delivered_once_across_workers(self):
        start = time.time() + 25
        rid = self.ids['request']
        a, b = self._both(f'collect {start} {rid}', f'collect {start} {rid}')
        winners = [x for x in (a, b) if x['status'] == 200]
        self.assertEqual(len(winners), 1, (a, b))
        self.assertEqual((winners[0]['releases'], winners[0]['sealed']), (1, 1))
        loser = a if winners[0] is b else b
        self.assertEqual(loser['status'], 409)
        counts = self.w2.ask(f'counts {self.ids["entry"]}')
        self.assertEqual((counts['delivered'], counts['undelivered']), (1, 0))

    def test_metadata_policy_changed_in_one_worker_applies_in_the_other(self):
        pk = self.ids['plain']
        self.assertEqual(self.w1.ask(f'save_plain {pk}'), {'sealed': False, 'bidx': False})
        self.w2.ask('policy username')
        self.assertEqual(self.w1.ask(f'save_plain {pk}'), {'sealed': True, 'bidx': True})
        self.w2.ask('policy')
        self.assertEqual(self.w1.ask(f'save_plain {pk}'), {'sealed': False, 'bidx': False})
