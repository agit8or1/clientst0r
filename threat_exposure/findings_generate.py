"""Automated finding generation (118.17, section 19).

`conditions(org)` reads only stored records and returns the conditions that
deserve a finding now, plus the ones whose source affirmatively shows them
cleared:

* control gaps   applicable controls the latest stored ScoreResult
                 ("Why this score?" breakdown) reads as missing, failed,
                 misconfigured (status ``missing``) or stale. Unknown is never
                 a gap: it is not a confirmed failure;
* overrides      critical overrides the latest result triggered. One raised
                 by a control merges into that control's finding (severity
                 critical, the override rule linked); one raised by an incident
                 or a threat-intelligence match gets its own finding; one raised
                 by a finding already is that finding;
* candidates     live endpoint finding-candidate observations (118.8,
                 ``prefill_endpoint.finding_candidates``);
* detections     open remote access tool detections flagged unauthorized,
                 undocumented, redundant or abandoned (118.9), and critical
                 systems confirmed not recoverable (not covered, or the latest
                 restore test failed; 118.12). Stale detections are skipped.

`sync(org)` turns them into `Finding` rows: one per dedup key and customer
(the database enforces it), updated in place when seen again, reopened when a
remediated finding's condition returns, and moved to "Pending verification"
when the source shows the condition cleared or the linked ticket closed.
Neither proves remediation: only `remediation.verify` sets "Remediated".
Findings a person recorded are never changed by generation (except that a
closed ticket moves them to "Pending verification").

Nothing runs unless the module and the "Automated findings" switch are on.
Automated tickets additionally need "Automated ticket creation" and are only
filed for new or reopened critical and high findings without a ticket; a
finding never gets a second ticket.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from django.db import transaction
from django.utils import timezone

from . import access, audit
from .scoring import constants as C

log = logging.getLogger(__name__)

SWITCH = 'automated_findings_enabled'
TICKET_SWITCH = 'automated_tickets_enabled'
GAP_STATUSES = ('missing', 'stale')
CLEAR_STATUSES = ('effective', 'partial', 'compensating', 'not_applicable')
# Workflow statuses that move to "Pending verification" when the source shows
# the condition cleared or the linked ticket closed.
WORKING_STATUSES = frozenset({'new', 'under_review', 'confirmed', 'assigned', 'scheduled', 'in_progress',
                              'awaiting_vendor', 'reopened'})
AUTO_TICKET_SEVERITIES = (C.SEVERITY_CRITICAL, C.SEVERITY_HIGH)
SEVERITY_RANK = C.SEVERITY_RANK  # 0 = most severe
DETECTION_FLAGS = {'unauthorized': C.SEVERITY_HIGH, 'undocumented': C.SEVERITY_MEDIUM,
                   'redundant': C.SEVERITY_LOW, 'abandoned': C.SEVERITY_LOW}
DETECTION_LABELS = {'unauthorized': 'Unauthorized remote access tool', 'undocumented': 'Undocumented remote access tool',
                    'redundant': 'Redundant remote access tool', 'abandoned': 'Abandoned remote access tool'}


@dataclass
class Condition:
    dedup_key: str
    origin: str
    title: str
    category: str
    severity: str
    source_ref: str = ''
    description: str = ''
    evidence: str = ''
    business_impact: str = ''
    recommended_remediation: str = ''
    detection_source: str = 'assessment'
    risk_contribution: Optional[Decimal] = None
    control: object = None
    control_assessment: object = None
    external_service: object = None
    override_rule: object = None
    assets: list = field(default_factory=list)
    locations: list = field(default_factory=list)
    observations: list = field(default_factory=list)


def _dec(value):
    if value is None:
        return None
    try:
        return Decimal(str(round(float(value), 2)))
    except (TypeError, ValueError):
        return None


def gap_severity(control, status):
    """Severity of a control gap: controls that carry a critical override and
    heavy controls (weight 8+) are high, weight 5+ medium, the rest low;
    stale evidence is one level lower than a confirmed failure."""
    if control is not None and control.critical_override:
        sev = C.SEVERITY_HIGH
    elif control is not None and control.weight >= 8:
        sev = C.SEVERITY_HIGH
    elif control is not None and control.weight >= 5:
        sev = C.SEVERITY_MEDIUM
    else:
        sev = C.SEVERITY_LOW
    if status == 'stale':
        sev = {C.SEVERITY_HIGH: C.SEVERITY_MEDIUM, C.SEVERITY_MEDIUM: C.SEVERITY_LOW}.get(sev, sev)
    return sev


def more_severe(a, b):
    return a if SEVERITY_RANK.get(a, 9) <= SEVERITY_RANK.get(b, 9) else b


def control_key(control_id, scope_id):
    return f'control:{control_id}@{scope_id or "customer"}'[:200]


def latest_result(org, *, compute_missing=True):
    from .models import ScoreResult
    row = ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk').first()
    if row is None and compute_missing:
        from . import recalc
        row = recalc.recalculate(org)
    return row


def _scope_label(row):
    if row is None:
        return ''
    if row.scope_kind == 'customer':
        return ''
    for attr in ('external_service', 'location', 'zone', 'asset'):
        obj = getattr(row, attr, None)
        if obj is not None:
            return str(obj)
    if row.scope_kind == 'population':
        return row.population
    return row.get_scope_kind_display()


def _control_conditions(org, result_row, present, cleared):
    from .models import ControlAssessment, ControlDefinition, CriticalOverrideRule
    breakdown = (result_row.breakdown or {}) if result_row is not None else {}
    nodes = []
    for cat in breakdown.get('categories', []):
        for node in cat.get('controls', []):
            nodes.append((cat.get('category'), node))
    keys = {n.get('control_id') for _c, n in nodes}
    for o in breakdown.get('overrides', []):
        src = o.get('source') or ''
        if src.startswith('control:'):
            keys.add(src.split(':', 1)[1])
    controls = {c.key: c for c in ControlDefinition.objects.filter(key__in=keys)}
    rows = {}
    for r in (ControlAssessment.objects.filter(organization=org, control__key__in=keys)
              .select_related('control', 'location', 'zone', 'asset', 'external_service')):
        rows[(r.control.key, r.scope_key)] = r
    for category, node in nodes:
        cid, sid = node.get('control_id'), node.get('scope_id')
        key = control_key(cid, sid)
        status = node.get('status')
        if status in CLEAR_STATUSES:
            cleared.add(key)
            continue
        if status not in GAP_STATUSES:
            continue
        ctl = controls.get(cid)
        row = rows.get((cid, sid or 'customer'))
        scope = _scope_label(row)
        label = node.get('state_label') or status
        notes = '; '.join(node.get('notes') or [])
        present[key] = Condition(
            dedup_key=key, origin='control_gap', source_ref=f'control:{cid}@{sid or "customer"}'[:200],
            title=(f'{node.get("name") or cid}: {label}' + (f' ({scope})' if scope else ''))[:255],
            category=category if category in C.CATEGORIES else (ctl.category if ctl else C.EXTERNAL_EXPOSURE),
            severity=gap_severity(ctl, status),
            description=(ctl.description if ctl else '') or '',
            evidence='\n'.join(x for x in ((row.evidence_summary if row else ''), notes) if x),
            recommended_remediation=(ctl.guidance if ctl else '') or '',
            detection_source='integration' if row is not None and row.provenance == 'integration_observed'
            else 'assessment',
            risk_contribution=_dec(node.get('overall_reduction')), control=ctl, control_assessment=row,
            external_service=row.external_service if row is not None and row.external_service_id else None,
            assets=[row.asset] if row is not None and row.asset_id else [],
            locations=[row.location] if row is not None and row.location_id else [],
            business_impact=f'Affects {scope}.' if scope else '',
        )
    # Critical overrides.
    rules = {r.key: r for r in CriticalOverrideRule.objects.all()}
    for o in breakdown.get('overrides', []):
        src = o.get('source') or ''
        rule = rules.get(o.get('key'))
        reason = o.get('reason') or ''
        if src.startswith('finding:'):
            continue  # the finding itself is the record
        if src.startswith('control:'):
            key = control_key(src.split(':', 1)[1], o.get('scope_id'))
            cond = present.get(key)
            if cond is None:
                cid = src.split(':', 1)[1]
                ctl = controls.get(cid)
                row = rows.get((cid, o.get('scope_id') or 'customer'))
                cond = present[key] = Condition(
                    dedup_key=key, origin='control_gap', source_ref=src[:200],
                    title=(o.get('condition') or reason)[:255],
                    category=ctl.category if ctl and ctl.category in C.CATEGORIES else C.EXTERNAL_EXPOSURE,
                    severity=C.SEVERITY_CRITICAL, control=ctl, control_assessment=row,
                    external_service=row.external_service if row is not None and row.external_service_id else None,
                    assets=[row.asset] if row is not None and row.asset_id else [],
                    locations=[row.location] if row is not None and row.location_id else [])
                cleared.discard(key)
            cond.severity = C.SEVERITY_CRITICAL
            cond.override_rule = rule
            cond.business_impact = (f'Critical override: {o.get("condition")}. The overall risk score cannot fall '
                                    f'below {o.get("floor")} while it holds.')
            cond.evidence = '\n'.join(x for x in (cond.evidence, o.get('evidence') or '', reason) if x)
            cond.recommended_remediation = o.get('remediation') or cond.recommended_remediation
            continue
        key = f'override:{o.get("key")}@{src or o.get("scope_id") or "customer"}'[:200]
        present[key] = Condition(
            dedup_key=key, origin='override', source_ref=src[:200], title=(o.get('condition') or reason)[:255],
            category=C.MONITORING if src.startswith('incident:') else C.ENDPOINT, severity=C.SEVERITY_CRITICAL,
            description=reason, evidence=o.get('evidence') or '', override_rule=rule,
            recommended_remediation=o.get('remediation') or '',
            business_impact=(f'Critical override: the overall risk score cannot fall below {o.get("floor")} while '
                             'it holds.'))


def _candidate_conditions(org, present, cleared):
    from .coverage import prefill_endpoint
    from .models import Observation
    for obs in prefill_endpoint.finding_candidates(org):
        p = obs.raw_payload or {}
        key = (p.get('dedup_key') or f'endpoint-protection:{p.get("endpoint_key")}')[:200]
        sev = p.get('severity') if p.get('severity') in C.SEVERITIES else C.SEVERITY_MEDIUM
        labels = p.get('reason_labels') or []
        present[key] = Condition(
            dedup_key=key, origin='candidate', source_ref=f'observation:{obs.pk}',
            title=f'Endpoint protection problem: {p.get("endpoint_name") or "endpoint"}'[:255],
            category=C.ENDPOINT, severity=sev, description='; '.join(labels),
            evidence=(obs.note or '')[:2000], detection_source='integration', control=obs.control,
            assets=[obs.asset] if obs.asset_id else [], observations=[obs],
            business_impact='Server endpoint.' if p.get('is_server') else '',
            recommended_remediation='Restore the protection on this endpoint (agent running, definitions current, '
                                    'patches applied), then verify it.')
    for obs in Observation.objects.filter(organization=org, adapter_key=prefill_endpoint.CANDIDATE_ADAPTER,
                                          superseded_by__isnull=True, raw_payload__cleared=True):
        p = obs.raw_payload or {}
        key = (p.get('dedup_key') or f'endpoint-protection:{p.get("endpoint_key")}')[:200]
        if key not in present:
            cleared.add(key)


def _detection_conditions(org, present, cleared):
    from .models import RemoteToolDetection
    from .remote_access import OPEN_STATUSES
    for d in RemoteToolDetection.objects.filter(organization=org).select_related('method'):
        key = f'remote-tool:{d.tool_key}'[:200]
        flags = [f for f in (d.flags or []) if f in DETECTION_FLAGS]
        if d.status not in OPEN_STATUSES or d.classification == 'approved' or not flags:
            cleared.add(key)
            continue
        if d.source_connected is False:
            continue  # stale inventory: neither present nor cleared
        sev = C.SEVERITY_LOW
        for f in flags:
            sev = more_severe(DETECTION_FLAGS[f], sev)
        present[key] = Condition(
            dedup_key=key, origin='detection', source_ref=f'remote-tool:{d.pk}',
            title=f'{DETECTION_LABELS[flags[0]]}: {d.tool_name}'[:255], category=C.REMOTE_ACCESS, severity=sev,
            description=d.reason or '', detection_source='integration',
            evidence=f'Seen on {d.device_count} device(s) in the RMM software inventory'
                     + (f', last {d.last_seen_at:%Y-%m-%d}' if d.last_seen_at else '') + '.',
            recommended_remediation='Remove the tool, or approve and document it as a remote access method.')


def _backup_conditions(org, present, cleared):
    from .resilience import backup
    try:
        rows, _truncated = backup.system_rows(org)
    except Exception:  # noqa: BLE001 - a backup read never stops finding generation
        log.exception('backup rows unavailable for %s', org.pk)
        return
    for row in rows:
        ident = (f'asset-{row.asset.pk}' if row.asset is not None else
                 f'app-{row.application.pk}' if row.application is not None else
                 f'record-{row.record.pk}' if row.record is not None else None)
        if ident is None:
            continue
        key = f'backup-recovery:{ident}'
        if row.recoverable == 'yes' or row.coverage_state == 'not_required':
            cleared.add(key)
            continue
        if row.recoverable != 'no':
            continue  # unknown is not a confirmed failure
        why = 'Not covered by any backup' if row.coverage_state == 'not_covered' else 'Latest restore test failed'
        present[key] = Condition(
            dedup_key=key, origin='detection', source_ref=key, title=f'Critical system not recoverable: {row.label}'[:255],
            category=C.BACKUP, severity=C.SEVERITY_HIGH, description=why,
            evidence='; '.join(row.reasons or []), assets=[row.asset] if row.asset is not None else [],
            detection_source='assessment',
            recommended_remediation='Protect the system with a monitored backup and pass a restore test.')


def conditions(org, result_row=None):
    """(present: {dedup_key: Condition}, cleared: set of dedup keys)."""
    present, cleared = {}, set()
    if result_row is None:
        result_row = latest_result(org)
    _control_conditions(org, result_row, present, cleared)
    _candidate_conditions(org, present, cleared)
    _detection_conditions(org, present, cleared)
    _backup_conditions(org, present, cleared)
    cleared -= set(present)
    return present, cleared


def ticket_closed(ticket):
    return ticket is not None and bool(ticket.closed_at or (ticket.status_id and ticket.status.is_terminal))


def _apply_links(finding, cond):
    if cond.assets:
        finding.affected_assets.add(*[a for a in cond.assets if a.organization_id == finding.organization_id])
    if cond.locations:
        finding.affected_locations.add(*cond.locations)
    if cond.observations:
        finding.observations.add(*cond.observations)


def sync(org, *, user=None, now=None, result_row=None):
    """Create, update, reopen and clear the customer's generated findings.
    Returns a summary dict, or None when the switch is off."""
    if not access.feature_enabled(SWITCH):
        return None
    from .models import Finding
    now = now or timezone.now()
    present, cleared = conditions(org, result_row)
    summary = {'created': 0, 'updated': 0, 'reopened': 0, 'cleared': 0, 'ticket_closed': 0, 'tickets': 0}
    to_ticket = []
    with transaction.atomic():
        existing = {f.dedup_key: f for f in Finding.objects.select_for_update().filter(organization=org)
                    .select_related('ticket__status')}
        for key, cond in sorted(present.items()):
            f = existing.get(key)
            if f is None:
                f = Finding(organization=org, dedup_key=key, origin=cond.origin, source_ref=cond.source_ref,
                            title=cond.title, description=cond.description, category=cond.category,
                            severity=cond.severity, risk_contribution=cond.risk_contribution,
                            control=cond.control, control_assessment=cond.control_assessment,
                            external_service=cond.external_service, override_rule=cond.override_rule,
                            business_impact=cond.business_impact, evidence=cond.evidence,
                            detection_source=cond.detection_source, last_observed_at=now,
                            recommended_remediation=cond.recommended_remediation, status='new',
                            created_by=user, updated_by=user)
                f.save()
                _apply_links(f, cond)
                summary['created'] += 1
                audit.record(user, 'create', f, f'Finding raised: {f.title}', event='threat_finding_created',
                             extra={'dedup_key': key, 'origin': cond.origin, 'severity': f.severity})
                to_ticket.append(f)
                continue
            fields = ['last_observed_at', 'updated_at']
            f.last_observed_at = now
            if f.origin != 'manual':
                if cond.risk_contribution is not None and f.risk_contribution != cond.risk_contribution:
                    f.risk_contribution = cond.risk_contribution
                    fields.append('risk_contribution')
                if more_severe(cond.severity, f.severity) != f.severity:  # only ever raised automatically
                    f.severity = cond.severity
                    fields.append('severity')
                for attr in ('control', 'control_assessment', 'external_service', 'override_rule'):
                    val = getattr(cond, attr)
                    if val is not None and getattr(f, f'{attr}_id') is None:
                        setattr(f, attr, val)
                        fields.append(attr)
                if cond.evidence and cond.evidence != f.evidence and f.origin != 'manual':
                    f.evidence = cond.evidence
                    fields.append('evidence')
            if f.condition_cleared_at is not None:
                f.condition_cleared_at = None
                fields.append('condition_cleared_at')
            reopen = f.status == 'remediated' or (f.status == 'pending_verification' and 'condition_cleared_at' in fields)
            if reopen:
                before = f.status
                f.status = 'reopened'
                f.reopened_count += 1
                f.resolved_at = None
                if before == 'remediated':
                    f.verified_at = None
                    f.verified_by = None
                fields += ['status', 'reopened_count', 'resolved_at', 'verified_at', 'verified_by']
                summary['reopened'] += 1
                audit.record(user, 'update', f, f'Finding reopened: the condition returned ({f.title})',
                             event='threat_finding_reopened', extra={'from': before, 'dedup_key': key})
                if f.ticket_id:
                    _ticket_note(f.ticket, f'The condition of finding "{f.title}" has returned; the finding was '
                                           'reopened in Threat & Exposure.')
                to_ticket.append(f)
            f.updated_by = user
            fields.append('updated_by')
            f.save(update_fields=sorted(set(fields)))
            _apply_links(f, cond)
            summary['updated'] += 1
        for key in sorted(cleared):
            f = existing.get(key)
            if f is None or f.origin == 'manual' or f.condition_cleared_at is not None:
                continue
            fields = ['condition_cleared_at', 'updated_at']
            f.condition_cleared_at = now
            if f.status in WORKING_STATUSES:
                before = f.status
                f.status = 'pending_verification'
                fields.append('status')
                audit.record(user, 'update', f, f'Source no longer shows the condition; awaiting verification: '
                             f'{f.title}', event='threat_finding_condition_cleared', extra={'from': before})
            f.save(update_fields=fields)
            summary['cleared'] += 1
        for f in existing.values():
            if f.status in WORKING_STATUSES and f.ticket_id and ticket_closed(f.ticket):
                before = f.status
                f.status = 'pending_verification'
                f.save(update_fields=['status', 'updated_at'])
                summary['ticket_closed'] += 1
                audit.record(user, 'update', f, f'Ticket {f.ticket.ticket_number} closed; the finding awaits '
                             'verification (closing a ticket does not prove remediation)',
                             event='threat_finding_ticket_closed', extra={'from': before, 'ticket': f.ticket_id})
    if access.feature_enabled(TICKET_SWITCH):
        from . import remediation
        for f in to_ticket:
            if f.severity in AUTO_TICKET_SEVERITIES and not f.ticket_id:
                try:
                    _ticket, created = remediation.create_ticket(f, user=None, automated=True)
                    summary['tickets'] += int(created)
                except remediation.ActionUnavailable:
                    break  # PSA off for the customer or not set up: no point trying the rest
    return summary


def _ticket_note(ticket, body):
    try:
        from psa.models import TicketComment
        TicketComment.objects.create(ticket=ticket, body=body[:8000], is_internal=True, is_system=True,
                                     source='monitoring')
    except Exception:  # noqa: BLE001 - a note never blocks generation
        log.exception('could not add a note to ticket %s', ticket.pk)


def customers_with_data():
    """Customers that have assessment data to generate findings from."""
    from .models import ControlAssessment, Observation, RemoteToolDetection, ScoreResult
    return (set(ScoreResult.objects.values_list('organization_id', flat=True).distinct())
            | set(ControlAssessment.objects.values_list('organization_id', flat=True).distinct())
            | set(Observation.objects.filter(adapter_key='endpoint_candidates')
                  .values_list('organization_id', flat=True).distinct())
            | set(RemoteToolDetection.objects.values_list('organization_id', flat=True).distinct()))
