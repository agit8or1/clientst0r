#!/usr/bin/env python3
"""Reference-peer interoperability run (roadmap 79.23): one real Clientst0r installation and the PUBLIC
reference peer of the agit8or-connect repository (an implementation that shares no code with Clientst0r's
connect app), over real HTTPS on 127.0.0.1 with a per-run test-only CA. Optionally the public TypeScript SDK
acts as the reference peer's calling side (second implementation).

    cd <repo> && AGIT8OR_CONNECT_PUBLIC=/path/to/agit8or-connect-public DB_ENGINE=sqlite3 \\
        venv/bin/python scripts/connect_interop/reference_peer_run.py [--out DIR] [--keep] [--template-cache DIR]

  * Clientst0r: the same throwaway installation, gunicorn over HTTPS, admin pages driven over HTTPS with
    password + TOTP re-authentication, management commands and simulated private addresses as run.py
    (infra.py, netshim.py, browser.py).
  * Reference peer: ``agit8or_connect.harness.peer`` from the public repository, unchanged, two worker
    processes over HTTPS (SO_REUSEPORT, shared SQLite stores, encrypted key state), started through
    refpeer_worker.py. Its administrator actions go through the worker's control endpoint.
  * TypeScript: ts_peer_client.ts imports the public SDK (``<public>/typescript/src``) with Node >= 22.18;
    the step is skipped (not passed) without Node.

Writes refpeer-<stamp>.json / .md under --out; exit status 0 only when every step passed.
Nothing touches the deployment: no .env, no production database, nothing bound outside 127.0.0.1.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import infra  # noqa: E402
import pki  # noqa: E402
import run as base  # noqa: E402
import scenario as sc  # noqa: E402
from browser import UI, messages  # noqa: E402
from run import ALIAS, Abort, brief, check, conn_row, now_iso, q, uuid_text  # noqa: E402

LABEL = 'local real-network (127.0.0.1, test CA) — Clientst0r <-> public reference peer'
SIM_A = '10.231.0.1'
SIM_R = '10.231.0.3'
ALIAS_R = '127.0.0.14'
MOVED_SIM = '10.231.0.23'
R_HOST = 'r.interop.test'
SCOPES = base.SCOPES
WORKERS = 2
API = '/connect/v1'
DISCOVERY = '/.well-known/agit8or-connect'


def public_repo():
    return os.environ.get('AGIT8OR_CONNECT_PUBLIC') or os.path.join(os.path.dirname(infra.REPO),
                                                                    'agit8or-connect-public')


class RefPeer:
    """The reference peer's worker processes and its administrator control channel."""

    def __init__(self, run_dir, net, pki_out, ca_pem, clientst0r):
        self.dir = os.path.join(run_dir, 'refpeer')
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.port = infra.free_port()
        self.base = f'https://{R_HOST}'              # port 443, forwarded to self.port by the harness
        self.pki, self.ca_pem, self.procs = pki_out, ca_pem, []
        self.py_root = os.path.join(public_repo(), 'python')
        self.resolver_file = os.path.join(self.dir, 'resolver.json')
        self.write_resolver({clientst0r.host: [clientst0r.sim_ip]})
        net.data['hosts'][R_HOST] = [SIM_R]
        net.data['nat'][ALIAS_R] = SIM_R
        net.data['ports'][SIM_R] = self.port
        net.save()
        mk = os.path.join(self.dir, 'master-keys.json')
        pki.write(mk, json.dumps({'current': 'mk1', 'keys': {'mk1': _master_key()}}).encode())
        crt, key = pki_out['r']
        self.cfg = {
            'name': 'Interop reference peer', 'base_url': self.base, 'listen_port': self.port,
            'cert_file': crt, 'key_file': key, 'database': os.path.join(self.dir, 'connect.db'),
            'state_dir': self.dir, 'master_key_file': mk, 'nonce_secret_hex': os.urandom(32).hex(),
            'control_token': os.urandom(16).hex(), 'resolver_file': self.resolver_file,
            'dial_ports': {clientst0r.sim_ip: clientst0r.port}, 'extensions': True,
            'approved_destinations': [{'origin': clientst0r.base, 'host': clientst0r.host, 'port': 443,
                                       'addresses': [f'{clientst0r.sim_ip}/32'], 'ca_pem': ca_pem}],
        }
        self.cfg_file = os.path.join(self.dir, 'config.json')
        self.save_cfg()

    def save_cfg(self):
        with open(self.cfg_file, 'w') as f:
            json.dump(self.cfg, f)

    def write_resolver(self, mapping):
        tmp = self.resolver_file + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(mapping, f)
        os.replace(tmp, self.resolver_file)

    def env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('DJANGO_', 'AGIT8OR_', 'DB_'))}
        env.update({'PYTHONPATH': self.py_root, 'INTEROP_SOURCE': ALIAS_R, 'PYTHONDONTWRITEBYTECODE': '1'})
        return env

    def _cmd(self, *args):
        return [sys.executable, os.path.join(HERE, 'refpeer_worker.py'), *args]

    def init(self):
        r = subprocess.run(self._cmd('--init', self.cfg_file), cwd=self.dir, env=self.env(), capture_output=True,
                           text=True, timeout=120)
        if r.returncode != 0 or 'initialised' not in r.stdout:
            raise RuntimeError(f'reference peer init failed: {r.stderr[-3000:]}')

    def start(self, cert=None):
        crt, key = cert or self.pki['r']
        self.cfg.update(cert_file=crt, key_file=key)
        self.save_cfg()
        log = open(os.path.join(self.dir, 'workers.log'), 'ab')
        for _ in range(WORKERS):
            proc = subprocess.Popen(self._cmd(self.cfg_file), cwd=self.dir, env=self.env(), stdout=subprocess.PIPE,
                                    stderr=log, text=True, start_new_session=True)
            line = proc.stdout.readline().strip()
            if line != 'ready':
                proc.kill()
                raise RuntimeError(f'reference peer worker did not start; see {log.name}')
            self.procs.append(proc)

    def stop(self):
        for proc in self.procs:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(10)
            proc.stdout.close()
        self.procs = []

    def restart(self, cert=None):
        self.stop()
        self.start(cert)

    def op(self, op, **args):
        ctx = ssl.create_default_context(cafile=self.pki['ca'])
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        c = http.client.HTTPSConnection(R_HOST, self.port, context=ctx, timeout=90)
        c.sock = ctx.wrap_socket(socket.create_connection(('127.0.0.1', self.port), 90), server_hostname=R_HOST)
        try:
            c.request('POST', '/_harness/op', body=json.dumps({'op': op, 'args': args}).encode(),
                      headers={'Authorization': f'Bearer {self.cfg["control_token"]}',
                               'Content-Type': 'application/json'})
            r = c.getresponse()
            body = r.read()
        finally:
            c.close()
        check(r.status == 200, f'reference peer control {op}', status=r.status, body=body[:300])
        return json.loads(body)

    def ok(self, op, **args):
        out = self.op(op, **args)
        check(out.get('ok'), f'reference peer {op}', out=out)
        return out['result']


def _master_key():
    import base64
    return base64.b64encode(os.urandom(32)).decode()


class RefHarness(base.Harness):
    def build(self):
        r = self.report
        with r.step('S01', 'Per-run test CA and certificates for Clientst0r and the reference peer',
                    critical=True) as st:
            self.pki = pki.build(os.path.join(self.run_dir, 'pki'), {'a': 'a.interop.test', 'r': R_HOST})
            with open(self.pki['ca']) as f:
                self.ca_pem = f.read()
            st.detail['ca_sha256'] = hashlib.sha256(self.ca_pem.encode()).hexdigest()
            st.detail['system_trust_store_modified'] = False
        with r.step('S02', 'Throwaway Clientst0r installation and reference peer (public repository, unchanged '
                           'HTTPS worker, separate stores)', critical=True) as st:
            check(os.path.isdir(os.path.join(public_repo(), 'python', 'agit8or_connect', 'harness')),
                  'public agit8or-connect checkout with python/agit8or_connect/harness', path=public_repo())
            self.net = infra.Network(os.path.join(self.run_dir, 'net.json'))
            self.net.data['nat'][ALIAS['rogue']] = base.ROGUE_SIM
            self.insts['a'] = infra.Installation(self.run_dir, 'a', SIM_A, ALIAS['a'], self.net, self.pki, workers=3)
            infra.copy_db(self._template(), self.insts['a'].db)
            self.ref = RefPeer(self.run_dir, self.net, self.pki, self.ca_pem, self.insts['a'])
            self.ref.init()
            st.detail['public_repo'] = {'path': public_repo(), 'commit': _git(public_repo())}
            st.detail['reference_peer'] = {'public_url': self.ref.base, 'simulated_address': SIM_R,
                                           'loopback_source': ALIAS_R, 'workers': WORKERS,
                                           'listen': f'127.0.0.1:{self.ref.port}'}
        with r.step('S03', 'Seed Clientst0r administrators (password + TOTP) and customers', critical=True) as st:
            self.seed = {'a': self.insts['a'].shell(base.SEED_CODE % {'side': 'A', 'pw1': base.PASSWORDS['admin1'],
                                                                       'pw2': base.PASSWORDS['admin2']})}
            st.detail['customers'] = self.seed['a']['orgs']

    def cleanup(self):
        try:
            self.ref.stop()
        except Exception as e:      # keep cleaning up
            infra.log(f'stop reference peer: {e}')
        super().cleanup()


def _git(path):
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=path, capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except Exception:
        return 'unknown'


def _protected(h, resp, st, key):
    loc = resp.headers.get('Location', '')
    if '/technician-access/changes/' in loc:
        pk = int(re.search(r'/changes/(\d+)/', loc).group(1))
        st.detail[key] = pk
        h.b[('a', 'admin1')].confirm_protected(pk)
        h.b[('a', 'admin2')].approve_protected(pk)


def _commit_until_active(h, pk, st):
    a1 = h.b[('a', 'admin1')]
    runs = []
    for attempt in range(4):
        row = conn_row(h.insts['a'], pk=pk)
        if row['state'] == 'active':
            break
        a1.post(UI + f'{pk}/', {'op': 'commit_test'})
        row = conn_row(h.insts['a'], pk=pk)
        lt = json.loads(row['last_test'] or '{}')
        runs.append({'attempt': attempt, 'state': row['state'], 'last_error': row['last_error'],
                     'failed_checks': [c.get('id') for c in lt.get('checks', []) if not c.get('ok')],
                     'messages': messages(a1.get(UI + f'{pk}/').text)[:2]})
    st.detail['commit_tests'] = runs
    row = conn_row(h.insts['a'], pk=pk)
    st.detail['a'] = brief(row)
    check(row['state'] == 'active' and row['health'] == 'connected', 'Clientst0r Connected', row=brief(row),
          runs=runs)


def _a_row(h):
    return conn_row(h.insts['a'], pk=h.ctx['conn_a'])


def _ref_conn(h):
    return h.ref.ok('info')['connections'][h.ctx['conn_r']]


def scenario(h):
    h.build()
    r, A, R = h.report, h.insts['a'], h.ref
    a1 = None
    acme, globex = h.seed['a']['orgs'][0], h.seed['a']['orgs'][1]
    t_acme = f'org-{acme["pk"]}'

    # --- feature flag, sign-in, default deny, installation rule -----------------------------------
    with r.step('F01', 'Connect off by default: Clientst0r discovery answers 404 to the reference peer\'s address',
                critical=True) as st:
        h.start_all(enabled=False)
        status, _ = h.raw_get('a', DISCOVERY, source=ALIAS_R)
        st.detail['discovery'] = status
        check(status == 404, 'discovery 404 while off', got=status)
    with r.step('F02', 'Clientst0r on; reference peer workers up; two administrators signed in (password + TOTP)',
                critical=True) as st:
        h.start_all(enabled=True)
        R.start()
        h.browsers()
        info = R.ok('info')
        st.detail['reference_installation'] = info['installation_id']
        h.ctx['ref_id'] = info['installation_id']
        a1 = h.b[('a', 'admin1')]
    with r.step('F03', 'Default deny: Clientst0r refuses the reference peer\'s address before authentication') as st:
        status, body = h.raw_get('a', DISCOVERY, source=ALIAS_R)
        st.detail.update(status=status, body=body[:200].decode('utf-8', 'replace'))
        check(status == 403 and b'source_not_authorised' in body, 'refused', status=status)
    with r.step('N02', 'Clientst0r allows the reference peer\'s address at the installation layer (staged change, '
                       'private flagged, second administrator for widening)', critical=True) as st:
        a1.post(UI + 'network/', {'op': 'propose_rule', 'network': SIM_R, 'action': 'allow', 'private': 'on',
                                  'description': 'Interop reference peer'})
        ch = q(A, 'SELECT id FROM connect_changes ORDER BY id DESC LIMIT 1')
        check(ch, 'change staged', page=messages(a1.get(UI + 'network/').text))
        sc.approve_connect_change(h, 'a', ch[0]['id'], st, 'a')
        rules = q(A, "SELECT network, private, status, layer FROM connect_source_rules WHERE layer = 'installation'")
        st.detail['installation_rules'] = rules
        check(any(x['network'].startswith(SIM_R) and x['status'] == 'active' for x in rules),
              'installation rule active', rules=rules)
        # Both layers must allow (connect/source_policy.py, evaluate_address): the installation rule alone opens
        # nothing. Discovery stays refused until a connection-layer rule (the pairing invitation's peer
        # sources, P01) names the peer's address.
        status, body = h.raw_get('a', DISCOVERY, source=ALIAS_R)
        st.detail['discovery_from_ref_installation_only'] = status
        check(status == 403 and b'source_not_authorised' in body,
              'installation layer alone does not open discovery', status=status)

    # --- flow 1: protocol 1 code flow, the reference peer initiates -------------------------------
    with r.step('P01', 'Code flow (reference peer initiates): Clientst0r issues a single-use code bound to the '
                       'peer\'s address; the peer pairs over HTTPS; SAS equal on both sides', critical=True) as st:
        resp = a1.post(UI + 'invite/', {'label': 'interop reference peer', 'peer_sources': SIM_R,
                                        'private_sources': 'on'})
        status, _ = h.raw_get('a', DISCOVERY, source=ALIAS_R)
        st.detail['discovery_from_ref'] = status
        check(status == 200, 'the invitation\'s pairing rule opens discovery to the peer', status=status)
        code = sc._scrape(r'data-connect-code[^>]*>([^<]+)<', resp.text, 'pairing code') \
            if 'data-connect-code' in resp.text else sc._scrape(r'<code[^>]*>([A-Z0-9-]{8,})</code>', resp.text,
                                                                  'pairing code')
        out = R.ok('start_pairing', base=A.base, code=code.strip(), scopes=SCOPES)
        h.ctx['conn_r'] = out['connection_id']
        row = conn_row(A, remote=h.ctx['ref_id'])
        check(row is not None, 'Clientst0r recorded the pairing request')
        h.ctx['conn_a'] = uuid_text(row['id'])
        st.detail.update(ref=out, a=brief(row))
        preq = q(A, 'SELECT id FROM connect_pairing_requests WHERE connection_id = ?', (row['id'],))[0]['id']
        h.ctx['preq'] = uuid_text(preq)
        page = a1.get(UI + f'requests/{h.ctx["preq"]}/')
        sas_a = sc._scrape(r'data-connect-sas>([^<]+)<', page.text, 'comparison code').strip()
        st.detail['sas'] = {'clientst0r': sas_a, 'reference_peer': out['sas']}
        check(_norm(sas_a) == _norm(out['sas']) and len(_norm(sas_a)) >= 6, 'SAS equal', a=sas_a, r=out['sas'])
        again = R.op('start_pairing', base=A.base, code=code.strip(), scopes=SCOPES)
        st.detail['code_reuse'] = again
        check(not again.get('ok'), 'a used code cannot pair again', out=again)
    with r.step('P02', 'Clientst0r looks the peer up (its discovery over HTTPS, test CA) and approves scopes and '
                       'the customer mapping', critical=True) as st:
        path = UI + f'requests/{h.ctx["preq"]}/'
        resp = a1.post(path, {'op': 'lookup', 'allow_private': 'on', 'ca_pem': h.ca_pem})
        check(resp.status_code == 302, 'lookup', status=resp.status_code, page=messages(resp.text))
        resp = a1.post(path, {'op': 'approve', 'scopes': SCOPES, 'requested_scopes': SCOPES, 'allow_private': 'on',
                              'ca_pem': h.ca_pem, 'destination_addresses': SIM_R, 'grant_rows': '1',
                              'org_0': str(acme['pk']), 'tenant_0': 'cust-1',
                              'scope_0': ['customers:read', 'events:publish']})
        _protected(h, resp, st, 'second_admin')
        row = _a_row(h)
        st.detail['a'] = brief(row)
        check(row['state'] not in ('awaiting_local_approval', 'revoked', 'failed'), 'approved', row=brief(row),
              page=messages(a1.get(path).text))
    with r.step('P03', 'Reference peer polls the signed result and accepts (what Clientst0r may do, customer '
                       'mapping)', critical=True) as st:
        st.detail['poll'] = R.ok('poll', connection_id=h.ctx['conn_r'])
        check(st.detail['poll']['status'] == 'approved', 'approved result verified by the peer')
        st.detail['accept'] = R.ok('accept_grants', connection_id=h.ctx['conn_r'], scopes=SCOPES, tenant_grants=[
            {'remote_tenant': t_acme, 'local_tenant': 'cust-1', 'scopes': ['customers:read', 'events:publish']}])
        st.detail['ref'] = _ref_conn(h)
        check(st.detail['ref']['state'] == 'active', 'peer active')
    with r.step('P04', 'Clientst0r commit test (connection test + diagnostics) until Connected', critical=True) as st:
        _commit_until_active(h, h.ctx['conn_a'], st)

    _live(h, acme, globex, t_acme)
    _ts(h, acme)
    _outage(h)
    _security(h)
    _controls(h, acme)
    _code_flow_clientst0r_initiates(h, acme, t_acme)


def _norm(s):
    return re.sub(r'[^0-9A-Za-z]', '', s or '')


def _live(h, acme, globex, t_acme):
    r, A, R = h.report, h.insts['a'], h.ref
    with r.step('L01', 'Authenticated API calls both ways (private_key_jwt + DPoP, tenant-scoped resource)') as st:
        out = h.connect_shell('a', sc.API_CALL % {'pk': h.ctx['conn_a'], 'org': acme['pk']})
        st.detail['clientst0r_to_ref'] = out
        check(out['customers_current']['status'] == 200 and out['customers_current']['body']['name'] == 'Customer One',
              'Clientst0r reads its mapped customer at the peer', out=out)
        check([t['name'] for t in out['customers']['body']['tenants']] == ['Customer One'],
              'only the granted customer listed', out=out)
        rc = R.ok('call', connection_id=h.ctx['conn_r'], url=A.base + API + '/customers/current', tenant='cust-1')
        rl = R.ok('call', connection_id=h.ctx['conn_r'], url=A.base + API + '/customers')
        st.detail['ref_to_clientst0r'] = {'current': rc, 'list': rl}
        check(rc['status'] == 200 and rc['body'].get('name') == acme['name'], 'peer reads its mapped customer',
              out=rc)
        check([t['name'] for t in (rl['body'] or {}).get('tenants', [])] == [acme['name']],
              'only the granted customer listed to the peer', out=rl)
    with r.step('L02', 'Signed events both ways: peer -> Clientst0r stored against the mapped customer; '
                       'Clientst0r -> peer through the delivery queue') as st:
        sent = [R.ok('send_event', connection_id=h.ctx['conn_r'], type='alert.raised', tenant='cust-1',
                     data={'alert_id': f'L02-r-{i}'}) for i in range(2)]
        got = q(A, 'SELECT e.event_type, o.name AS customer FROM connect_inbound_events e LEFT JOIN '
                   'connect_tenant_grants g ON g.id = e.tenant_grant_id LEFT JOIN organizations o ON '
                   'o.id = g.organization_id WHERE e.connection_id = ?', (h.ctx['conn_a'].replace('-', ''),))
        st.detail['ref_to_clientst0r'] = {'sent': sent, 'stored': got}
        check(all(s['status'] in (200, 202) for s in sent), 'accepted', sent=sent)
        check(len([g for g in got if g['event_type'] == 'alert.raised' and g['customer'] == acme['name']]) >= 2,
              'stored for the mapped customer', got=got)
        h.connect_shell('a', sc.ENQUEUE % {'pk': h.ctx['conn_a'], 'n': 2, 'prefix': 'L02-a'})
        out = A.manage('connect_deliver_events')
        evs = R.ok('events', connection_id=h.ctx['conn_r'])['events']
        st.detail['clientst0r_to_ref'] = {'delivery': out.stdout.strip()[-300:], 'received': evs}
        mine = [e for e in evs if str(e['data'].get('alert_id', '')).startswith('L02-a')]
        check(len(mine) == 2 and all(e['tenant'] == t_acme for e in mine), 'peer received both, tenant mapped',
              evs=evs)
    with r.step('L03', 'Clientst0r health check (monitor command) against the peer: Connected') as st:
        st.detail['monitor'] = h.monitor('a')
        row = _a_row(h)
        st.detail['a'] = brief(row)
        check(row['state'] == 'active' and row['health'] == 'connected', 'connected', row=brief(row))
    with r.step('L04', 'Replay both ways: the same DPoP proof sent twice — the second is refused') as st:
        pr = R.ok('probe', connection_id=h.ctx['conn_r'], url=A.base + API + '/customers/current', granted='cust-1',
                  other_tenants={'ungranted_peer_tenant': 'cust-2', 'unknown': 'org-999999'})
        pa = h.connect_shell('a', sc.PROBES % {'pk': h.ctx['conn_a'], 'granted': t_acme,
                                                 'ungranted': f'org-{globex["pk"]}', 'peer_id': 'cust-2'})
        h.ctx.update(probe_r=pr, probe_a=pa)
        st.detail.update(ref_to_clientst0r={k: pr[k] for k in ('first', 'replayed')},
                         clientst0r_to_ref={k: pa[k] for k in ('first', 'replayed')})
        check(pr['first']['status'] == 200 and pr['replayed']['status'] in (400, 401, 403), 'Clientst0r refuses '
              'the replay', out=pr)
        check(pa['first']['status'] == 200 and pa['replayed']['status'] in (400, 401, 403), 'peer refuses the '
              'replay', out=pa)
    with r.step('L05', 'Cross-tenant both ways: tenants never granted are refused without data') as st:
        pr, pa = h.ctx['probe_r'], h.ctx['probe_a']
        st.detail.update(ref_to_clientst0r={k: pr[k] for k in ('ungranted_peer_tenant', 'unknown')},
                         clientst0r_to_ref={k: pa[k] for k in ('ungranted_customer_of_ours', 'peer_side_tenant_id')})
        for out in (pr['ungranted_peer_tenant'], pr['unknown'], pa['ungranted_customer_of_ours'],
                    pa['peer_side_tenant_id']):
            check(out['status'] in (403, 404) and 'Globex' not in json.dumps(out['body'])
                  and 'Customer Two' not in json.dumps(out['body']), 'refused without data', out=out)
    with r.step('L06', 'Source policy at Clientst0r: an unknown address is refused before authentication; the '
                       'peer\'s address is admitted') as st:
        rogue = h.raw_get('a', DISCOVERY, source=ALIAS['rogue'])
        peer = h.raw_get('a', DISCOVERY, source=ALIAS_R)
        st.detail.update(rogue=rogue[0], peer=peer[0])
        check(rogue[0] == 403 and b'source_not_authorised' in rogue[1], 'rogue refused')
        check(peer[0] == 200, 'peer admitted')


def _ts(h, acme):
    r, A, R = h.report, h.insts['a'], h.ref
    node = shutil.which('node')
    sdk = os.path.join(public_repo(), 'typescript', 'src', 'index.ts')
    with r.step('T01', 'Second implementation: the public TypeScript SDK as the peer\'s calling side against '
                       'Clientst0r (token, API call, tenant read, replay refused, signed event, duplicate)') as st:
        if not node or not os.path.exists(sdk):
            raise _Skip(f'node ({node}) or the TypeScript SDK ({sdk}) is not available')
        ver = subprocess.run([node, '--version'], capture_output=True, text=True).stdout.strip()
        st.detail['node'] = ver
        client = R.ok('export_client', connection_id=h.ctx['conn_r'])
        cfg = {'sdk': sdk, 'client_id': client['client_id'], 'private_key_pem': client['private_key_pem'],
               'endpoints': client['endpoints'], 'installation_id': client['installation_id'],
               'remote_installation': client['remote_installation'], 'ca_pem': h.ca_pem, 'doc_ip': A.sim_ip,
               'dial_port': A.port, 'local_address': ALIAS_R, 'tenant': 'cust-1'}
        path = os.path.join(R.dir, 'ts-client.json')
        pki.write(path, json.dumps(cfg).encode())
        out = subprocess.run([node, os.path.join(HERE, 'ts_peer_client.ts'), path], cwd=R.dir, capture_output=True,
                             text=True, timeout=180)
        os.unlink(path)
        check(out.returncode == 0, 'TypeScript client ran', stderr=out.stderr[-2000:])
        res = json.loads(out.stdout.strip().splitlines()[-1])
        st.detail['result'] = res
        check(res['token'] == 'ok' and res['test_status'] == 200, 'token + test call', res=res)
        check(res['customer_status'] == 200 and res['customer_name'] == acme['name'], 'tenant read', res=res)
        check(res['replay_status'] in (400, 401, 403), 'replayed proof refused', res=res)
        check(res['event_status'] in (200, 202) and res['event_again_status'] in (200, 202) and
              res['event'] != res['event_again'], 'event accepted once, duplicate recognised', res=res)
        n = q(A, 'SELECT COUNT(*) AS n FROM connect_inbound_events WHERE event_id = ?', (res['event_id'],))
        n = n[0]['n'] if n else 0
        if not n:
            n = q(A, "SELECT COUNT(*) AS n FROM connect_inbound_events WHERE event_id = ?",
                  (res['event_id'].replace('-', ''),))[0]['n']
        st.detail['stored'] = n
        check(n == 1, 'stored exactly once', n=n)


class _Skip(Exception):
    pass


LADDER = sc.LADDER


def _outage(h):
    r, A, R = h.report, h.insts['a'], h.ref
    with r.step('O01', 'Availability failure: reference peer stopped -> Clientst0r Degraded, then Offline with '
                       'the backoff ladder; events queued meanwhile wait') as st:
        R.stop()
        passes = []
        for i in range(6):
            out = h.monitor('a')
            passes.append([x for x in out['after'] if x['id'] == h.ctx['conn_a']])
            if _a_row(h)['health'] == 'offline':
                break
        st.detail['passes'] = passes
        row = _a_row(h)
        st.detail['a'] = brief(row)
        check(row['state'] == 'active' and row['health'] == 'offline' and row['circuit'] == 'open', 'Offline, '
              'circuit open, state active', row=brief(row))
        delays = [p[0]['scheduled_delay_s'] for p in passes]
        st.detail['scheduled_delays_s'] = delays
        check(all(sc._ladder_ok(d, min(k, len(LADDER) - 1)) for k, d in enumerate(delays)),
              'ladder with jitter', delays=delays)
        h.connect_shell('a', sc.ENQUEUE % {'pk': h.ctx['conn_a'], 'n': 3, 'prefix': 'O01'})
        A.manage('connect_deliver_events')
        evs = q(A, "SELECT status FROM connect_outbound_events WHERE connection_id = ? AND envelope LIKE '%%O01-%%'",
                (h.ctx['conn_a'].replace('-', ''),))
        st.detail['queued'] = evs
        check(len(evs) == 3 and all(e['status'] == 'queued' for e in evs), 'events wait', evs=evs)
    with r.step('O02', 'Recovery: peer restarted -> Connected without an administrator; the queue drains in '
                       'order') as st:
        R.start()
        for _ in range(4):
            h.monitor('a')
            if _a_row(h)['health'] == 'connected':
                break
        row = _a_row(h)
        st.detail['a'] = brief(row)
        check(row['state'] == 'active' and row['health'] == 'connected' and row['circuit'] == 'closed',
              'Connected again', row=brief(row))
        A.manage('connect_deliver_events')
        evs = R.ok('events', connection_id=h.ctx['conn_r'])['events']
        order = [e['data'].get('alert_id') for e in evs if str(e['data'].get('alert_id', '')).startswith('O01')]
        st.detail['order'] = order
        check(order == ['O01-0', 'O01-1', 'O01-2'], 'drained in order', order=order)


def _security(h):
    r, A, R = h.report, h.insts['a'], h.ref
    with r.step('X01', 'Security failure: the peer presents a certificate from another CA -> Clientst0r Security '
                       'Blocked with evidence, no automatic reconnect') as st:
        R.restart(cert=h.pki['r-other-ca'])
        h.monitor('a')
        row = _a_row(h)
        st.detail['after_check'] = brief(row)
        check(row['state'] == 'security_blocked', 'Security Blocked', row=brief(row))
        R.restart()
        for _ in range(2):
            h.monitor('a', due_now=False)
        row = _a_row(h)
        st.detail['after_restore'] = brief(row)
        check(row['state'] == 'security_blocked' and not row['next_check_at'], 'nothing reconnects by itself',
              row=brief(row))
    with r.step('X02', 'Administrator retest (password + TOTP) after the certificate is right again -> active') as st:
        row, msgs = sc._retest(h, 'a')
        st.detail.update(a=brief(row), messages=msgs)
        check(row['state'] == 'active', 'active', row=brief(row))
    with r.step('X03', 'Address change: the peer\'s name resolves elsewhere -> destination_changed; restored -> '
                       'blocked until re-approval and retest') as st:
        h.net.data['hosts'][R_HOST] = [MOVED_SIM]
        h.net.data['ports'][MOVED_SIM] = R.port
        h.net.save()
        try:
            h.monitor('a')
            row = _a_row(h)
            st.detail['after_move'] = brief(row)
            check(row['state'] == 'security_blocked' and row['security_block_code'] == 'destination_changed',
                  'destination_changed', row=brief(row))
        finally:
            h.net.data['hosts'][R_HOST] = [SIM_R]
            h.net.save()
        h.monitor('a', due_now=False)
        check(_a_row(h)['state'] == 'security_blocked', 'no automatic reconnect')
        row, msgs = sc._retest(h, 'a')
        st.detail['retest_without_approval'] = brief(row)
        check(row['state'] == 'security_blocked', 'retest alone stays blocked', row=brief(row))
        a1 = h.b[('a', 'admin1')]
        a1.post(UI + f'{h.ctx["conn_a"]}/', {'op': 'propose_destination', 'destination_addresses': SIM_R,
                                             'private_destination': 'on'})
        ch = q(A, "SELECT id FROM connect_changes WHERE kind = 'destination' ORDER BY id DESC LIMIT 1")
        check(ch, 'destination change staged')
        sc.approve_connect_change(h, 'a', ch[0]['id'], st, 'destination_change')
        row = _a_row(h)
        if row['state'] != 'active':
            row, _ = sc._retest(h, 'a')
        st.detail['final'] = brief(row)
        check(row['state'] == 'active', 'active after re-approval and retest', row=brief(row))


def _controls(h, acme):
    r, A, R = h.report, h.insts['a'], h.ref
    a1 = h.b[('a', 'admin1')]
    with r.step('C01', 'Kill switch on the peer: Clientst0r\'s calls answer 503 kill_switch (availability, never a '
                       'security block); released and resumed -> calls work again') as st:
        R.ok('kill_switch', engaged=True)
        st.detail['call'] = sc._call(h, 'a')
        check(st.detail['call'].get('status') == 503 and st.detail['call'].get('refused_locally') == 'kill_switch',
              '503 kill_switch', out=st.detail['call'])
        h.monitor('a')
        st.detail['a_after_check'] = brief(_a_row(h))
        check(_a_row(h)['state'] == 'active', 'not Security Blocked', row=brief(_a_row(h)))
        R.ok('kill_switch', engaged=False)
        R.ok('resume', connection_id=h.ctx['conn_r'])
        h.monitor('a')
        st.detail['after'] = sc._call(h, 'a')
        check(st.detail['after'].get('status') == 200, 'works again', out=st.detail['after'])
    with r.step('C02', 'Kill switch on Clientst0r: the peer\'s calls answer 503 kill_switch; released and '
                       'resumed -> the peer\'s calls work again') as st:
        a1.post(UI + 'kill-switch/', {'op': 'engage'})
        url = A.base + API + '/customers/current'
        st.detail['during'] = R.op('call', connection_id=h.ctx['conn_r'], url=url, tenant='cust-1')
        d = st.detail['during']
        check((d.get('ok') and d['result']['status'] == 503) or d.get('error') == 'kill_switch', '503 kill_switch',
              out=d)
        a1.post(UI + 'kill-switch/', {'op': 'release'})
        a1.post(UI + f'{h.ctx["conn_a"]}/', {'op': 'resume'})
        row = _a_row(h)
        st.detail['a_after_resume'] = brief(row)
        after = R.op('call', connection_id=h.ctx['conn_r'], url=url, tenant='cust-1')
        st.detail['after'] = after
        check(row['state'] == 'active', 'Clientst0r active after release + resume', row=brief(row))
        check(after.get('ok') and after['result']['status'] == 200, 'the peer\'s calls work again', out=after)


def _code_flow_clientst0r_initiates(h, acme, t_acme):
    r, A, R = h.report, h.insts['a'], h.ref
    a1 = h.b[('a', 'admin1')]
    with r.step('V01', 'Code flow, other direction: first pair revoked on both sides; the peer issues a code; '
                       'Clientst0r pairs with it over HTTPS; SAS equal; the code is single-use') as st:
        a1.post(UI + f'{h.ctx["conn_a"]}/', {'op': 'revoke'})
        R.ok('revoke', connection_id=h.ctx['conn_r'])
        st.detail['first_pair'] = {'a': brief(_a_row(h)), 'ref': _ref_conn(h)['state']}
        code = R.ok('create_invitation')['code']
        data = {'url': R.base, 'op': 'pair', 'pairing_secret': code, 'scopes': SCOPES, 'orgs': [acme['pk']],
                'peer_sources': SIM_R, 'private_sources': 'on', 'allow_private': 'on', 'ca_pem': h.ca_pem,
                'destination_addresses': SIM_R, 'rotation_days': '90'}
        resp = a1.post(UI + 'new/other/', data)
        check(resp.status_code == 302, 'pairing request sent', status=resp.status_code, page=messages(resp.text))
        pk = resp.headers['Location'].rstrip('/').split('/')[-1]
        h.ctx['v_a'] = pk
        row = conn_row(A, pk=pk)
        info = R.ok('info')
        rid = next(cid for cid, c in info['connections'].items()
                   if c['role'] == 'responder' and c['remote_connection_id'].replace('-', '') == row['id'])
        h.ctx['v_r'] = rid
        req_id = next(k for k, v in info['requests'].items() if v == rid)
        h.ctx['v_req'] = req_id
        st.detail.update(a=brief(row), ref_connection=rid)
        page = a1.get(UI + f'{pk}/')
        sas_page = re.search(r'data-connect-sas>([^<]+)<', page.text)
        st.detail['sas_a'] = row['sas']
        check(row['sas'] and (sas_page is None or _norm(sas_page.group(1)) == _norm(row['sas'])), 'SAS shown')
        again = a1.post(UI + 'new/other/', data)
        st.detail['code_reuse'] = {'status': again.status_code, 'messages': messages(again.text)}
        check(again.status_code == 200, 'a used code cannot pair again')
    with r.step('V02', 'Peer approves (scopes, customer); Clientst0r polls, approves its side, commit test -> '
                       'active; API calls both ways') as st:
        # The peer asks Clientst0r for SCOPES in return: Clientst0r grants only what was asked
        # (connect.pairing._check_grantable), so without this it refuses "connection:read".
        R.ok('approve_requesting', request_id=h.ctx['v_req'], scopes=SCOPES, requested_scopes=SCOPES, tenant_grants=[
            {'remote_tenant': t_acme, 'local_tenant': 'cust-1', 'scopes': ['customers:read', 'events:publish']}])
        path = UI + f'{h.ctx["v_a"]}/'
        a1.post(path, {'op': 'poll'})
        st.detail['after_poll'] = brief(conn_row(A, pk=h.ctx['v_a']))
        resp = a1.post(path, {'op': 'approve_local', 'scopes': SCOPES, 'grant_rows': '1', 'org_0': str(acme['pk']),
                              'tenant_0': 'cust-1', 'scope_0': ['customers:read', 'events:publish']})
        _protected(h, resp, st, 'second_admin')
        _commit_until_active(h, h.ctx['v_a'], st)
        out = h.connect_shell('a', sc.API_CALL % {'pk': h.ctx['v_a'], 'org': acme['pk']})
        st.detail['clientst0r_to_ref'] = out['customers_current']
        check(out['customers_current']['status'] == 200, 'Clientst0r -> peer', out=out)
        rc = R.ok('call', connection_id=h.ctx['v_r'], url=A.base + API + '/customers/current', tenant='cust-1')
        st.detail['ref_to_clientst0r'] = rc
        check(rc['status'] == 200 and rc['body'].get('name') == acme['name'], 'peer -> Clientst0r', out=rc)
    with r.step('V03', 'Revoke on the peer: Clientst0r\'s next check -> Security Blocked, no automatic reconnect, '
                       'Clientst0r sends nothing') as st:
        R.ok('revoke', connection_id=h.ctx['v_r'])
        h.ctx['conn_a'] = h.ctx['v_a']
        h.monitor('a')
        row = _a_row(h)
        st.detail['a_after_check'] = brief(row)
        check(row['state'] == 'security_blocked', 'Security Blocked', row=brief(row))
        h.monitor('a', due_now=False)
        row = _a_row(h)
        check(row['state'] == 'security_blocked' and not row['next_check_at'], 'no automatic reconnect',
              row=brief(row))
        out = sc._call(h, 'a')
        st.detail['a_calls'] = out
        check(out.get('refused_locally') == 'connection_inactive', 'sends nothing', out=out)


def write_report(h, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    rep = h.report
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    counts = {k: sum(1 for s in rep.steps if s['result'] == k) for k in ('pass', 'fail', 'skipped')}
    data = {'label': LABEL, 'not': ['production', 'an independent review', 'two different hosts', 'real DNS',
                                    'Quick Connect (the public HTTPS worker does not persist Quick Connect attempts)'],
            'started': rep.started, 'ended': now_iso(), 'summary': {'steps': len(rep.steps), **counts},
            'environment': {'clientst0r_code': sc._git_head(), 'public_repo': public_repo(),
                            'public_commit': _git(public_repo())},
            'steps': rep.steps}
    jpath = os.path.join(out_dir, f'refpeer-{stamp}.json')
    with open(jpath, 'w') as f:
        json.dump(data, f, indent=1, default=str)
    lines = [f'# Agit8or Connect reference-peer interoperability run — {LABEL}', '',
             f'- Clientst0r: `{data["environment"]["clientst0r_code"]}`',
             f'- Reference peer: `{public_repo()}` at `{data["environment"]["public_commit"]}`',
             f'- Result: **{counts["pass"]}/{len(rep.steps)} steps passed** ({counts["fail"]} failed, '
             f'{counts["skipped"]} skipped)', '', '| Step | Result | Seconds | What it proves |', '|---|---|---|---|']
    for s in rep.steps:
        lines.append(f'| {s["id"]} | {s["result"].upper()} | {s.get("seconds", "")} | {s["title"]} |')
    fails = [s for s in rep.steps if s['result'] != 'pass']
    if fails:
        lines += ['', '## Not passed', '']
        for s in fails:
            lines += [f'### {s["id"]} {s["title"]}', '', '```', s.get('error', '') or
                      json.dumps(s.get('detail', {}))[:500], '```', '']
    lines += ['', '## Not proven by this run', '', '- Quick Connect (protocol 1.1) with the reference peer.',
              '- Two different hosts, real DNS, NAT or a reverse proxy (addresses simulated on 127.0.0.1).',
              '- Independent review (roadmap 79.24).', '']
    mpath = os.path.join(out_dir, f'refpeer-{stamp}.md')
    with open(mpath, 'w') as f:
        f.write('\n'.join(lines))
    return mpath


class _Report(base.Report):
    """Report whose steps can be skipped (TypeScript without Node) instead of passed."""

    class _Step(base.Report._Step):
        def __exit__(self, et, ev, tb):
            if et is _Skip:
                self.row.update(result='skipped', ended=now_iso(), reason=str(ev))
                infra.log(f'[{self.sid}] SKIPPED {ev}')
                return True
            return super().__exit__(et, ev, tb)

    def step(self, sid, title, critical=False):
        return _Report._Step(self, sid, title, critical)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(HERE, 'reports'))
    ap.add_argument('--work-dir', default=None)
    ap.add_argument('--template-cache', default=None)
    ap.add_argument('--keep', action='store_true')
    ap.add_argument('--stop-after', default='')
    args = ap.parse_args()
    import signal

    def _terminate(signum, frame):
        raise KeyboardInterrupt(f'signal {signum}')
    signal.signal(signal.SIGTERM, _terminate)
    signal.signal(signal.SIGHUP, _terminate)
    h = RefHarness(args)
    h.report = _Report()
    h.ref = None
    try:
        scenario(h)
    except Abort as e:
        infra.log(f'aborted at {e}')
    except KeyboardInterrupt:
        infra.log('interrupted')
    finally:
        if h.ref is None:
            base.Harness.cleanup(h)
        else:
            h.cleanup()
        path = write_report(h, args.out)
        failed = [s for s in h.report.steps if s['result'] == 'fail']
        passed = sum(1 for s in h.report.steps if s['result'] == 'pass')
        infra.log(f'report: {path} ({passed}/{len(h.report.steps)} passed, {len(failed)} failed)')
    return 0 if not failed and passed == len(h.report.steps) else 1


if __name__ == '__main__':
    sys.exit(main())
