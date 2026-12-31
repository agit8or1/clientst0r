"""Post-quantum readiness of each place that uses public-key cryptography (158).
Pure: data in, result out.

A place is one asset, component and purpose (key establishment or signature).
Its status comes from the strongest statement the current evidence allows.
Capability, configuration and observed use are never merged, stale or disputed
evidence proves nothing, and a place without information counts as unknown.
"""
from __future__ import annotations

from dataclasses import dataclass

from .. import vocab

PURPOSES = ('key_establishment', 'signature', 'certificate')
STATUSES = (
    ('verified', 'Verified against the policy'), ('pq_enabled', 'Post-quantum enabled'),
    ('hybrid_enabled', 'Hybrid enabled'), ('scheduled', 'Migration scheduled'), ('exception', 'Exception approved'),
    ('disabled', 'Supported but disabled'), ('pq_supported', 'Post-quantum supported'),
    ('hybrid_supported', 'Hybrid supported'), ('vendor', 'Vendor assessment required'), ('unknown', 'Unknown'),
)
CAPABLE = frozenset({'supported', 'installed', 'vendor_attested', 'manual_attested'})
DEPLOYED = frozenset({'verified', 'pq_enabled', 'hybrid_enabled'})
KNOWN_CAPABLE = DEPLOYED | {'disabled', 'pq_supported', 'hybrid_supported'}


@dataclass(frozen=True)
class Use:
    quantum: str            # taxonomy: vulnerable, resistant, hybrid, unknown
    state: str              # vocab.EVIDENCE_STATES
    reliable: bool          # current and undisputed evidence
    outcome: str            # result of the policy
    plan: str = ''          # 'scheduled' or 'exception' from the finding


def _strongest(uses, words):
    """Status for post-quantum or hybrid uses. `words`: (resistant, hybrid)."""
    kinds = {use.quantum for use in uses}
    return words[0] if 'resistant' in kinds else words[1] if 'hybrid' in kinds else ''


def _without(uses):
    """A place where nothing shows post-quantum capability."""
    plans = {use.plan for use in uses}
    for plan in ('exception', 'scheduled'):
        if plan in plans:
            return plan
    return 'vendor' if any(use.quantum == 'vulnerable' for use in uses) else 'unknown'


def _with(safe):
    """Status of a place with reliable statements about post-quantum or hybrid algorithms; '' when they say nothing."""
    active = [use for use in safe if use.state in vocab.IN_FORCE_STATES]
    if any(use.state == 'observed' and use.outcome == 'compliant' for use in active):
        return 'verified'
    if active:
        return _strongest(active, ('pq_enabled', 'hybrid_enabled'))
    states = {use.state for use in safe}
    if 'disabled' in states:
        return 'disabled'
    return _strongest(safe, ('pq_supported', 'hybrid_supported')) if states & CAPABLE else ''


def status_of(uses):
    reliable = [use for use in uses if use.reliable]
    return _with([use for use in reliable if use.quantum in ('resistant', 'hybrid')]) or _without(reliable)


def metrics(statuses, still_vulnerable):
    """Separate counts. `still_vulnerable`: places where a vulnerable algorithm is in force."""
    return {'places': len(statuses), 'capable': sum(s in KNOWN_CAPABLE for s in statuses),
            'deployed': sum(s in DEPLOYED for s in statuses), 'verified': statuses.count('verified'),
            'unknown': statuses.count('unknown'), 'remaining': still_vulnerable}
