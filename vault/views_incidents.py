"""Vault security incident pages and detection settings (roadmap 151.13, WP-09).

* ``incident_list``   - Vault -> Security incidents: incidents the user may see
  (``vault_security_view`` install-wide = every incident; at a customer = that
  customer's incidents), filtered by status, severity and customer.
* ``incident_detail`` - one incident: summary, suspensions, notes, ticket.
* ``incident_action`` - POST: acknowledge, add a note, resolve, reopen, lift a
  suspension. Needs ``vault_security_admin`` where the incident applies
  (install-wide for install-wide incidents).
* ``detection_settings`` - rule thresholds, windows, severity and monitor /
  enforce mode, business hours, notification and ticket settings. Viewing
  needs ``vault_security_view`` install-wide; changing needs install-wide
  ``vault_security_admin`` plus a confirmed identity.

Every change writes a durable audit row in the same transaction (no audit
row, no change). Nothing here reads or shows a secret.
"""
from __future__ import annotations

import datetime

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from audit.guard import AuditUnavailable, require_audit, unavailable_response
from core.models import Organization

from . import detection, notify
from .models_detection import MODE_CHOICES, SEVERITY_CHOICES, VaultDetectionRule, VaultDetectionSettings
from .models_security import VaultIncidentNote, VaultSecurityIncident as Incident, VaultSecuritySettings, \
    VaultSuspension
from .policy_state import can_admin_vault_security, can_view_vault_security

NOTE_MAX = 5000
THRESHOLD_MAX = 100000
MINUTES_MAX = 7 * 24 * 60


def _fresh_auth(request) -> str:
    from .views_classification import _fresh_auth as confirm
    return confirm(request)


def _incident_or_404(request, pk):
    qs = detection.visible_incidents(request.user)
    if qs is None:
        raise PermissionDenied("You don't have permission to view vault security incidents.")
    incident = qs.select_related('organization', 'acknowledged_by', 'resolved_by', 'ticket').filter(pk=pk).first()
    if incident is None:
        raise Http404
    return incident


def _can_act(user, incident) -> bool:
    return can_admin_vault_security(user, incident.organization if incident.organization_id else None)


def _actor_names(ids):
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(get_user_model().objects.filter(pk__in=ids).values_list('pk', 'username'))


@login_required
def incident_list(request):
    qs = detection.visible_incidents(request.user)
    if qs is None:
        raise PermissionDenied("You don't have permission to view vault security incidents.")
    status = request.GET.get('status', '')
    severity = request.GET.get('severity', '')
    org_id = request.GET.get('org', '')
    if status in dict(Incident.STATUS_CHOICES):
        qs = qs.filter(status=status)
    elif status == 'active':
        qs = qs.filter(status__in=(Incident.STATUS_OPEN, Incident.STATUS_ACK))
    if severity in dict(Incident.SEVERITY_CHOICES):
        qs = qs.filter(severity=severity)
    if org_id == 'install':
        qs = qs.filter(organization__isnull=True)
    elif org_id.isdigit():
        qs = qs.filter(organization_id=int(org_id))
    page = Paginator(qs.select_related('organization').order_by('-last_seen', '-id'), 50).get_page(
        request.GET.get('page'))
    names = _actor_names(i.actor_id for i in page.object_list)
    rows = [{'incident': i, 'actor': names.get(i.actor_id) or (i.source or ''),
             'rule': notify.rule_label(i.rule_key)} for i in page.object_list]
    org_ids = set(detection.visible_incidents(request.user).exclude(organization__isnull=True)
                  .values_list('organization_id', flat=True).distinct())
    return render(request, 'vault/security/incidents.html', {
        'rows': rows, 'page': page, 'status': status, 'severity': severity, 'org_filter': org_id,
        'orgs': Organization.objects.filter(pk__in=org_ids).order_by('name'),
        'status_choices': Incident.STATUS_CHOICES, 'severity_choices': Incident.SEVERITY_CHOICES,
        'counts': detection.open_counts() if can_view_vault_security(request.user) else None,
        'can_view_detection': can_view_vault_security(request.user),
    })


@login_required
def incident_detail(request, pk):
    incident = _incident_or_404(request, pk)
    names = _actor_names([incident.actor_id])
    now = timezone.now()
    suspensions = [{'s': s, 'active': s.is_active_at(now)} for s in incident.suspensions.select_related('user')]
    return render(request, 'vault/security/incident_detail.html', {
        'incident': incident, 'actor': names.get(incident.actor_id) or incident.source or '',
        'rule': detection.RULES.get(incident.rule_key), 'rule_label': notify.rule_label(incident.rule_key),
        'notes': incident.notes.select_related('author'), 'suspensions': suspensions,
        'can_act': _can_act(request.user, incident), 'note_max': NOTE_MAX,
    })


@login_required
@require_POST
def incident_action(request, pk):
    incident = _incident_or_404(request, pk)
    if not _can_act(request.user, incident):
        raise PermissionDenied("You don't have permission to act on this vault security incident.")
    action = request.POST.get('action', '')
    back = reverse('vault:security_incident_detail', args=[incident.pk])
    org = incident.organization if incident.organization_id else None
    text = (request.POST.get('body') or request.POST.get('resolution') or '').strip()[:NOTE_MAX]
    audit = dict(request=request, user=request.user, organization=org, object_type='vault_security_incident',
                 object_id=incident.pk, object_repr=f'Vault security incident #{incident.pk}')
    now = timezone.now()
    try:
        with transaction.atomic():
            locked = Incident.objects.select_for_update().get(pk=incident.pk)
            if action == 'acknowledge':
                if locked.status != Incident.STATUS_OPEN:
                    messages.info(request, 'The incident is not open.')
                    return redirect(back)
                locked.status, locked.acknowledged_by, locked.acknowledged_at = Incident.STATUS_ACK, request.user, now
                locked.save(update_fields=['status', 'acknowledged_by', 'acknowledged_at'])
                require_audit('vault_incident_acknowledged', action='update',
                              description=f'Vault security incident #{incident.pk} acknowledged', **audit)
                message = 'Incident acknowledged.'
            elif action == 'note':
                if not text:
                    messages.error(request, 'Write a note first.')
                    return redirect(back)
                note = VaultIncidentNote.objects.create(incident=locked, author=request.user, body=text)
                require_audit('vault_incident_note', action='update',
                              description=f'Note added to vault security incident #{incident.pk}',
                              extra_data={'note_id': note.pk}, **audit)
                message = 'Note added.'
            elif action == 'resolve':
                if locked.status == Incident.STATUS_RESOLVED:
                    messages.info(request, 'The incident is already resolved.')
                    return redirect(back)
                if not text:
                    messages.error(request, 'Describe the resolution.')
                    return redirect(back)
                locked.status, locked.resolved_by, locked.resolved_at = Incident.STATUS_RESOLVED, request.user, now
                locked.resolution = text
                locked.save(update_fields=['status', 'resolved_by', 'resolved_at', 'resolution'])
                require_audit('vault_incident_resolved', action='update',
                              description=f'Vault security incident #{incident.pk} resolved', **audit)
                notify.incident_resolved(locked.pk)
                message = 'Incident resolved. Active suspensions stay until lifted or expired.'
            elif action == 'reopen':
                if locked.status != Incident.STATUS_RESOLVED:
                    messages.info(request, 'The incident is not resolved.')
                    return redirect(back)
                locked.status = Incident.STATUS_OPEN
                locked.save(update_fields=['status'])
                require_audit('vault_incident_reopened', action='update',
                              description=f'Vault security incident #{incident.pk} reopened', **audit)
                message = 'Incident reopened.'
            elif action == 'lift':
                suspension = VaultSuspension.objects.filter(pk=request.POST.get('suspension'),
                                                            incident=locked).first()
                if suspension is None:
                    raise Http404
                if not detection.lift_suspension(suspension, by=request.user):
                    messages.info(request, 'That suspension was already lifted.')
                    return redirect(back)
                require_audit('vault_suspension_lifted', action='update',
                              description=f'Vault disclosure suspension #{suspension.pk} lifted '
                                          f'(incident #{incident.pk})',
                              extra_data={'suspension_id': suspension.pk, 'suspended_user_id': suspension.user_id},
                              **audit)
                message = 'Suspension lifted. The user can disclose secrets again from the next request.'
            else:
                messages.error(request, 'Unknown action.')
                return redirect(back)
    except AuditUnavailable:
        return unavailable_response(request)
    messages.success(request, message)
    return redirect(back)


def _rule_rows(configs):
    rows = []
    for key in detection.RULE_ORDER:
        d, c = detection.RULES[key], configs[key]
        rows.append({'key': key, 'def': d, 'config': c, 'window_minutes': max(1, c.window_seconds // 60),
                     'suspend_minutes': max(1, c.suspend_seconds // 60) if c.suspend_seconds else 0,
                     'event': d.kind == detection.KIND_EVENT})
    return rows


def _int_field(request, name, low, high):
    raw = (request.POST.get(name) or '').strip()
    value = int(raw)
    if value < low or value > high:
        raise ValueError(name)
    return value


@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def detection_settings(request):
    if not can_view_vault_security(request.user):
        raise PermissionDenied("You don't have permission to view vault detection settings.")
    can_admin = can_admin_vault_security(request.user)
    back = reverse('vault:security_detection')
    if request.method == 'POST':
        if not can_admin:
            raise PermissionDenied('Only an install-wide vault security administrator can change detection.')
        err = _fresh_auth(request)
        if err:
            messages.error(request, err)
            return redirect(back)
        try:
            return _save_detection(request, back)
        except AuditUnavailable:
            return unavailable_response(request)
    configs = detection.rule_configs()
    det = VaultDetectionSettings.get_solo()
    sec = VaultSecuritySettings.get_solo()
    try:
        from psa.models import Queue
        queues = Queue.objects.filter(is_active=True).order_by('name')
    except Exception:  # noqa: BLE001 - no service desk
        queues = []
    return render(request, 'vault/security/detection.html', {
        'rules': _rule_rows(configs), 'det': det, 'sec': sec, 'can_admin': can_admin,
        'mode_choices': MODE_CHOICES, 'severity_choices': SEVERITY_CHOICES,
        'hours_choices': VaultDetectionSettings.HOURS_CHOICES,
        'weekdays': [(i, name) for i, name in enumerate(('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'))],
        'queues': queues, 'orgs': Organization.objects.filter(is_active=True).order_by('name'),
        'enforcing': [r['key'] for r in _rule_rows(configs) if r['config'].enforcing],
    })


def _save_detection(request, back):
    errors, changes = [], {}
    configs = detection.rule_configs()
    new_rules = {}
    for key in detection.RULE_ORDER:
        d, c = detection.RULES[key], configs[key]
        try:
            values = {
                'enabled': request.POST.get(f'{key}-enabled') == 'on',
                'severity': request.POST.get(f'{key}-severity', c.severity),
                'mode': request.POST.get(f'{key}-mode', c.mode) if d.enforceable else 'monitor',
            }
            if values['severity'] not in dict(SEVERITY_CHOICES) or values['mode'] not in dict(MODE_CHOICES):
                raise ValueError(key)
            if d.kind == detection.KIND_EVENT:
                values.update(threshold=c.threshold, window_seconds=c.window_seconds,
                              suspend_seconds=c.suspend_seconds)
            else:
                values['threshold'] = _int_field(request, f'{key}-threshold', 1, THRESHOLD_MAX)
                values['window_seconds'] = _int_field(request, f'{key}-window', 1, MINUTES_MAX) * 60
                values['suspend_seconds'] = (_int_field(request, f'{key}-suspend', 1, MINUTES_MAX) * 60
                                             if d.enforceable else c.suspend_seconds)
        except (TypeError, ValueError):
            errors.append(f'{d.label}: enter whole numbers in range (minutes up to {MINUTES_MAX}).')
            continue
        new_rules[key] = values
        before = {k: getattr(c, k) for k in values}
        if before != values:
            changes[key] = {'before': before, 'after': values}
    source = request.POST.get('business_hours_source', VaultDetectionSettings.HOURS_CALENDAR)
    try:
        start = datetime.time.fromisoformat(request.POST.get('business_start', '08:00'))
        end = datetime.time.fromisoformat(request.POST.get('business_end', '18:00'))
        days = sorted({int(x) for x in request.POST.getlist('business_days') if x.isdigit() and int(x) < 7})
        if source not in dict(VaultDetectionSettings.HOURS_CHOICES) or start == end:
            raise ValueError('hours')
    except (TypeError, ValueError):
        errors.append('Business hours: choose a source, a start and an end time that differ.')
        start = end = days = None
    min_sev = request.POST.get('ticket_min_severity', 'high')
    if min_sev not in dict(SEVERITY_CHOICES):
        errors.append('Ticket severity: not a valid choice.')
    queue_id = request.POST.get('ticket_queue') or ''
    org_id = request.POST.get('ticket_organization') or ''
    if errors:
        for e in errors:
            messages.error(request, e)
        return redirect(back)
    queue_obj = None
    if queue_id:
        from psa.models import Queue
        queue_obj = Queue.objects.filter(pk=queue_id if queue_id.isdigit() else 0, is_active=True).first()
    ticket_org = Organization.objects.filter(pk=org_id if org_id.isdigit() else 0).first() if org_id else None
    with transaction.atomic():
        for key, values in new_rules.items():
            VaultDetectionRule.objects.update_or_create(key=key, defaults={**values, 'updated_by': request.user})
        det = VaultDetectionSettings.get_solo()
        det_before = {'source': det.business_hours_source, 'start': det.business_start.isoformat(),
                      'end': det.business_end.isoformat(), 'days': det.business_days,
                      'ticket_organization': det.ticket_organization_id}
        det.business_hours_source, det.business_start, det.business_end = source, start, end
        det.business_days, det.ticket_organization, det.updated_by = days, ticket_org, request.user
        det.save()
        det_after = {'source': source, 'start': start.isoformat(), 'end': end.isoformat(), 'days': days,
                     'ticket_organization': getattr(ticket_org, 'pk', None)}
        sec = VaultSecuritySettings.get_solo()
        sec_before = {'notify_email': sec.notify_email, 'ticket_queue': sec.ticket_queue_id,
                      'ticket_min_severity': sec.ticket_min_severity}
        sec.notify_email = request.POST.get('notify_email') == 'on'
        sec.ticket_queue = queue_obj
        sec.ticket_min_severity = min_sev
        sec.updated_by = request.user
        sec.save()
        sec_after = {'notify_email': sec.notify_email, 'ticket_queue': getattr(queue_obj, 'pk', None),
                     'ticket_min_severity': min_sev}
        enforced = sorted(k for k, ch in changes.items() if ch['after'].get('mode') != ch['before'].get('mode'))
        require_audit('vault_detection_settings_change', request=request, user=request.user, action='update',
                      object_type='vault_detection_settings', object_id=1, object_repr='Vault detection settings',
                      description='Vault detection settings changed'
                                  + (f' (mode changed: {", ".join(enforced)})' if enforced else ''),
                      extra_data={'rules': changes,
                                  'hours': {'before': det_before, 'after': det_after} if det_before != det_after
                                  else {},
                                  'notifications': {'before': sec_before, 'after': sec_after}
                                  if sec_before != sec_after else {}})
    messages.success(request, 'Detection settings saved. They apply to the next evaluation.')
    return redirect(back)
