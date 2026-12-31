"""Datasets about the inventory, policy, readiness and evidence (158)."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from assets.models import Asset

from .. import assessment, findings, policies, vocab
from ..engine import risk
from ..engine.taxonomy import get
from ..models import (
    BusinessContext,
    ScopeSwitch,
    StandardVersion,
    VendorProduct,
)
from .base import dataset

LABEL = {'outcome': dict(assessment.OUTCOMES), 'state': dict(vocab.EVIDENCE_STATES), 'purpose': dict(vocab.PURPOSES),
         'category': dict(vocab.COLLECTION_CATEGORIES), 'source': dict(vocab.SOURCES),
         'confidence': dict(vocab.CONFIDENCE), 'class': dict(risk.CLASSES)}
INVENTORY = ('Customer', 'Asset', 'Component', 'Version', 'Vendor', 'Category', 'Protocol', 'Used for', 'Algorithm',
             'Evidence', 'Seen', 'Result')


# --- figures -----------------------------------------------------------------------

@dataset('figures', 'Key figures', ('Figure', 'Value', 'Of', 'Meaning'))
def figures(scope):
    reports = list(scope.readiness.values())

    def add(part, name):
        return sum(report[part][name] for report in reports)
    levels = Counter()
    for org in scope.orgs:
        levels.update({row['label']: row['all'] for row in findings.exposure(org)})
    places = add('metrics', 'places')
    rows = [
        *((f'Open findings: {label.lower()}', levels[label], sum(levels.values()), '') for label in levels),
        ('Assets with current evidence', add('coverage', 'covered'), add('coverage', 'assets'),
         'Nothing is known about the others.'),
        ('Records that meet the policy', add('compliance', 'compliant'), add('compliance', 'records'),
         f'{add("compliance", "unknown")} can\'t be judged.'),
        ('Places that can do post-quantum or hybrid', add('metrics', 'capable'), places, 'Capability, not use.'),
        ('Places where it is switched on', add('metrics', 'deployed'), places, ''),
        ('Places where its use was seen', add('metrics', 'verified'), places, 'The only figure for finished work.'),
        ('Places left to migrate', add('metrics', 'remaining'), places, 'A vulnerable algorithm is still in use.')]
    return rows, 'These figures cover the whole customer, not only the site.' if scope.asset_ids is not None else ''


@dataset('customers', 'Customers', ('Customer', 'Critical', 'High', 'Medium', 'Low', 'Unknown', 'Assets with evidence',
                                    'Assets', 'Left to migrate', 'Last assessed'))
def customers(scope):
    seen = dict(ScopeSwitch.objects.filter(site_key=0, organization__in=scope.orgs).values_list(
        'organization_id', 'assessed_at'))
    for org in scope.orgs:
        report = scope.readiness[org.pk]
        levels = {row['key']: row['all'] for row in findings.exposure(org)}
        yield (org.name, *(levels.get(key, 0) for key in ('critical', 'high', 'medium', 'low', 'unknown')),
               report['coverage']['covered'], report['coverage']['assets'], report['metrics']['remaining'],
               seen.get(org.pk) or 'Never')


# --- inventory ---------------------------------------------------------------------

def _quantum(record):
    algorithm = get(record.algorithm_key)
    return algorithm.quantum if algorithm else 'unknown'


def _state(record):
    return record.current.state if record.current else 'unknown'


FIELDS = {'categories': lambda r, _o: r.category, 'purposes': lambda r, _o: r.purpose, 'states': lambda r, _o: _state(r),
          'outcomes': lambda _r, o: o.outcome, 'quantum': lambda r, _o: _quantum(r),
          'reasons': lambda _r, o: o.reason}


def _matches(record, result, protocol, words, wanted):
    if protocol and protocol.casefold() not in f'{record.protocol} {record.component}'.casefold():
        return False
    text = f'{record.vendor} {record.component} {record.protocol} {record.asset_name}'.casefold()
    if words and not any(word.casefold() in text for word in words):
        return False
    return all(FIELDS[name](record, result) in values for name, values in wanted.items() if values)


def select(scope, protocol='', words=(), policy='', **wanted):
    """Judged records that fit the filters. `policy`: judge by this one instead of the customer's own."""
    pairs = scope.judged_by(policy) if policy else scope.judged
    return [(r, o) for r, o in pairs if _matches(r, o, protocol, words, wanted)]


FILTERS = ('categories', 'purposes', 'states', 'outcomes', 'quantum', 'protocol', 'words')


def _line(scope, record, result):
    seen = record.current
    return (scope.names[record.organization_id], record.asset_name, record.component, record.component_version,
            record.vendor, LABEL['category'][record.category], f'{record.protocol} {record.protocol_version}'.strip(),
            LABEL['purpose'][record.purpose], record.algorithm_name, LABEL['state'][_state(record)],
            seen.last_seen_at if seen else None, LABEL['outcome'][result.outcome])


@dataset('inventory', 'Inventory', INVENTORY, needs=('inventory',), filters=FILTERS)
def inventory(scope, **wanted):
    return [_line(scope, record, result) for record, result in select(scope, **wanted)]


@dataset('deadlines', 'Transition dates for what is in use',
         ('Customer', 'Asset', 'Component', 'Algorithm', 'Today', 'From', 'Then', 'Planned'), needs=('inventory',),
         filters=FILTERS)
def deadlines(scope, **wanted):
    rows = [(scope.names[r.organization_id], r.asset_name, r.component, r.algorithm_name, LABEL['outcome'][o.outcome],
             o.next_date, LABEL['outcome'].get(o.next_status, o.next_status), 'Yes' if o.planned else 'No')
            for r, o in select(scope, **wanted) if o.next_date]
    return sorted(rows, key=lambda row: row[5])


def _provider(record):
    return f'{record.vendor} {record.component} {record.component_version}'.strip() or 'Not stated'


GROUPS = {'algorithm': lambda r: r.algorithm_name, 'protocol': lambda r: f'{r.protocol} {r.protocol_version}'.strip(),
          'category': lambda r: LABEL['category'][r.category], 'provider': _provider, 'purpose': lambda r: LABEL['purpose'][r.purpose]}


@dataset('distribution', 'How often', ('Name', 'Records', 'Assets', 'Meets the policy', 'Being phased out', 'Not allowed',
                                       'Unknown'), filters=FILTERS)
def distribution(scope, by='algorithm', **wanted):
    groups = defaultdict(list)
    for record, result in select(scope, **wanted):
        groups[GROUPS[by](record) or 'Not stated'].append((record, result.outcome))
    for name, members in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0])):
        counts = Counter(outcome for _record, outcome in members)
        yield (name, len(members), len({record.asset_id for record, _outcome in members if record.asset_id}),
               counts['compliant'], counts['deprecated'], counts['disallowed'], counts['unknown'])


@dataset('uncovered', 'Assets without current evidence', ('Customer', 'Asset', 'Type', 'Manufacturer', 'Model'),
         needs=('inventory',))
def uncovered(scope):
    seen = {r.asset_id for r, _o in scope.judged if r.asset_id and r.current and r.current.fresh_until > scope.now}
    rows = Asset.objects.filter(organization__in=scope.orgs).exclude(pk__in=seen).order_by('organization_id', 'name')
    if scope.asset_ids is not None:
        rows = rows.filter(pk__in=scope.asset_ids)
    return [(scope.names[a.organization_id], a.name, a.get_asset_type_display(), a.manufacturer, a.model) for a in rows]


@dataset('unknown', 'Records that can\'t be judged', ('Customer', 'Asset', 'Component', 'Algorithm', 'Reason', 'What to do'),
         needs=('inventory',))
def unknown(scope):
    return [(scope.names[r.organization_id], r.asset_name, r.component, r.algorithm_name,
             assessment.REASONS[o.reason], findings.GAP_ACTIONS.get(o.reason, ''))
            for r, o in scope.judged if o.outcome == 'unknown']


@dataset('certificates', 'Certificates of monitored websites',
         ('Customer', 'Website', 'Issuer', 'Issued to', 'Expires', 'Days left', 'Negotiated version'), needs=('inventory',))
def certificates(scope, within=None):
    from monitoring.models import WebsiteMonitor
    rows = WebsiteMonitor.objects.filter(organization__in=scope.orgs, ssl_enabled=True).exclude(ssl_expires_at=None)
    if within is not None:
        rows = rows.filter(ssl_expires_at__lte=scope.now + timedelta(days=within))
    if scope.asset_ids is not None:
        return [], 'Monitored websites belong to no site, so they are not in a report for one site.'
    return [(scope.names[m.organization_id], m.name, m.ssl_issuer, m.ssl_subject, m.ssl_expires_at.date(),
             (m.ssl_expires_at - scope.now).days, m.ssl_version) for m in rows.order_by('ssl_expires_at')]


@dataset('issuers', 'Certificate authorities', ('Issuer', 'Certificates', 'First expiry'))
def issuers(scope):
    from monitoring.models import WebsiteMonitor
    found = defaultdict(list)
    for name, day in WebsiteMonitor.objects.filter(organization__in=scope.orgs, ssl_enabled=True).exclude(
            ssl_expires_at=None).values_list('ssl_issuer', 'ssl_expires_at'):
        found[name or 'Not stated'].append(day)
    return [(name, len(days), min(days).date()) for name, days in sorted(found.items())]


# --- readiness ---------------------------------------------------------------------

@dataset('places', 'Places that use public-key cryptography',
         ('Customer', 'Asset', 'Component', 'Used for', 'Status', 'Vendor says', 'Left to migrate'), needs=('inventory',))
def places(scope, statuses=(), remaining=False):
    def fits(row):
        return ((not statuses or row['status'] in statuses) and (row['remaining'] or not remaining)
                and (scope.asset_ids is None or row['asset_id'] in scope.asset_ids))
    return [(org.name, row['asset'], row['component'], row['purpose'], row['label'],
             row['vendor'].get_status_display() if row['vendor'] else 'Not recorded', 'Yes' if row['remaining'] else 'No')
            for org in scope.orgs for row in scope.readiness[org.pk]['places'] if fits(row)]


@dataset('vendors', 'Vendor answers', ('Product', 'Status', 'Post-quantum', 'Hybrid', 'Versions', 'Hardware needed',
                                       'Roadmap', 'End of support', 'Last checked'))
def vendor_table(scope, statuses=(), hardware=False, roadmap=False):
    rows = VendorProduct.objects.all()
    if statuses:
        rows = rows.filter(status__in=statuses)
    if hardware:
        rows = rows.exclude(required_hardware='')
    if roadmap:
        rows = rows.exclude(roadmap='')
    return [(str(v), v.get_status_display(), v.get_post_quantum_display(), v.get_hybrid_display(), v.supported_versions,
             v.required_hardware, v.roadmap, v.end_of_support, v.verified_on) for v in rows]


@dataset('confidentiality', 'How long data has to stay secret',
         ('Customer', 'Asset', 'Data', 'Has to stay secret for', 'Exposure', 'Owner', 'Backups kept'), needs=('inventory',))
def confidentiality(scope):
    rows = BusinessContext.objects.filter(organization__in=scope.orgs).exclude(lifetime='unknown').select_related('asset')
    order = [key for key, _label in risk.LIFETIMES]
    found = [row for row in rows if scope.asset_ids is None or row.asset_id in scope.asset_ids]
    return [(scope.names[c.organization_id], c.asset.name if c.asset else 'All other assets',
             c.get_data_class_display() or 'Unknown', c.get_lifetime_display(), c.get_exposure_display(),
             c.business_owner, c.backup_retention) for c in sorted(found, key=lambda c: -order.index(c.lifetime))]


# --- policy ------------------------------------------------------------------------

@dataset('rules', 'Rules and their dates', ('Policy', 'Rule', 'Today', 'Later', 'What to do', 'Source', 'Records'))
def rules(scope):
    counts = Counter((scope.profiles[r.organization_id].key, o.rule_id) for r, o in scope.judged if o.rule_id)
    for profile in {p.key: p for p in scope.profiles.values()}.values():
        for rule in profile.rules:
            steps = rule['steps']
            later = '; '.join(f'{s["status"]} from {s["from"]}{" (planned)" if s.get("planned") else ""}' for s in steps[1:])
            yield (profile.title, rule['title'], steps[0]['status'], later, rule['action'],
                   profile.sources[rule['source']]['title'], counts[(profile.key, rule['id'])])


@dataset('versions', 'Policy versions', ('Policy', 'Version', 'State', 'Origin', 'Decided', 'Person', 'Note'))
def versions(_scope, waiting=False):
    rows = StandardVersion.objects.select_related('decided_by')
    if waiting:
        rows = rows.filter(status=StandardVersion.PROPOSED)
    return [(v.title, v.version, v.get_status_display(), v.get_origin_display(), v.decided_at,
             str(v.decided_by or ''), v.note) for v in rows]


@dataset('policy_impact', 'What a waiting policy version would change',
         ('Policy', 'Version', 'Customers', 'Assets', 'New rules', 'Changed rules', 'Removed rules'), needs=('install',))
def policy_impact(_scope):
    for version in StandardVersion.objects.filter(status=StandardVersion.PROPOSED):
        found = policies.impact(version)
        yield (version.title, version.version, found['customers'], found['assets'],
               *(len(found['rules'][kind]) for kind in ('added', 'changed', 'removed')))


# --- evidence ----------------------------------------------------------------------

@dataset('evidence', 'Evidence', ('Customer', 'Asset', 'Component', 'Algorithm', 'Source', 'Confidence', 'Last seen',
                                  'Valid until'), needs=('inventory',))
def evidence(scope, stale=False, confidence=()):
    for record, _result in scope.judged:
        seen = record.current
        if seen is None or (stale and seen.fresh_until > scope.now) or (confidence and seen.confidence not in confidence):
            continue
        yield (scope.names[record.organization_id], record.asset_name, record.component, record.algorithm_name,
               LABEL['source'][seen.source], LABEL['confidence'][seen.confidence], seen.last_seen_at, seen.fresh_until.date())


@dataset('sources', 'Sources', ('Customer', 'Source', 'Records', 'Newest', 'Oldest', 'Expired'))
def sources(scope):
    groups = defaultdict(list)
    for record, _result in scope.judged:
        if record.current:
            groups[(scope.names[record.organization_id], LABEL['source'][record.current.source])].append(record.current)
    for (customer, source), seen in sorted(groups.items()):
        days = [e.last_seen_at for e in seen]
        yield customer, source, len(seen), max(days), min(days), sum(e.fresh_until <= scope.now for e in seen)
