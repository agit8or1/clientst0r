"""Settings pages for SLA working-hours calendars (roadmap 93.1, 93.2).

Administrators only (superusers), like the rest of the Service Desk global
settings: list, create and edit calendars (working hours, time zone, holidays,
install default) and the explicit, previewed recompute of stored due dates.
"""
from __future__ import annotations

from datetime import date

from django.conf import settings as django_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from audit.models import AuditLog
from core.safe_redirect import safe_redirect

from .feature_flags import require_psa_enabled
from .models import SLACalendar
from .sla_calendar import WEEKDAYS, format_hhmm, normalize_weekly, parse_hhmm, weekly_errors

SLOTS = 2  # time ranges per weekday on the form (a split shift needs two)


def _admin_or_404(request):
    if not request.user.is_superuser:
        raise Http404()


def _ip(request):
    try:
        from core.client_ip import get_client_ip
        return get_client_ip(request)
    except Exception:  # noqa: BLE001
        return None


def _audit(request, action, cal_id, repr_, description, extra=None):
    AuditLog.log(user=request.user, action=action, object_type='psa.SLACalendar', object_id=cal_id,
                 object_repr=str(repr_)[:200], description=description[:1000],
                 ip_address=_ip(request), path=request.path, extra_data=extra or {})


def _usage(cal):
    return {
        'contracts': cal.contracts.count(),
        'coverages': cal.coverages.count(),
        'customers': cal.customers.count(),
        'open_tickets': cal.tickets.filter(status__is_terminal=False).count(),
    }


def _day_rows(weekly_hours, posted=None):
    """Form rows: one per weekday with SLOTS start/end pairs."""
    weekly = normalize_weekly(weekly_hours)
    rows = []
    for day, name in WEEKDAYS:
        slots = []
        spans = weekly.get(day, [])
        for i in range(SLOTS):
            suffix = '' if i == 0 else str(i + 1)
            if posted is not None:
                start = posted.get(f'd{day}_start{suffix}', '')
                end = posted.get(f'd{day}_end{suffix}', '')
            elif i < len(spans):
                start, end = format_hhmm(spans[i][0]), format_hhmm(spans[i][1])
            else:
                start = end = ''
            slots.append({'start_name': f'd{day}_start{suffix}', 'end_name': f'd{day}_end{suffix}',
                          'start': start, 'end': end})
        rows.append({'day': day, 'name': name, 'slots': slots})
    return rows


def _read_weekly(post):
    """(weekly_hours dict, errors) from the posted day rows."""
    weekly, errors = {}, []
    names = dict(WEEKDAYS)
    for day, _name in WEEKDAYS:
        for i in range(SLOTS):
            suffix = '' if i == 0 else str(i + 1)
            start = (post.get(f'd{day}_start{suffix}') or '').strip()
            end = (post.get(f'd{day}_end{suffix}') or '').strip()
            if not start and not end:
                continue
            if not start or not end:
                errors.append(f'{names[day]}: give both a start and an end time.')
                continue
            if end == '00:00':
                end = '24:00'
            if parse_hhmm(start) is None or parse_hhmm(end) is None:
                errors.append(f'{names[day]}: times are written HH:MM, e.g. 08:30.')
                continue
            weekly.setdefault(str(day), []).append([start, end])
    errors += weekly_errors(weekly)
    return weekly, errors


def _zones():
    from zoneinfo import available_timezones
    try:
        return sorted(z for z in available_timezones() if '/' in z and not z.startswith(('Etc/', 'SystemV/')))
    except Exception:  # noqa: BLE001
        return []


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def calendar_list(request):
    _admin_or_404(request)
    calendars = list(SLACalendar.objects.all())
    for c in calendars:
        c.usage = _usage(c)
        c.holiday_count = c.holidays.count()
    from resourcing.models import Holiday
    shared = Holiday.objects.filter(calendar__isnull=True, organization__isnull=True).order_by('date')[:50]
    return render(request, 'psa/sla_calendars.html', {
        'calendars': calendars,
        'shared_holidays': shared,
        'has_default': any(c.is_default for c in calendars),
    })


def _render_form(request, cal, *, posted=None, errors=None, status=200):
    from resourcing.models import Holiday
    return render(request, 'psa/sla_calendar_form.html', {
        'cal': cal,
        'days': _day_rows(cal.weekly_hours if cal else {'0': [['09:00', '17:00']], '1': [['09:00', '17:00']],
                                                       '2': [['09:00', '17:00']], '3': [['09:00', '17:00']],
                                                       '4': [['09:00', '17:00']]}, posted),
        'posted': posted,
        'errors': errors or [],
        'zones': _zones(),
        'install_zone': django_settings.TIME_ZONE,
        'holidays': list(cal.holidays.order_by('date')) if cal else [],
        'shared_count': Holiday.objects.filter(calendar__isnull=True).count(),
        'usage': _usage(cal) if cal else None,
    }, status=status)


def _save_calendar(request, cal):
    """Validate and save the main form. Returns (cal, errors)."""
    post = request.POST
    errors = []
    name = (post.get('name') or '').strip()[:120]
    if not name:
        errors.append('Give the calendar a name.')
    elif SLACalendar.objects.filter(name__iexact=name).exclude(pk=getattr(cal, 'pk', None)).exists():
        errors.append(f'A calendar called "{name}" already exists.')
    tz = (post.get('time_zone') or '').strip()[:64]
    if tz:
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(tz)
        except Exception:  # noqa: BLE001
            errors.append(f'Unknown time zone "{tz}".')
    always_open = post.get('always_open') == 'on'
    weekly, weekly_errs = _read_weekly(post)
    if not always_open:
        errors += weekly_errs
        if not weekly_errs and not weekly:
            errors.append('Add working hours for at least one day, or choose around the clock.')
    if errors:
        return cal, errors
    before = None
    if cal is None:
        cal = SLACalendar(created_by=request.user)
    else:
        before = {'name': cal.name, 'time_zone': cal.time_zone, 'always_open': cal.always_open,
                  'weekly_hours': cal.weekly_hours, 'observe_shared_holidays': cal.observe_shared_holidays,
                  'is_default': cal.is_default}
    cal.name = name
    cal.description = (post.get('description') or '').strip()[:255]
    cal.time_zone = tz
    cal.always_open = always_open
    cal.weekly_hours = weekly if not always_open else (weekly if not weekly_errs else {})
    cal.observe_shared_holidays = post.get('observe_shared_holidays') == 'on'
    cal.is_default = post.get('is_default') == 'on'
    cal.updated_by = request.user
    cal.save()
    after = {'name': cal.name, 'time_zone': cal.time_zone, 'always_open': cal.always_open,
             'weekly_hours': cal.weekly_hours, 'observe_shared_holidays': cal.observe_shared_holidays,
             'is_default': cal.is_default}
    _audit(request, 'create' if before is None else 'update', cal.pk, cal.name,
           f'SLA calendar "{cal.name}" {"created" if before is None else "changed"}',
           {'before': before, 'after': after})
    return cal, []


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def calendar_new(request):
    _admin_or_404(request)
    if request.method == 'POST':
        cal, errors = _save_calendar(request, None)
        if errors:
            return _render_form(request, None, posted=request.POST, errors=errors)
        messages.success(request, f'Calendar "{cal.name}" saved. It applies to new tickets and priority '
                                  f'changes; existing tickets keep their due dates until you recompute them.')
        return redirect('psa:sla_calendar_edit', pk=cal.pk)
    return _render_form(request, None)


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def calendar_edit(request, pk):
    _admin_or_404(request)
    cal = get_object_or_404(SLACalendar, pk=pk)
    if request.method == 'POST':
        action = request.POST.get('action') or 'save'
        if action == 'add_holiday':
            return _add_holiday(request, cal)
        if action == 'delete_holiday':
            from resourcing.models import Holiday
            h = Holiday.objects.filter(calendar=cal, pk=request.POST.get('holiday_id') or 0).first()
            if h is not None:
                _audit(request, 'update', cal.pk, cal.name, f'Holiday "{h.name}" ({h.date}) removed from "{cal.name}"')
                h.delete()
                messages.success(request, 'Holiday removed.')
            return redirect('psa:sla_calendar_edit', pk=cal.pk)
        if action == 'delete_calendar':
            usage = _usage(cal)
            name = cal.name
            with transaction.atomic():
                _audit(request, 'delete', cal.pk, name, f'SLA calendar "{name}" deleted', {'usage': usage})
                cal.delete()
            messages.success(request, f'Calendar "{name}" deleted. Tickets that used it keep their due dates; '
                                      f'contracts and customers that used it fall back to the next calendar.')
            return redirect('psa:sla_calendars')
        cal, errors = _save_calendar(request, cal)
        if errors:
            return _render_form(request, cal, posted=request.POST, errors=errors)
        messages.success(request, f'Calendar "{cal.name}" saved. Existing tickets keep their due dates until '
                                  f'you recompute them.')
        return redirect('psa:sla_calendar_edit', pk=cal.pk)
    return _render_form(request, cal)


def _add_holiday(request, cal):
    from resourcing.models import Holiday
    name = (request.POST.get('holiday_name') or '').strip()[:120]
    try:
        day = date.fromisoformat((request.POST.get('holiday_date') or '').strip())
    except ValueError:
        day = None
    if not name or day is None:
        messages.error(request, 'A holiday needs a name and a date.')
        return redirect('psa:sla_calendar_edit', pk=cal.pk)
    yearly = request.POST.get('holiday_yearly') == 'on'
    Holiday.objects.create(calendar=cal, name=name, date=day, is_recurring_yearly=yearly)
    _audit(request, 'update', cal.pk, cal.name, f'Holiday "{name}" ({day}) added to "{cal.name}"')
    messages.success(request, f'Holiday "{name}" added.')
    return redirect('psa:sla_calendar_edit', pk=cal.pk)


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def recompute(request):
    """Preview, then apply, a recompute of open tickets' due dates on the
    current calendars and targets. Nothing changes without the confirmation
    box; values are computed again when applied."""
    _admin_or_404(request)
    from core.models import Organization
    from .sla_recompute import PREVIEW_LIMIT, apply as apply_recompute, candidates, preview
    from .models import Ticket
    org_id = request.POST.get('client') or request.GET.get('client') or ''
    qs = Ticket.objects.all()
    org = None
    if str(org_id).isdigit():
        org = Organization.objects.filter(pk=int(org_id)).first()
        if org is not None:
            qs = qs.filter(organization=org)
    if request.method == 'POST':
        ids = request.POST.getlist('ticket_ids')
        if request.POST.get('confirm') != 'on':
            messages.error(request, 'Tick the confirmation box to recompute the selected tickets.')
        elif not ids:
            messages.error(request, 'Select at least one ticket.')
        else:
            n = apply_recompute(qs, ids=ids, user=request.user, request=request)
            messages.success(request, f'Recomputed the due dates of {n} ticket{"s" if n != 1 else ""}.')
        url = request.path + (f'?client={org.pk}' if org is not None else '')
        return safe_redirect(request, url, 'psa:sla_recompute')
    rows = preview(qs)
    return render(request, 'psa/sla_recompute.html', {
        'rows': rows,
        'open_count': candidates(qs).count(),
        'limit': PREVIEW_LIMIT,
        'client': org,
        'clients': Organization.objects.filter(is_active=True).order_by('name'),
    })
