"""
A Rem0te connection's ticket-rmm-v1 pairing, Ed25519 only.

Where it lives (the connection's field_mappings; nothing here is secret —
Rem0te's keys are public, Clientst0r's private keys are in Rem0teIdentity):

  ticket_rmm_enabled        approved (protected change) and switched on
  ticket_rmm_url            Rem0te's site; blank = the connection's address
  ticket_rmm_location       'hosted' | 'local'
  ticket_rmm_auth           'ed25519' (always, for Rem0te)
  rem0te_audience           Rem0te's own audience (peers[].audience)
  rem0te_signing_keys       [{kid, public_key_pem}] — Rem0te's event/request key(s)
  ticket_rmm_capabilities   the last Check pairing result
  ticket_rmm_needs_repair   set by migration 0035 for pairings made with HMAC
  ticket_rmm_legacy_hmac    what 0035 switched off, so reversing it restores it

The organization id Rem0te maps to a business is `organization_id()`
("org-<pk>"); technicians are "tech-<user pk>". Rem0te matches nothing by
name: an administrator maps both in Rem0te.

Check pairing (`check()`) makes one signed GET /capabilities and records
exactly why it failed, without secrets. Revisions (contract_revision in
/capabilities; absent = 1):

  1  Rem0te 0.26–0.29. The organization mapping is learned from a signed,
     side-effect-free GET /alerts/events probe (403 = not mapped). Nothing
     says which business the organization is bound to.
  2  Rem0te 0.30. `organizations` names every organization of this peer with
     its business id, name and containment pauses. Clientst0r keeps only
     this connection's own entry (the others are other customers'), checks
     its business id against the business the connection's inventory API
     key belongs to (a mismatch stops the pairing: BUSINESS_MISMATCH), and
     shows the pauses. Alerts may carry `patch_summary`.
  3  Rem0te 0.158. Adds the optional `capabilities` list (what this Rem0te
     offers, in Clientst0r's capability names) and `diagnostics` (its
     read-only diagnostic catalog), plus new routes (diagnostics, fixes,
     remote launch, handoffs, computer summary) and an `Idempotency-Key`
     header Rem0te accepts when it equals the body's key. Everything is
     additive: jobs, action proposals, alerts and ticket links are as in
     revision 2. Clientst0r validates a revision-3 document strictly,
     keeps `capabilities` as `peer_capabilities`, offers only what both
     sides support (`advertised()`: a feature Rem0te leaves out of the list
     is not offered here), and sends `Idempotency-Key` on its POSTs. Since
     51.113 it calls the handoff, diagnostic and remote launch routes
     (routes_r3) when Rem0te lists them; fix referrals (/fixes) and the
     computer summary are not called yet.
  >3 accepted with a warning and used as revision 3 (`negotiated_revision`):
     fields Clientst0r does not know are tolerated in what Rem0te sends
     (logged by path, never by value) and never used; a document that does
     not even match revision 3 is refused (CONTRACT_MISMATCH).

Compatibility is pinned to the revision in contract/PIN.json; rev2/ and
rev1/ keep the older copies of the schemas later revisions changed.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, UTC
from functools import lru_cache
from typing import Any

import logging

from . import client, identity, protocol, revision4, schema

logger = logging.getLogger('integrations.rem0te')

AUTH = 'ticket_rmm_auth'
AUDIENCE = 'rem0te_audience'
SIGNING_KEYS = 'rem0te_signing_keys'
NEEDS_REPAIR = 'ticket_rmm_needs_repair'
LEGACY = 'ticket_rmm_legacy_hmac'

MIN_VERSION = (0, 26, 0)      # analysis jobs + action proposals in the contract shape tested here
ALERTS_VERSION = (0, 29, 0)   # alert events
IMPLEMENTED_REVISION = schema.IMPLEMENTED_REVISION
SUPPORTED_REVISIONS = f'{schema.OLDEST_REVISION}–{schema.IMPLEMENTED_REVISION}'  # shown to administrators
_VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)')

# Catalog actions Clientst0r knows how to propose (Rem0te's catalog decides
# everything else). params must equal Rem0te's catalog entry.
KNOWN_ACTIONS = {
    'windows.service.start@1': {'id': 'windows.service.start', 'version': 1, 'params': {'service': 'Spooler'},
                                'label': 'Start the Print Spooler service', 'risk': 'low'},
}

# Alert kinds contract revision 2 carries (alert.schema.json). Rem0te monitors
# more kinds than that; these never reach Clientst0r over this contract, so the
# connection page says so instead of implying full coverage.
CONTRACT_ALERT_KINDS = ('OFFLINE', 'DISK_FREE', 'CPU_HIGH', 'MEMORY_HIGH', 'SERVICE_STOPPED', 'EVENT_MATCH',
                        'REBOOT_PENDING', 'SITE_OUTAGE')
REM0TE_KINDS_NOT_SENT = (
    ('AGENT_SILENT', 'Agent not checking in'),
    ('DRIVE_FREE', 'Free space on other fixed drives'),
    ('UPTIME_LONG', 'Not restarted in a long time'),
    ('UPDATES_MISSING', 'Security updates missing'),
    ('UPDATE_FAILED', 'Update install failed'),
    ('WARRANTY_EXPIRING', 'Hardware warranty expiring'),
)


@lru_cache(maxsize=1)
def pin() -> dict:
    return json.loads((schema.CONTRACT_DIR / 'PIN.json').read_text())


def tested_releases() -> list:
    """The Rem0te releases the cross-peer suite must pass against
    (PIN.json `tested_releases`: the baseline and the latest supported)."""
    return [r for r in pin().get('tested_releases') or [] if isinstance(r, dict) and r.get('rem0te_version')]


def tested_versions() -> list:
    return sorted(v for v in (version_tuple(r['rem0te_version']) for r in tested_releases()) if v is not None)


def _now():
    return datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def is_rem0te(connection) -> bool:
    return getattr(connection, 'provider_type', '') == 'rem0te'


def organization_id(connection) -> str:
    return f'org-{connection.organization_id}'


def technician_id(user) -> str:
    return f'tech-{user.pk}'


def signing_keys(connection) -> list[dict]:
    keys = (connection.field_mappings or {}).get(SIGNING_KEYS) or []
    return [k for k in keys if isinstance(k, dict)] if isinstance(keys, list) else []


def parse_signing_keys(text: str) -> list[dict]:
    """Rem0te's public keys as pasted: `kid` lines each followed by a PEM
    block, or JSON — a list of {kid, public_key_pem} or a capabilities
    document's signing_keys. Raises ValueError with a reason."""
    text = (text or '').strip()
    if not text:
        return []
    entries = []
    if text[0] in '[{':
        try:
            doc = json.loads(text)
        except ValueError:
            raise ValueError('That is not valid JSON.')
        if isinstance(doc, dict):
            doc = doc.get('signing_keys')
        if not isinstance(doc, list):
            raise ValueError('Expected a list of {"kid", "public_key_pem"} or a capabilities document.')
        for e in doc:
            if not isinstance(e, dict):
                raise ValueError('Each key needs a "kid" and a "public_key_pem".')
            entries.append((str(e.get('kid') or ''), str(e.get('public_key_pem') or '')))
    else:
        kid, pem = None, None
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if pem is not None:
                pem.append(line)
                if line.startswith('-----END'):
                    entries.append((kid or '', '\n'.join(pem) + '\n'))
                    kid, pem = None, None
            elif line.startswith('-----BEGIN'):
                if 'PRIVATE' in line:
                    raise ValueError('That is a private key. Paste Rem0te\'s public key only — and replace that '
                                     'private key, since it has now been copied.')
                if kid is None:
                    raise ValueError('Put the key id on the line before each PEM block.')
                pem = [line]
            else:
                if kid is not None:
                    raise ValueError(f'Key id "{kid[:40]}" has no PEM block after it.')
                kid = line
        if pem is not None or kid is not None:
            raise ValueError('The last key is incomplete.')
    out, seen = [], set()
    for kid, pem in entries:
        if not protocol.KID_RE.match(kid):
            raise ValueError(f'"{kid[:40]}" is not a valid key id (letters, digits, ".", "_", "-").')
        if kid in seen:
            raise ValueError(f'Key id "{kid}" is listed twice.')
        try:
            key = protocol.load_public_key(pem)
        except protocol.ProtocolError as e:
            raise ValueError(f'Key "{kid}": {e}.')
        seen.add(kid)
        out.append({'kid': kid, 'public_key_pem': protocol.public_pem(key)})
    if len(out) > 4:
        raise ValueError('At most 4 keys (the current one and previous ones during rotation).')
    return out


def format_signing_keys(keys) -> str:
    return '\n'.join(f"{k.get('kid', '')}\n{(k.get('public_key_pem') or '').strip()}" for k in keys or []
                     if isinstance(k, dict))


def keyring(connection):
    return protocol.keyring(signing_keys(connection))


def settings(connection) -> dict[str, Any]:
    from integrations.ticket_rmm import ENABLED, LOCATION, URL, contract_site
    m = connection.field_mappings or {}
    site = contract_site(connection)
    location = 'local' if m.get(LOCATION) == 'local' else 'hosted'
    audience = str(m.get(AUDIENCE) or '')
    keys = signing_keys(connection)
    problems = []
    if connection.organization_id is None:
        # A Rem0te pairing serves exactly one customer (organization_id is
        # "org-<customer>"); a platform-owned connection has no customer to
        # map, so it never sends or accepts anything.
        problems.append('A Rem0te pairing must belong to one customer; this connection is platform-owned.')
    if m.get(NEEDS_REPAIR):
        problems.append('This pairing was made with shared secrets (HMAC) before Clientst0r spoke Rem0te\'s '
                        'Ed25519 protocol. It must be paired again with Ed25519.')
    if not audience:
        problems.append("Rem0te's audience is not set.")
    if not keyring(connection):
        problems.append("Rem0te's public signing key is not set.")
    if not site:
        problems.append("Rem0te's address is not set.")
    elif not (site.startswith('https://') or (site.startswith('http://') and location == 'local')):
        problems.append("Rem0te's address must use https (plain http only for an on-premises Rem0te).")
    return {
        'requested': bool(m.get(ENABLED)),
        'enabled': bool(m.get(ENABLED)) and connection.is_active and not problems,
        'incomplete': ' '.join(problems),
        'needs_repair': bool(m.get(NEEDS_REPAIR)),
        'site': site, 'url': str(m.get(URL) or ''), 'location': location,
        'rem0te_audience': audience, 'signing_keys': keys,
        'organization_id': organization_id(connection),
    }


def last_check(connection) -> dict:
    from integrations.ticket_rmm import CAPS
    doc = (connection.field_mappings or {}).get(CAPS) or {}
    return doc if isinstance(doc, dict) and doc.get('protocol') == 'ed25519' else {}


def is_processor(connection) -> bool:
    s = settings(connection)
    doc = last_check(connection)
    return bool(s['enabled'] and doc.get('compatible'))


# The revision-3 capability names Clientst0r implements against Rem0te.
# rmm_handoff, diagnostics_readonly and remote_control need the revision-3
# routes (routes_r3, 51.113), so they are offered only when the negotiated
# revision is 3 and Rem0te lists them. remote_view is never offered: Rem0te
# cannot enforce a view-only session (VIEW_ONLY_NOT_ENFORCEABLE).
USED_PEER_CAPABILITIES = ('analysis.jobs', 'signed_actions')
REV3_ROUTE_CAPABILITIES = ('rmm_handoff', 'diagnostics_readonly', 'remote_control')


def negotiated_revision(connection) -> int:
    """The contract revision both sides speak, from the last compatible
    check: Rem0te's reported revision capped at IMPLEMENTED_REVISION (1
    before any check)."""
    doc = last_check(connection)
    if not doc.get('compatible'):
        return schema.OLDEST_REVISION
    return schema.negotiated(doc.get('contract_revision'))


def peer_capabilities(connection):
    """Rem0te's revision-3 `capabilities` list, or None when there is none to
    apply: a revision 1 or 2 peer, a revision-3 document without the
    (optional) list, or a check recorded before this Clientst0r read it. With
    None, Rem0te's `features` decide alone, as in revision 2."""
    if negotiated_revision(connection) < 3:
        return None
    caps = last_check(connection).get('peer_capabilities')
    return set(caps) if isinstance(caps, list) else None


def advertised(connection) -> set:
    """Clientst0r capability names this Rem0te supports, from its last
    compatible check: only what both sides support. Revisions 1 and 2:
    Rem0te's `features`. Revision 3: also Rem0te's `capabilities` list, so a
    feature Rem0te leaves out of it is not offered here. Handoff,
    diagnostics and remote control are advertised only at revision 3 when
    Rem0te lists them (REV3_ROUTE_CAPABILITIES, 51.113); remote view never."""
    if not is_processor(connection):
        return set()
    feats = last_check(connection).get('features') or {}
    listed = peer_capabilities(connection)
    out = set()
    if feats.get('ticket_analysis') and (listed is None or 'analysis.jobs' in listed):
        out.add('analysis.jobs')
    if proposable_actions(connection) and (listed is None or 'signed_actions' in listed):
        out.add('signed_actions')
    if feats.get('alerts'):
        out.add('alerts')
    if listed is not None and revision3_routes_enabled():
        # Revision 3 only (peer_capabilities is None below it): the routes
        # Clientst0r calls since 51.113, when Rem0te lists them and an
        # administrator turned them on after the cross-peer test.
        out.update(c for c in REV3_ROUTE_CAPABILITIES if c in listed)
    return out


def revision3_routes_enabled() -> bool:
    from .identity import revision3_routes_enabled as enabled
    return enabled()


def diagnostics(connection) -> list[dict]:
    """Rem0te's read-only diagnostic catalog from its last compatible
    revision-3 check, when it offers diagnostics_readonly (51.113)."""
    if 'diagnostics_readonly' not in advertised(connection):
        return []
    return [dict(d) for d in (last_check(connection).get('peer_diagnostics') or []) if isinstance(d, dict)]


def proposable_actions(connection) -> list[dict]:
    """The catalog actions Rem0te advertises that Clientst0r defines
    (catalog.offered: data-driven, unknown actions never offered)."""
    from . import catalog
    return catalog.offered(connection)


def kinds_not_sent(connection) -> tuple:
    """REM0TE_KINDS_NOT_SENT less the kinds this Rem0te sends under an
    active revision 4 (monitor_kinds; none while revision 4 is inactive)."""
    from . import monitor_kinds
    sent = monitor_kinds.sent_by_peer(connection)
    return tuple((k, label) for k, label in REM0TE_KINDS_NOT_SENT if k not in sent)


def offered_profiles(connection) -> list[str]:
    return [p for p in (last_check(connection).get('model_profiles') or []) if isinstance(p, str)]


def profile_slug(profile) -> str:
    """The model profile name Rem0te knows a Clientst0r AI profile by. Stable
    across renames; Rem0te never learns the model or the key behind it."""
    return f'cs-profile-{profile.pk}'


def version_tuple(v) -> tuple[int, int, int] | None:
    m = _VERSION_RE.match(str(v or ''))
    return tuple(int(x) for x in m.groups()) if m else None


# --- Check pairing -------------------------------------------------------------

FAILURE_TEXT = {
    'NOT_CONFIGURED_LOCAL': 'Clientst0r\'s side is incomplete: {detail}',
    'UNREACHABLE': '{detail}',
    'BLOCKED': '{detail}',
    'NOT_CONFIGURED': 'Rem0te says the integration is not configured on that server (404 NOT_CONFIGURED): '
                      'INTEGRATION_PEERS_FILE is not set, or it lists no enabled peers. Add Clientst0r\'s entry '
                      'below to the peers file and restart the Rem0te API and worker.',
    'KEY_UNKNOWN': 'Rem0te does not know the key id "{key_id}" (401 Unknown key). The peers file must list peer '
                   '"{peer_id}" with request key "{kid}" — copy the entry below and restart Rem0te.',
    'CLOCK_SKEW': 'Rem0te refused the request timestamp (401: outside the allowed ±120 s window).{skew} Fix the '
                  'clock (NTP) on whichever side is wrong.',
    'SIGNATURE_REJECTED': 'Rem0te rejected the request signature (401). Either Rem0te\'s audience here '
                          '("{audience}") is not the peers file\'s peers[].audience for "{peer_id}", or the '
                          'request public key in the peers file is not Clientst0r\'s (fingerprint {fp}).',
    'HEADERS_REJECTED': 'Rem0te refused the signature headers as malformed (401).',
    'REPLAYED': 'Rem0te refused the request as a replay (401 REPLAYED). Try again; if it repeats, two '
                'Clientst0r instances may be sharing one identity.',
    'CLIENT_CERT': 'Rem0te requires a pinned client certificate for this peer (mTLS), and none was presented.',
    'RATE_LIMITED': 'Rem0te is rate limiting this peer (429). Try again shortly.',
    'CONTRACT_MISMATCH': 'Rem0te does not speak the contract revision Clientst0r was tested against: {detail}',
    'VERSION_INCOMPATIBLE': '{detail}',
    'PEER_MISMATCH': '{detail}',
    'SIGNING_KEY_MISMATCH': '{detail}',
    'INVALID_RESPONSE': '{detail}',
    'HTTP_ERROR': 'Rem0te answered HTTP {status}{code}.',
    'BUSINESS_MISMATCH': '{detail}',
}
BUSINESS_MISMATCH = 'BUSINESS_MISMATCH'


def _bind_business(connection, organizations, doc, pins, warnings) -> str:
    """Revision 2's `organizations`: record this organization's own entry and
    check its business against the one this connection is pinned to (the
    business its inventory API key answers for). Returns why the pairing
    must stop, or ''. Never stores another organization's entry."""
    from integrations.ticket_rmm import REM0TE_BUSINESS_PIN, TENANT_PIN
    own_id = organization_id(connection)
    own = next((o for o in organizations if isinstance(o, dict) and o.get('organization_id') == own_id), None)
    doc['organizations_count'] = len(organizations)
    if own is None:
        doc['org_mapped'] = False
        doc.pop('organization', None)
        warnings.append(f'Rem0te has no business mapped to this organization ("{own_id}"). A Platform Admin maps '
                        'it in Rem0te (POST /api/v1/admin/integration/mappings/organizations); analysis jobs and '
                        'alerts are refused until then.')
        return ''
    paused = sorted({p for p in own.get('paused') or [] if p in ('actions', 'remote', 'updates', 'integration')})
    business_id = client.safe_text(own.get('business_id'), 64)
    doc['org_mapped'] = True
    doc['organization'] = {'organization_id': own_id, 'business_id': business_id,
                           'business_name': client.safe_text(own.get('business_name'), 120), 'paused': paused}
    m = connection.field_mappings or {}
    pinned = str(m.get(REM0TE_BUSINESS_PIN) or m.get(TENANT_PIN) or '')
    if pinned and pinned != business_id:
        doc['business_binding'] = {
            'status': 'mismatch', 'pinned': pinned, 'reported': business_id,
            'detail': f'Rem0te binds organization "{own_id}" to business {business_id}, but this connection belongs '
                      f'to business {pinned} (its inventory API key). Clientst0r stopped the pairing so one '
                      "customer's alerts and computers are never filed under another."}
        return doc['business_binding']['detail']
    if not pinned:
        pins[TENANT_PIN] = business_id  # the inventory sync now refuses a key for any other business
    doc['business_binding'] = {'status': 'match', 'pinned': pinned or business_id, 'reported': business_id,
                               'detail': f'Organization "{own_id}" is bound to business {business_id}'
                                         + (' (pinned now).' if not pinned else ', the same business as the '
                                            'inventory API key.')}
    if paused:
        warnings.append('Rem0te reports a containment pause for this business: ' + ', '.join(paused) + '.')
    return ''


def _classify(r: client.Result, ctx: dict) -> tuple[str, str]:
    if r.transport in ('unreachable', 'timeout', 'read'):
        return 'UNREACHABLE', r.message
    if r.transport == 'blocked':
        return 'BLOCKED', r.message
    if r.transport:
        return 'INVALID_RESPONSE', r.message
    if r.status == 404 and r.code == 'NOT_CONFIGURED':
        return 'NOT_CONFIGURED', ''
    if r.status == 401:
        msg = r.message.lower()
        if r.code == 'REPLAYED':
            return 'REPLAYED', ''
        if 'unknown key' in msg:
            return 'KEY_UNKNOWN', ''
        if 'timestamp' in msg:
            return 'CLOCK_SKEW', ''
        if 'malformed' in msg or 'missing' in msg:
            return 'HEADERS_REJECTED', ''
        if 'certificate' in msg:
            return 'CLIENT_CERT', ''
        if r.clock_skew_s is not None and abs(r.clock_skew_s) > protocol.MAX_CLOCK_SKEW_S:
            return 'CLOCK_SKEW', ''
        return 'SIGNATURE_REJECTED', ''
    if r.status == 429:
        return 'RATE_LIMITED', ''
    return 'HTTP_ERROR', ''


def _text(code, ctx, detail='') -> str:
    skew = ctx.get('skew')
    return FAILURE_TEXT[code].format(
        detail=detail, skew=(f' Rem0te\'s clock is {skew:+d} s from Clientst0r\'s.' if isinstance(skew, int) else ''),
        **{k: v for k, v in ctx.items() if k != 'skew'})


def validate_capabilities(doc, connection, ident, meta=None) -> tuple[str, str, list[str]]:
    """(failure code or '', detail, warnings) for a capabilities response.
    `meta` (a dict) receives the revision Rem0te reports and the unknown
    field paths that were tolerated."""
    warnings: list[str] = []
    meta = meta if meta is not None else {}
    if not isinstance(doc, dict):
        return 'INVALID_RESPONSE', 'The capabilities response is not a JSON object.', warnings
    if doc.get('contract') != protocol.CONTRACT:
        return 'CONTRACT_MISMATCH', f'it reports contract "{client.safe_text(doc.get("contract"), 40)}", ' \
                                    f'Clientst0r speaks "{protocol.CONTRACT}".', warnings
    raw_rev = doc.get('contract_revision', 1)
    if not isinstance(raw_rev, int) or isinstance(raw_rev, bool) or raw_rev < 1:
        return 'CONTRACT_MISMATCH', 'its contract_revision is not a positive integer.', warnings
    errs, unknown, validated = schema.errors_from_peer('capabilities', doc, raw_rev)
    meta.update(contract_revision=raw_rev, validated_revision=validated, unknown_fields=unknown,
                negotiated_revision=schema.negotiated(raw_rev))
    if errs:
        return 'CONTRACT_MISMATCH', f'its capabilities (revision {raw_rev}) do not match the pinned schema (' + \
            '; '.join(client.safe_text(e, 80) for e in errs[:3]) + ').', warnings
    if validated != raw_rev and raw_rev <= IMPLEMENTED_REVISION:
        return 'CONTRACT_MISMATCH', (f'it reports revision {raw_rev} but sends a revision-{validated} document.'), \
            warnings
    if raw_rev > IMPLEMENTED_REVISION:
        logger.warning('Rem0te speaks ticket-rmm-v1 revision %s (Clientst0r implements %s); tolerated unknown '
                    'capabilities fields: %s', raw_rev, IMPLEMENTED_REVISION, ', '.join(unknown) or 'none')
        warnings.append(f'Rem0te speaks contract revision {raw_rev}; this Clientst0r implements revision '
                        f'{IMPLEMENTED_REVISION} and uses nothing newer'
                        + (f' (ignored: {", ".join(unknown[:6])})' if unknown else '') + '.')
    version = version_tuple(doc.get('rem0te_version'))
    tested_range = tested_versions()
    tested = tested_range[-1] if tested_range else version_tuple(pin()['rem0te_version'])
    if version is None:
        warnings.append(f'Rem0te reports its version as "{client.safe_text(doc.get("rem0te_version"), 40)}"; '
                        f'Clientst0r was tested against {pin()["rem0te_version"]}.')
    elif version < MIN_VERSION:
        return 'VERSION_INCOMPATIBLE', (f'Rem0te {doc["rem0te_version"]} is older than the oldest revision this '
                                        f'Clientst0r supports ({".".join(map(str, MIN_VERSION))}). Update Rem0te.'), \
            warnings
    elif not any(version[:2] == t[:2] for t in tested_range or [tested]):
        names = ', '.join(r['rem0te_version'] for r in tested_releases()) or pin()['rem0te_version']
        warnings.append(f'Rem0te {doc["rem0te_version"]} is a different release from the ones this Clientst0r was '
                        f'tested against ({names}). The contract check passed; run the cross-peer tests before '
                        'relying on new behaviour.')
    if doc.get('peer_id') != ident.peer_id:
        return 'PEER_MISMATCH', (f'Rem0te accepted the request as peer "{client.safe_text(doc.get("peer_id"), 64)}", '
                                 f'but Clientst0r is "{ident.peer_id}".'), warnings
    s = settings(connection)
    if doc.get('audience') != s['rem0te_audience']:
        return 'PEER_MISMATCH', (f'Rem0te calls itself "{client.safe_text(doc.get("audience"), 100)}", but this '
                                 f'connection has "{s["rem0te_audience"]}".'), warnings
    advertised_keys = {k.get('kid'): k.get('public_key_pem') for k in doc.get('signing_keys') or []}
    for k in s['signing_keys']:
        pem = advertised_keys.get(k.get('kid'))
        if pem is None:
            return 'SIGNING_KEY_MISMATCH', (f'Rem0te does not advertise the signing key "{k.get("kid")}" configured '
                                            'here. Advertised: ' + ', '.join(
                                                f'{kid} ({_fp(pem)})' for kid, pem in advertised_keys.items())
                                            + '. Compare the fingerprint with Rem0te\'s key and update this '
                                              'connection.'), warnings
        if not protocol.same_public_key(pem, k.get('public_key_pem') or ''):
            return 'SIGNING_KEY_MISMATCH', (f'Rem0te advertises a different public key under "{k.get("kid")}" '
                                            f'({_fp(pem)}) than the one configured here '
                                            f'({_fp(k.get("public_key_pem"))}).'), warnings
    if not doc['features'].get('ticket_analysis'):
        warnings.append('Rem0te does not offer ticket analysis to this peer.')
    if not doc['features'].get('alerts') and version and version >= ALERTS_VERSION:
        warnings.append('Rem0te does not offer alert events to this peer.')
    return '', '', warnings


def _fp(pem) -> str:
    try:
        return protocol.fingerprint(pem or '')
    except protocol.ProtocolError:
        return 'unreadable key'


def check(connection) -> dict:
    """Check pairing: signed capabilities + organization-mapping probe.
    Stores and returns the result (never raises for a remote failure)."""
    from integrations.ticket_rmm import CAPS, _save
    ident = identity.get(create=False)
    s = settings(connection)
    ctx = {'peer_id': getattr(ident, 'peer_id', ''), 'kid': getattr(ident, 'request_kid', ''),
           'key_id': identity.request_key_id(ident) if ident else '', 'audience': s['rem0te_audience'],
           'fp': (identity.public_view(ident) or {}).get('request', {}).get('fingerprint', '—') if ident else '—',
           'status': '', 'code': ''}
    previous = last_check(connection)
    doc: dict[str, Any] = {'protocol': 'ed25519', 'checked_at': _now(), 'ok': False, 'compatible': False,
                           'code': '', 'error': '', 'warnings': [],
                           'tested_against': {'contract': pin()['contract'], 'rem0te_version': pin()['rem0te_version'],
                                              'rem0te_sha': pin()['rem0te_sha']}}

    pins = {}

    def done(code='', detail=''):
        if code:
            doc.update(code=code, error=_text(code, ctx, detail)[:600])
            # An outage after a good check keeps the last good capabilities
            # (shown with the error); a protocol failure does not.
            if code in ('UNREACHABLE', 'RATE_LIMITED') and previous.get('compatible'):
                for k in ('features', 'model_profiles', 'limits', 'rem0te_version', 'signing_keys',
                          'org_mapped', 'fetched_at', 'contract_revision', 'validated_revision', 'organization',
                          'negotiated_revision', 'peer_capabilities', 'peer_diagnostics',
                          'business_binding', 'technicians', 'peer_additions'):
                    if k in previous:
                        doc[k] = previous[k]
                doc['compatible'] = True
            doc['failures'] = int(previous.get('failures') or 0) + 1 if not previous.get('ok') else 1
        else:
            doc['failures'] = 0
            if previous.get('technicians'):
                doc['technicians'] = previous['technicians']
        mappings = dict(connection.field_mappings or {})
        mappings.update(pins)
        mappings[CAPS] = doc
        _save(connection, mappings)
        return doc

    if not s['requested']:
        return done('NOT_CONFIGURED_LOCAL', 'the pairing is not switched on and approved yet.')
    if s['incomplete']:
        return done('NOT_CONFIGURED_LOCAL', s['incomplete'])
    missing = identity.configured(ident)
    if missing:
        return done('NOT_CONFIGURED_LOCAL', missing)
    try:
        r = client.request(connection, 'GET', '/capabilities', probe=True)
    except client.NotSent as e:
        return done('NOT_CONFIGURED_LOCAL', e.message)
    ctx['skew'] = r.clock_skew_s
    if not r.ok:
        code, detail = _classify(r, ctx)
        ctx['status'] = r.status
        ctx['code'] = f' ({r.code})' if r.code and not r.code.startswith('HTTP_') else ''
        return done(code, detail)
    meta: dict[str, Any] = {}
    code, detail, warnings = validate_capabilities(r.data, connection, ident, meta)
    doc['warnings'] = warnings
    doc.update(meta)
    if isinstance(r.clock_skew_s, int):
        doc['clock_skew_s'] = r.clock_skew_s
    if code:
        return done(code, detail)
    cap = r.data
    doc.update(ok=True, compatible=True, fetched_at=_now(), rem0te_version=cap['rem0te_version'],
               features=cap['features'], model_profiles=cap['model_profiles'], limits=cap['limits'],
               signing_keys=[{'kid': k['kid'], 'fingerprint': _fp(k['public_key_pem'])} for k in cap['signing_keys']])
    if doc['negotiated_revision'] >= 3 and isinstance(cap.get('capabilities'), list):
        # Revision 3: what this Rem0te offers, in Clientst0r's names (the
        # schema's closed list). The field is optional in the schema; when
        # it is absent, `features` decide alone, as in revision 2.
        doc['peer_capabilities'] = sorted({c for c in cap['capabilities'] if isinstance(c, str)})
        # Its read-only diagnostic catalog (validated by the schema), cleaned.
        doc['peer_diagnostics'] = [
            {'key': client.safe_text(d.get('key'), 64), 'label': client.safe_text(d.get('label'), 100),
             'description': client.safe_text(d.get('description'), 300),
             'device_classes': [client.safe_text(c, 20) for c in (d.get('device_classes') or [])][:10]}
            for d in (cap.get('diagnostics') or [])[:50] if isinstance(d, dict) and d.get('key')]
    _record_additions(doc, cap)
    if isinstance(r.clock_skew_s, int) and abs(r.clock_skew_s) > 60:
        warnings.append(f'Rem0te\'s clock is {r.clock_skew_s:+d} s from Clientst0r\'s; requests fail beyond ±120 s.')
    if isinstance(cap.get('organizations'), list):
        # Revision 2: the binding, stated by Rem0te. Only this organization's
        # own entry is kept: the others are other customers' businesses.
        problem = _bind_business(connection, cap['organizations'], doc, pins, warnings)
        if problem:
            # Not a processor for this connection until the binding agrees.
            doc.update(ok=False, compatible=False)
            return done(BUSINESS_MISMATCH, problem)
        from . import health
        paused = (doc.get('organization') or {}).get('paused') or []
        # A refusal recorded during a pause is history once Rem0te says the
        # pause is lifted; the next job or proposal shows any new problem.
        if 'integration' not in paused:
            health.clear(connection, 'jobs', code='CONTAINED')
        if 'actions' not in paused:
            health.clear(connection, 'actions', code='CONTAINED')
    elif cap['features'].get('alerts'):
        # Revision 1: is this organization mapped to a business in Rem0te?
        # Alert polling answers 403 for an unmapped organization and is
        # service-level (no technician token): a side-effect-free probe.
        probe = client.request(connection, 'GET', '/alerts/events',
                               query={'organization_id': organization_id(connection), 'after': 999999999},
                               probe=True)
        if probe.ok:
            doc['org_mapped'] = True
        elif probe.status == 403:
            doc['org_mapped'] = False
            warnings.append(f'Rem0te has no business mapped to this organization ("{organization_id(connection)}"). '
                            'A Platform Admin maps it in Rem0te (POST /api/v1/admin/integration/mappings/'
                            'organizations); analysis jobs and alerts are refused until then.')
        else:
            doc['org_mapped'] = None
            warnings.append(f'Could not confirm the organization mapping ({probe.code or probe.status}).')
    profiles = usable_profile_slugs(connection)
    missing_profiles = [p for p in profiles if p not in cap['model_profiles']]
    if missing_profiles:
        warnings.append('Rem0te does not offer these Clientst0r model profiles to this peer: '
                        + ', '.join(missing_profiles) + '. Add them to modelProfiles in the peers file.')
    return done()


def _record_additions(doc, cap):
    """Revision 4 is Clientst0r's proposal (CR-CS4), not agreed: what a
    newer Rem0te advertises is recorded for the connection page and used
    only once revision4.ACTIVE (never before agreement)."""
    if doc.get('contract_revision', 1) < revision4.PROPOSED_REVISION:
        return
    additions = revision4.parse_additions(cap)
    if additions:
        doc['peer_additions'] = additions


def usable_profile_slugs(connection) -> list[str]:
    try:
        from psa_ai.models import AIBusinessPolicy
        policy = AIBusinessPolicy.objects.filter(organization_id=connection.organization_id).first()
        if policy is None:
            return []
        return [profile_slug(p) for p in policy.allowed_profiles.filter(enabled=True).order_by('pk')]
    except Exception:
        return []


def status(connection) -> dict[str, Any]:
    """Plain-words pairing state and the to-do list for the connection page."""
    s = settings(connection)
    doc = last_check(connection)
    ident = identity.get(create=False)
    pending = False
    if connection.pk:
        from tech_access.models import ProtectedChange
        pending = any(c.payload.get('connection') == connection.pk for c in ProtectedChange.objects.filter(
            kind='business_mapping', status=ProtectedChange.PENDING))
    if s['needs_repair']:
        state, label = 'error', 'Needs re-pairing (Ed25519)'
        detail = ('This Rem0te pairing used shared secrets (HMAC). Rem0te authenticates Clientst0r only with '
                  'Ed25519 signatures, so Clientst0r has stopped all traffic to and from it. Follow the steps '
                  'below, then press Check pairing.')
    elif not s['requested'] and not pending:
        state, label, detail = 'off', 'Not paired', 'Ticket integration pairing is off for this connection.'
    elif not s['requested'] and pending:
        state, label = 'pending', 'Waiting for approval'
        detail = 'A second administrator has to approve this pairing (Settings → Security → Technician Access).'
    elif s['incomplete'] or identity.configured(ident):
        state, label = 'pending', 'Incomplete'
        detail = ' '.join(x for x in (s['incomplete'], identity.configured(ident)) if x)
    elif not doc:
        state, label, detail = 'checking', 'Not checked yet', 'Approved. Press Check pairing.'
    elif not doc.get('compatible'):
        state, label, detail = 'error', 'Not paired yet', doc.get('error') or 'The last check failed.'
    elif doc.get('error'):
        state, label = 'warning', 'Paired — last check failed'
        detail = doc['error'] + ' The capabilities below are from the last successful check.'
    else:
        state, label, detail = 'ok', 'Paired', 'Rem0te processes ticket-rmm-v1 requests for this organization.'
    from . import health
    return {
        'health': health.evaluate(connection),
        'protocol': 'ed25519', 'state': state, 'label': label, 'detail': detail, 'pending_approval': pending,
        'settings': s, 'check': doc, 'warnings': doc.get('warnings') or [],
        'capabilities': sorted(advertised(connection)), 'diagnostics': [],
        'checked_at': doc.get('checked_at', ''), 'tenant_name': '',
        'identity': identity.public_view(ident),
        'peer_entry': identity.peer_entry_json(connection, usable_profile_slugs(connection)),
        'organization_id': organization_id(connection),
        'proposable_actions': proposable_actions(connection),
        'kinds_not_sent': kinds_not_sent(connection),
        'pin': pin(),
        'steps': [
            "Generate Clientst0r's Rem0te keys (below) and set Clientst0r's audience and the address Rem0te "
            'reaches Clientst0r at.',
            'On the Rem0te server (root), add the peers-file entry shown below to INTEGRATION_PEERS_FILE — '
            'public keys, audiences and the two URLs — and restart the Rem0te API and integration worker.',
            "Enter Rem0te's audience and Rem0te's public signing key (and its key id) on this connection; save. "
            'A second administrator approves the pairing.',
            f'In Rem0te (Platform Admin, step-up), map organization "{organization_id(connection)}" to its '
            'business, and each technician ("tech-<Clientst0r user id>") to their Rem0te user; grant them '
            '"Ticket analysis (Clientst0r)" there.',
            'Press Check pairing.',
        ],
    }
