"""Value mapping for PSA sources: what each source status / priority /
category / contract type becomes, with the default and the current choice,
for the mapping page. Changing a mapping rebuilds the plan from the staged
data (nothing is fetched or written), so its effect is previewed in the plan
before anything is applied."""
from __future__ import annotations

from collections import Counter

from . import itflow, psa_values

GROUP_LABELS = {
    'itflow_ticket_status': 'Ticket status',
    'itflow_ticket_priority': 'Ticket priority',
    'itflow_ticket_type': 'Ticket category -> ticket type',
    'itflow_queue': 'Queue for imported tickets',
    'itflow_contract_type': 'Contract type',
    'itflow_contract_status': 'Contract status (imported contracts are never active)',
    'itflow_archived': 'Archived records',
}


def choices_for(group):
    """[(value, label)] a group may map to."""
    from psa.models import Contract, Queue, TicketPriority, TicketStatus, TicketType
    shared = psa_values.suffix(group)
    if shared:
        group = f'itflow_{shared}'  # same targets as the ITFlow groups
    if group == 'itflow_ticket_status':
        return [(s.slug, s.name) for s in TicketStatus.objects.order_by('sort_order', 'name')]
    if group == 'itflow_ticket_priority':
        return [(p.code, f'{p.code} {p.name}') for p in TicketPriority.objects.order_by('sort_order', 'code')]
    if group == 'itflow_ticket_type':
        return [(t.slug, t.name) for t in TicketType.objects.filter(is_active=True).order_by('sort_order', 'name')]
    if group == 'itflow_queue':
        return [(q.slug, q.name) for q in Queue.objects.filter(is_active=True).order_by('sort_order', 'name')]
    if group == 'itflow_contract_type':
        return list(Contract.CONTRACT_TYPES)
    if group == 'itflow_contract_status':
        return [(s, s.capitalize()) for s in itflow.CONTRACT_STATUSES]
    if group == 'itflow_archived':
        return [('skip', 'Do not import archived records'), ('import', 'Import archived records too')]
    return []


def _status_name(raw):
    return str(raw.get('_status_name') or '')


def mapping_rows(plan):
    """One row per (group, source value) seen in the staging."""
    if plan.source_system in psa_values.SYSTEMS:
        return _shared_rows(plan)
    if plan.source_system != 'itflow':
        return []
    overrides = plan.type_overrides or {}
    seen = {g: Counter() for g in itflow.MAPPING_GROUPS}
    closed = {}
    for rec in plan.staged.filter(source_type__in=('ticket', 'contract')).only('source_type', 'raw'):
        raw = rec.raw
        if rec.source_type == 'ticket':
            name = _status_name(raw)
            seen['itflow_ticket_status'][name] += 1
            closed[name] = closed.get(name, False) or bool(itflow.parse_dt(raw.get('ticket_closed_at')))
            seen['itflow_ticket_priority'][str(raw.get('ticket_priority') or '')] += 1
            seen['itflow_ticket_type'][str(raw.get('ticket_category') or '')] += 1
            seen['itflow_queue']['*'] += 1
        else:
            seen['itflow_contract_type'][str(raw.get('contract_type') or '')] += 1
            seen['itflow_contract_status'][str(raw.get('contract_status') or '')] += 1
    archived = sum(1 for rec in plan.staged.only('source_type', 'raw')
                   if itflow.ARCHIVE_PREFIX.get(rec.source_type)
                   and itflow.is_archived(rec.raw, itflow.ARCHIVE_PREFIX[rec.source_type]))
    if archived:
        seen['itflow_archived']['*'] = archived

    def default(group, value):
        if group == 'itflow_ticket_status':
            return itflow.status_slug(value, closed.get(value, False), {})
        if group == 'itflow_ticket_priority':
            return itflow.priority_code(value, {})
        if group == 'itflow_ticket_type':
            return itflow.ticket_type_slug(value, {})
        if group == 'itflow_queue':
            return itflow.queue_slug({})
        if group == 'itflow_contract_type':
            return itflow.contract_type(value, {})
        if group == 'itflow_contract_status':
            return itflow.contract_status(value, None, {})
        return 'skip'

    rows = []
    for group in itflow.MAPPING_GROUPS:
        if not seen[group]:
            continue
        choices = choices_for(group)
        valid = {v for v, _ in choices}
        for value, count in sorted(seen[group].items()):
            d = default(group, value)
            current = (overrides.get(group) or {}).get(value) or d
            rows.append({'group': group, 'group_label': GROUP_LABELS[group], 'value': value,
                         'display': {'*': 'all'}.get(value, value) or '(empty)', 'count': count,
                         'default': d, 'current': current, 'overridden': current != d,
                         'missing': current not in valid, 'choices': choices})
    return rows


def _shared_counts(plan):
    """(value counts per suffix, {status: closed}) over the plan's staged tickets."""
    seen = {s: Counter() for s in psa_values.SUFFIXES}
    closed = {}
    for rec in plan.staged.filter(source_type='ticket').only('raw'):
        values = rec.raw.get('_values') or {}
        status = str(values.get('status') or '')
        seen['ticket_status'][status] += 1
        closed[status] = closed.get(status, False) or bool(values.get('closed'))
        seen['ticket_priority'][str(values.get('priority') or '')] += 1
        seen['ticket_type'][str(values.get('category') or '')] += 1
        seen['queue']['*'] += 1
    return seen, closed


def _shared_group_rows(system, sfx, counter, closed, overrides):
    group = f'{system}_{sfx}'
    choices = choices_for(group)
    valid = {v for v, _ in choices}
    rows = []
    for value, count in sorted(counter.items()):
        d = psa_values.default_for(system, sfx, value, closed.get(value, False))
        current = (overrides.get(group) or {}).get(value) or d
        rows.append({'group': group, 'group_label': psa_values.LABELS[sfx], 'value': value,
                     'display': {'*': 'all'}.get(value, value) or '(empty)', 'count': count,
                     'default': d, 'current': current, 'overridden': current != d,
                     'missing': current not in valid, 'choices': choices})
    return rows


def _shared_rows(plan):
    """Mapping rows for the 95.10/95.11 sources: their staged tickets carry
    the normalised source values under ``_values`` (status, closed, priority,
    category), set by the stager."""
    overrides = plan.type_overrides or {}
    seen, closed = _shared_counts(plan)
    rows = []
    for sfx in psa_values.SUFFIXES:
        if seen[sfx]:
            rows += _shared_group_rows(plan.source_system, sfx, seen[sfx], closed, overrides)
    return rows
