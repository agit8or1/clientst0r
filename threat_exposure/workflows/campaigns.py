"""119.18 Remediation campaigns and per-customer tickets (spec section 18).

One campaign per threat across customers (`RemediationCampaign`), one
`CampaignTarget` per customer holding that customer's affected assets,
technician, status, evidence, exception and the exposure timeline. A person
only ever works the targets of customers where they hold
threat_manage_campaigns ("Remediation campaigns" switch on).

Tickets: one PSA ticket per target, created through the 118.17 ticket helper
(threat_exposure.remediation.new_ticket: staff-only, PSA switches and
tickets_create checked). Idempotent per customer and threat: a target's own
open ticket, another campaign's open ticket for the same threat and customer,
or an open ticket of a finding raised from that threat's matches is linked
instead of creating a second one. The ticket text names only that customer's
affected items (never another customer's names, assets or evidence).

Projects (119.18): optionally one PSA project per target (this customer only,
`create_project`): the campaign's checklist becomes its tasks, the target's
ticket joins it, and a customer's open project for the same threat is reused.
Needs PSA projects on and the service desk on for the customer; completing a
project never verifies a target either.

Closing a ticket never completes or verifies a target. Verification needs
threat_resolve_findings, written evidence, and no confirmed-affected match
of the threat left at the customer.

Timeline (spec 18.23-18.31): disclosed (threat publication), detected (first
match at the customer), notified (ticket or notification), acknowledged,
started, completed, verified; exposure duration and SLA performance against
the campaign deadline.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Min, Q
from django.utils import timezone

from .. import access, audit
from . import impact

PERM = access.INTEL_CAMPAIGNS_PERM       # threat_manage_campaigns
VERIFY_PERM = 'threat_resolve_findings'
EXCEPTION_PERM = 'threat_accept_risk'
SWITCH = 'intel_campaigns_enabled'
CLOSED_TARGET = ('completed', 'verified', 'not_applicable', 'cancelled')
DONE_TARGET = ('verified', 'not_applicable', 'cancelled')
PRIORITY_SEVERITY = {'emergency': 'critical', 'high': 'high', 'normal': 'medium', 'low': 'low'}
TARGET_ACTIONS = ('acknowledge', 'start', 'complete', 'verify', 'exception', 'escalate', 'reopen', 'assign')


def enabled():
    return access.intel_feature_enabled(SWITCH)


def _require(user, org_id, perm=PERM):
    if user is not None and not access.has_perm(user, org_id, perm):
        raise PermissionDenied(f'This needs the {perm} permission for this customer.')


def _disclosed(threat):
    from ..models import Advisory
    agg = Advisory.objects.filter(threat=threat).aggregate(at=Min('published_at'), on=Min('published_on'))
    if agg['at']:
        return agg['at']
    if agg['on']:
        from datetime import datetime, time
        return timezone.make_aware(datetime.combine(agg['on'], time.min))
    return threat.first_seen_at


def create(user, threat, *, title='', priority='normal', deadline=None, instructions='', checklist=(),
           communication_draft=''):
    from ..models import RemediationCampaign
    if not access.holds_anywhere(user, PERM):
        raise PermissionDenied(f'This needs the {PERM} permission.')
    with transaction.atomic():
        c = RemediationCampaign.objects.create(
            title=(title or f'{threat.canonical_key}: {threat.title}')[:200], threat=threat, priority=priority,
            deadline=deadline, instructions=instructions, checklist=[str(x)[:300] for x in checklist if str(x).strip()],
            communication_draft=communication_draft, status='draft', owner=user, created_by=user)
        audit.record(user, 'create', c, f'Remediation campaign created: {c.title}', event='threat_intel_campaign',
                     organization=None, extra={'threat': threat.canonical_key})
    sync_targets(c, user)
    return c


def sync_targets(campaign, user):
    """Add a target for every customer the user may work where the threat
    currently affects something; refresh assets and detection times. Never
    removes a target (history is kept). Returns the number added."""
    from ..models import CampaignTarget
    if campaign.threat_id is None:
        return 0
    allowed = access.org_ids(user, PERM) if user is not None else None
    rows = impact.affected(allowed, threat_ids=[campaign.threat_id])
    per = {}
    for org_id, asset_id, first in rows.values_list('organization_id', 'asset_id', 'first_seen_at'):
        d = per.setdefault(org_id, {'assets': set(), 'first': first})
        if asset_id:
            d['assets'].add(asset_id)
        if first and (d['first'] is None or first < d['first']):
            d['first'] = first
    disclosed = _disclosed(campaign.threat)
    added = 0
    with transaction.atomic():
        existing = {t.organization_id: t for t in CampaignTarget.objects.filter(campaign=campaign)}
        for org_id, d in per.items():
            t = existing.get(org_id)
            if t is None:
                t = CampaignTarget.objects.create(campaign=campaign, organization_id=org_id, disclosed_at=disclosed,
                                                  detected_at=d['first'], created_by=user, updated_by=user)
                added += 1
            elif t.detected_at is None and d['first']:
                t.detected_at = d['first']
                t.save(update_fields=['detected_at', 'updated_at'])
            if d['assets']:
                from assets.models import Asset
                t.assets.add(*Asset.objects.filter(pk__in=d['assets'], organization_id=org_id).values_list('pk',
                                                                                                          flat=True))
        if added:
            audit.record(user, 'update', campaign, f'{added} customer target(s) added to "{campaign.title}"',
                         event='threat_intel_campaign_targets', organization=None)
    return added


def set_status(campaign, user, status):
    from ..models import RemediationCampaign
    if status not in ('active', 'paused', 'completed', 'cancelled', 'draft'):
        raise ValidationError('Unknown status.')
    if not access.holds_anywhere(user, PERM):
        raise PermissionDenied(f'This needs the {PERM} permission.')
    with transaction.atomic():
        c = RemediationCampaign.objects.select_for_update().get(pk=campaign.pk)
        if status == 'completed' and c.targets.exclude(status__in=DONE_TARGET).exists():
            raise ValidationError('Every customer must be verified, not applicable or cancelled first.')
        before = c.status
        c.status = status
        c.completed_at = timezone.now() if status == 'completed' else None
        c.save(update_fields=['status', 'completed_at', 'updated_at'])
        audit.record(user, 'update', c, f'Campaign "{c.title}" {before} -> {status}',
                     event='threat_intel_campaign_status', organization=None,
                     changes=audit.diff({'status': before}, {'status': status}))
    return c


# --- tickets -----------------------------------------------------------------------------------------------------

def _open_ticket(ticket):
    return ticket is not None and not (ticket.status_id and ticket.status.is_terminal)


def existing_ticket(target):
    """An open ticket already covering this threat at this customer (dedup across campaigns and findings)."""
    from ..models import CampaignTarget
    from psa.models import Ticket
    if _open_ticket(target.ticket):
        return target.ticket
    threat_id = target.campaign.threat_id
    if threat_id is None:
        return None
    other = (CampaignTarget.objects.filter(organization_id=target.organization_id, campaign__threat_id=threat_id,
                                           ticket__isnull=False, ticket__status__is_terminal=False)
             .exclude(pk=target.pk).select_related('ticket').first())
    if other is not None:
        return other.ticket
    ids = (impact.current_matches([target.organization_id], threat_ids=[threat_id], statuses=None)
           .filter(finding__ticket__isnull=False).values_list('finding__ticket_id', flat=True))
    return Ticket.objects.filter(pk__in=ids, organization_id=target.organization_id,
                                 status__is_terminal=False).order_by('pk').first()


def ticket_text(target):
    """The ticket description: this customer's facts only."""
    c = target.campaign
    t = c.threat
    lines = [f'Remediation campaign: {c.title}']
    if t is not None:
        lines.append(f'Threat: {t.canonical_key} {t.title}'.rstrip())
        if t.kev_listed:
            lines.append('Listed as known exploited.')
    if c.deadline:
        lines.append(f'Deadline: {c.deadline:%Y-%m-%d}')
    rows = []
    if t is not None:
        rows = list(impact.current_matches([target.organization_id], threat_ids=[t.pk])
                    .filter(organization_id=target.organization_id)
                    .values_list('inventory_label', 'detected_version', 'status').order_by('inventory_label')[:100])
    if rows:
        lines.append('')
        lines.append(f'Affected items ({len(rows)}):')
        lines += [f'  - {label}' + (f' (version {ver})' if ver else '') + f' [{st.replace("_", " ")}]'
                  for label, ver, st in rows]
    if c.instructions.strip():
        lines += ['', 'Instructions:', c.instructions.strip()]
    if c.checklist:
        lines += ['', 'Verification checklist:'] + [f'  [ ] {item}' for item in c.checklist]
    lines += ['', 'Closing this ticket does not verify the remediation: a technician records the evidence on the '
                  'campaign.']
    return '\n'.join(lines)


def create_ticket(target, user=None, *, automated=False):
    """(ticket, created) for one target; linked when one already exists."""
    from .. import remediation
    from ..models import CampaignTarget
    _require(user, target.organization_id)
    org = target.organization
    if not remediation._psa_on(org):
        raise remediation.ActionUnavailable('The service desk is off for this customer (or it uses an external '
                                            'PSA).')
    if user is not None and not remediation._psa_perm(user, org, 'tickets_create'):
        raise PermissionDenied("Your role does not include 'tickets_create' for this customer.")
    with transaction.atomic():
        t = CampaignTarget.objects.select_for_update().select_related('campaign__threat', 'organization',
                                                                      'ticket__status').get(pk=target.pk)
        found = existing_ticket(t)
        created = False
        if found is None:
            asset = t.assets.filter(organization_id=t.organization_id).first()
            found = remediation.new_ticket(
                org, subject=f'[Security campaign] {t.campaign.title}', description=ticket_text(t),
                severity=PRIORITY_SEVERITY.get(t.campaign.priority, 'medium'), user=user, automated=automated,
                asset=asset)
            created = True
        fields = ['ticket', 'updated_at']
        t.ticket = found
        if t.notified_at is None:
            t.notified_at = timezone.now()
            fields.append('notified_at')
        if t.status == 'pending':
            t.status = 'notified'
            fields.append('status')
        t.save(update_fields=fields)
        audit.record(user, 'update', t, f'Ticket {found.ticket_number} {"created" if created else "linked"} for '
                     f'campaign "{t.campaign.title}"', event='threat_intel_campaign_ticket',
                     extra={'ticket_id': found.pk, 'created': created, 'automated': automated})
    target.ticket = found
    return found, created


def create_tickets(campaign, user):
    """A ticket for every target the user may work; {'created', 'linked', 'skipped'}."""
    from .. import remediation
    from ..models import CampaignTarget
    allowed = access.org_ids(user, PERM)
    qs = CampaignTarget.objects.filter(campaign=campaign).exclude(status__in=CLOSED_TARGET).select_related(
        'organization')
    if allowed is not None:
        qs = qs.filter(organization_id__in=allowed)
    out = {'created': 0, 'linked': 0, 'skipped': 0}
    for t in qs:
        try:
            _ticket, created = create_ticket(t, user)
            out['created' if created else 'linked'] += 1
        except (remediation.ActionUnavailable, PermissionDenied):
            out['skipped'] += 1
    return out


# --- 119.18 PSA projects ----------------------------------------------------------------------------------------

def projects_available(org=None):
    """PSA projects are on (Settings feature "projects_enabled") and, for `org`, the service desk is on."""
    from core.feature_gates import feature_on

    from .. import remediation
    try:
        on = bool(feature_on('projects_enabled'))
    except Exception:  # noqa: BLE001 - fail closed
        on = False
    return on and (org is None or remediation._psa_on(org))


def _project_text(target):
    lines = ticket_text(target).split('\n')
    out = [ln for ln in lines if not ln.startswith('Closing this ticket')]
    out.append('Completing this project or its tasks does not verify the remediation: a technician records the '
               'evidence on the campaign.')
    return '\n'.join(out)


def existing_project(target):
    """The customer's project already linked to this target, to its ticket, or to another campaign's target for
    the same threat (one project per customer and threat)."""
    from psa.models import Project

    from ..models import CampaignTarget
    open_q = ~Q(status__in=('completed', 'cancelled'))
    if target.project_id:
        p = Project.objects.filter(pk=target.project_id, organization_id=target.organization_id).filter(open_q).first()
        if p is not None:
            return p
    if target.ticket_id and target.ticket and target.ticket.project_id:
        p = Project.objects.filter(pk=target.ticket.project_id, organization_id=target.organization_id) \
            .filter(open_q).first()
        if p is not None:
            return p
    if target.campaign.threat_id:
        other = (CampaignTarget.objects.filter(organization_id=target.organization_id,
                                               campaign__threat_id=target.campaign.threat_id,
                                               project__isnull=False).exclude(pk=target.pk)
                 .select_related('project').order_by('-pk'))
        for o in other:
            if o.project.organization_id == target.organization_id and o.project.status not in ('completed',
                                                                                                'cancelled'):
                return o.project
    return None


def create_project(target, user=None):
    """(project, created) for one target: a PSA project of this customer only, with one task per checklist item;
    the target's ticket joins the project when it has none. Linked when one already exists."""
    from psa.models import Project, ProjectTask, Ticket

    from .. import remediation
    from ..models import CampaignTarget
    _require(user, target.organization_id)
    org = target.organization
    if not projects_available(org):
        raise remediation.ActionUnavailable('PSA projects are off, or the service desk is off for this customer.')
    with transaction.atomic():
        t = CampaignTarget.objects.select_for_update().select_related(
            'campaign__threat', 'organization', 'ticket', 'project', 'technician').get(pk=target.pk)
        found = existing_project(t)
        created = False
        if found is None:
            c = t.campaign
            found = Project.objects.create(
                organization=org, client_org=org, name=f'Security campaign: {c.title}'[:200],
                description=_project_text(t), status='active' if c.status == 'active' else 'planning',
                due_date=c.deadline, owner=t.technician or user, is_billable=False)
            for i, item in enumerate(c.checklist or ()):
                ProjectTask.objects.create(project=found, title=str(item)[:300], sort_order=i, created_by=user)
            created = True
        fields = ['project', 'updated_at']
        t.project = found
        t.save(update_fields=fields)
        if t.ticket_id:
            Ticket.objects.filter(pk=t.ticket_id, organization_id=org.pk, project__isnull=True).update(project=found)
        audit.record(user, 'update', t, f'PSA project "{found.name}" {"created" if created else "linked"} for '
                     f'campaign "{t.campaign.title}"', event='threat_intel_campaign_project', organization=org,
                     extra={'project_id': found.pk, 'created': created})
        if created:
            from audit.models import AuditLog
            AuditLog.log(user=user, action='create', organization=org, object_type='psa.Project',
                         object_id=found.pk, object_repr=found.name[:255],
                         description=f'Created PSA project "{found.name}" from remediation campaign '
                                     f'"{t.campaign.title}"'[:1000])
    target.project = found
    return found, created


def create_projects(campaign, user):
    """A project for every open target the user may work; {'created', 'linked', 'skipped'}."""
    from .. import remediation
    from ..models import CampaignTarget
    allowed = access.org_ids(user, PERM)
    qs = CampaignTarget.objects.filter(campaign=campaign).exclude(status__in=CLOSED_TARGET).select_related(
        'organization')
    if allowed is not None:
        qs = qs.filter(organization_id__in=allowed)
    out = {'created': 0, 'linked': 0, 'skipped': 0}
    for t in qs:
        try:
            _p, created = create_project(t, user)
            out['created' if created else 'linked'] += 1
        except (remediation.ActionUnavailable, PermissionDenied):
            out['skipped'] += 1
    return out


# --- target actions ----------------------------------------------------------------------------------------------

def _still_affected(target):
    if target.campaign.threat_id is None:
        return False
    return impact.current_matches([target.organization_id], threat_ids=[target.campaign.threat_id],
                                  statuses=('confirmed_affected',)).exists()


def target_action(target, user, action, *, note='', evidence='', until=None, technician=None):
    from ..models import CampaignTarget
    if action not in TARGET_ACTIONS:
        raise ValidationError('Unknown action.')
    perm = {'verify': VERIFY_PERM, 'exception': EXCEPTION_PERM}.get(action, PERM)
    _require(user, target.organization_id, PERM)
    _require(user, target.organization_id, perm)
    now = timezone.now()
    with transaction.atomic():
        t = CampaignTarget.objects.select_for_update().select_related('campaign').get(pk=target.pk)
        before = t.status
        fields = ['status', 'updated_by', 'updated_at']
        if action == 'acknowledge':
            t.status, t.acknowledged_at = 'acknowledged', t.acknowledged_at or now
            fields.append('acknowledged_at')
        elif action == 'start':
            t.status, t.started_at = 'in_progress', t.started_at or now
            t.acknowledged_at = t.acknowledged_at or now
            fields += ['started_at', 'acknowledged_at']
        elif action == 'complete':
            if t.status in DONE_TARGET:
                raise ValidationError('This customer is already closed.')
            t.status, t.completed_at = 'completed', now
            t.started_at = t.started_at or now
            fields += ['completed_at', 'started_at']
        elif action == 'verify':
            if not evidence.strip():
                raise ValidationError('Record the evidence that the remediation works.')
            if _still_affected(t):
                raise ValidationError('A confirmed-affected item of this threat is still recorded for this customer. '
                                      'Update the inventory (or the match status) first, then verify.')
            t.status, t.verified_at, t.verified_by, t.evidence = 'verified', now, user, evidence.strip()[:8000]
            t.completed_at = t.completed_at or now
            fields += ['verified_at', 'verified_by', 'evidence', 'completed_at']
        elif action == 'exception':
            if not note.strip() or until is None:
                raise ValidationError('An exception needs a reason and an end date.')
            t.status, t.exception_reason, t.exception_until, t.exception_by = ('not_applicable', note.strip()[:4000],
                                                                                until, user)
            fields += ['exception_reason', 'exception_until', 'exception_by']
        elif action == 'escalate':
            if not note.strip():
                raise ValidationError('Describe why it is escalated.')
            t.escalated_at = now
            t.escalation_note = (t.escalation_note + f'\n{now:%Y-%m-%d %H:%M}: {note.strip()}').strip()[:4000]
            fields += ['escalated_at', 'escalation_note']
        elif action == 'reopen':
            if t.status not in CLOSED_TARGET:
                raise ValidationError('This customer is not closed.')
            t.status = 'in_progress'
            t.verified_at, t.verified_by, t.completed_at = None, None, None
            fields += ['verified_at', 'verified_by', 'completed_at']
        elif action == 'assign':
            if technician is not None and not ((technician.is_superuser or access.is_msp_staff(technician))
                                               and access.has_perm(technician, t.organization_id, PERM)):
                raise ValidationError('Pick a technician who may work campaigns for this customer.')
            t.technician = technician
            fields.append('technician')
        t.updated_by = user
        if action == 'verify':
            t.clean()
        t.save(update_fields=list(dict.fromkeys(fields)))
        audit.record(user, 'update', t, f'Campaign "{t.campaign.title}": {action}', event='threat_intel_campaign_target',
                     changes=audit.diff({'status': before}, {'status': t.status}),
                     extra={'note': note.strip()[:500], 'evidence': evidence.strip()[:500]})
    return t


# --- progress and SLA -----------------------------------------------------------------------------------------------

def target_metrics(t, deadline, now=None):
    now = now or timezone.now()
    start = t.detected_at or t.disclosed_at
    end = t.verified_at or t.completed_at
    exposure = ((end or now) - start) if start else None
    if deadline is None:
        sla = None
    elif end is not None:
        sla = timezone.localtime(end).date() <= deadline
    else:
        sla = False if timezone.localdate(now) > deadline else None
    return {'exposure_days': round(exposure.total_seconds() / 86400, 1) if exposure else None,
            'sla_met': sla, 'open': end is None and t.status not in CLOSED_TARGET}


def progress(campaign, org_ids=None, now=None):
    """{'total', 'by_status', 'verified_pct', 'sla_met', 'sla_missed', 'overdue', 'avg_exposure_days'} over the
    targets in `org_ids` (None = all)."""
    targets = list(campaign.targets.all() if org_ids is None else campaign.targets.filter(organization_id__in=org_ids))
    by = {}
    met = missed = overdue = 0
    exp = []
    for t in targets:
        by[t.status] = by.get(t.status, 0) + 1
        m = target_metrics(t, campaign.deadline, now)
        if m['sla_met'] is True:
            met += 1
        elif m['sla_met'] is False:
            missed += 1
            overdue += 1 if m['open'] else 0
        if m['exposure_days'] is not None:
            exp.append(m['exposure_days'])
    done = sum(by.get(s, 0) for s in DONE_TARGET)
    return {'total': len(targets), 'by_status': by,
            'verified_pct': round(100 * done / len(targets)) if targets else 0, 'sla_met': met, 'sla_missed': missed,
            'overdue': overdue, 'avg_exposure_days': round(sum(exp) / len(exp), 1) if exp else None}
