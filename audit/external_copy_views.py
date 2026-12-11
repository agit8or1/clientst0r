"""Audit log → External copy (roadmap 94.1): where the sealed audit chain is
copied outside this server. Superusers only.

Adding a destination starts it from the beginning of the retained chain, so
the copy is complete. Disabling or removing one weakens the evidence, so it
is recorded in the audit log (which the other destinations still receive) and
e-mailed to the other administrators and the recovery contact. The Test
button sends one message outside the chain, with the transports' bounded
timeouts; nothing here contacts a destination while a page renders.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from . import shipping
from .models import AuditChainState, AuditLog, AuditShipTarget
from core.client_ip import get_client_ip


def _superuser(u):
    return u.is_active and u.is_superuser


def _audit(request, verb, target, text, **extra):
    AuditLog.log(user=request.user, action=verb, object_type='audit_ship_target', object_id=target.pk,
                 object_repr=target.name[:255], description=text,
                 ip_address=get_client_ip(request), path=request.path,
                 extra_data={'event': 'audit_copy_' + extra.pop('event'), 'kind': target.kind,
                             'destination': target.destination, **extra})


def _announce(request, subject, body):
    """Weakening the external copy is told to the other administrators and
    the recovery contact (best effort; the audit log is the record)."""
    from django.contrib.auth import get_user_model
    from django.core.mail import send_mail
    recipients = {u.email for u in get_user_model().objects.filter(is_superuser=True, is_active=True)
                  .exclude(pk=request.user.pk) if u.email}
    try:
        from tech_access.models import ProtectionSettings
        s = ProtectionSettings.load()
        if s.recovery_email and s.recovery_verified_at:
            recipients.add(s.recovery_email)
    except Exception:
        pass
    if recipients:
        send_mail(f'[Clientst0r] {subject}', body + '\n\nIf you did not expect this, review the audit log.',
                  None, sorted(recipients), fail_silently=True)


def _clean(post):
    """The form, validated. Returns (fields, error)."""
    kind = post.get('kind')
    name = (post.get('name') or '').strip()[:100]
    if kind not in (AuditShipTarget.SYSLOG, AuditShipTarget.HTTPS):
        return None, 'Choose syslog or HTTPS.'
    if not name:
        return None, 'Give the destination a name.'
    ca = (post.get('ca_pem') or '').strip()
    if ca and '-----BEGIN CERTIFICATE-----' not in ca:
        return None, 'The CA certificate must be PEM (-----BEGIN CERTIFICATE-----).'
    fields = {'name': name, 'kind': kind, 'ca_pem': ca}
    if kind == AuditShipTarget.SYSLOG:
        host = (post.get('host') or '').strip()
        try:
            port = int(post.get('port') or 6514)
        except ValueError:
            port = 0
        if not host or ' ' in host or '/' in host:
            return None, 'Enter the collector\'s host name.'
        if not 1 <= port <= 65535:
            return None, 'Enter a port from 1 to 65535.'
        fields.update(host=host, port=port)
    else:
        url = (post.get('url') or '').strip()
        if not url.lower().startswith('https://'):
            return None, 'The endpoint must start with https://.'
        from core.safe_http import UnsafeURLError, lan_controller_policy, validate_url
        try:
            validate_url(url, lan_controller_policy())
        except UnsafeURLError as e:
            return None, str(e)
        fmt = post.get('http_format') or AuditShipTarget.NDJSON
        if fmt not in (AuditShipTarget.NDJSON, AuditShipTarget.SPLUNK_HEC):
            return None, 'Choose a format.'
        token = (post.get('token') or '').strip()
        if fmt == AuditShipTarget.SPLUNK_HEC and not token:
            return None, 'The Splunk HTTP Event Collector needs its token.'
        fields.update(url=url, http_format=fmt, token=token)
    return fields, ''


@login_required
@user_passes_test(_superuser)
@require_http_methods(['GET', 'POST'])
@ratelimit(key='user', rate='40/h', method='POST', block=True)   # Test opens connections
def external_copy(request):
    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'add':
            fields, error = _clean(request.POST)
            if error:
                messages.error(request, error)
                return redirect('audit:external_copy')
            state = AuditChainState.get()
            target = AuditShipTarget.objects.create(**fields, created_by=request.user,
                                                    shipped_through_seq=state.base_seq)
            _audit(request, 'create', target, f'Added external audit copy "{target.name}" ({target.destination})',
                   event='added')
            messages.success(request, f'"{target.name}" added. The scheduler copies the whole retained audit log '
                                      'to it within a few minutes; press Test to check the connection now.')
            return redirect('audit:external_copy')
        target = get_object_or_404(AuditShipTarget, pk=request.POST.get('target'))
        if action == 'test':
            err = shipping.send_test(target)
            if err:
                messages.error(request, f'Test to "{target.name}" failed: {err}')
            else:
                messages.success(request, f'Test message accepted by "{target.name}".')
        elif action in ('enable', 'disable'):
            on = action == 'enable'
            if target.enabled != on:
                target.enabled = on
                target.next_attempt_at = None
                target.save(update_fields=['enabled', 'next_attempt_at'])
                _audit(request, 'update', target, f'{"Enabled" if on else "Disabled"} external audit copy '
                                                  f'"{target.name}"', event='enabled' if on else 'disabled')
                if not on:
                    _announce(request, 'External audit copy disabled',
                              f'{request.user.get_username()} disabled the external audit log copy '
                              f'"{target.name}" ({target.destination}). New audit entries are no longer sent '
                              'there.')
            messages.success(request, f'"{target.name}" {"enabled" if on else "disabled"}.')
        elif action == 'delete':
            name, dest = target.name, target.destination
            _audit(request, 'delete', target, f'Removed external audit copy "{name}" ({dest})', event='removed',
                   shipped_through_seq=target.shipped_through_seq)
            target.delete()
            _announce(request, 'External audit copy removed',
                      f'{request.user.get_username()} removed the external audit log copy "{name}" ({dest}). '
                      'What was already sent there stays there.')
            messages.success(request, f'"{name}" removed. What was already sent stays at the destination.')
        return redirect('audit:external_copy')

    state = AuditChainState.get()
    rows = []
    for t in AuditShipTarget.objects.all():
        behind, age = shipping.lag(t, state)
        rows.append({'t': t, 'behind': behind, 'oldest': (timezone.now() - age) if age is not None else None,
                     'late': bool(t.enabled and age is not None and age >= shipping.LAG_WARNING)})
    return render(request, 'audit/external_copy.html', {
        'rows': rows, 'state': state, 'kinds': AuditShipTarget.KINDS, 'formats': AuditShipTarget.FORMATS,
        'lag_hours': int(shipping.LAG_WARNING.total_seconds() // 3600),
    })
