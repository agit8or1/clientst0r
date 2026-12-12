"""Unrestricted (legacy) API keys: review, guided migration and retirement
(roadmap 51.92, finding CS-1212-01).

Keys made before resource scopes existed (51.85) kept ``resource_scopes =
None``: they reach every resource their permission level and owner allow.
Rather than revoke them silently, administrators get a controlled workflow:

* **Usage** - every call made with an unrestricted key adds to an
  `APIKeyUsage` row (route pattern, read / write, count, last address and
  user agent; never the query string, body, headers or the key). Older calls
  are read back from the audit log (``api_call`` entries) so a key used
  before this release still has history.
* **Guided migration** - `suggest_scopes()` turns that usage into resource
  scopes (write when a write was seen, otherwise read). An administrator
  reviews the suggestion, adjusts it and approves; the change is audited
  with who, before and after.
* **Periodic review** - a key left unrestricted needs a review every
  `APIKeyPolicy.review_days`; overdue keys are flagged on the page and in the
  system warnings (and so in the daily digest).
* **Retirement** - `APIKeyPolicy.retirement_mode`: ``off`` (the default:
  nothing changes), ``warn`` (calls carry ``Warning`` / ``Deprecation``
  headers) or ``retire`` (warn until ``retire_on``, then refuse with 403 and
  an audit entry).

Scoped keys are never affected by anything here.
"""
from __future__ import annotations

import logging
from collections import OrderedDict
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import resources

logger = logging.getLogger('api')

STATE_OFF = 'off'
STATE_WARN = 'warn'
STATE_ENFORCE = 'enforce'

REVIEW_DAYS_MIN = 1
REVIEW_DAYS_MAX = 730
AUDIT_HISTORY_DAYS = 90
AUDIT_HISTORY_ROWS = 2000
UNDECLARED = ''

REFUSED_MESSAGE = ('This API key has no resource limits and unrestricted keys are retired on this '
                   'install. Ask an administrator to limit the key to the resources it needs '
                   '(API keys → Legacy unrestricted keys).')
REQUEST_ATTR = '_legacy_key_notice'


def policy():
    from .models import APIKeyPolicy
    return APIKeyPolicy.get()


def legacy_keys():
    """Every unrestricted key, active or not."""
    from .models import APIKey
    return APIKey.objects.filter(resource_scopes__isnull=True)


def is_legacy(api_key) -> bool:
    return getattr(api_key, 'resource_scopes', None) is None


def retire_at(pol):
    """Aware datetime at which retirement starts (local midnight of
    `retire_on`), or None."""
    if pol.retirement_mode != pol.RETIRE_SCHEDULED or not pol.retire_on:
        return None
    return timezone.make_aware(datetime.combine(pol.retire_on, time.min))


def retirement_state(pol=None, now=None) -> str:
    pol = pol or policy()
    if pol.retirement_mode == pol.RETIRE_WARN:
        return STATE_WARN
    if pol.retirement_mode == pol.RETIRE_SCHEDULED:
        when = retire_at(pol)
        if when is not None and (now or timezone.now()) >= when:
            return STATE_ENFORCE
        return STATE_WARN
    return STATE_OFF


def warning_text(pol):
    when = retire_at(pol)
    if when is not None:
        return (f'This API key has no resource limits; unrestricted keys are refused from '
                f'{pol.retire_on.isoformat()}. Limit it to the resources it needs.')
    return 'This API key has no resource limits. Limit it to the resources it needs.'


# --- review ------------------------------------------------------------------

def review_due_at(api_key, pol=None):
    """When the next review is due; None when never reviewed (due now)."""
    pol = pol or policy()
    if not api_key.scope_reviewed_at:
        return None
    return api_key.scope_reviewed_at + timedelta(days=pol.review_days)


def review_overdue(api_key, pol=None, now=None) -> bool:
    """An active unrestricted key whose review is due (or never happened)."""
    if not is_legacy(api_key) or not api_key.is_active or api_key.is_expired:
        return False
    due = review_due_at(api_key, pol)
    return due is None or due <= (now or timezone.now())


def review_status(api_key, pol=None, now=None):
    """(code, label) for the page: never / overdue / ok."""
    if not api_key.scope_reviewed_at:
        return 'never', 'Never reviewed'
    due = review_due_at(api_key, pol)
    if due <= (now or timezone.now()):
        return 'overdue', f'Review overdue since {timezone.localtime(due):%Y-%m-%d}'
    return 'ok', f'Reviewed; next review {timezone.localtime(due):%Y-%m-%d}'


# --- usage -------------------------------------------------------------------

def _route_and_resource(django_request):
    match = getattr(django_request, 'resolver_match', None)
    if match is None:
        return (getattr(django_request, 'path', '') or '')[:200], UNDECLARED
    route = getattr(match, 'route', '') or getattr(django_request, 'path', '') or ''
    resource = resources.view_resource(match.func) or UNDECLARED
    if resource == resources.INDEX:
        resource = UNDECLARED
    return route[:200], resource


def record_usage(api_key, django_request, writing):
    """Count this call against the key's usage (unrestricted keys only).
    Best effort: a failure is logged and never refuses the request."""
    if not is_legacy(api_key):
        return
    from core.client_ip import get_client_ip
    from .models import APIKeyUsage
    try:
        route, resource = _route_and_resource(django_request)
        access = resources.WRITE if writing else resources.READ
        now = timezone.now()
        ip = get_client_ip(django_request) or None
        agent = (django_request.META.get('HTTP_USER_AGENT', '') or '')[:200]
        with transaction.atomic():
            updated = APIKeyUsage.objects.filter(api_key_id=api_key.pk, route=route, access=access).update(
                count=F('count') + 1, last_seen_at=now, last_ip=ip, last_user_agent=agent, resource=resource)
            if not updated:
                try:
                    with transaction.atomic():
                        APIKeyUsage.objects.create(api_key_id=api_key.pk, route=route, access=access,
                                                   resource=resource, count=1, first_seen_at=now,
                                                   last_seen_at=now, last_ip=ip, last_user_agent=agent)
                except IntegrityError:
                    APIKeyUsage.objects.filter(api_key_id=api_key.pk, route=route, access=access).update(
                        count=F('count') + 1, last_seen_at=now, last_ip=ip, last_user_agent=agent)
    except Exception:
        logger.warning('could not record API key usage for key %s', api_key.pk, exc_info=True)


def _audit_usage(api_key):
    """Usage rows rebuilt from the key's recent `api_call` audit entries
    (calls made before usage recording existed)."""
    from django.urls import Resolver404, resolve
    from audit.models import AuditLog
    since = timezone.now() - timedelta(days=AUDIT_HISTORY_DAYS)
    entries = (AuditLog.objects.filter(object_type='APIKey', object_id=api_key.pk, action='api_call',
                                       timestamp__gte=since)
               .exclude(path='').order_by('-timestamp')
               .values('path', 'extra_data', 'timestamp', 'ip_address', 'user_agent')[:AUDIT_HISTORY_ROWS])
    rows = OrderedDict()
    for e in entries:
        method = str((e['extra_data'] or {}).get('method') or '').upper()
        access = resources.READ if method in resources.SAFE_METHODS or not method else resources.WRITE
        try:
            match = resolve(e['path'].split('?', 1)[0])
        except Resolver404:
            continue
        route = (match.route or e['path'])[:200]
        resource = resources.view_resource(match.func) or UNDECLARED
        if resource == resources.INDEX:
            resource = UNDECLARED
        row = rows.get((route, access))
        if row is None:
            rows[(route, access)] = row = {
                'route': route, 'access': access, 'resource': resource, 'count': 0,
                'first_seen_at': e['timestamp'], 'last_seen_at': e['timestamp'],
                'last_ip': e['ip_address'], 'last_user_agent': (e['user_agent'] or '')[:200],
                'source': 'audit log'}
        row['count'] += 1
        row['first_seen_at'] = e['timestamp']
    return list(rows.values())


def observed_usage(api_key):
    """Recorded usage plus older usage from the audit log, merged per route
    and access, most recent first."""
    merged = OrderedDict()
    for u in api_key.usage.all().order_by('-last_seen_at'):
        merged[(u.route, u.access)] = {
            'route': u.route, 'access': u.access, 'resource': u.resource, 'count': u.count,
            'first_seen_at': u.first_seen_at, 'last_seen_at': u.last_seen_at,
            'last_ip': u.last_ip, 'last_user_agent': u.last_user_agent, 'source': 'recorded'}
    try:
        history = _audit_usage(api_key)
    except Exception:
        logger.warning('could not read audit history for key %s', api_key.pk, exc_info=True)
        history = []
    for row in history:
        key = (row['route'], row['access'])
        if key in merged:
            # Recorded counts already include these calls when both exist;
            # keep the earliest first-seen time only.
            if row['first_seen_at'] < merged[key]['first_seen_at']:
                merged[key]['first_seen_at'] = row['first_seen_at']
            continue
        merged[key] = row
    out = list(merged.values())
    for row in out:
        row['resource_label'] = resources.RESOURCE_LABELS.get(row['resource'], '')
    out.sort(key=lambda r: r['last_seen_at'], reverse=True)
    return out


def clients(usage_rows):
    """Distinct (user agent, last address) pairs seen, for the list page."""
    seen = OrderedDict()
    for row in usage_rows:
        key = (row['last_user_agent'] or '(no user agent)', row['last_ip'] or '')
        if key not in seen:
            seen[key] = row['last_seen_at']
    return [{'user_agent': ua, 'ip': ip, 'last_seen_at': when} for (ua, ip), when in seen.items()]


def suggest_scopes(usage_rows):
    """(scopes, undeclared_routes) from observed usage. Write when a write
    was seen on the resource, otherwise read; routes that declare no
    resource are listed because a limited key is refused there."""
    scopes, undeclared = {}, []
    for row in usage_rows:
        resource = row['resource']
        if not resource or resource not in resources.RESOURCE_VALUES:
            if row['route'] not in undeclared:
                undeclared.append(row['route'])
            continue
        if row['access'] == resources.WRITE:
            scopes[resource] = resources.WRITE
        else:
            scopes.setdefault(resource, resources.READ)
    ordered = {v: scopes[v] for v in resources.RESOURCE_VALUES if v in scopes}
    return ordered, undeclared


# --- enforcement (called from api.authentication.establish) -------------------

def enforce(api_key, request, django_request, entry):
    """Apply the retirement policy to an unrestricted key. Raises
    PermissionDenied (403, audited) when retired; marks the request for the
    warning headers during the warning period. Scoped keys pass untouched."""
    if not is_legacy(api_key):
        return
    pol = policy()
    state = retirement_state(pol)
    if state == STATE_OFF:
        return
    if state == STATE_ENFORCE:
        from rest_framework import exceptions
        from audit.guard import audit_or_report
        entry = dict(entry, success=False)
        entry['extra_data'] = dict(entry['extra_data'], refused='legacy_unrestricted_key',
                                   retire_on=pol.retire_on.isoformat() if pol.retire_on else None)
        audit_or_report('api_call', **entry)
        raise exceptions.PermissionDenied(REFUSED_MESSAGE)
    setattr(django_request, REQUEST_ATTR, {
        'warning': warning_text(pol),
        'sunset': retire_at(pol),
    })


def add_headers(request, response):
    """Warning / Deprecation / Sunset headers on a response to a call made
    with an unrestricted key during the warning period."""
    notice = getattr(request, REQUEST_ATTR, None)
    if not notice or response is None:
        return response
    from django.utils.http import http_date
    response['Warning'] = f'299 - "{notice["warning"]}"'
    response['Deprecation'] = 'true'
    if notice.get('sunset'):
        response['Sunset'] = http_date(notice['sunset'].timestamp())
    return response


# --- notifications ---------------------------------------------------------------

def overdue_keys(pol=None, now=None):
    pol = pol or policy()
    now = now or timezone.now()
    return [k for k in legacy_keys().filter(is_active=True).select_related('organization', 'user')
            if review_overdue(k, pol, now)]


def system_warnings():
    """For core.system_warnings: overdue reviews, and retirement that is
    coming up or already refusing active unrestricted keys."""
    pol = policy()
    now = timezone.now()
    out = []
    active = [k for k in legacy_keys().filter(is_active=True) if not k.is_expired]
    if not active:
        return out
    url = '/api/keys/legacy/'
    overdue = [k for k in active if review_overdue(k, pol, now)]
    if overdue:
        out.append({
            'id': f'api_legacy_key_review:{timezone.localdate().isoformat()}',
            'severity': 'medium',
            'category': 'api_keys',
            'title': f'API keys: {len(overdue)} unrestricted key(s) due for review',
            'detail': 'Keys without resource limits need a review every '
                      f'{pol.review_days} days. Limit them to the resources they use or confirm they '
                      'should stay unrestricted.',
            'action_url': url,
            'action_label': 'Review legacy keys',
            'source_date': None,
        })
    state = retirement_state(pol, now)
    if state == STATE_ENFORCE:
        out.append({
            'id': f'api_legacy_key_retired:{pol.retire_on.isoformat()}',
            'severity': 'high',
            'category': 'api_keys',
            'title': f'API keys: {len(active)} unrestricted key(s) are being refused',
            'detail': 'Unrestricted keys are retired. Integrations still using them get 403 until the '
                      'keys are limited to resources.',
            'action_url': url,
            'action_label': 'Review legacy keys',
            'source_date': None,
        })
    elif state == STATE_WARN and retire_at(pol) is not None:
        out.append({
            'id': f'api_legacy_key_retiring:{pol.retire_on.isoformat()}',
            'severity': 'high',
            'category': 'api_keys',
            'title': f'API keys: {len(active)} unrestricted key(s) stop working on {pol.retire_on.isoformat()}',
            'detail': 'Limit them to the resources they use before that date.',
            'action_url': url,
            'action_label': 'Review legacy keys',
            'source_date': None,
        })
    return out
