"""Export completeness: what came over, checked record by record.

For one migration plan:

* per type: records in the source export, imported (created, updated or
  mapped to an existing record), skipped, failed, could not be imported, and
  how many of them are found in Clientst0r right now through their source-ID
  mapping;
* spot checks: a sample of records per type, each with its source ID and a
  link to the record it became, to open and compare with the source;
* everything not imported, with the reason.

Read-only. Names and reasons pass through ``redact_text`` with the plan's
staged secrets, like the reconciliation report.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .normalize import KINDS
from .planner import mapped_target, mapping_for
from .redact import redact_text
from .report import _secrets, build_totals
from .targets import SPECS

KIND_LABELS = {
    'location': 'Locations', 'contact': 'Contacts', 'network': 'Networks', 'asset': 'Assets',
    'ip_address': 'IP addresses', 'password': 'Credentials', 'document': 'Documents', 'process': 'Runbooks',
    'website': 'Websites / domains', 'relation': 'Relationships', 'attachment': 'Files',
    'contract': 'Contracts', 'ticket': 'Tickets', 'ticket_comment': 'Ticket comments',
    'time_entry': 'Time entries', 'ticket_attachment': 'Ticket attachments', 'invoice': 'Invoices (imported history)',
}


def verify(plan, samples_per_kind=5):
    secrets = _secrets(plan)
    counts = defaultdict(Counter)
    spot = defaultdict(list)
    missing = []
    items = list(plan.items.select_related('staged').order_by('order', 'id'))
    for item in items:
        c = counts[item.target_kind]
        c['source'] += 1
        kind, obj = mapped_target(plan, mapping_for(plan, item.source_type, item.source_id))
        found = obj is not None and kind == item.target_kind
        if item.outcome == 'applied':
            c['imported'] += 1
            c[{'create': 'created', 'update': 'updated', 'link': 'matched'}.get(item.action, 'created')] += 1
        elif item.outcome == 'failed':
            c['failed'] += 1
        elif item.category == 'unavailable':
            c['unavailable'] += 1
        elif item.action == 'skip' or item.outcome == 'skipped':
            c['already' if item.category == 'unchanged' and found else 'skipped'] += 1
        else:
            c['pending'] += 1
        if found:
            c['in_clientst0r'] += 1
            if len(spot[item.target_kind]) < samples_per_kind:
                spec = SPECS[item.target_kind]
                try:
                    url = spec.url(obj)
                except Exception:  # noqa: BLE001 - a missing route never hides the record
                    url = ''
                spot[item.target_kind].append({
                    'source_type': item.source_type, 'source_id': item.source_id,
                    'name': redact_text(item.display_name, secrets),
                    'target_model': spec.model_name, 'target_id': obj.pk,
                    'target_label': redact_text(spec.label(obj), secrets), 'url': url,
                })
        elif not (item.category == 'unchanged'):
            reason = item.outcome_message if item.outcome == 'failed' else (item.reason or item.category)
            if item.outcome == 'applied':
                reason = 'imported, but the record is no longer in Clientst0r (deleted or rolled back)'
            elif item.outcome == 'pending' and item.action != 'skip':
                reason = 'not applied yet'
            missing.append({
                'item_id': item.pk, 'source_type': item.source_type, 'source_id': item.source_id,
                'name': redact_text(item.display_name, secrets), 'kind': item.target_kind,
                'category': item.category, 'outcome': item.outcome,
                'reason': redact_text(reason, secrets),
            })
    rows = []
    for kind in KINDS:
        if kind not in counts:
            continue
        c = counts[kind]
        expected = c['source'] - c['unavailable'] - c['skipped']
        rows.append({'kind': kind, 'label': KIND_LABELS.get(kind, kind),
                     **{k: c.get(k, 0) for k in ('source', 'imported', 'created', 'updated', 'matched',
                                                 'already', 'skipped', 'failed', 'unavailable', 'pending',
                                                 'in_clientst0r')},
                     'complete': c.get('failed', 0) == 0 and c.get('pending', 0) == 0
                     and c.get('in_clientst0r', 0) >= expected})
    totals = {k: sum(r[k] for r in rows) for k in ('source', 'imported', 'skipped', 'failed', 'unavailable',
                                                   'pending', 'in_clientst0r')}
    return {
        'rows': rows, 'totals': totals,
        'spot_checks': [{'kind': k, 'label': KIND_LABELS.get(k, k), 'records': spot[k]}
                        for k in KINDS if spot.get(k)],
        'not_imported': missing,
        'unavailable_endpoints': plan.unavailable or [],
        'measures': build_totals(plan, items),
        'complete': all(r['complete'] for r in rows) and not missing_failed(missing),
    }


def missing_failed(missing):
    return [m for m in missing if m['outcome'] == 'failed']
