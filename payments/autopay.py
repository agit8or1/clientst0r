"""
Autopay: charge the customer-authorized default method when an invoice is due.

Clientst0r decides what is due (invoice due date, less the connection's lead
days); the gateway only collects. One due cycle = one invoice due date. Per
cycle there are at most `autopay_max_attempts` attempts, numbered 1..N, and
(invoice, cycle, number) is unique, so running the command twice (or two
schedulers at once) cannot create a second attempt. Each attempt's
idempotency key is derived from the same triple and sent to the provider, so
even a crash between the provider call and our save cannot double-charge.

Retries: a failed attempt gets `next_retry_at` from the connection's retry
days; after the last attempt the cycle stops and staff are e-mailed once.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from . import services
from .models import GatewaySettings, PaymentAttempt, StoredPaymentMethod

logger = logging.getLogger('payments.autopay')

DUE_STATUSES = ('sent', 'partial', 'overdue')


def cycle_for(invoice):
    return (invoice.due_date or invoice.invoice_date).isoformat()


def candidate_invoices(connection, gs: GatewaySettings, today=None):
    from psa.models import Invoice
    today = today or timezone.localdate()
    horizon = today + timedelta(days=gs.autopay_lead_days)
    clients = (StoredPaymentMethod.objects.filter(connection=connection, is_default=True, authorized_for_autopay=True,
                                                  status='active')
               .values_list('client_org_id', flat=True))
    qs = (Invoice.objects.filter(status__in=DUE_STATUSES, is_credit_memo=False, client_org_id__in=list(clients))
          .filter(Q(due_date__lte=horizon) | Q(due_date__isnull=True, invoice_date__lte=horizon))
          .select_related('organization', 'client_org'))
    for inv in qs:
        if services.connection_for_invoice(inv) == connection:
            yield inv


def next_attempt_number(invoice, cycle, gs):
    """The number of the attempt to make now, or None (in flight, settled,
    waiting for the retry date, or out of attempts)."""
    attempts = list(PaymentAttempt.objects.filter(invoice=invoice, kind='autopay', autopay_cycle=cycle)
                    .order_by('attempt_number'))
    if not attempts:
        return 1
    if any(a.status in PaymentAttempt.OPEN_STATUSES or a.status == 'succeeded' for a in attempts):
        return None
    last = attempts[-1]
    if last.attempt_number >= gs.autopay_max_attempts:
        return None
    if last.next_retry_at and last.next_retry_at > timezone.now():
        return None
    return last.attempt_number + 1


def charge(attempt):
    """Make the provider call for a created autopay attempt."""
    provider = services.provider_for(attempt.connection)
    method = attempt.payment_method
    if attempt.provider == 'stripe':
        from integrations.providers.payment.stripe import StripeError
        customer = method.gateway_customer or services.gateway_customer(attempt.connection, attempt.client_org)
        try:
            pi = provider.charge_off_session(
                customer_id=customer.provider_customer_id, payment_method_id=method.provider_method_id,
                amount=attempt.amount, currency=attempt.currency,
                description=f'Invoice {attempt.invoice.invoice_number}',
                metadata=services._invoice_metadata(attempt), idempotency_key=attempt.idempotency_key)
        except StripeError as exc:
            if outcome_unknown(exc):
                return _keep_for_resend(attempt, exc)
            pi = (exc.body.get('error') or {}).get('payment_intent')
            if pi:
                PaymentAttempt.objects.filter(pk=attempt.pk).update(provider_object_id=pi.get('id', ''))
            return services.record_failure(attempt, code=exc.code or 'card_error', message=str(exc),
                                           provider_status=(pi or {}).get('status', ''))
        except Exception as exc:  # noqa: BLE001 - no answer: the next run re-sends with the same key
            return _keep_for_resend(attempt, exc)
        PaymentAttempt.objects.filter(pk=attempt.pk).update(provider_object_id=pi.get('id', ''))
        if pi.get('status') == 'requires_action':
            return services.record_failure(attempt, code='authentication_required',
                                           message='The bank asked the customer to authenticate this payment.',
                                           provider_status='requires_action')
        return services.stripe_sync_payment_intent(attempt.connection, pi, attempt)
    return services._gc_create_payment(attempt, on_unknown=_keep_for_resend)


# A provider keeps an idempotency key's answer for at least 24 hours (Stripe:
# 24 h; GoCardless: longer). Within this window an attempt whose outcome is
# unknown is sent again with the same key, which can only return the first
# answer; after it, it is left for staff to check in the provider (153.81).
RESEND_WINDOW = timedelta(hours=23)
OUTCOME_UNKNOWN = 'outcome_unknown'


def outcome_unknown(exc) -> bool:
    """No HTTP answer, or a provider-side 5xx: the charge may or may not
    have been made."""
    status = getattr(exc, 'status', None)
    return status is None or status >= 500


def _keep_for_resend(attempt, exc):
    """Leave the attempt 'created' (so no new attempt with a new key can be
    made for the cycle) and note why; the next run re-sends it with the same
    idempotency key. Recording it as failed scheduled attempt n+1 with a new
    key, which charged twice when the first request had in fact gone through."""
    PaymentAttempt.objects.filter(pk=attempt.pk, status='created').update(
        failure_code=OUTCOME_UNKNOWN, failure_message=str(exc)[:2000])
    logger.warning('autopay attempt %s: no answer from the provider (%s); will re-send with the same key',
                   attempt.pk, type(exc).__name__)
    return PaymentAttempt.objects.get(pk=attempt.pk)


def _resend_unresolved(inv, cycle, now, dry_run):
    """An attempt of this cycle still 'created' (no answer, or the process
    stopped before the provider call): send it again with its own key inside
    the window. Returns (handled, status)."""
    pending = (PaymentAttempt.objects.filter(invoice=inv, kind='autopay', autopay_cycle=cycle, status='created')
               .order_by('attempt_number').first())
    if pending is None:
        return False, None
    if dry_run or pending.created_at < now - RESEND_WINDOW:
        if not dry_run:
            logger.warning('autopay attempt %s has had no answer for over %s; check it in the provider before '
                           'charging this invoice again', pending.pk, RESEND_WINDOW)
        return True, 'skipped'
    result = charge(pending)
    result = PaymentAttempt.objects.get(pk=pending.pk) if result is None else result
    return True, getattr(result, 'status', 'failed')


def run(*, now=None, dry_run=False, stdout=None):
    """Create and charge due autopay attempts. Returns a summary dict."""
    from integrations.models import PaymentConnection
    summary = {'created': 0, 'skipped': 0, 'succeeded': 0, 'processing': 0, 'failed': 0}
    conns = PaymentConnection.objects.filter(is_active=True, sync_enabled=True,
                                             provider_type__in=services.GATEWAY_TYPES,
                                             gateway_settings__autopay_enabled=True)
    for conn in conns:
        gs = conn.gateway_settings
        for inv in candidate_invoices(conn, gs):
            amount = services.amount_due(inv)
            if amount <= 0:
                summary['skipped'] += 1
                continue
            method = services.default_method(conn, inv.client_org)
            if method is None or not method.authorized_for_autopay or method.status != 'active':
                summary['skipped'] += 1
                continue
            cycle = cycle_for(inv)
            handled, status = _resend_unresolved(inv, cycle, now or timezone.now(), dry_run)
            if handled:
                status = 'skipped' if status == 'created' else status
                summary[status if status in summary else 'failed'] += 1
                continue
            n = next_attempt_number(inv, cycle, gs)
            if n is None:
                summary['skipped'] += 1
                continue
            if dry_run:
                summary['created'] += 1
                continue
            try:
                with transaction.atomic():
                    attempt = PaymentAttempt.objects.create(
                        invoice=inv, client_org=inv.client_org, connection=conn, provider=conn.provider_type,
                        kind='autopay', payment_method=method, amount=amount, currency=inv.currency or 'USD',
                        idempotency_key=f'autopay-{inv.pk}-{cycle}-{n}', autopay_cycle=cycle, attempt_number=n)
            except IntegrityError:
                summary['skipped'] += 1  # another run made it
                continue
            summary['created'] += 1
            services.audit(None, 'create', inv.client_org, attempt,
                           f'Autopay attempt {n} for invoice {inv.invoice_number}', amount=amount)
            result = charge(attempt)
            result = PaymentAttempt.objects.get(pk=attempt.pk) if result is None else result
            status = getattr(result, 'status', 'failed')
            summary[status if status in summary else 'failed'] += 1
    return summary
