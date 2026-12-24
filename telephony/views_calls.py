"""Call log, call page, screen pop and click-to-call (roadmap 99.4–99.6).

MSP staff only, and only while telephony is on (404 otherwise, so the pages
do not exist for a standalone install that never turned it on).
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.permission_utils import user_has_org_perm
from core.client_ip import get_client_ip

from . import click_to_call as c2c
from . import tickets as T
from .access import allowed_orgs, candidates_for, is_staff, org_visible, visible_calls
from .models import (
    MATCH_AMBIGUOUS,
    MATCH_NONE,
    STATES,
    TERMINAL_STATES,
    TelephonyExtension,
    TelephonySettings,
)
from .numbers import display

ACTIVE_WINDOW = timedelta(minutes=30)
FINAL_SHOWN_FOR = timedelta(seconds=90)


def _gate(request):
    if not TelephonySettings.is_enabled():
        raise Http404
    if not is_staff(request.user):
        raise PermissionDenied


def _call_or_404(request, pk):
    call = visible_calls(request.user).filter(pk=pk).first()
    if call is None:
        raise Http404
    return call


@login_required
@require_GET
def call_list(request):
    _gate(request)
    qs = visible_calls(request.user)
    state = request.GET.get('state', '')
    if state in dict(STATES):
        qs = qs.filter(state=state)
    if request.GET.get('mine') == '1':
        qs = qs.filter(user=request.user)
    page = Paginator(qs, 50).get_page(request.GET.get('page'))
    allowed = allowed_orgs(request.user)
    for call in page:
        call.customer_visible = org_visible(call.client_org_id, allowed)
        call.remote_display = display(call.remote_e164) or call.from_raw
    return render(request, 'telephony/call_list.html', {'page': page, 'states': STATES, 'state': state,
                                                        'mine': request.GET.get('mine') == '1'})


def _time_entry_context(request, call):
    ticket = call.ticket
    if ticket is None or not user_has_org_perm(request.user, ticket.organization, 'tickets_edit'):
        return None
    minutes = max(1, -(-(call.duration_s or 0) // 60))   # whole minutes, rounded up
    return {'minutes': min(minutes, 1440),
            'notes': f'Phone call {call.get_direction_display().lower()} {display(call.remote_e164)} '
                     f'on {call.created_at:%Y-%m-%d %H:%M} UTC'}


@login_required
@require_GET
def call_detail(request, pk):
    _gate(request)
    call = _call_or_404(request, pk)
    candidates, hidden = candidates_for(request.user, call)
    settings_row = TelephonySettings.load()
    customer_visible = org_visible(call.client_org_id, allowed_orgs(request.user))
    return render(request, 'telephony/call_detail.html', {
        'call': call, 'candidates': candidates, 'hidden_candidates': hidden,
        'customer_visible': customer_visible, 'remote_display': display(call.remote_e164),
        'open_tickets': T.open_tickets(request.user, call) if customer_visible else [],
        'ticket_visible': call.ticket_id is not None and customer_visible,
        'time_entry': _time_entry_context(request, call) if customer_visible else None,
        'events': call.events.all()[:100],
        'show_recording': settings_row.recording_links_enabled and bool(call.recording_url),
        'can_call_back': bool(call.remote_e164) and _has_click_to_call(request.user),
    })


def _has_click_to_call(user):
    return TelephonyExtension.objects.filter(user=user, connection__is_active=True,
                                             connection__click_to_call_enabled=True).exists()


def _post_action(request, pk, action):
    _gate(request)
    call = _call_or_404(request, pk)
    try:
        result = action(call)
    except T.Refusal as exc:
        messages.error(request, exc.message)
        return redirect('telephony:call_detail', pk=call.pk)
    if result:
        messages.success(request, result)
    return redirect('telephony:call_detail', pk=call.pk)


def _int(raw):
    raw = (raw or '').strip()
    return int(raw) if raw.isdigit() and len(raw) < 18 else None


@login_required
@require_POST
def call_confirm(request, pk):
    def act(call):
        T.confirm_match(request.user, call, request.POST.get('kind', ''), _int(request.POST.get('id')),
                        get_client_ip(request))
        return 'Caller confirmed for this call.'
    return _post_action(request, pk, act)


@login_required
@require_POST
def call_link(request, pk):
    def act(call):
        ticket = T.link_ticket(request.user, call, (request.POST.get('ticket_number') or '').strip()[:32],
                               get_client_ip(request))
        return f'Linked to {ticket.ticket_number}.'
    return _post_action(request, pk, act)


@login_required
@require_POST
def call_ticket(request, pk):
    def act(call):
        ticket = T.create_ticket(request.user, call, request.POST.get('subject', ''), get_client_ip(request))
        return f'Ticket {ticket.ticket_number} created.'
    return _post_action(request, pk, act)


@login_required
@require_POST
def call_notes(request, pk):
    def act(call):
        call.notes = (request.POST.get('notes') or '').strip()[:4000]
        call.save(update_fields=['notes', 'updated_at'])
        return 'Notes saved.'
    return _post_action(request, pk, act)


@login_required
@require_POST
def click_to_call(request):
    _gate(request)
    try:
        call = c2c.request_call(request.user, request.POST.get('number', ''), get_client_ip(request))
    except c2c.Refusal as exc:
        return JsonResponse({'ok': False, 'message': exc.message}, status=exc.status)
    return JsonResponse({'ok': call.state not in TERMINAL_STATES, 'call': _summary(request.user, call)})


def _match_label(user, call, allowed):
    if call.match_state == MATCH_NONE:
        return 'Unknown caller'
    if call.match_state == MATCH_AMBIGUOUS:
        return 'Several matches: choose on the call page'
    if not org_visible(call.client_org_id, allowed):
        return 'A customer you do not have access to'
    name = call.client_org.name if call.client_org else ''
    return f'{call.contact} · {name}' if call.contact_id else name


def _summary(user, call, allowed=None):
    from django.urls import reverse
    allowed = allowed_orgs(user) if allowed is None else allowed
    return {'id': call.pk, 'state': call.state, 'state_label': call.get_state_display(),
            'direction': call.direction, 'number': display(call.remote_e164) or call.from_raw,
            'unverified': True, 'match': _match_label(user, call, allowed), 'error': call.error,
            'url': reverse('telephony:call_detail', args=[call.pk])}


@login_required
@require_GET
def me_active(request):
    """Polled by the screen pop: the user's own ringing / live calls, and
    calls that just ended (so a failed request shows as failed)."""
    if not TelephonySettings.is_enabled() or not is_staff(request.user):
        return JsonResponse({'enabled': False, 'calls': []})
    now = timezone.now()
    qs = (visible_calls(request.user).filter(user=request.user, created_at__gte=now - ACTIVE_WINDOW)
          .exclude(state__in=TERMINAL_STATES, updated_at__lt=now - FINAL_SHOWN_FOR)[:5])
    allowed = allowed_orgs(request.user)
    resp = JsonResponse({'enabled': True, 'poll_seconds': TelephonySettings.load().popup_poll_seconds,
                         'calls': [_summary(request.user, c, allowed) for c in qs]})
    resp['Cache-Control'] = 'no-store'
    return resp

