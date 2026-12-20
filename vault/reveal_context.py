"""Access reason and ticket typed for a reveal (151.7).

A classification policy may require an access reason (Critical always does)
or a ticket of the entry's customer before a secret is shown
(vault.policy.decide() step 11). The web vault asks for them when a reveal
is refused with ``reason_required`` / ``ticket_required`` and sends them
again with the retry, as request headers (``X-Vault-Reason``,
``X-Vault-Ticket``) or POST fields (``access_reason``, ``access_ticket``):
never in the URL, so they stay out of access logs and browser history.

The reason is recorded on the disclosure's audit row truncated and redacted
(audit.vault_fields); the ticket as its id.
"""
from __future__ import annotations

REASON_MAX_LENGTH = 500
TICKET_MAX_LENGTH = 64


def _raw(request, header, field):
    value = request.META.get(header)
    if value is not None:
        # The web vault percent-encodes the header (fetch() headers are Latin-1 only).
        from urllib.parse import unquote
        value = unquote(value)
    elif getattr(request, 'method', '') == 'POST':
        try:
            value = request.POST.get(field)
        except Exception:  # noqa: BLE001 - unreadable body: nothing typed
            value = None
    return (value or '').strip()


def resolve_ticket_id(value, organization_id):
    """The pk of the ticket named by `value` (its number, e.g. PSA-2026-000123,
    or its id) in `organization_id`; None when there is none. Whether the user
    may see it is checked by vault.policy (tickets_view in that customer)."""
    value = (value or '').strip()[:TICKET_MAX_LENGTH]
    if not value or organization_id is None:
        return None
    try:
        from psa.models import Ticket
    except Exception:  # noqa: BLE001 - PSA not installed: no ticket can match
        return None
    pk = (Ticket.objects.filter(ticket_number__iexact=value, organization_id=organization_id)
          .values_list('pk', flat=True).first())
    if pk is None and value.isdigit():
        pk = (Ticket.objects.filter(pk=int(value), organization_id=organization_id)
              .values_list('pk', flat=True).first())
    return pk


def prompt_kwargs(request, credential):
    """``reason`` and ``ticket_id`` for vault.policy.AccessRequest from what the
    user typed for this reveal (empty / None when nothing was sent)."""
    reason = _raw(request, 'HTTP_X_VAULT_REASON', 'access_reason')[:REASON_MAX_LENGTH]
    ticket = _raw(request, 'HTTP_X_VAULT_TICKET', 'access_ticket')
    return {'reason': reason,
            'ticket_id': resolve_ticket_id(ticket, getattr(credential, 'organization_id', None))}
