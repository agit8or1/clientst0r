"""Public, account-less page of a document share link (107.2), mounted at /shared/.

The token in the path is the only secret. Unknown, revoked, expired and used-up links answer with the same plain
page, so a probe learns nothing about which links exist. The page is read-only, rate limited per address and per
link, never cached, never indexed, and sends no referrer.
"""
from __future__ import annotations

import time
from functools import wraps

from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from core.public_throttle import throttled

from . import share

UNLOCK_SECONDS = 30 * 60
_SESSION_KEY = 'doc_share_unlocked'


def _harden(response):
    response['Referrer-Policy'] = 'no-referrer'
    response['Cache-Control'] = 'no-store, private'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


def hardened(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        return _harden(view(request, *args, **kwargs))
    return wrapper


def _gone(request):
    return render(request, 'docs/share/message.html', {
        'title': 'This link does not work',
        'text': 'The link is incomplete, expired or was withdrawn. Ask the person who sent it for a new one.'},
        status=404)


def _unlocked(request, link) -> bool:
    stamp = (request.session.get(_SESSION_KEY) or {}).get(str(link.pk))
    return bool(stamp) and time.time() - float(stamp) < UNLOCK_SECONDS


def _unlock(request, link):
    data = dict(request.session.get(_SESSION_KEY) or {})
    data[str(link.pk)] = time.time()
    request.session[_SESSION_KEY] = data


def _password_gate(request, link):
    """None when the visitor may read, otherwise the response (form, or the dead-end page)."""
    if not link.has_password or _unlocked(request, link):
        return None
    error = ''
    if request.method == 'POST':
        if share.password_ok(link, request.POST.get('password', '')):
            _unlock(request, link)
            return None
        share.register_failure(link)
        share.audit(None, link, 'read', 'Wrong password for a shared document link', request=request, success=False)
        if link.status() == 'locked':
            return _gone(request)
        error = 'That password is not right.'
    return render(request, 'docs/share/password.html', {'error': error}, status=401 if error else 200)


@throttled('docshare', '60/m', token_rate='30/m')
@hardened
@require_http_methods(['GET', 'HEAD', 'POST'])
def view(request, token):
    link = share.find_link(token)
    if link is None or share.unavailable_reason(link):
        return _gone(request)
    blocked = _password_gate(request, link)
    if blocked is not None:
        return blocked
    if request.method == 'POST' or not share.consume_view(link):
        # A password POST unlocks and shows the page on the next GET (a refresh never repeats the POST).
        if request.method == 'POST':
            from django.shortcuts import redirect
            return redirect('doc_share:view', token=token)
        return _gone(request)
    title, html = share.shared_html(link)
    share.audit(None, link, 'read', 'Shared document viewed', request=request)
    return render(request, 'docs/share/view.html', {
        'title': title, 'body': html, 'org_name': link.organization.name,
        'version_number': link.version.version_number if link.version_id else None})
