"""118.13 Monitoring and incident response pages: monitoring sources with
their freshness, incident records linked to security incidents, incident
timelines (confirmed vs estimated events with their evidence source) and the
monitoring controls."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, audit
from .forms_resilience import IncidentForm, TimelineEventForm
from .models import IncidentRecord, IncidentTimelineEvent
from .models.resilience import MILESTONE_ORDER, TIMELINE_MILESTONES
from .resilience import capture, monitoring
from .views_resilience import area_context

M2M_FIELDS = ('applications', 'assets', 'controls', 'findings', 'tickets', 'risk_snapshots')


@access.require_org_perm(capture.VIEW_PERM)
def monitoring_home(request, org_id):
    org = request.threat_org
    ctx = area_context(request, org, 'monitoring', monitoring.suggestions(org))
    records = list(IncidentRecord.objects.filter(organization=org).select_related('security_incident')
                   .prefetch_related('timeline'))
    labels = {'edr': 'EDR / antivirus', 'firewall': 'Firewall', 'siem': 'SIEM webhooks', 'rmm': 'RMM',
              'backup': 'Backup monitoring'}
    ctx.update({
        'sources': [(labels[k], v) for k, v in monitoring.monitoring_sources(org).items() if v],
        'incidents': records, 'unlinked': list(monitoring.unlinked_open_incidents(org)[:20]),
        'active_compromise': any(r.triggers_active_compromise for r in records),
    })
    return render(request, 'threat_exposure/monitoring/home.html', ctx)


def _incident(request, org, pk, perm=capture.VIEW_PERM):
    return access.get_object_or_404(IncidentRecord.objects.filter(organization=org).select_related(
        'security_incident'), request.user, perm, pk=pk)


def _snapshot(rec):
    data = {f: getattr(rec, f) for f in ('title', 'severity', 'status', 'summary', 'confirmed_compromise',
                                         'compromise_evidence', 'risk_change_note')}
    data['security_incident'] = rec.security_incident_id
    if rec.pk:
        for f in M2M_FIELDS:
            data[f] = sorted(getattr(rec, f).values_list('pk', flat=True))
    return data


@access.require_org_perm(capture.VIEW_PERM)
def incident_edit(request, org_id, pk=None):
    org = request.threat_org
    obj = _incident(request, org, pk) if pk is not None else None
    can_edit = access.has_perm(request.user, org, capture.EDIT_PERM)
    can_verify = access.has_perm(request.user, org, capture.VERIFY_PERM)
    initial = {}
    if obj is None and (request.GET.get('security_incident') or '').isdigit():
        initial['security_incident'] = int(request.GET['security_incident'])
    if request.method == 'POST':
        if not can_edit:
            raise PermissionDenied('Editing an assessment needs threat_edit_assessments.')
        form = IncidentForm(request.POST, instance=obj, organization=org, can_verify=can_verify)
        if form.is_valid():
            with transaction.atomic():
                before = {} if obj is None else _snapshot(IncidentRecord.objects.get(pk=obj.pk))
                rec = form.save(commit=False)
                rec.organization = org
                if obj is None:
                    rec.created_by = request.user
                rec.updated_by = request.user
                was_confirmed = bool(before.get('confirmed_compromise'))
                if rec.confirmed_compromise and not was_confirmed:
                    rec.compromise_confirmed_at = timezone.now()
                    rec.compromise_confirmed_by = request.user
                elif not rec.confirmed_compromise:
                    rec.compromise_confirmed_at = None
                    rec.compromise_confirmed_by = None
                rec.save()
                form.save_m2m()
                changes = audit.diff(before, _snapshot(rec))
                audit.record(request.user, 'create' if obj is None else 'update', rec,
                             f'Incident record {rec.display_title}', event='threat_incident_saved',
                             organization=org, request=request, changes=changes)
                if rec.confirmed_compromise != was_confirmed:
                    audit.record(request.user, 'update', rec,
                                 f'Compromise {"confirmed" if rec.confirmed_compromise else "withdrawn"}: '
                                 f'{rec.display_title}', event='threat_compromise_confirmed'
                                 if rec.confirmed_compromise else 'threat_compromise_withdrawn',
                                 organization=org, request=request,
                                 extra={'evidence': rec.compromise_evidence[:1000]})
            if rec.security_incident_id and obj is None:
                monitoring.derive_timeline(request.user, rec, request=request)
            messages.success(request, 'Incident record saved.')
            return redirect('threat_exposure:incident_detail', org_id=org.pk, pk=rec.pk)
    else:
        form = IncidentForm(instance=obj, organization=org, can_verify=can_verify, initial=initial)
    return render(request, 'threat_exposure/monitoring/incident_form.html', {
        'org': org, 'form': form, 'record': obj, 'can_edit': can_edit, 'can_verify': can_verify,
        'area_conf': capture.AREAS['monitoring'],
    })


@access.require_org_perm(capture.VIEW_PERM)
def incident_detail(request, org_id, pk):
    org = request.threat_org
    rec = _incident(request, org, pk)
    events = list(rec.timeline.select_related('evidence_document', 'created_by').order_by('occurred_at', 'pk'))
    recorded = {e.milestone for e in events}
    return render(request, 'threat_exposure/monitoring/incident_detail.html', {
        'org': org, 'record': rec, 'events': events, 'metrics': monitoring.timeline_metrics(events),
        'missing_milestones': [(k, label) for k, label in TIMELINE_MILESTONES if k not in recorded],
        'milestone_order': MILESTONE_ORDER, 'can_edit': access.has_perm(request.user, org, capture.EDIT_PERM),
        'can_sensitive': access.has_perm(request.user, org, capture.SENSITIVE_PERM),
        'area_conf': capture.AREAS['monitoring'],
    })


@access.require_org_perm(capture.VIEW_PERM)
def timeline_event_edit(request, org_id, pk, event_id=None):
    org = request.threat_org
    rec = _incident(request, org, pk)
    obj = None
    if event_id is not None:
        obj = access.get_object_or_404(IncidentTimelineEvent.objects.filter(organization=org, incident=rec),
                                       request.user, capture.VIEW_PERM, pk=event_id)
    can_edit = access.has_perm(request.user, org, capture.EDIT_PERM)
    initial = {}
    if obj is None and request.GET.get('milestone') in MILESTONE_ORDER:
        initial['milestone'] = request.GET['milestone']
    if request.method == 'POST':
        if not can_edit:
            raise PermissionDenied('Editing an assessment needs threat_edit_assessments.')
        form = TimelineEventForm(request.POST, instance=obj, organization=org, incident=rec)
        if form.is_valid():
            with transaction.atomic():
                fields = TimelineEventForm.Meta.fields
                before = {} if obj is None else {
                    f: str(getattr(IncidentTimelineEvent.objects.get(pk=obj.pk), f)) for f in fields}
                ev = form.save(commit=False)
                ev.organization = org
                ev.incident = rec
                if obj is None:
                    ev.created_by = request.user
                ev.updated_by = request.user
                ev.save()
                audit.record(request.user, 'create' if obj is None else 'update', ev,
                             f'Timeline: {ev.get_milestone_display()} ({ev.get_certainty_display()})',
                             event='threat_incident_timeline_saved', organization=org, request=request,
                             changes=audit.diff(before, {f: str(getattr(ev, f)) for f in fields}))
            messages.success(request, 'Timeline event saved.')
            return redirect('threat_exposure:incident_detail', org_id=org.pk, pk=rec.pk)
    else:
        form = TimelineEventForm(instance=obj, organization=org, incident=rec, initial=initial)
    return render(request, 'threat_exposure/monitoring/timeline_form.html', {
        'org': org, 'record': rec, 'form': form, 'event': obj, 'can_edit': can_edit,
        'area_conf': capture.AREAS['monitoring'],
    })


@require_POST
@access.require_org_perm(capture.EDIT_PERM)
def timeline_derive(request, org_id, pk):
    org = request.threat_org
    rec = _incident(request, org, pk, capture.EDIT_PERM)
    created = monitoring.derive_timeline(request.user, rec, request=request)
    messages.success(request, f'{len(created)} timeline events added from the security incident record.'
                     if created else 'The timeline already holds every milestone the security incident records.')
    return redirect('threat_exposure:incident_detail', org_id=org.pk, pk=rec.pk)
