"""
Clientst0r's proposal for ticket-rmm-v1 revision 4 (CR-CS4,
INTEGRATION_COORDINATION.md §18): catalog actions with parameter schemas,
six more monitor kinds, and remote-session confirmation events.

Inactive. The schemas live in contract/proposed/cs-r4-*.schema.json and are
not part of any contract revision; PIN.json is unchanged. Nothing here is
used with a peer until both sides record agreement in the coordination
document, a tested Rem0te release speaks revision 4, and ACTIVE is switched
on in the same change that vendors the revision. Until then `active()` is
False for every connection, so:

  * the new catalog actions are never offered (catalog.offered()),
  * the six monitor kinds stay "not sent" on the connection page and an
    event carrying one is skipped as not understood, exactly as today
    (monitor_kinds.accepted()),
  * launches stay "launch requested, not confirmed".

What the peer advertises is still recorded at Check pairing (`peer_additions`)
when a Rem0te reports revision 4 or newer, so an administrator can see it;
recording grants nothing.
"""
from __future__ import annotations

import hashlib
import json
from functools import cache

from . import protocol, schema

PROPOSED_REVISION = 4
# Switched on only together with vendoring the agreed revision 4 (see above).
ACTIVE = False

PROPOSED_DIR = schema.CONTRACT_DIR / 'proposed'
FILES = {
    'action-catalog': 'cs-r4-action-catalog.schema.json',
    'capabilities-additions': 'cs-r4-capabilities-additions.schema.json',
    'monitor-detail': 'cs-r4-monitor-detail.schema.json',
    'session-event': 'cs-r4-session-event.schema.json',
}


@cache
def load(name: str) -> dict:
    return json.loads((PROPOSED_DIR / FILES[name]).read_text())


def definition(name: str, key: str) -> dict | None:
    """One $defs entry of a proposed schema (an action's parameters, a
    monitor kind's detail), or None."""
    d = (load(name).get('$defs') or {}).get(key)
    return d if isinstance(d, dict) else None


def digest(doc) -> str:
    """SHA-256 of the canonical JSON of a schema: how both sides prove they
    mean the same parameter schema for an action."""
    return hashlib.sha256(protocol.canonical_json(doc).encode()).hexdigest()


def peer_reports(doc) -> int:
    """The revision the last check recorded the peer reporting (not capped)."""
    rev = (doc or {}).get('contract_revision')
    return rev if isinstance(rev, int) and not isinstance(rev, bool) else 1


def active(connection) -> bool:
    """Revision-4 behaviour applies to this connection: switched on here, the
    last check compatible, and the peer reports revision 4 or newer."""
    if not ACTIVE:
        return False
    from . import pairing
    doc = pairing.last_check(connection)
    return bool(doc.get('compatible')) and peer_reports(doc) >= PROPOSED_REVISION


def parse_additions(cap: dict) -> dict:
    """The proposed capabilities additions from a peer reporting revision 4+,
    validated against the proposed schema; {} when absent or not valid (an
    invalid addition is ignored, never half-used)."""
    if not isinstance(cap, dict):
        return {}
    extra = {k: cap[k] for k in ('action_catalog', 'alert_kinds', 'session_events') if k in cap}
    if not extra or schema.errors_for(load('capabilities-additions'), extra):
        return {}
    out = {}
    if 'action_catalog' in extra:
        out['action_catalog'] = [dict(e) for e in extra['action_catalog']]
    if 'alert_kinds' in extra:
        out['alert_kinds'] = sorted(set(extra['alert_kinds']))
    if 'session_events' in extra:
        out['session_events'] = bool(extra['session_events'])
    return out


def additions(connection) -> dict:
    """What the peer advertised, only while revision 4 is active for it."""
    if not active(connection):
        return {}
    from . import pairing
    doc = pairing.last_check(connection).get('peer_additions')
    return doc if isinstance(doc, dict) else {}
