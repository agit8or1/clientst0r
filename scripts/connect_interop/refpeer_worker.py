"""One worker of the public reference peer for the reference-peer interoperability run
(scripts/connect_interop/reference_peer_run.py, roadmap 79.23). Harness only; never imported by the app.

It runs the UNCHANGED reference peer HTTPS worker of the public agit8or-connect repository
(``agit8or_connect.harness.peer``, PYTHONPATH must point at ``<public repo>/python`` and NOT at this
repository, whose own ``agit8or_connect`` package would shadow it) with three harness additions:

  * outbound connections to 127.0.0.1 leave from this peer's loopback source alias (INTEROP_SOURCE), so
    Clientst0r's harness NAT reports the peer's simulated address to Clientst0r's source policy;
  * a few administrator operations the public worker does not expose (accept with grants, revoke, resume
    after the kill switch, received events, replay / cross-tenant probes);
  * ``--init CONFIG``: create the peer's stores and record the destinations its administrator approved
    (Clientst0r's origin, address, private flag and the per-run test CA).

    python refpeer_worker.py [--init] CONFIG.json
"""
from __future__ import annotations

import json
import os
import socket
import sys

_SOURCE = os.environ.get('INTEROP_SOURCE', '')
_real_create_connection = socket.create_connection


def _create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, *args, **kwargs):
    if _SOURCE and source_address is None and address[0] == '127.0.0.1':
        source_address = (_SOURCE, 0)
    return _real_create_connection(address, timeout, source_address, *args, **kwargs)


socket.create_connection = _create_connection


def _init(cfg):
    from agit8or_connect import discovery
    from agit8or_connect.destinations import ApprovedAddress, new_destination
    from agit8or_connect.storage import SqlDestinationStore, SqliteBackend
    db = SqliteBackend(cfg['database'])
    db.migrate()
    store = SqlDestinationStore(db)
    for d in cfg.get('approved_destinations', []):
        store.put(new_destination(discovery.origin(d['origin']), d['host'], d['port'],
                                  [ApprovedAddress(a, private=True) for a in d['addresses']],
                                  ca_pem=d['ca_pem'], approved_by=['interop-admin-1', 'interop-admin-2']))


def _extra_ops(hp):
    from agit8or_connect import tokens
    from agit8or_connect.errors import ConnectError
    base_control = hp.control

    def control(peer, op, a):
        if op == 'approve_requesting':
            # The responder's approval with what it asks of the initiator in return
            # (ReferencePeer.approve(requested_scopes=...)); the public harness's own
            # 'approve' op does not pass requested_scopes, so the peer would ask for nothing.
            c = peer.approve(a['request_id'], scopes=a['scopes'], tenant_grants=a.get('tenant_grants', []),
                             requested_scopes=a.get('requested_scopes', []))
            return {'state': c.state}
        if op == 'accept_grants':
            c = peer.accept(a['connection_id'], scopes=a.get('scopes', []), tenant_grants=a.get('tenant_grants', []))
            return {'state': c.state}
        if op == 'revoke':
            peer.revoke(a['connection_id'])
            return {'state': peer.connections[a['connection_id']].state}
        if op == 'resume':
            c = peer.connections[a['connection_id']]
            if c.state == 'suspended' and not peer.kill_switch:
                c.state = 'active'
            return {'state': c.state}
        if op == 'events':
            c = peer.connections[a['connection_id']]
            return {'events': [{'id': e['id'], 'type': e['type'], 'tenant': e.get('tenant', ''),
                                'data': e.get('data', {})} for e in c.received_events]}
        if op == 'probe':
            # One signed request sent twice (replay), then tenant headers this connection was never granted.
            c = peer.connections[a['connection_id']]
            _, key = c.active_key()
            tok = peer.get_token(c.id)['access_token']
            url = a['url']

            def send(tenant, proof=None):
                h = {'Authorization': f'DPoP {tok}', 'Accept': 'application/json',
                     'DPoP': proof or tokens.build_dpop_proof(key, 'GET', url, now=peer.now(), access_token=tok)}
                if tenant:
                    h['Agit8or-Tenant'] = tenant
                r = peer.network.request('GET', url, h, b'')
                try:
                    body = json.loads(r.body or b'null')
                except ValueError:
                    body = r.body[:200].decode('utf-8', 'replace')
                return {'status': r.status, 'body': body}, h['DPoP']
            first, proof = send(a['granted'])
            replayed, _ = send(a['granted'], proof)
            out = {'first': first, 'replayed': replayed}
            for k, t in a.get('other_tenants', {}).items():
                out[k], _ = send(t)
            return out
        return base_control(peer, op, a)

    hp.control = control
    hp.ConnectError = ConnectError


def main(argv):
    init = argv and argv[0] == '--init'
    path = argv[1] if init else argv[0]
    with open(path) as f:
        cfg = json.load(f)
    if init:
        _init(cfg)
        print('initialised', flush=True)
        return
    from agit8or_connect.harness import peer as hp
    _extra_ops(hp)
    hp.main([path])


if __name__ == '__main__':
    main(sys.argv[1:])
