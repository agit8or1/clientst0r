"""Field Mode for technicians (roadmap 21.1, 21.6, 21.9, 21.13, 21.14).

* Site check-in / check-out against a ticket (21.13) — per-ticket onsite
  duration evidence, separate from the generic Timeclock.
* GPS on timer start/stop and check-in/out (21.6) — only while the
  technician has opted in on the Field Mode page, stored with the reported
  accuracy, shown back to the technician, removable by them, never required.
* Mileage (21.14) — an automatic trip from the previous visit's departure to
  the next arrival (straight-line distance, correctable), manual trips, and a
  per-technician / per-customer report with CSV export.
* Offline sync (21.1) — static/js/field_mode.js queues these actions in the
  browser while offline and replays them on reconnect with a `client_id`
  (idempotent, FieldSyncReceipt) and the time they happened (`occurred_at`).
* Browser push (21.9) — subscribe / unsubscribe / test; delivery in
  psa/webpush.py.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages

from core.permissions_policy import allow_browser_features
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from audit.guard import audited_export
from audit.models import AuditLog
from core.decorators import require_write

from .feature_flags import require_psa_enabled
from .models import (FieldModePreference, FieldSyncReceipt, MileageLog, SiteVisit, TicketTimeEntry,
                     WebPushSubscription)

OFFLINE_WINDOW = timedelta(hours=72)     # oldest queued action accepted
CLOCK_SKEW = timedelta(minutes=2)
MAX_ACCURACY_M = 100000
AUTO_TRIP_MAX_GAP = timedelta(hours=14)  # previous departure must be this recent
AUTO_TRIP_MAX_ACCURACY_M = 1000          # fixes worse than this do not make a trip
AUTO_TRIP_MIN_MILES = Decimal('0.10')
CLIENT_ID_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')


# ---------------------------------------------------------------------------
# Helpers shared with psa.views (timer start / stop)
# ---------------------------------------------------------------------------

def _staff_or_403(request):
    from .visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise PermissionDenied('MSP staff only.')


def _client_ip(request):
    from core.client_ip import get_client_ip
    return get_client_ip(request)


def location_consent(user) -> bool:
    return bool(FieldModePreference.objects.filter(user=user, location_consent=True).exists())


def geo_from_request(request):
    """(lat, lng, accuracy_m) from POST `lat`/`lng`/`accuracy`, or None.
    None unless the user opted in and the values are a plausible fix."""
    lat_s, lng_s = request.POST.get('lat'), request.POST.get('lng')
    if not lat_s or not lng_s or not location_consent(request.user):
        return None
    try:
        lat = Decimal(lat_s).quantize(Decimal('0.0000001'))
        lng = Decimal(lng_s).quantize(Decimal('0.0000001'))
        acc_s = request.POST.get('accuracy')
        acc = int(round(float(acc_s))) if acc_s not in (None, '') else None
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    if acc is not None and not (0 <= acc <= MAX_ACCURACY_M):
        acc = None
    return lat, lng, acc


def occurred_at(request, *, floor=None):
    """When a queued offline action really happened (POST `occurred_at`, ISO
    8601). Accepted only within the last 72 hours and not in the future;
    otherwise None (the server time is used)."""
    raw = (request.POST.get('occurred_at') or '').strip()
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return None
    if timezone.is_naive(when):
        return None
    now = timezone.now()
    if when > now + CLOCK_SKEW or when < now - OFFLINE_WINDOW:
        return None
    when = min(when, now)
    if floor is not None and when < floor:
        when = floor
    return when


def offline_state(request):
    """core.offline_pages.state for the Field Mode offline card."""
    from core.offline_pages import state
    return state(request)


def replay_refusal(request):
    """A queued offline item (``offline_replay=1``) whose user / session
    binding does not verify, or that is past the retention period, is
    refused (core.offline_pages.replay_refusal); None otherwise."""
    from core.offline_pages import replay_refusal as _refusal
    return _refusal(request)


def client_id(request):
    cid = (request.POST.get('client_id') or '').strip()
    return cid if CLIENT_ID_RE.match(cid) else ''


def already_synced(request):
    """The receipt for a replayed offline action, or None."""
    cid = client_id(request)
    if not cid:
        return None
    return FieldSyncReceipt.objects.filter(user=request.user, client_id=cid).first()


def record_receipt(request, action, obj=None):
    cid = client_id(request)
    if not cid:
        return
    try:
        with transaction.atomic():
            FieldSyncReceipt.objects.create(user=request.user, client_id=cid, action=action,
                                            object_id=getattr(obj, 'pk', None))
    except IntegrityError:
        pass


def apply_timer_geo(request, entry, which):
    """Store the opted-in fix on a time entry at start or stop (21.6)."""
    geo = geo_from_request(request)
    if geo is None:
        return False
    lat, lng, acc = geo
    if which == 'start':
        entry.start_lat, entry.start_lng, entry.start_accuracy_m = lat, lng, acc
        fields = ['start_lat', 'start_lng', 'start_accuracy_m']
    else:
        entry.end_lat, entry.end_lng, entry.end_accuracy_m = lat, lng, acc
        fields = ['end_lat', 'end_lng', 'end_accuracy_m']
    TicketTimeEntry.objects.filter(pk=entry.pk).update(**{f: getattr(entry, f) for f in fields})
    return True


def _wants_json(request):
    return 'application/json' in (request.headers.get('Accept') or '')


def _ticket_url(ticket):
    return reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})


def _scoped_ticket(request, ticket_number):
    from .views import _require_ticket_perm, _scoped_ticket_for_write
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    return ticket


def _visit_payload(visit, message, ok=True, **extra):
    data = {'ok': ok, 'message': message}
    if visit is not None:
        data['visit'] = {
            'id': visit.pk, 'open': visit.is_open, 'ticket': visit.ticket.ticket_number,
            'checked_in_at': visit.checked_in_at.isoformat(),
            'checked_out_at': visit.checked_out_at.isoformat() if visit.checked_out_at else None,
            'duration_minutes': visit.duration_minutes,
            'arrival_located': visit.arrival_lat is not None,
        }
    data.update(extra)
    return data


def _respond(request, ticket, payload, status=200):
    if _wants_json(request):
        return JsonResponse(payload, status=status)
    (messages.success if payload.get('ok') else messages.warning)(request, payload['message'])
    return redirect(_ticket_url(ticket))


# ---------------------------------------------------------------------------
# 21.14 automatic trips
# ---------------------------------------------------------------------------

def auto_trip_for(visit):
    """Create the automatic trip ending at `visit` (its arrival fix) from the
    same technician's previous departure fix, when both fixes exist, are
    accurate enough and the departure was recent. Returns the MileageLog or
    None."""
    if visit.arrival_lat is None or visit.technician_id is None:
        return None
    if visit.arrival_accuracy_m is not None and visit.arrival_accuracy_m > AUTO_TRIP_MAX_ACCURACY_M:
        return None
    prev = (SiteVisit.objects.filter(technician_id=visit.technician_id, checked_out_at__isnull=False,
                                     departure_lat__isnull=False,
                                     checked_out_at__lte=visit.checked_in_at,
                                     checked_out_at__gte=visit.checked_in_at - AUTO_TRIP_MAX_GAP)
            .exclude(pk=visit.pk).order_by('-checked_out_at').first())
    if prev is None:
        return None
    if prev.departure_accuracy_m is not None and prev.departure_accuracy_m > AUTO_TRIP_MAX_ACCURACY_M:
        return None
    if MileageLog.objects.filter(to_visit=visit).exists():
        return None
    miles = Decimal(str(MileageLog.haversine_miles(prev.departure_lat, prev.departure_lng,
                                                   visit.arrival_lat, visit.arrival_lng))).quantize(Decimal('0.01'))
    if miles < AUTO_TRIP_MIN_MILES:
        return None
    return MileageLog.objects.create(
        organization=visit.organization, ticket=visit.ticket, technician_id=visit.technician_id,
        trip_date=timezone.localtime(visit.checked_in_at).date(), miles=miles, computed_miles=miles,
        is_auto=True, from_visit=prev, to_visit=visit,
        start_lat=prev.departure_lat, start_lng=prev.departure_lng,
        end_lat=visit.arrival_lat, end_lng=visit.arrival_lng,
        purpose=f'{prev.ticket.ticket_number} → {visit.ticket.ticket_number}'[:200])


# ---------------------------------------------------------------------------
# 21.13 check-in / check-out
# ---------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def site_check_in(request, ticket_number):
    _staff_or_403(request)
    ticket = _scoped_ticket(request, ticket_number)
    receipt = already_synced(request)
    if receipt is not None:
        visit = SiteVisit.objects.filter(pk=receipt.object_id, technician=request.user).first()
        return _respond(request, ticket, _visit_payload(visit, 'Check-in already recorded.', replayed=True))
    refusal = replay_refusal(request)
    if refusal is not None:
        return refusal
    open_visit = (SiteVisit.objects.filter(technician=request.user, checked_out_at__isnull=True)
                  .select_related('ticket').first())
    if open_visit is not None:
        if open_visit.ticket_id == ticket.pk:
            record_receipt(request, 'check_in', open_visit)
            return _respond(request, ticket, _visit_payload(open_visit, 'You are already checked in here.'))
        return _respond(request, ticket, _visit_payload(
            open_visit, f'You are still checked in at {open_visit.ticket.ticket_number}. '
                        'Check out there first.', ok=False), status=409)
    when = occurred_at(request)
    geo = geo_from_request(request)
    visit = SiteVisit.objects.create(organization=ticket.organization, ticket=ticket, technician=request.user)
    updates = {}
    if when is not None:
        updates['checked_in_at'] = when
    if geo is not None:
        updates.update(arrival_lat=geo[0], arrival_lng=geo[1], arrival_accuracy_m=geo[2])
    if updates:
        SiteVisit.objects.filter(pk=visit.pk).update(**updates)
        visit.refresh_from_db()
    trip = auto_trip_for(visit)
    record_receipt(request, 'check_in', visit)
    AuditLog.log(user=request.user, action='create', organization=ticket.organization,
                 object_type='psa.SiteVisit', object_id=visit.pk,
                 object_repr=f'checked in at {ticket.ticket_number}',
                 description=f'Checked in onsite for {ticket.ticket_number}'
                             + (' (synced from offline)' if when else '')
                             + (' with location' if geo else ''),
                 ip_address=_client_ip(request), path=request.path,
                 extra_data={'located': bool(geo), 'offline': bool(when),
                             'auto_trip_miles': str(trip.miles) if trip else None})
    msg = 'Checked in.' + (f' Trip of {trip.miles} mi logged.' if trip else '')
    return _respond(request, ticket, _visit_payload(visit, msg, trip_miles=str(trip.miles) if trip else None))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def site_check_out(request, ticket_number):
    _staff_or_403(request)
    ticket = _scoped_ticket(request, ticket_number)
    receipt = already_synced(request)
    if receipt is not None:
        visit = SiteVisit.objects.filter(pk=receipt.object_id, technician=request.user).first()
        return _respond(request, ticket, _visit_payload(visit, 'Check-out already recorded.', replayed=True))
    refusal = replay_refusal(request)
    if refusal is not None:
        return refusal
    visit = SiteVisit.objects.filter(technician=request.user, ticket=ticket,
                                     checked_out_at__isnull=True).first()
    if visit is None:
        return _respond(request, ticket, _visit_payload(None, 'You are not checked in on this ticket.',
                                                        ok=False), status=409)
    geo = geo_from_request(request) or (None, None, None)
    when = occurred_at(request, floor=visit.checked_in_at)
    notes = (request.POST.get('notes') or '').strip()[:2000]
    visit.check_out(lat=geo[0], lng=geo[1], accuracy_m=geo[2], notes=notes, at=when)
    record_receipt(request, 'check_out', visit)
    AuditLog.log(user=request.user, action='update', organization=ticket.organization,
                 object_type='psa.SiteVisit', object_id=visit.pk,
                 object_repr=f'checked out at {ticket.ticket_number}',
                 description=f'Checked out of {ticket.ticket_number} after {visit.duration_minutes}m onsite'
                             + (' (synced from offline)' if when else ''),
                 ip_address=_client_ip(request), path=request.path,
                 extra_data={'minutes': visit.duration_minutes, 'located': geo[0] is not None})
    return _respond(request, ticket, _visit_payload(visit, f'Checked out — {visit.duration_minutes} min onsite.'))


def ticket_panel_context(request, ticket):
    """Context for templates/psa/_field_visit_panel.html (ticket page)."""
    user = request.user
    visits = list(SiteVisit.objects.filter(ticket=ticket).select_related('technician')
                  .order_by('-checked_in_at')[:10])
    total = SiteVisit.objects.filter(ticket=ticket, duration_minutes__isnull=False).aggregate(
        m=Sum('duration_minutes'))['m'] or 0
    my_open = SiteVisit.objects.filter(technician=user, checked_out_at__isnull=True).select_related('ticket').first()
    return {
        'ticket': ticket, 'visits': visits, 'onsite_total_minutes': total,
        'my_open_visit': my_open, 'open_here': bool(my_open and my_open.ticket_id == ticket.pk),
        'open_elsewhere': my_open if (my_open and my_open.ticket_id != ticket.pk) else None,
        'geo_consent': location_consent(user),
    }


# ---------------------------------------------------------------------------
# Field Mode home, preferences
# ---------------------------------------------------------------------------

def _may_review_team(user):
    from accounts.permission_utils import user_has_perm_any_org
    return user_has_perm_any_org(user, 'timesheets_approve')


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
@allow_browser_features('geolocation')  # 21.6 "Share my location" reads the device position here
def field_home(request):
    _staff_or_403(request)
    user = request.user
    since = timezone.now() - timedelta(days=14)
    pref = FieldModePreference.for_user(user)
    visits = list(SiteVisit.objects.filter(technician=user, checked_in_at__gte=since)
                  .select_related('ticket', 'organization')[:50])
    entries = list(TicketTimeEntry.objects.filter(user=user, started_at__gte=since)
                   .filter(Q(start_lat__isnull=False) | Q(end_lat__isnull=False))
                   .select_related('ticket').order_by('-started_at')[:50])
    trips = list(MileageLog.objects.filter(technician=user, trip_date__gte=since.date())
                 .select_related('ticket', 'organization')[:50])
    from .views import _scoped_ticket_qs
    my_tickets = (_scoped_ticket_qs(request).filter(assigned_to=user, closed_at__isnull=True)
                  .order_by('-updated_at')[:25])
    from accounts.permission_utils import navigable_org_ids
    from core.models import Organization
    ids = navigable_org_ids(user)
    orgs = Organization.objects.filter(is_active=True)
    if ids is not None:
        orgs = orgs.filter(pk__in=ids)
    return render(request, 'psa/field/home.html', {
        'pref': pref, 'visits': visits, 'entries': entries, 'trips': trips,
        'open_visit': next((v for v in visits if v.is_open), None)
        or SiteVisit.objects.filter(technician=user, checked_out_at__isnull=True).select_related('ticket').first(),
        'my_tickets': my_tickets, 'orgs': orgs.order_by('name')[:500],
        'push_subscriptions': WebPushSubscription.objects.filter(user=user, is_active=True).order_by('-created_at'),
        'may_review_team': _may_review_team(user), 'today': timezone.localdate(),
        'offline': offline_state(request),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def field_preferences(request):
    _staff_or_403(request)
    pref = FieldModePreference.for_user(request.user)
    action = request.POST.get('action') or 'save'
    if action == 'clear_locations':
        n = _clear_locations(request.user)
        AuditLog.log(user=request.user, action='update', object_type='psa.FieldModePreference',
                     object_id=request.user.pk, object_repr='cleared stored locations',
                     description=f'Removed stored location from {n} of their own field records',
                     ip_address=_client_ip(request), path=request.path)
        messages.success(request, f'Location removed from {n} record{"s" if n != 1 else ""}. '
                                  'Durations and mileage are kept.')
        return redirect('psa:field_home')
    consent = request.POST.get('location_consent') in ('1', 'on', 'true')
    if consent != pref.location_consent:
        pref.location_consent = consent
        pref.location_consent_changed_at = timezone.now()
    pref.push_assignments = request.POST.get('push_assignments') in ('1', 'on', 'true')
    pref.save()
    AuditLog.log(user=request.user, action='update', object_type='psa.FieldModePreference',
                 object_id=request.user.pk, object_repr='field mode preferences',
                 description=f'Location sharing {"on" if consent else "off"}, '
                             f'push for assignments {"on" if pref.push_assignments else "off"}',
                 ip_address=_client_ip(request), path=request.path)
    messages.success(request, 'Field mode preferences saved.')
    return redirect('psa:field_home')


def _clear_locations(user):
    n = TicketTimeEntry.objects.filter(user=user).filter(
        Q(start_lat__isnull=False) | Q(end_lat__isnull=False)).update(
        start_lat=None, start_lng=None, end_lat=None, end_lng=None, start_accuracy_m=None, end_accuracy_m=None)
    n += SiteVisit.objects.filter(technician=user).filter(
        Q(arrival_lat__isnull=False) | Q(departure_lat__isnull=False)).update(
        arrival_lat=None, arrival_lng=None, departure_lat=None, departure_lng=None,
        arrival_accuracy_m=None, departure_accuracy_m=None)
    n += MileageLog.objects.filter(technician=user).filter(
        Q(start_lat__isnull=False) | Q(end_lat__isnull=False)).update(
        start_lat=None, start_lng=None, end_lat=None, end_lng=None)
    return n


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def onsite_now(request):
    """Technicians currently checked in, on tickets this user can see."""
    _staff_or_403(request)
    from .views import _scoped_ticket_qs
    visits = (SiteVisit.objects.filter(checked_out_at__isnull=True,
                                       ticket__in=_scoped_ticket_qs(request).values('pk'))
              .select_related('ticket', 'organization', 'technician').order_by('checked_in_at'))
    return render(request, 'psa/field/onsite.html', {'visits': visits, 'now': timezone.now()})


# ---------------------------------------------------------------------------
# 21.14 mileage
# ---------------------------------------------------------------------------

def _parse_miles(raw):
    try:
        miles = Decimal((raw or '').strip()).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return None
    return miles if Decimal('0') < miles <= Decimal('2000') else None


def _parse_date(raw, default=None):
    try:
        return datetime.strptime((raw or '').strip(), '%Y-%m-%d').date()  # noqa: DTZ007 - a calendar date, no instant (117.137)
    except ValueError:
        return default


def _mileage_org_and_ticket(request):
    """Customer (and ticket) for a manual trip, both inside the user's reach."""
    from accounts.permission_utils import navigable_org_ids
    from core.models import Organization
    from .views import _scoped_ticket_qs
    number = (request.POST.get('ticket_number') or '').strip()
    if number:
        ticket = _scoped_ticket_qs(request).filter(ticket_number=number).first()
        if ticket is None:
            return None, None, 'That ticket was not found.'
        return ticket.organization, ticket, ''
    try:
        org_id = int(request.POST.get('organization') or 0)
    except ValueError:
        org_id = 0
    ids = navigable_org_ids(request.user)
    if not org_id or (ids is not None and org_id not in ids):
        return None, None, 'Choose a customer or a ticket for the trip.'
    org = Organization.objects.filter(pk=org_id, is_active=True).first()
    if org is None:
        return None, None, 'Choose a customer or a ticket for the trip.'
    return org, None, ''


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def mileage_add(request):
    _staff_or_403(request)
    receipt = already_synced(request)
    if receipt is not None:
        return _mileage_done(request, 'Trip already recorded.')
    refusal = replay_refusal(request)
    if refusal is not None:
        return refusal
    miles = _parse_miles(request.POST.get('miles'))
    trip_date = _parse_date(request.POST.get('trip_date'), timezone.localdate())
    if miles is None:
        return _mileage_done(request, 'Enter a distance between 0.01 and 2000 miles.', ok=False)
    if trip_date > timezone.localdate() or trip_date < timezone.localdate() - timedelta(days=366):
        return _mileage_done(request, 'The trip date must be within the last year.', ok=False)
    org, ticket, err = _mileage_org_and_ticket(request)
    if err:
        return _mileage_done(request, err, ok=False)
    log = MileageLog.objects.create(
        organization=org, ticket=ticket, technician=request.user, trip_date=trip_date, miles=miles,
        is_auto=False, purpose=(request.POST.get('purpose') or '').strip()[:200],
        notes=(request.POST.get('notes') or '').strip()[:2000])
    record_receipt(request, 'mileage_add', log)
    AuditLog.log(user=request.user, action='create', organization=org, object_type='psa.MileageLog',
                 object_id=log.pk, object_repr=str(log),
                 description=f'Logged a {miles} mi trip on {trip_date}',
                 ip_address=_client_ip(request), path=request.path)
    return _mileage_done(request, f'Trip of {miles} mi logged.')


def _mileage_done(request, message, ok=True):
    if _wants_json(request):
        return JsonResponse({'ok': ok, 'message': message}, status=200 if ok else 400)
    (messages.success if ok else messages.error)(request, message)
    return redirect('psa:field_home')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def mileage_edit(request, pk):
    """Correct a trip's distance or label (own trips only). An automatic
    trip keeps its computed straight-line distance in `computed_miles`."""
    _staff_or_403(request)
    log = get_object_or_404(MileageLog, pk=pk, technician=request.user)
    if request.POST.get('action') == 'delete':
        AuditLog.log(user=request.user, action='delete', organization=log.organization,
                     object_type='psa.MileageLog', object_id=log.pk, object_repr=str(log),
                     description=f'Deleted a {log.miles} mi trip on {log.trip_date}',
                     ip_address=_client_ip(request), path=request.path)
        log.delete()
        return _mileage_done(request, 'Trip deleted.')
    miles = _parse_miles(request.POST.get('miles'))
    if miles is None:
        return _mileage_done(request, 'Enter a distance between 0.01 and 2000 miles.', ok=False)
    before = log.miles
    log.miles = miles
    if 'purpose' in request.POST:
        log.purpose = (request.POST.get('purpose') or '').strip()[:200]
    log.save(update_fields=['miles', 'purpose', 'updated_at'])
    AuditLog.log(user=request.user, action='update', organization=log.organization,
                 object_type='psa.MileageLog', object_id=log.pk, object_repr=str(log),
                 description=f'Corrected trip on {log.trip_date} from {before} to {miles} mi',
                 ip_address=_client_ip(request), path=request.path)
    return _mileage_done(request, f'Trip updated to {miles} mi.')


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
@audited_export('mileage_export', object_type='psa.mileage')
def mileage_report(request):
    """Mileage per technician and per customer for a date range. Everyone
    sees their own trips; `?scope=team` (timesheets_approve) shows every
    technician's trips at the customers where the viewer holds that flag."""
    _staff_or_403(request)
    from accounts.permission_utils import filter_by_org_perm
    today = timezone.localdate()
    start = _parse_date(request.GET.get('start'), today.replace(day=1))
    end = _parse_date(request.GET.get('end'), today)
    if end < start:
        start, end = end, start
    team = request.GET.get('scope') == 'team' and _may_review_team(request.user)
    qs = MileageLog.objects.filter(trip_date__gte=start, trip_date__lte=end).select_related(
        'technician', 'organization', 'ticket')
    if team:
        qs = filter_by_org_perm(qs, request.user, 'timesheets_approve')
        tech = request.GET.get('tech')
        if tech and tech.isdigit():
            qs = qs.filter(technician_id=int(tech))
    else:
        qs = qs.filter(technician=request.user)
    if request.GET.get('format') == 'csv':
        from core import csv_safe

        # Streamed (153.86), rows read in key chunks: same bytes as the buffered export.
        def rows():
            yield ['Date', 'Technician', 'Customer', 'Ticket', 'Miles', 'Automatic', 'Computed miles',
                   'Purpose', 'Notes']
            for log in csv_safe.iter_rows(qs.order_by('trip_date', 'pk'), None):
                yield [
                    log.trip_date.isoformat(), getattr(log.technician, 'username', ''),
                    log.organization.name, getattr(log.ticket, 'ticket_number', ''), log.miles,
                    'yes' if log.is_auto else 'no', log.computed_miles if log.computed_miles is not None else '',
                    log.purpose, log.notes]
        return csv_safe.streaming_response(rows(), f'mileage-{start}-{end}.csv')
    by_tech = (qs.values('technician__id', 'technician__username')
               .annotate(miles=Sum('miles'), trips=Count('id')).order_by('technician__username'))
    by_org = (qs.values('organization__id', 'organization__name')
              .annotate(miles=Sum('miles'), trips=Count('id')).order_by('organization__name'))
    totals = qs.aggregate(miles=Sum('miles'), trips=Count('id'))
    return render(request, 'psa/field/mileage_report.html', {
        'start': start, 'end': end, 'team': team, 'may_review_team': _may_review_team(request.user),
        'by_tech': by_tech, 'by_org': by_org, 'totals': totals, 'rows': qs.order_by('-trip_date', '-pk')[:500],
    })


# ---------------------------------------------------------------------------
# 21.9 Web Push subscription endpoints
# ---------------------------------------------------------------------------

def _json_body(request):
    try:
        return json.loads(request.body or b'{}')
    except ValueError:
        return None


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def push_key_api(request):
    _staff_or_403(request)
    from . import webpush
    try:
        key = webpush.public_key()
    except webpush.WebPushError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=503)
    resp = JsonResponse({'ok': True, 'public_key': key})
    resp['Cache-Control'] = 'no-store'
    return resp


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def push_subscribe(request):
    _staff_or_403(request)
    from . import webpush
    data = _json_body(request)
    if not isinstance(data, dict):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON.'}, status=400)
    endpoint = str(data.get('endpoint') or '')[:600]
    keys = data.get('keys') if isinstance(data.get('keys'), dict) else {}
    p256dh, auth = str(keys.get('p256dh') or '')[:200], str(keys.get('auth') or '')[:200]
    if not webpush.allowed_endpoint(endpoint):
        return JsonResponse({'ok': False, 'error': 'This browser push service is not allowed.'}, status=400)
    try:
        ua = webpush.b64u_decode(p256dh)
        secret = webpush.b64u_decode(auth)
    except Exception:
        ua, secret = b'', b''
    if len(ua) != 65 or ua[:1] != b'\x04' or len(secret) < 16:
        return JsonResponse({'ok': False, 'error': 'The subscription keys are not valid.'}, status=400)
    active = WebPushSubscription.objects.filter(user=request.user, is_active=True).exclude(endpoint=endpoint)
    if active.count() >= webpush.MAX_SUBSCRIPTIONS_PER_USER:
        oldest = active.order_by('created_at').first()
        oldest.is_active = False
        oldest.save(update_fields=['is_active'])
    sub, created = WebPushSubscription.objects.update_or_create(
        user=request.user, endpoint=endpoint,
        defaults={'p256dh_key': p256dh, 'auth_secret': auth, 'is_active': True, 'last_error': '',
                  'user_agent': (request.headers.get('User-Agent') or '')[:400]})
    AuditLog.log(user=request.user, action='create' if created else 'update', object_type='psa.WebPushSubscription',
                 object_id=sub.pk, object_repr='browser notifications',
                 description='Turned on browser notifications on a device',
                 ip_address=_client_ip(request), path=request.path)
    return JsonResponse({'ok': True, 'id': sub.pk})


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def push_unsubscribe(request):
    _staff_or_403(request)
    data = _json_body(request) if request.content_type == 'application/json' else None
    qs = WebPushSubscription.objects.filter(user=request.user)
    if isinstance(data, dict) and data.get('endpoint'):
        qs = qs.filter(endpoint=str(data['endpoint'])[:600])
    elif request.POST.get('id', '').isdigit():
        qs = qs.filter(pk=int(request.POST['id']))
    else:
        return _push_done(request, 'Nothing to turn off.', ok=False)
    n = qs.delete()[0]
    return _push_done(request, 'Browser notifications turned off on that device.' if n else 'Nothing to turn off.',
                      ok=bool(n))


def _push_done(request, message, ok=True):
    if _wants_json(request) or request.content_type == 'application/json':
        return JsonResponse({'ok': ok, 'message': message}, status=200 if ok else 400)
    (messages.success if ok else messages.warning)(request, message)
    return redirect('psa:field_home')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def push_test(request):
    _staff_or_403(request)
    from . import webpush
    n = webpush.notify_user(request.user, 'Test notification',
                            'Browser notifications from Clientst0r are working on this device.',
                            url=reverse('psa:field_home'), tag='test', force=True)
    return _push_done(request, f'Test sent to {n} device{"s" if n != 1 else ""}.' if n
                      else 'No device has browser notifications turned on.', ok=bool(n))


urlpatterns = [
    path('field/', field_home, name='field_home'),
    path('field/preferences/', field_preferences, name='field_preferences'),
    path('field/onsite/', onsite_now, name='field_onsite'),
    path('field/mileage/add/', mileage_add, name='mileage_add'),
    path('field/mileage/<int:pk>/edit/', mileage_edit, name='mileage_edit'),
    path('field/mileage/report/', mileage_report, name='mileage_report'),
    path('field/push/key/', push_key_api, name='push_key_api'),
    path('field/push/subscribe/', push_subscribe, name='push_subscribe'),
    path('field/push/unsubscribe/', push_unsubscribe, name='push_unsubscribe'),
    path('field/push/test/', push_test, name='push_test'),
    path('t/<str:ticket_number>/visit/check-in/', site_check_in, name='site_check_in'),
    path('t/<str:ticket_number>/visit/check-out/', site_check_out, name='site_check_out'),
]
