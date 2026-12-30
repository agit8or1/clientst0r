"""Building blocks: what a check returns and how a check is described."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

OK, ATTENTION, CRITICAL, UNKNOWN, NOT_APPLICABLE = 'ok', 'attention', 'critical', 'unknown', 'not_applicable'

# state -> (label, badge modifier, meaning)
STATES = {
    CRITICAL: ('Critical', 'danger', 'Fix now. Cannot be covered by an exception.'),
    ATTENTION: ('Needs attention', 'warn', 'Weaker than recommended.'),
    UNKNOWN: ('Unknown', 'info', 'Not measured: Clientst0r cannot see it, or the check failed. Not a pass.'),
    OK: ('OK', 'active', 'Met the recommendation when it was checked.'),
    NOT_APPLICABLE: ('Not applicable', 'neutral', 'Does not apply to this installation.'),
}
SEVERITIES = ('high', 'medium', 'low')
MAX_DETAILS = 25


@dataclass(frozen=True)
class Finding:
    """One check's answer.

    ``observed``, ``reason`` and ``scope`` are safe to hand out: counts, states
    and dates only, never a name, address, host or path. Those belong in
    ``details``, which only the page for administrators shows; the report and
    the export leave them out."""
    state: str
    observed: str
    reason: str = ''
    scope: str = ''
    details: tuple = ()


@dataclass(frozen=True)
class Check:
    id: str
    area: str
    title: str
    severity: str           # how much it matters when it is not met
    run: Callable[[], Finding]
    steps: tuple            # recommended steps
    verify: str
    rollback: str
    link: str = ''          # URL name of the page that owns the setting or evidence
    link_label: str = ''
    scope: str = 'This installation'


def ok(observed, reason='', **kw):
    return Finding(OK, observed, reason, **kw)


def attention(observed, reason, **kw):
    return Finding(ATTENTION, observed, reason, **kw)


def critical(observed, reason, **kw):
    return Finding(CRITICAL, observed, reason, **kw)


def unknown(observed, reason, **kw):
    return Finding(UNKNOWN, observed, reason, **kw)


def not_applicable(observed, reason='', **kw):
    return Finding(NOT_APPLICABLE, observed, reason, **kw)


def n(count, singular, plural=''):
    """'1 key' / '3 keys'."""
    return f'{count} {singular if count == 1 else (plural or singular + "s")}'


def day(when):
    return f'{when:%Y-%m-%d}' if when else 'never'


def names(rows):
    """At most MAX_DETAILS lines, saying how many were left out."""
    rows = [str(r) for r in rows]
    if len(rows) > MAX_DETAILS:
        return (*rows[:MAX_DETAILS], f'and {len(rows) - MAX_DETAILS} more')
    return tuple(rows)
