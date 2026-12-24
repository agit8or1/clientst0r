"""
Warranty-expiring tickets with one dedupe key per asset and expiry date
(Objective 3; WARRANTY_EXPIRING, roadmap 63.16).

Two sources can report the same warranty:

  * locally, from the Asset's own warranty fields (`open_local`, run by
    `manage.py rmm_warranty_tickets`), and
  * a Rem0te WARRANTY_EXPIRING alert, once revision 4 is agreed and active
    (integrations.rem0te.alerts via `claim_for_alert`).

Whichever comes first holds `warranty:<asset>:<expiry date>`
(psa_ai.MonitorTicketKey, unique) and opens the ticket; the other joins it
and opens nothing. Tickets are staff-only and never closed or answered here.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

WINDOW_DAYS = 30


def key_for(asset_pk, expires_on) -> str:
    from integrations.rem0te.monitor_kinds import warranty_key
    return warranty_key(asset_pk, expires_on)


def _claim(organization_id, key, source):
    """(row, created). Created rows have no ticket yet."""
    from psa_ai.models import MonitorTicketKey
    try:
        with transaction.atomic():
            return MonitorTicketKey.objects.create(key=key, organization_id=organization_id, source=source), True
    except IntegrityError:
        return MonitorTicketKey.objects.filter(key=key).select_related('ticket').first(), False


def _ticket(asset, lines, subject):
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    queue = Queue.objects.filter(is_active=True).first() or Queue.objects.first()
    status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
    if queue is None or status is None:
        return None
    return Ticket.objects.create(
        organization_id=asset.organization_id, subject=subject[:300], description='\n'.join(lines),
        queue=queue, priority=TicketPriority.objects.filter(code='P4').first() or TicketPriority.objects.first(),
        status=status, ticket_type=TicketType.objects.first(), source='rmm', visibility='staff',
        client_can_view=False, related_asset=asset)


def open_local(asset, today=None):
    """The warranty ticket for `asset` from its own fields, unless one exists
    for the same expiry (from either source). Returns the new ticket or None."""
    today = today or timezone.localdate()
    if asset.warranty_expiry is None:
        return None
    row, created = _claim(asset.organization_id, key_for(asset.pk, asset.warranty_expiry.isoformat()), 'local')
    if not created:
        return None
    days = (asset.warranty_expiry - today).days
    lines = ['Opened automatically: the hardware warranty is expiring.', '',
             f'Asset: {asset.name}', f'Warranty expires: {asset.warranty_expiry.isoformat()} ({days} days)',
             f'Warranty status: {asset.warranty_status or "—"}',
             'Source: the asset\'s warranty fields in Clientst0r.']
    ticket = _ticket(asset, lines, f'Warranty expiring: {asset.name}')
    if ticket is None:
        row.delete()  # PSA not set up: try again next run
        return None
    type(row).objects.filter(pk=row.pk).update(ticket=ticket)
    return ticket


def open_local_all(days=WINDOW_DAYS, today=None, limit=500) -> int:
    from assets.models import Asset
    today = today or timezone.localdate()
    n = 0
    for asset in (Asset.objects.filter(warranty_expiry__isnull=False, warranty_expiry__gte=today,
                                       warranty_expiry__lte=today + timedelta(days=days))
                  .order_by('warranty_expiry', 'pk')[:limit]):
        if open_local(asset, today) is not None:
            n += 1
    return n


def expiry_of(alert, asset) -> str:
    detail = alert.get('detail') if isinstance(alert.get('detail'), dict) else {}
    if detail.get('expires_on'):
        return str(detail['expires_on'])[:10]
    return asset.warranty_expiry.isoformat() if asset.warranty_expiry else ''


def claim_for_alert(organization_id, asset, alert):
    """For a Rem0te WARRANTY_EXPIRING raise: (key row, existing ticket or None,
    created). A key already held means the warranty already has (or is
    getting) its ticket: the alert joins it."""
    if asset is None:
        return None, None, False
    expires = expiry_of(alert, asset)
    if not expires:
        return None, None, False
    row, created = _claim(organization_id, key_for(asset.pk, expires), 'rem0te')
    return row, (None if created or row is None else row.ticket), created


def bind(row, ticket):
    if row is not None and ticket is not None and row.ticket_id is None:
        type(row).objects.filter(pk=row.pk, ticket__isnull=True).update(ticket=ticket)
