"""
Test helpers: an in-process Rem0te that checks Clientst0r's requests the way
Rem0te does (Ed25519 request signature over rem0te-http-req-v1 with its
audience, ±120 s, single-use nonce, delegation JWS with req_sha256 over the
canonical body) and answers in the contract's shapes; and a Rem0te signing
key for events and inbound requests. Never imported by the application.
The real Rem0te is exercised by scripts/e2e/cross_peer/.
"""
from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests
from requests.models import Response
from requests.structures import CaseInsensitiveDict

from . import identity, pairing, protocol, schema

REM0TE_AUDIENCE = 'rem0te:test'
CS_AUDIENCE = 'clientst0r:test'
PEER_ID = 'clientst0r-test'
KID = 'rem0te-test-1'
API = '/api/integration/v1'

_KEY = None


def rem0te_key():
    global _KEY
    if _KEY is None:
        _KEY = protocol.load_private_key(protocol.generate_private_key_pem())
    return _KEY


def rem0te_public_pem():
    return protocol.public_pem(rem0te_key())


def setup_identity(base='https://cs.example.com'):
    ident = identity.generate_keys()
    identity.update(ident, peer_id=PEER_ID, audience=CS_AUDIENCE, public_base_url=base)
    return identity.get()


def make_connection(org, name='Rem0te', enabled=True, base_url='https://rem0te.example.com', **extra):
    from integrations.models import RMMConnection
    from integrations.ticket_rmm import ENABLED, LOCATION
    conn = RMMConnection.objects.create(organization=org, provider_type='rem0te', name=name, base_url=base_url,
                                        customer_scope=RMMConnection.CUSTOMER_SCOPE_SINGLE)
    conn.set_credentials({'api_key': 'rk_test'})
    conn.field_mappings = dict({ENABLED: enabled, LOCATION: 'hosted', pairing.AUTH: 'ed25519',
                                pairing.AUDIENCE: REM0TE_AUDIENCE,
                                pairing.SIGNING_KEYS: [{'kid': KID, 'public_key_pem': rem0te_public_pem()}]},
                               **extra)
    conn.save()
    return conn


def sign_event(event, alert=False, key=None, kid=KID):
    msg = (protocol.alert_event_signing_string if alert else protocol.event_signing_string)(event)
    return {'alg': 'Ed25519', 'kid': kid, 'sig': protocol.sign(key or rem0te_key(), msg)}


def signed_post(client, path, body, key=None, kid=KID, audience=CS_AUDIENCE, ts=None, nonce=None):
    """POST to Clientst0r as Rem0te does. Returns the Django test response."""
    raw = protocol.canonical_json(body).encode() if not isinstance(body, bytes) else body
    h = protocol.request_headers(key or rem0te_key(), f'rem0te/{kid}', audience, 'POST', path, raw,
                                 timestamp=ts, nonce=nonce)
    return client.post(path, raw, content_type='application/json',
                       **{'HTTP_' + k.upper().replace('-', '_'): v for k, v in h.items()})


# What Rem0te 0.158+ lists in revision 3 with an approval signer configured
# (apps/api/src/integration/revision3.ts capabilityList: never remote_view).
REV3_CAPABILITIES = ['analysis.jobs', 'rmm_handoff', 'diagnostics_readonly', 'remote_control', 'signed_actions']
REV3_DIAGNOSTICS = [
    {'key': 'disk_space', 'label': 'Disk space', 'description': 'Size and free space of every fixed volume.',
     'device_classes': ['windows']},
    {'key': 'service_health', 'label': 'Service health', 'description': 'Automatic services that are not running.',
     'device_classes': ['windows']},
]


def capabilities(version='0.29.0', revision=None, organizations=None, **over):
    """A capabilities document. `revision` None = revision 1 (no
    contract_revision, no organizations), as Rem0te 0.25–0.29 sends it;
    2 as Rem0te 0.30–0.157 sends it; 3 (Rem0te 0.158+) adds the
    `capabilities` and `diagnostics` lists (override them with `over`)."""
    doc = {
        'contract': protocol.CONTRACT, 'rem0te_version': version, 'audience': REM0TE_AUDIENCE, 'peer_id': PEER_ID,
        'features': {'ticket_analysis': True, 'model_comparison': True, 'endpoint_evidence': ['inventory', 'heartbeat'],
                     'actions': ['windows.service.start@1'], 'alerts': True},
        'model_profiles': [],
        'limits': {'max_model_profiles': 3, 'max_job_ttl_seconds': 86400, 'max_delegation_ttl_seconds': 300,
                   'max_request_bytes': 524288},
        'signing_keys': [{'kid': KID, 'alg': 'Ed25519', 'public_key_pem': rem0te_public_pem()}],
    }
    if revision is not None:
        doc['contract_revision'] = revision
        doc['organizations'] = list(organizations or [])
    if revision is not None and revision >= 3:
        doc['capabilities'] = list(REV3_CAPABILITIES)
        doc['diagnostics'] = json.loads(json.dumps(REV3_DIAGNOSTICS))
    doc.update(over)
    return doc


def organization(org_id, business_id='cmbiz000000000000000000001', name='Acme Dental', paused=()):
    return {'organization_id': org_id, 'business_id': business_id, 'business_name': name, 'paused': list(paused)}


def patch_summary(**over):
    doc = {'evidence_source': 'signed_agent_scan', 'evidence_at': _iso_now(), 'evidence_age_hours': 0.5,
           'freshness': 'fresh', 'last_boot_at': _iso_now(), 'managed_by': 'rem0te_or_windows_update', 'managers': [],
           'reboot_required': True, 'pending_count': 1, 'pending_kbs': ['KB5044284'], 'confirmed_kbs': [],
           'failed_kbs': [], 'awaiting_confirmation_kbs': [], 'deploy_available': True}
    doc.update(over)
    return doc


def _iso_now():
    return time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())


class FakeRem0te:
    """Patch requests.Session.request. `fail` = callable(method, path) →
    None | ('unreachable',) | (status, code, message) to inject errors.

    It speaks the revision its capabilities document reports
    (`self.caps['contract_revision']`, absent = 1): from revision 3 it
    checks an `Idempotency-Key` header against the body's key the way Rem0te
    0.158+ does (400 IDEMPOTENCY_KEY_MISMATCH, nothing recorded); older
    revisions ignore the header, as Rem0te 0.26–0.157 do. `idempotency_headers`
    records (route, header or None) for every POST that carries a key.
    From revision 3 it also answers handoffs, diagnostic requests (and their
    events, from `diag_events`) and remote launch the way Rem0te 0.158+ does
    (51.113); below revision 3 those routes are 404 like any unknown route.
    It also answers fix referrals (P4, `fixes`; events from `fix_events`,
    `fix_event()`) and the computer summary (P10, from `summaries`, keyed by
    endpoint id; an unknown computer is 404)."""

    def __init__(self, revision=None):
        self.calls = []
        self.idempotency_headers = []
        self.nonces = set()
        self.caps = capabilities(**({'version': '0.158.0' if revision >= 3 else '0.30.1', 'revision': revision}
                                    if revision else {}))
        self.jobs = {}
        self.proposals = {}
        self.links = {}
        self.alert_events = []
        self.fail = None
        self.rewrite_headers = None  # callable(dict) -> dict: alter a request's headers in transit
        self.mapped_orgs = None  # None = every organization is mapped
        self.mapped_techs = None  # None = every technician is mapped (and allowed)
        self.paused = {}  # organization id -> containment kinds in force
        self.handoffs = {}
        self.diagnostics = {}   # idempotency key -> diagnostic view
        self.diag_events = {}   # request id -> [signed diagnostic events]
        self.launch_host = 'rem0te.example.com'
        self.fixes = {}         # idempotency key -> fix view (P4)
        self.fix_events = {}    # request id -> [signed fix events] (P5)
        self.summaries = {}     # endpoint id -> computer summary (P10)

    @property
    def revision(self) -> int:
        return schema.peer_revision(self.caps)

    @contextmanager
    def running(self):
        with patch.object(requests.Session, 'request', autospec=True, side_effect=self._handle):
            yield self

    def _respond(self, status, body=None, headers=None):
        r = Response()
        r.status_code = status
        r._content = b'' if body is None else json.dumps(body).encode()
        r._content_consumed = True
        r.headers = CaseInsensitiveDict({'Content-Type': 'application/json',
                                         'Date': time.strftime('%a, %d %b %Y %H:%M:%S GMT', time.gmtime()),
                                         **(headers or {})})
        return r

    def _err(self, status, code, message):
        return self._respond(status, {'error': {'code': code, 'message': message}})

    def _handle(self, session, method, url, data=None, headers=None, **kw):
        parts = urlsplit(url)
        path = parts.path + (f'?{parts.query}' if parts.query else '')
        route = parts.path[len(API):] if parts.path.startswith(API) else parts.path
        body_raw = data or b''
        if self.rewrite_headers:
            headers = self.rewrite_headers(dict(headers or {}))
        self.calls.append((method, route, body_raw, dict(headers or {})))
        if self.fail:
            f = self.fail(method, route)
            if f == ('unreachable',):
                raise requests.ConnectionError('refused')
            if f:
                return self._err(*f)
        h = {k.lower(): v for k, v in (headers or {}).items()}
        ident = identity.get(create=False)
        try:
            key_id, ts, nonce, sig = (h['rem0te-key-id'], h['rem0te-timestamp'], h['rem0te-nonce'],
                                      h['rem0te-signature'])
        except KeyError:
            return self._err(401, 'UNAUTHENTICATED', 'Missing or malformed signature headers')
        if key_id != f'{ident.peer_id}/{ident.request_kid}':
            return self._err(401, 'UNAUTHENTICATED', 'Unknown key')
        if abs(time.time() - int(ts)) > 120:
            return self._err(401, 'UNAUTHENTICATED', 'Timestamp outside the allowed window')
        msg = protocol.request_signing_string(REM0TE_AUDIENCE, method, path, ts, nonce, protocol.sha256_hex(body_raw))
        if not protocol.verify(protocol.load_public_key(protocol.public_pem(ident.request_private_key)), msg, sig):
            return self._err(401, 'UNAUTHENTICATED', 'Request signature invalid')
        if nonce in self.nonces:
            return self._err(401, 'REPLAYED', 'Nonce already used')
        self.nonces.add(nonce)
        body = json.loads(body_raw) if body_raw else None
        claims = None
        if 'rem0te-delegation' in h:
            keys = {ident.delegation_kid: protocol.load_public_key(protocol.public_pem(ident.delegation_private_key))}
            try:
                claims = protocol.verify_jws(h['rem0te-delegation'], keys)
            except protocol.ProtocolError as e:
                return self._err(401, 'DELEGATION_INVALID', str(e))
            if claims['aud'] != REM0TE_AUDIENCE or claims['iss'] != ident.peer_id \
                    or claims['exp'] - claims['iat'] > 300:
                return self._err(401, 'DELEGATION_INVALID', 'claims')
            if body is not None and claims.get('req_sha256') != protocol.sha256_hex(protocol.canonical_json(body)):
                return self._err(401, 'DELEGATION_INVALID', 'req_sha256 mismatch')
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        org = (body or {}).get('organization_id') or q.get('organization_id')
        if org and self.mapped_orgs is not None and org not in self.mapped_orgs:
            return self._err(403, 'FORBIDDEN', 'Organization not mapped')
        if claims is not None and self.mapped_techs is not None and claims['sub'] not in self.mapped_techs:
            return self._err(403, 'FORBIDDEN', 'Technician is not mapped')
        if method == 'POST' and isinstance(body, dict) and 'idempotency_key' in body:
            header = h.get('idempotency-key')
            self.idempotency_headers.append((route, header))
            if header is not None and self.revision >= 3 and header != body['idempotency_key']:
                return self._err(400, 'IDEMPOTENCY_KEY_MISMATCH',
                                 "Idempotency-Key does not equal the body's idempotency_key")
        kind = {'/jobs': 'integration', '/action-proposals': 'actions'}.get(route) if method == 'POST' else None
        if kind and kind in self.paused.get(org, ()):
            return self._err(423, 'CONTAINED', 'This business is suspended: Clientst0r jobs are stopped. '
                                               'Reason: under review (test)')
        return self._route(method, route, body, q, claims)

    def _route(self, method, route, body, q, claims):
        if method == 'GET' and route == '/capabilities':
            return self._respond(200, self.caps)
        if method == 'GET' and route == '/alerts/events':
            after = int(q.get('after', 0))
            evs = [e for e in self.alert_events if e['alert_event']['organization_id'] == q['organization_id']
                   and e['alert_event']['sequence'] > after][:100]
            last = max([e['alert_event']['sequence'] for e in self.alert_events
                        if e['alert_event']['organization_id'] == q['organization_id']] or [0])
            return self._respond(200, {'organization_id': q['organization_id'], 'last_sequence': last,
                                       'events': evs})
        if method == 'POST' and route == '/jobs':
            if claims is None or claims['scope'] != 'ticket_analysis:submit':
                return self._err(401, 'DELEGATION_INVALID', 'scope')
            errs = schema.errors('job-request', body)
            if errs:
                return self._err(400, 'INVALID_REQUEST', errs[0])
            sha = protocol.sha256_hex(protocol.canonical_json(body))
            prior = self.jobs.get(body['idempotency_key'])
            if prior:
                if prior['payload_sha256'] != sha:
                    return self._err(409, 'IDEMPOTENCY_CONFLICT', 'different payload')
                return self._respond(200, prior, {'idempotent-replayed': 'true'})
            now = _iso_now()
            job = {'contract': protocol.CONTRACT, 'job_id': str(uuid.uuid4()), 'status': 'queued',
                   'organization_id': body['organization_id'], 'technician_id': body['technician_id'],
                   'ticket': {'id': body['ticket']['id'], 'revision': body['ticket']['revision']},
                   'endpoint_id': (body.get('endpoint') or {}).get('rem0te_endpoint_id'),
                   'model_profiles': body['model_profiles'], 'correlation_id': body['correlation_id'],
                   'idempotency_key': body['idempotency_key'], 'payload_sha256': sha, 'created_at': now,
                   'updated_at': now, 'expires_at': body['expires_at'], 'completed_at': None,
                   'last_event_sequence': 1,
                   'runs': [{'model_profile': p, 'status': 'pending', 'error_code': None}
                            for p in body['model_profiles']], 'error': None, 'result': None}
            self.jobs[body['idempotency_key']] = job
            return self._respond(202, job)
        if method == 'GET' and route.startswith('/jobs/') and route.count('/') == 2:
            if claims is None or claims['scope'] != 'ticket_analysis:read':
                return self._err(401, 'DELEGATION_INVALID', 'scope')
            for job in self.jobs.values():
                if job['job_id'] == route.split('/')[2]:
                    return self._respond(200, job)
            return self._err(404, 'NOT_FOUND', 'Not found')
        if method == 'GET' and route.startswith('/jobs/') and route.endswith('/events'):
            return self._respond(200, {'job_id': route.split('/')[2], 'last_event_sequence': 0, 'events': []})
        if method == 'POST' and route.startswith('/alerts/') and route.endswith('/ticket'):
            alert_id = route.split('/')[2]
            errs = schema.errors('alert-ticket-link', body)
            if errs:
                return self._err(400, 'INVALID_REQUEST', errs[0])
            have = self.links.get(alert_id)
            if have and have['ticket_id'] != body['ticket_id']:
                return self._err(409, 'TICKET_ALREADY_LINKED', 'another ticket')
            self.links[alert_id] = body
            return self._respond(200, {'alert_id': alert_id, 'ticket': {'id': body['ticket_id'],
                                                                        'url': body['ticket_url']}})
        if method == 'POST' and route == '/action-proposals':
            if claims is None or claims['scope'] != 'actions:propose':
                return self._err(401, 'DELEGATION_INVALID', 'scope')
            errs = schema.errors('action-proposal-request', body)
            if errs:
                return self._err(400, 'INVALID_REQUEST', errs[0])
            key = body['idempotency_key']
            if key in self.proposals:
                return self._respond(200, self.proposals[key], {'idempotent-replayed': 'true'})
            now = _iso_now()
            job_id = uuid.uuid4().hex
            p = {'contract': protocol.CONTRACT, 'idempotency_key': key, 'job_id': job_id,
                 'status': 'awaiting_approval', 'status_reason': None,
                 'rem0te_endpoint_id': body['rem0te_endpoint_id'], 'action': body['action'],
                 'origin': body['origin'], 'ticket_ref': body['ticket_ref'], 'risk': 'low',
                 'approvals_required': 1, 'customer_signoff': False,
                 'approval_url': f'https://approve.example.com/approve/{job_id}', 'plan_digest': 'a' * 64,
                 'window': {'not_before': now, 'not_after': now}, 'outcome': None, 'observed': None,
                 'created_at': now, 'updated_at': now}
            self.proposals[key] = p
            return self._respond(201, p)
        if method == 'GET' and route.startswith('/action-proposals/'):
            job_id = route.split('/')[2]
            for p in self.proposals.values():
                if p['job_id'] == job_id:
                    return self._respond(200, p)
            return self._err(404, 'NOT_FOUND', 'no such proposal')
        if self.revision >= 3:
            r3 = self._route_r3(method, route, body, q, claims)
            if r3 is not None:
                return r3
        return self._err(404, 'NOT_FOUND', f'no route {method} {route}')

    def _route_r3(self, method, route, body, q, claims):
        """Revision 3 (Rem0te 0.158+): P2/P3, P6, P7."""
        def need(scope):
            if claims is None or claims['scope'] != scope:
                return self._err(401, 'DELEGATION_INVALID', 'scope')
            return None
        if method == 'POST' and route == '/handoffs':
            bad = need('handoffs:create')
            if bad:
                return bad
            errs = schema.errors('handoff-request', body)
            if errs:
                return self._err(400, 'INVALID_REQUEST', errs[0])
            key = body['idempotency_key']
            if key in self.handoffs:
                return self._respond(200, self.handoffs[key], {'idempotent-replayed': 'true'})
            h = {'contract': protocol.CONTRACT, 'request_id': body['request_id'], 'idempotency_key': key,
                 'status': 'recorded', 'rem0te_endpoint_id': body['rem0te_endpoint_id'], 'ticket': body['ticket'],
                 'note_id': 'cmnote' + uuid.uuid4().hex[:18], 'created_at': _iso_now()}
            self.handoffs[key] = h
            return self._respond(201, h)
        if method == 'POST' and route == '/diagnostics/requests':
            bad = need('diagnostics:read')
            if bad:
                return bad
            errs = schema.errors('diagnostic-request', body)
            if errs:
                return self._err(400, 'INVALID_REQUEST', errs[0])
            key = body['idempotency_key']
            if key in self.diagnostics:
                return self._respond(200, self.diagnostics[key], {'idempotent-replayed': 'true'})
            known = {d['key'] for d in self.caps.get('diagnostics') or []}
            now = _iso_now()
            view = {'contract': protocol.CONTRACT, 'request_id': body['request_id'], 'idempotency_key': key,
                    'status': 'accepted' if body['diagnostic'] in known else 'rejected',
                    'organization_id': body['organization_id'], 'technician_id': body['technician_id'],
                    'ticket': body['ticket'], 'rem0te_endpoint_id': body['rem0te_endpoint_id'],
                    'diagnostic': body['diagnostic'], 'created_at': now, 'updated_at': now, 'completed_at': None,
                    'last_event_sequence': 1, 'result': None, 'result_bytes': None, 'truncated': False,
                    'error': None if body['diagnostic'] in known else 'NOT_IN_CATALOG'}
            self.diagnostics[key] = view
            return self._respond(202, view)
        if method == 'GET' and route.startswith('/diagnostics/requests/') and route.endswith('/events'):
            bad = need('diagnostics:read')
            if bad:
                return bad
            rid = route.split('/')[3]
            after = int(q.get('after', 0))
            evs = [e for e in self.diag_events.get(rid, []) if e['event']['sequence'] > after][:100]
            last = max([e['event']['sequence'] for e in self.diag_events.get(rid, [])] or [0])
            return self._respond(200, {'request_id': rid, 'last_event_sequence': last, 'events': evs})
        if method == 'POST' and route == '/fixes':
            bad = need('actions:propose')
            if bad:
                return bad
            errs = schema.errors('fix-request', body)
            if errs:
                return self._err(400, 'INVALID_REQUEST', errs[0])
            key = body['idempotency_key']
            if key in self.fixes:
                return self._respond(200, self.fixes[key], {'idempotent-replayed': 'true'})
            now = _iso_now()
            # Without a catalog action Rem0te records a staff note (kind referral).
            view = {'contract': protocol.CONTRACT, 'request_id': body['request_id'], 'idempotency_key': key,
                    'status': 'received', 'kind': 'referral', 'organization_id': body['organization_id'],
                    'technician_id': body['technician_id'], 'ticket': body['ticket'],
                    'rem0te_endpoint_id': body['rem0te_endpoint_id'], 'action': None,
                    'stated_risk': body['fix']['risk'], 'risk': None, 'job_id': None, 'approval_url': None,
                    'plan_digest': None, 'approvals_required': None, 'note_id': 'cmnote' + uuid.uuid4().hex[:18],
                    'verification': None, 'error': None, 'created_at': now, 'updated_at': now,
                    'last_event_sequence': 1}
            self.fixes[key] = view
            return self._respond(201, view)
        if method == 'GET' and route.startswith('/fixes/') and route.endswith('/events'):
            bad = need('actions:read')
            if bad:
                return bad
            rid = route.split('/')[2]
            after = int(q.get('after', 0))
            evs = [e for e in self.fix_events.get(rid, []) if e['event']['sequence'] > after][:100]
            last = max([e['event']['sequence'] for e in self.fix_events.get(rid, [])] or [0])
            return self._respond(200, {'request_id': rid, 'last_event_sequence': last, 'events': evs})
        if method == 'GET' and route.startswith('/computers/') and route.endswith('/summary'):
            bad = need('computers:read')
            if bad:
                return bad
            endpoint = route.split('/')[2]
            summary = self.summaries.get(endpoint)
            if summary is None or summary.get('organization_id') != q.get('organization_id'):
                return self._err(404, 'NOT_FOUND', 'no such computer for this organization')
            return self._respond(200, summary)
        if method == 'POST' and route == '/remote/launch':
            bad = need('remote:launch')
            if bad:
                return bad
            errs = schema.errors('remote-launch-request', body)
            if errs:
                return self._err(400, 'INVALID_REQUEST', errs[0])
            if body['mode'] == 'view':
                return self._err(400, 'VIEW_ONLY_NOT_ENFORCEABLE', 'view-only sessions are not enforced')
            expires = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.time() + 600))
            return self._respond(201, {
                'contract': protocol.CONTRACT, 'request_id': body['request_id'],
                'idempotency_key': body['idempotency_key'], 'rem0te_endpoint_id': body['rem0te_endpoint_id'],
                'ticket': body['ticket'], 'mode': body['mode'],
                'launch_url': f'https://{self.launch_host}/integration-launch/cm' + uuid.uuid4().hex[:20],
                'expires_at': expires})
        return None

    def diagnostic_event(self, view, seq, status, result=None, error=None, key=None):
        """A signed revision-3 diagnostic event for `view` (a stored view),
        queued for GET .../events and returned for a push."""
        snap = dict(view, status=status, last_event_sequence=seq, updated_at=_iso_now(), result=result,
                    result_bytes=len(json.dumps(result)) if result is not None else None, error=error,
                    completed_at=_iso_now() if status in ('completed', 'failed') else None)
        event = {'contract': protocol.CONTRACT, 'event_id': str(uuid.uuid4()), 'sequence': seq,
                 'occurred_at': _iso_now(), 'peer_id': PEER_ID, 'organization_id': view['organization_id'],
                 'request_id': view['request_id'], 'type': f'diagnostic.{status}', 'diagnostic': snap}
        signed = {'event': event, 'signature': sign_event(event, key=key)}
        self.diag_events.setdefault(view['request_id'], []).append(signed)
        return signed

    def fix_event(self, view, seq, status, key=None, **over):
        """A signed revision-3 fix event (P5) for a stored fix view, queued for
        GET .../events and returned for a push."""
        snap = dict(view, status=status, last_event_sequence=seq, updated_at=_iso_now(), **over)
        event = {'contract': protocol.CONTRACT, 'event_id': str(uuid.uuid4()), 'sequence': seq,
                 'occurred_at': _iso_now(), 'peer_id': PEER_ID, 'organization_id': view['organization_id'],
                 'request_id': view['request_id'], 'type': f'fix.{status}', 'fix': snap}
        signed = {'event': event, 'signature': sign_event(event, key=key)}
        self.fix_events.setdefault(view['request_id'], []).append(signed)
        return signed

    def computer_summary(self, org_id, endpoint, alerts=True):
        """Store a P10 summary for `endpoint` in Rem0te's shape."""
        now = _iso_now()
        self.summaries[endpoint] = {
            'contract': protocol.CONTRACT, 'organization_id': org_id, 'rem0te_endpoint_id': endpoint,
            'observed_at': now, 'platform': 'Windows',
            'connectivity': {'state': 'online', 'last_seen_at': now, 'observed_at': now},
            'agent': {'type': 'signed', 'version': '0.158.0', 'observed_at': now},
            'boot': {'last_boot_at': now, 'observed_at': now},
            'alerts': {'open': 3, 'critical': 1, 'warning': 2, 'info': 0, 'observed_at': now} if alerts else None,
            'patch_summary': None}
        return self.summaries[endpoint]

    # -- helpers for tests -------------------------------------------------
    def job_event(self, job_doc, seq, etype, status, result=None, runs_status=None):
        snap = dict(job_doc, status=status, last_event_sequence=seq, result=result)
        if runs_status:
            snap['runs'] = [dict(r, status=runs_status) for r in job_doc['runs']]
        event = {'contract': protocol.CONTRACT, 'event_id': str(uuid.uuid4()), 'sequence': seq, 'type': etype,
                 'occurred_at': _iso_now(), 'peer_id': PEER_ID, 'organization_id': job_doc['organization_id'],
                 'job_id': job_doc['job_id'], 'correlation_id': job_doc['correlation_id'], 'job': snap}
        return {'event': event, 'signature': sign_event(event)}

    def alert_event(self, org_id, seq, etype='alert.raised', alert_id='cmalert0000000000000000001',
                    endpoint='cmendpoint00000000000000001', computer='FRONTDESK-01', severity='critical',
                    state='open', patch=False, kind='SERVICE_STOPPED'):
        alert = {'alert_id': alert_id, 'monitor': 'spooler', 'kind': kind, 'severity': severity,
                 'state': 'resolved' if etype == 'alert.resolved' else state,
                 'title': f'{computer}: service Spooler is Stopped', 'rem0te_endpoint_id': endpoint,
                 'computer_name': computer, 'site_name': None, 'first_seen_at': _iso_now(),
                 'last_seen_at': _iso_now(), 'occurrences': seq,
                 'resolved_at': _iso_now() if etype == 'alert.resolved' else None, 'outage_alert_id': None,
                 'ticket': None}
        if patch is not False:
            alert['patch_summary'] = patch  # revision 2: a dict on REBOOT_PENDING alerts, else None
        event = {'contract': protocol.CONTRACT, 'event_id': str(uuid.uuid4()), 'sequence': seq, 'type': etype,
                 'occurred_at': _iso_now(), 'peer_id': PEER_ID, 'organization_id': org_id, 'alert': alert}
        signed = {'alert_event': event, 'signature': sign_event(event, alert=True)}
        self.alert_events.append(signed)
        return signed
