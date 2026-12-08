"""Office editor in the customer portal (62.6).

Customer users open Word, Excel and PowerPoint attachments of their tickets
in the organization's Office editor (ONLYOFFICE or Collabora) without leaving
the portal surface. The rules are the staff ones, narrowed:

* only ticket attachments the portal already shows them (office.targets
  TicketAttachmentTarget.can_view: their customer, a shared ticket, never an
  internal attachment or one on an internal note);
* only when the organization's Office policy allows it
  (OrganizationOfficePolicy.portal_access: off by default, ``view`` opens
  read-only, ``edit_own`` also edits files they attached themselves to a
  ticket that is still open);
* editing goes through the same sessions, scoped tokens, stale-save refusal
  and quarantine as staff editing, and every save rechecks the rule
  (office.sessions.still_allowed).

Every failure is a 404, so another customer's file is indistinguishable from a
missing one.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from office import policy, sessions, storage, targets
from office.models import EditSession
from office.providers import NotConfigured, get_provider

from .views import portal_required


def _ticket_url(target):
    return reverse('portal:ticket_detail', args=[target.obj.ticket.ticket_number])


def _attachment_target(request, pk):
    target = targets.resolve('tkt', pk)
    org = request.portal_membership.organization
    if target.organization_id != org.pk or not target.can_view(request.user):
        raise Http404('Not found')
    return target


def editor_actions(user, attachments):
    """{attachment pk: 'edit' | 'view'} for the portal ticket page: what the
    Office editor offers on each attachment (missing = download only)."""
    out = {}
    for att in attachments:
        target = targets.TicketAttachmentTarget(att)
        if not policy.portal_may_open(user, target):
            continue
        av = policy.availability(user, target)
        if av.can_edit and policy.portal_may_open(user, target, 'edit'):
            out[att.pk] = 'edit'
        elif av.can_view_in_editor:
            out[att.pk] = 'view'
    return out


@portal_required
@require_POST
def office_open(request, pk):
    target = _attachment_target(request, pk)
    mode = 'edit' if request.POST.get('mode') == 'edit' else 'view'
    if not policy.portal_may_open(request.user, target, mode):
        raise Http404('Not found')
    av = policy.availability(request.user, target)
    if (mode == 'edit' and not av.can_edit) or (mode == 'view' and not av.can_view_in_editor):
        messages.error(request, av.reason or 'The editor is not available for this file.')
        return redirect(_ticket_url(target))
    try:
        session = sessions.open_session(target, request.user, mode=mode, instance=av.instance,
                                        request=request)
    except PermissionDenied:
        raise Http404('Not found')
    except NotConfigured as e:
        messages.error(request, str(e))
        return redirect(_ticket_url(target))
    except storage.StorageError as e:
        messages.error(request, f'This file cannot be opened in the editor: {e.message}')
        return redirect(_ticket_url(target))
    return redirect('portal:office_editor', session_id=session.pk)


def _own_session(request, session_id):
    session = (EditSession.objects.select_related('base_revision', 'user', 'instance')
               .filter(pk=session_id, user=request.user, ticket_attachment__isnull=False).first())
    if session is None:
        raise Http404('Not found')
    return session


@portal_required
@require_GET
def office_editor(request, session_id):
    from office.views import _origin_str, editor_csp
    session = sessions.get_live(session_id, user=request.user)
    target = targets.target_of(session)
    if (target is None or target.kind != 'ticket_attachment'
            or target.organization_id != request.portal_membership.organization_id
            or not policy.portal_may_open(request.user, target, session.mode)
            or not sessions.still_allowed(session)):
        sessions.revoke(session, 'permission lost' if target else 'file deleted')
        raise Http404('Not found')
    instance = session.instance
    page, error = None, ''
    try:
        page = get_provider(session.provider).editor_page_context(session, request)
    except NotConfigured as e:
        error = str(e) or 'The editor connector is not available.'
        EditSession.objects.filter(pk=session.pk).update(
            state='failed', closed_at=timezone.now(), end_reason=error[:255])
    origin = _origin_str(instance.browser_url) if instance else ''
    script_urls = [u for u in (page.script_urls if page else [])
                   if instance and _origin_str(u) == origin and u.startswith(('https://', 'http://'))]
    download_url = target.obj.file.url if target.obj.file else _ticket_url(target)
    office_config = {
        'sessionId': str(session.pk),
        'mode': session.mode,
        'readOnly': session.mode != 'edit',
        'statusUrl': reverse('office:editor_status', args=[session.pk]),
        'renewUrl': reverse('office:editor_renew', args=[session.pk]),
        'closeUrl': reverse('portal:office_close', args=[session.pk]),
        'downloadUrl': download_url,
        'baseRevision': session.base_revision.revision_number if session.base_revision else None,
        'editorOrigin': origin,
        'failed': bool(error),
        'csrfToken': get_token(request),
    }
    response = render(request, 'office/editor.html', {
        'session': session, 'target': target, 'page': page, 'error': error,
        'office_config': office_config,
        'provider_config': page.config if page else {},
        'script_urls': script_urls,
        'back_url': _ticket_url(target),
        'download_url': download_url,
        'organization': target.organization,
        'portal': True,
    })
    response['Cache-Control'] = 'no-store'
    response['Referrer-Policy'] = 'no-referrer'
    if page and instance:
        editor_csp(request, response, instance, page.csp)
    return response


@portal_required
@require_POST
def office_close(request, session_id):
    session = _own_session(request, session_id)
    sessions.close(session, reason='closed by user', pending_final_save=session.mode == 'edit',
                   request=request)
    if request.headers.get('Accept', '').startswith('application/json') or \
            request.POST.get('beacon'):
        return JsonResponse({'ok': True})
    target = targets.target_of(session)
    return redirect(_ticket_url(target) if target else 'portal:ticket_list')
