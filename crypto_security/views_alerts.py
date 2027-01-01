"""Alert pages (158): the list, marking as seen, assigning, pausing a customer and the own subscription."""
from __future__ import annotations

from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, alerts, audit, conditions, switches
from .forms import SubscriptionForm
from .models import Alert, AlertSubscription, CryptoSecuritySettings, ScopeSwitch

READ, WORK = alerts.READ, 'crypto_create_tickets'
STATES = (('', 'Open'), ('acknowledged', 'Seen'), ('ended', 'Over'))
MANY = 200


def _on():
    if not switches.feature_enabled('notifications_enabled'):
        raise Http404('Alerts are switched off.')


def _back():
    return redirect('crypto_security:alert_list')


def _may_work(user, row):
    if row.organization_id is None:
        return access.can_manage_install(user, alerts.INSTALL)
    return access.has_perm(user, row.organization, WORK)


@access.require_staff_perm(READ)
def alert_list(request):
    _on()
    state, code = request.GET.get('state', ''), request.GET.get('code', '')
    rows = alerts.visible(request.user).filter(status=state if state in dict(STATES) and state else Alert.OPEN)
    if code in conditions.LABELS:
        rows = rows.filter(code=code)
    page = Paginator(rows.select_related('organization', 'assignee', 'acknowledged_by').order_by('-severity', '-opened_at', '-pk'),
                     50).get_page(request.GET.get('page'))
    for row in page:
        row.label, row.may = conditions.LABELS.get(row.code, row.code), _may_work(request.user, row)
    return render(request, 'crypto_security/alert_list.html', {
        'page': page, 'conf': CryptoSecuritySettings.get(), 'states': STATES, 'state': state, 'codes': sorted(conditions.LABELS.items(), key=lambda c: c[1]), 'code': code,
        'mine': AlertSubscription.objects.filter(user=request.user).select_related('organization')})


@access.require_staff_perm(READ)
@require_POST
def alert_work(request):
    """Mark the chosen alerts as seen, or take them."""
    _on()
    ids = [int(pk) for pk in request.POST.getlist('alert')[:MANY] if pk.isdecimal()]
    rows = [row for row in alerts.visible(request.user).filter(pk__in=ids).exclude(status=Alert.ENDED).select_related('organization')
            if _may_work(request.user, row)]
    values = ({'assignee': request.user} if request.POST.get('action') == 'take' else
              {'status': Alert.ACKNOWLEDGED, 'acknowledged_by': request.user, 'acknowledged_at': timezone.now()})
    with transaction.atomic():
        Alert.objects.filter(pk__in=[row.pk for row in rows]).update(**values)
        for row in rows:
            audit.record(request, 'update', row, 'Alert taken' if 'assignee' in values else 'Alert marked as seen',
                         event='crypto_alert_changed')
    messages.success(request, f'{len(rows)} changed.')
    return _back()


@access.require_staff_perm(READ)
def subscription_edit(request, pk=None):
    _on()
    row = get_object_or_404(AlertSubscription, user=request.user, pk=pk) if pk else AlertSubscription(
        user=request.user, sent_until=timezone.now())
    if request.method == 'POST' and pk and request.POST.get('action') == 'delete':
        row.delete()
        return _back()
    form = SubscriptionForm(request.POST or None, instance=row, ids=access.org_ids(request.user, READ))
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Saved.')
        return _back()
    return render(request, 'crypto_security/subscription_form.html', {'form': form, 'row': row})


def _day(text):
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


@access.require_org_perm(READ)
@require_POST
def alert_pause(request, org_id):
    """Send nothing about this customer until a date, for example during maintenance. The list goes on."""
    _on()
    if not access.has_perm(request.user, request.crypto_org, WORK):
        raise PermissionDenied('This needs the permission to work on findings.')
    until = _day(request.POST.get('until', ''))
    if until and not 0 <= (until - timezone.localdate()).days <= 90:
        messages.error(request, 'Choose a date within the next 90 days.')
        return redirect('crypto_security:customer', org_id=org_id)
    row = get_object_or_404(ScopeSwitch, organization=request.crypto_org, site_key=0)
    with transaction.atomic():
        ScopeSwitch.objects.filter(pk=row.pk).update(alerts_paused_until=timezone.make_aware(
            timezone.datetime.combine(until, timezone.datetime.max.time())) if until else None)
        audit.record(request, 'update', row, f'Alerts paused until {until}' if until else 'Alerts resumed',
                     event='crypto_alerts_paused')
    return redirect('crypto_security:customer', org_id=org_id)
