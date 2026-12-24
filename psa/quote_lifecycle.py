"""Quote expiry, reminders, decline and signed-document acceptance (103.5).

`run(now)` is the `psa_quote_lifecycle` scheduler job:

* a sent quote past its "valid until" date is marked expired (its sign
  links refuse signing from that date anyway);
* a sent quote expiring within Settings -> Billing "Quote expiry reminder"
  days gets one reminder e-mail per recipient it was e-mailed to (or the
  customer's primary contact), through the delivery outbox (kind
  `quote_reminder`): stored in the job's transaction, retried with backoff,
  each with a sign link of its own (psa.QuoteRecipientLink);
* a quote whose multi-party contract document is fully signed, and whose
  content is unchanged, is accepted.

`decline(quote, reason, ...)` is the customer's decline with a reason from
the sign page. Nothing here sends mail directly.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger('psa')
REMINDER_KIND = 'quote_reminder'


class DeclineError(ValueError):
    pass


def _audit(quote, description, extra=None, user=None):
    from audit.models import AuditLog
    AuditLog.log(user=user if getattr(user, 'pk', None) else None, action='update',
                 organization=quote.organization, object_type='psa.Quote', object_id=quote.pk,
                 object_repr=quote.quote_number, description=description[:500], extra_data=extra or {})


def expire_due(today) -> int:
    from .models import Quote
    n = 0
    for q in Quote.objects.filter(status='sent', valid_until__lt=today).select_related('organization'):
        if Quote.objects.filter(pk=q.pk, status='sent').update(status='expired'):
            _audit(q, f'Quote {q.quote_number} expired (valid until {q.valid_until})', {'event': 'expired'})
            n += 1
    return n


def reminder_days() -> int:
    from core.models import SystemSetting
    return int(getattr(SystemSetting.get_settings(), 'quote_expiry_reminder_days', 0) or 0)


def reminder_recipients(quote) -> list:
    emails = sorted(set(quote.recipient_links.filter(revoked_at__isnull=True).values_list('email', flat=True)))
    if not emails and getattr(quote.client_org, 'primary_contact_email', ''):
        emails = [quote.client_org.primary_contact_email]
    return emails


def queue_reminders(today) -> int:
    from core import delivery_outbox

    from .models import Quote
    days = reminder_days()
    if days <= 0:
        return 0
    n = 0
    due = Quote.objects.filter(status='sent', expiry_reminder_sent_at__isnull=True, valid_until__gte=today,
                               valid_until__lte=today + timedelta(days=days)).select_related('client_org',
                                                                                              'organization')
    for q in due:
        with transaction.atomic():
            if not Quote.objects.filter(pk=q.pk, expiry_reminder_sent_at__isnull=True).update(
                    expiry_reminder_sent_at=timezone.now()):
                continue
            emails = reminder_recipients(q)
            delivery_outbox.enqueue_many(REMINDER_KIND, [{'quote_id': q.pk, 'email': e} for e in emails])
            _audit(q, f'Expiry reminder for quote {q.quote_number} queued for {len(emails)} recipient(s)',
                   {'event': 'expiry_reminder', 'recipients': len(emails)})
            n += len(emails)
    return n


def accept_signed_documents() -> int:
    from .models import Quote
    n = 0
    for q in Quote.objects.filter(status='sent', signing_document__status='signed'):
        if not q.esign_status()['satisfied'] or q.has_open_approvals:
            continue
        try:
            q.mark_accepted(user=None, create_ticket=False)
        except ValueError:
            logger.warning('quote %s: signed document but not accepted', q.pk, exc_info=True)
            continue
        _audit(q, f'Quote {q.quote_number} accepted: every party signed {q.signing_document.reference}',
               {'event': 'accepted_by_document'})
        n += 1
    return n


def run(now=None) -> dict:
    now = now or timezone.now()
    today = timezone.localdate(now)
    return {'expired': expire_due(today), 'reminders': queue_reminders(today),
            'accepted': accept_signed_documents()}


def deliver_reminder_row(row):
    """`core.delivery_outbox` handler for kind `quote_reminder`."""
    from django.conf import settings as django_settings
    from django.core.mail import EmailMessage

    from core.delivery_outbox import Cancel, Retry
    from core.portal_surface import portal_absolute_url

    from .models import Quote, QuoteRecipientLink
    payload = row.payload or {}
    quote = Quote.objects.select_related('organization').filter(pk=payload.get('quote_id')).first()
    if quote is None or quote.status != 'sent' or not payload.get('email'):
        raise Cancel('The quote is no longer waiting for the customer.')
    link, raw = QuoteRecipientLink.issue(quote, payload['email'])
    url = portal_absolute_url(f'/portal/quote/{raw}/sign/', None)
    body = (f'Hello,\n\nQuote {quote.quote_number} ("{quote.title}") from {quote.organization.name} expires on '
            f'{quote.valid_until:%Y-%m-%d}.\n\nTo review, choose options and sign: {url}\n\n'
            f'Thank you,\n{quote.organization.name}')
    try:
        sent = EmailMessage(subject=f'Reminder: quote {quote.quote_number} expires {quote.valid_until:%Y-%m-%d}',
                            body=body, from_email=django_settings.DEFAULT_FROM_EMAIL,
                            to=[payload['email']]).send(fail_silently=False)
    except Exception as exc:
        QuoteRecipientLink.objects.filter(pk=link.pk).update(revoked_at=timezone.now())
        raise Retry(f'Sending failed ({type(exc).__name__}).') from exc
    if not sent:
        QuoteRecipientLink.objects.filter(pk=link.pk).update(revoked_at=timezone.now())
        raise Retry('The mail server accepted no recipient.')


@transaction.atomic
def decline(quote, *, reason, name='', email='', ip=None, recipient_link=None):
    """The customer declines the quote with a reason (sign page)."""
    from .models import Quote
    reason = (reason or '').strip()
    if not reason:
        raise DeclineError('Please tell us why you are declining.')
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    if quote.status != 'sent':
        raise DeclineError('This quote is no longer open.')
    quote.status = 'rejected'
    quote.rejected_at = timezone.now()
    quote.rejection_reason = reason[:4000]
    quote.save(update_fields=['status', 'rejected_at', 'rejection_reason', 'updated_at'])
    _audit(quote, f'Quote {quote.quote_number} declined by the customer'
           + (f' ({name} <{email}>)' if name or email else ''),
           {'event': 'declined', 'reason': reason[:500], 'ip': ip or '',
            'link_sent_to': recipient_link.email if recipient_link else ''})
    return quote
