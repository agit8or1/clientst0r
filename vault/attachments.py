"""Files attached to vault entries (151.9, INVENTORY G-20).

A file on a vault entry is disclosed like the entry's secret: every download
(``/files/<pk>/`` and ``/media/<org>/password/<id>/...``) is decided by
vault.policy.decide(action='reveal_attachment') on the web channel — reach
(reveal permission in the entry's own customer, personal entries for their
owner), lockdown, classification, suspension, checkout, the approval
requirement (an approval for ``reveal_attachment`` or "any reveal"), access
rules, MFA, step-up, hardware key and reason / ticket — and a durable audit
row naming the file is written before the file is opened (vault.disclosure
.disclose: no audit row, no file). Single-use approvals are spent by the
download, as by a reveal. Responses are never cached.

core.media_views keeps its coarse rule (files_view + vault_view + reveal
reach, no lockdown) in front of this, so nothing that was refused before is
allowed now.
"""
from __future__ import annotations

import logging

from django.http import Http404, HttpResponse

logger = logging.getLogger('vault')


def is_vault_attachment(att) -> bool:
    return getattr(att, 'entity_type', None) == 'password'


def _refusal(request, decision, entry):
    from django.shortcuts import render
    return render(request, 'vault/access_denied.html', {
        'password': entry,
        'reason': decision.reason,
        'refusal_code': decision.code,
        'access_ip': decision.context.get('ip'),
        'access_country': decision.context.get('country'),
        'matched_rule_id': decision.context.get('matched_rule_id'),
    }, status=decision.status)


def _refused_download(request, access, decision, entry):
    """Audit a refused download; reach refusals look like a missing file (Http404), as before."""
    from .disclosure import no_store
    from .policy import CODE_PERMISSION_DENIED, CODE_REVEAL_DENIED, audit_denial
    audit_denial(access, decision)
    if decision.status == 403 and decision.code in (CODE_PERMISSION_DENIED, CODE_REVEAL_DENIED) \
            and 'rule_reason' not in decision.context:
        raise Http404('File not found')  # reach refusals look like a missing file, as before
    return no_store(_refusal(request, decision, entry))


def _denied_in_transaction(request, access, denial, entry):
    """Response for a RevealDenied raised by decide() inside the disclosure transaction."""
    from .disclosure import no_store
    from .policy import audit_denial
    if denial.decision is not None:
        audit_denial(access, denial.decision)
        return no_store(_refusal(request, denial.decision, entry))
    return no_store(HttpResponse(denial.detail, status=denial.status, content_type='text/plain'))


# Downloads per user and hour, on their own counter; only attempts the policy allows count.
ATTACHMENT_RATE = '60/h'


def serve(request, att, stored_name, download_name=None):
    """The response for downloading vault attachment `att` (decided, audited,
    no-store). Raises Http404 where the file or the entry is not reachable."""
    from core.media_views import resolve_under_media_root, stream_file
    from audit.guard import audit_or_report
    from .disclosure import (ApprovalAlreadyUsedError, DisclosureAuditError, DisclosureReadError, disclose,
                             disclosure_rate_limited, no_store, rate_limited_page)
    from .models import Password
    from .permissions import RevealDenied
    from .policy import AccessRequest, decide
    from .reveal_context import prompt_kwargs

    entry = Password.objects.filter(pk=att.entity_id, organization_id=att.organization_id).first()
    if entry is None:
        raise Http404('File not found')
    access = AccessRequest(user=request.user, request=request, channel='web', action='reveal_attachment',
                           credential=entry, **prompt_kwargs(request, entry))
    decision = decide(access)
    if not decision.allowed:
        return _refused_download(request, access, decision, entry)
    full = resolve_under_media_root(stored_name)
    name = (download_name or att.original_filename or '')[:255]
    if disclosure_rate_limited(request, 'vault.attachment', ATTACHMENT_RATE):
        audit_or_report('vault_attachment_rate_limited', request=request, organization=entry.organization,
                        user=request.user, action='download_rate_limited', object_type='password',
                        object_id=entry.pk, object_repr=entry.title[:200], success=False,
                        description=f"Attachment '{name}' of '{entry.title}' not downloaded: rate limit exceeded",
                        extra_data={'attachment_id': att.pk, 'rate': ATTACHMENT_RATE})
        return rate_limited_page(f'You can download at most {ATTACHMENT_RATE.split("/")[0]} vault files per hour. '
                                 'Nothing was downloaded and no approval was used. Try again later.')
    try:
        response = disclose(
            request, entry, action='download', channel='web', field='attachment', object_type='password',
            description=f"Attachment '{name}' of '{entry.title}' downloaded",
            extra={'attachment_id': att.pk, 'file_name': name, 'file_size': att.file_size},
            reveal=lambda: stream_file(request, full, stored_name, download_name),
            access=access)
    except RevealDenied as denial:  # decide() refused inside the transaction
        return _denied_in_transaction(request, access, denial, entry)
    except ApprovalAlreadyUsedError as exc:
        return no_store(HttpResponse(str(exc), status=exc.status, content_type='text/plain'))
    except DisclosureAuditError as exc:
        return no_store(HttpResponse(str(exc), status=exc.status, content_type='text/plain'))
    except DisclosureReadError:
        logger.error('Vault attachment %s could not be opened after its download was recorded', att.pk)
        raise Http404('File not found') from None
    return no_store(response)
