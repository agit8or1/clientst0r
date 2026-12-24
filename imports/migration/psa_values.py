"""Ticket value mappings shared by the API and file sources added in 95.10
and 95.11 (Atera, SuperOps, JSON import).

Each source keeps its own mapping groups (``<system>_ticket_status`` ...), so
a choice made for one source never changes another. Defaults reuse the ITFlow
tables (status names, priority words), and the mapping page shows the
default and the current choice before anything is written.
"""
from __future__ import annotations

from . import itflow
from .normalize import _s

SYSTEMS = ('atera', 'superops', 'json', 'connectwise', 'autotask', 'halo', 'syncro')
SUFFIXES = ('ticket_status', 'ticket_priority', 'ticket_type', 'queue')
LABELS = {
    'ticket_status': 'Ticket status',
    'ticket_priority': 'Ticket priority',
    'ticket_type': 'Ticket category -> ticket type',
    'queue': 'Queue for imported tickets',
}
EXTRA_PRIORITY = {'very high': 'P1', 'p1': 'P1', 'p2': 'P2', 'p3': 'P3', 'p4': 'P4', 'very low': 'P4'}
EXTRA_STATUS = {'waiting on third party': 'waiting-on-vendor', 'awaiting customer': 'waiting-on-client',
                'customer replied': 'in-progress'}


def groups(system):
    return tuple(f'{system}_{s}' for s in SUFFIXES)


def suffix(group):
    """'atera_ticket_status' -> 'ticket_status' (None for other groups)."""
    for system in SYSTEMS:
        if group.startswith(system + '_') and group[len(system) + 1:] in SUFFIXES:
            return group[len(system) + 1:]
    return None


def _override(overrides, system, name, value):
    return (overrides.get(f'{system}_{name}') or {}).get(_s(value))


def status_slug(system, name, closed, overrides):
    choice = _override(overrides, system, 'ticket_status', name)
    if choice:
        return choice
    lowered = _s(name).lower()
    found = itflow.DEFAULT_STATUS.get(lowered) or EXTRA_STATUS.get(lowered)
    if found:
        return found
    return 'closed' if closed else 'new'


def priority_code(system, name, overrides):
    lowered = _s(name).lower()
    return (_override(overrides, system, 'ticket_priority', name)
            or itflow.DEFAULT_PRIORITY.get(lowered) or EXTRA_PRIORITY.get(lowered) or 'P3')


def ticket_type_slug(system, category, overrides):
    return _override(overrides, system, 'ticket_type', category) or itflow.DEFAULT_TICKET_TYPE


def queue_slug(system, overrides):
    return _override(overrides, system, 'queue', '*') or itflow.DEFAULT_QUEUE


def default_for(system, group_suffix, value, closed=False):
    if group_suffix == 'ticket_status':
        return status_slug(system, value, closed, {})
    if group_suffix == 'ticket_priority':
        return priority_code(system, value, {})
    if group_suffix == 'ticket_type':
        return ticket_type_slug(system, value, {})
    return queue_slug(system, {})


def ticket_fields(system, status, closed, priority, category, overrides):
    """The four mapped ticket fields of a canonical ticket."""
    return {'_status': status_slug(system, status, closed, overrides),
            '_priority': priority_code(system, priority, overrides),
            '_type': ticket_type_slug(system, category, overrides),
            '_queue': queue_slug(system, overrides)}
