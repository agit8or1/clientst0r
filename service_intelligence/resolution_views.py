"""115.5 / 115.6 endpoints (OPTIONAL AI). POST only, CSRF-protected forms
from the ticket panel; each answers with a redirect back to the ticket's
panel section (or JSON when asked for it).

  POST /service-intelligence/resolution/<ticket_number>/generate/   kind=suggestions|internal_note [regenerate=1]
  POST /service-intelligence/resolution/output/<pk>/accept/         becomes an internal comment
  POST /service-intelligence/resolution/output/<pk>/dismiss/

With AI or the switches off, for an excluded customer, for anyone who is not
a technician with AI access on that ticket, or for another customer's ticket
every route answers 404 — like a ticket that doesn't exist.
"""
from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import resolution
from .models import ResolutionOutput

SECTION = {ResolutionOutput.KIND_SUGGESTIONS: 'resolution_suggestions',
           ResolutionOutput.KIND_NOTE: 'resolution_note'}


def _wants_json(request):
    return 'application/json' in request.headers.get('Accept', '')


def _ticket(request, ticket_number):
    from psa.views import _scoped_ticket_qs
    ticket = get_object_or_404(_scoped_ticket_qs(request).select_related('related_asset', 'organization'),
                               ticket_number=ticket_number)
    return ticket


def _gate(request, ticket, kind, generate=False):
    flags = resolution.panel_flags(request, ticket)
    shown = flags['suggestions'] if kind == ResolutionOutput.KIND_SUGGESTIONS else flags['notes']
    if not shown or (generate and not flags['can_generate']):
        raise Http404()


def _done(request, ticket, kind, message, ok, status=200):
    if _wants_json(request):
        return JsonResponse({'ok': ok, 'message': message}, status=status if not ok else 200)
    request.session[resolution.SESSION_MESSAGE_KEY.format(ticket.pk)] = {
        'kind': kind, 'text': message, 'ok': ok}
    return redirect(reverse('psa:ticket_detail', args=[ticket.ticket_number]) + f'#si-section-{SECTION[kind]}')


@login_required
@require_POST
def generate(request, ticket_number):
    ticket = _ticket(request, ticket_number)
    kind = request.POST.get('kind', '')
    if kind not in SECTION:
        raise Http404()
    _gate(request, ticket, kind, generate=True)
    try:
        outcome = resolution.generate(request.user, ticket, kind, regenerate=request.POST.get('regenerate') == '1')
    except resolution.Refused as e:
        return _done(request, ticket, kind, e.message, False, e.status)
    msg = outcome.message or ('Suggestions generated. Review them before acting.'
                              if kind == ResolutionOutput.KIND_SUGGESTIONS
                              else 'AI note generated. It stays unverified until you accept or dismiss it.')
    return _done(request, ticket, kind, msg, True)


def _output(request, pk):
    output = get_object_or_404(ResolutionOutput.objects.select_related('ticket', 'organization'), pk=pk)
    ticket = _ticket(request, output.ticket.ticket_number)
    _gate(request, ticket, output.kind, generate=True)
    return output, ticket


@login_required
@require_POST
def accept(request, pk):
    output, ticket = _output(request, pk)
    try:
        resolution.accept(request.user, output)
    except resolution.Refused as e:
        return _done(request, ticket, output.kind, e.message, False, e.status)
    return _done(request, ticket, output.kind, 'Added as an internal note, labelled as AI-generated and reviewed '
                                               'by you. Customers never see it.', True)


@login_required
@require_POST
def dismiss(request, pk):
    output, ticket = _output(request, pk)
    try:
        resolution.dismiss(request.user, output)
    except resolution.Refused as e:
        return _done(request, ticket, output.kind, e.message, False, e.status)
    return _done(request, ticket, output.kind, 'Dismissed.', True)


# --- 115.6 automatic note modes (administrators) -----------------------------------

_MODE_LABELS = {
    'notes_on_ticket_created': 'When a ticket is created',
    'notes_on_customer_reply': 'When the customer adds new information',
    'notes_on_escalation': 'When a ticket is escalated',
}
_NUMBER_FIELDS = {
    'notes_after_unresolved_hours': ('Open for this many hours (0 = never)', 0, 8760),
    'min_minutes_between_auto_notes': ('Minutes between automatic notes on one ticket', 0, 10080),
    'max_auto_notes_per_run': ('Automatic notes per scheduler run', 1, 500),
}


def _admin(user):
    return user.is_authenticated and user.is_active and user.is_superuser


@login_required
def settings_view(request):
    from django.contrib import messages
    from django.shortcuts import render
    from audit.models import AuditLog
    from core.ai_gate import ai_features_enabled
    from .models import ResolutionSettings, ServiceIntelligenceSettings
    if not _admin(request.user):
        raise Http404()
    rs = ResolutionSettings.load()
    if request.method == 'POST':
        before = {f: getattr(rs, f) for f in list(_MODE_LABELS) + list(_NUMBER_FIELDS)}
        for f in _MODE_LABELS:
            setattr(rs, f, request.POST.get(f) == 'on')
        for f, (_label, lo, hi) in _NUMBER_FIELDS.items():
            try:
                setattr(rs, f, max(lo, min(hi, int(request.POST.get(f, getattr(rs, f))))))
            except (TypeError, ValueError):
                continue
        rs.updated_by = request.user
        rs.save()
        after = {f: getattr(rs, f) for f in before}
        AuditLog.log(user=request.user, action='update', object_type='service_intelligence.ResolutionSettings',
                     object_id=rs.pk, object_repr='Resolution Intelligence settings',
                     description='Updated automatic AI note settings', path=request.path,
                     extra_data={'changed_fields': {k: {'from': before[k], 'to': after[k]}
                                                    for k in before if before[k] != after[k]}})
        messages.success(request, 'Automatic AI note settings saved.')
        return redirect('service_intelligence:resolution_settings')
    si = ServiceIntelligenceSettings.load()
    return render(request, 'service_intelligence/resolution_settings.html', {
        'rs': rs, 'ai_on': ai_features_enabled(), 'switch_on': si.automatic_internal_notes,
        'modes': [{'name': f, 'label': lab, 'value': getattr(rs, f)} for f, lab in _MODE_LABELS.items()],
        'numbers': [{'name': f, 'label': lab, 'min': lo, 'max': hi, 'value': getattr(rs, f)}
                    for f, (lab, lo, hi) in _NUMBER_FIELDS.items()],
    })
