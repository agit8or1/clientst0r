"""Phase 71.4-71.10: the durable accounting outbox and its worker.

Everything the system has to tell QuickBooks Online / Xero after the first
invoice push goes through an `AccountingSyncJob`:

* invoice amendments and voids (71.4),
* credit memos, applied / allocated to the invoice they credit (71.4),
* payments and refunds settled by the payment gateways (71.6, the consumer of
  `payments.accounting.pending_posts()`),
* refreshes asked for by a provider webhook (71.7).

Rules (71.8 / 71.10):

1. A job is committed before the provider is called. A worker that dies
   leaves a `running` row that is picked up again after STALE_RUNNING_AFTER.
2. `event_key` is the stable internal billing-event id and is unique, so the
   same event cannot be queued twice; a refused duplicate is counted.
3. `request_id` is sent as QBO `requestid` / Xero `Idempotency-Key` and kept
   across retries: a retried write whose outcome was unknown is replayed by
   the provider, not applied twice. Credit memos are also searched for by
   their push key before a retry creates anything.
4. Transient failures (5xx, 429, network, unknown outcome) retry with
   exponential backoff up to `max_attempts`; definite refusals (4xx, missing
   mapping or configuration) stop at once as "needs review". Nothing is
   retried forever, and nothing runs on a page render: the scheduler task
   `accounting_queue` (every 5 minutes) and the explicit buttons on the queue
   page are the only callers.
"""
from __future__ import annotations

import hashlib
import logging
import random
import secrets
import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Sum
from django.utils import timezone

from integrations.providers.accounting import get_accounting_provider

logger = logging.getLogger('integrations.accounting.queue')

# Seconds before attempt n+1 (n = attempts so far, 1-based); jitter added.
BACKOFF_SECONDS = (60, 300, 900, 3600, 3 * 3600, 6 * 3600)
STALE_RUNNING_AFTER = timedelta(minutes=15)


def _job_model():
    from integrations.models import AccountingSyncJob
    return AccountingSyncJob


def backoff_for(attempts: int) -> timedelta:
    idx = max(0, min(attempts - 1, len(BACKOFF_SECONDS) - 1))
    base = BACKOFF_SECONDS[idx]
    return timedelta(seconds=base * (1 + random.random() * 0.1))


# ---------------------------------------------------------------------------
# Which connection an invoice belongs to
# ---------------------------------------------------------------------------

def connection_for_invoice(invoice):
    """The connection this invoice's provider copy lives on: the one its push
    succeeded through, else its pinned connection, else the organization's
    sync-enabled connection for the same provider. None when it was never
    pushed anywhere we can identify."""
    from integrations.models import InvoicePushAttempt
    from integrations.ownership import accounting_connection_for
    att = (InvoicePushAttempt.objects
           .filter(invoice=invoice, state=InvoicePushAttempt.STATE_SUCCEEDED, connection__isnull=False)
           .select_related('connection').order_by('-completed_at', '-pk').first())
    if att is not None:
        return att.connection
    job = (_job_model().objects.filter(invoice=invoice, state='succeeded',
                                        kind__in=('push_invoice', 'push_credit_memo'))
           .select_related('connection').order_by('-completed_at', '-pk').first())
    if job is not None:
        return job.connection
    if invoice.target_connection_id:
        return invoice.target_connection
    conn = accounting_connection_for(invoice.organization, platform_fallback=True)
    if conn is not None and (not invoice.accounting_provider
                             or conn.provider_type == invoice.accounting_provider):
        return conn
    return None


def _usable(conn):
    return conn is not None and conn.is_active and conn.sync_enabled


# ---------------------------------------------------------------------------
# Enqueue
# ---------------------------------------------------------------------------

def enqueue(kind, connection, *, event_key, invoice=None, payment=None, source=None,
            user=None, payload=None):
    """Queue one billing event. Returns (job, created). The same `event_key`
    twice returns the existing job and counts a refused duplicate."""
    from psa.billing.imported import refuse_if_imported
    refuse_if_imported(invoice, 'pushed to accounting')  # roadmap 95.8
    Job = _job_model()
    src_type, src_id = '', ''
    if source is not None:
        src_type = f'{source._meta.app_label}.{source.__class__.__name__}'
        src_id = str(source.pk)
    try:
        with transaction.atomic():
            job = Job.objects.create(
                organization=connection.organization, connection=connection, kind=kind,
                event_key=event_key[:160], request_id=uuid.uuid4().hex,
                invoice=invoice, payment=payment, source_type=src_type, source_id=src_id,
                payload=payload or {},
                created_by=user if getattr(user, 'pk', None) else None,
            )
        return job, True
    except IntegrityError:
        job = Job.objects.filter(event_key=event_key[:160]).first()
        if job is None:
            raise
        Job.objects.filter(pk=job.pk).update(duplicate_hits=F('duplicate_hits') + 1)
        job.refresh_from_db()
        logger.info('duplicate billing event %s refused (job %s)', event_key, job.pk)
        return job, False


def _content_hash(invoice):
    parts = [str(invoice.total), str(invoice.tax_amount), str(invoice.invoice_date),
             str(invoice.due_date)]
    for li in invoice.line_items.all().order_by('pk'):
        parts.append(f'{li.pk}|{li.description}|{li.quantity}|{li.unit_price}|'
                     f'{li.is_taxable}|{getattr(li, "gl_account_code", "")}')
    return hashlib.sha256('\n'.join(parts).encode('utf-8')).hexdigest()[:16]


def on_invoice_changed(invoice, *, user=None):
    """Called after a pushed invoice is saved: queue a void when it was
    voided, otherwise an update carrying its current lines. Returns the job,
    or None when there is nothing to sync (never pushed, credit memo not yet
    pushed, no usable connection)."""
    if not invoice.accounting_external_id:
        return None
    conn = connection_for_invoice(invoice)
    if not _usable(conn):
        return None
    Job = _job_model()
    if invoice.status == 'void':
        # A void supersedes any update still waiting.
        Job.objects.filter(invoice=invoice, kind=Job.KIND_UPDATE_INVOICE,
                           state__in=(Job.STATE_QUEUED, Job.STATE_RETRY)).update(
            state=Job.STATE_CANCELLED, resolution_note='superseded by void',
            completed_at=timezone.now())
        job, _ = enqueue(Job.KIND_VOID_INVOICE, conn, invoice=invoice, user=user,
                         event_key=f'void:{invoice.pk}:{conn.pk}')
        return job
    if invoice.is_credit_memo:
        return None  # provider credit memos are not amended; issue another memo
    open_update = Job.objects.filter(invoice=invoice, kind=Job.KIND_UPDATE_INVOICE,
                                     state__in=(Job.STATE_QUEUED, Job.STATE_RETRY)).first()
    if open_update is not None:
        # It reads the invoice when it runs, so it will send these lines too.
        Job.objects.filter(pk=open_update.pk).update(duplicate_hits=F('duplicate_hits') + 1)
        return open_update
    key = f'update:{invoice.pk}:{conn.pk}:{_content_hash(invoice)}'
    if Job.objects.filter(event_key=key).exists():
        return None  # these exact lines were already sent (a notes-only edit)
    job, _ = enqueue(Job.KIND_UPDATE_INVOICE, conn, invoice=invoice, user=user, event_key=key)
    return job


def on_credit_memo_issued(memo, *, user=None):
    """Queue the provider credit memo when the invoice it credits is in the
    accounting system. Returns the job or None."""
    source = memo.credits_invoice
    if source is None or not source.accounting_external_id or memo.accounting_external_id:
        return None
    conn = connection_for_invoice(source)
    if not _usable(conn):
        return None
    return enqueue_credit_memo(memo, conn, user=user)


def enqueue_credit_memo(memo, conn, *, user=None):
    Job = _job_model()
    job, _ = enqueue(Job.KIND_PUSH_CREDIT_MEMO, conn, invoice=memo, user=user,
                     event_key=f'credit_memo:{memo.pk}:{conn.pk}',
                     payload={'key': f'CS-CM-{memo.pk}-{secrets.token_hex(4)}'})
    return job


def enqueue_invoice_push(invoice, conn, *, user=None):
    """A push to be retried by the worker (the recurring generator uses this
    when its direct push did not complete). push_invoice_safely reconciles
    before creating, so the retry cannot duplicate."""
    Job = _job_model()
    job, _ = enqueue(Job.KIND_PUSH_INVOICE, conn, invoice=invoice, user=user,
                     event_key=f'push:{invoice.pk}:{conn.pk}')
    return job


def enqueue_vendor_bill_push(bill, conn, *, user=None):
    """73.7: queue the push of an approved vendor bill. One job per bill and
    connection (the event key), so a second click or a replay returns the
    existing job; the push key in the payload lets a retry find a bill an
    earlier attempt created before it creates anything."""
    Job = _job_model()
    job, _ = enqueue(Job.KIND_PUSH_VENDOR_BILL, conn, user=user, source=bill,
                     event_key=f'vendor_bill:{bill.pk}:{conn.pk}',
                     payload={'key': f'CS-VB-{bill.pk}-{secrets.token_hex(4)}'})
    return job


def enqueue_pending_payment_posts():
    """71.6 — the consumer of payments.accounting.pending_posts().

    A gateway payment, refund or lost dispute waits (status stays pending)
    until its invoice is in the accounting system; then one job per local
    payment row is queued. A row that came *from* the provider (it already has
    a provider payment id) is marked posted without posting it back.
    Returns the number of jobs queued.
    """
    from payments.accounting import mark_posted, pending_posts
    Job = _job_model()
    queued = 0
    for _kind, record, payment in pending_posts():
        invoice = payment.invoice
        if payment.accounting_external_id:
            mark_posted(record)
            continue
        if not invoice.accounting_external_id:
            continue
        conn = connection_for_invoice(invoice)
        if not _usable(conn):
            continue
        kind = Job.KIND_POST_PAYMENT if payment.amount > 0 else Job.KIND_POST_REFUND
        key = f'{kind}:{payment.pk}:{conn.pk}'
        if Job.objects.filter(event_key=key).exists():
            continue
        _job, created = enqueue(kind, conn, event_key=key, invoice=invoice, payment=payment,
                                source=record,
                                payload={'key': f'CS-PAY-{payment.pk}-{secrets.token_hex(4)}'})
        queued += int(created)
    return queued


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------

def release_stale(now=None):
    """Running jobs whose worker vanished go back to retry. Every handler is
    safe to repeat (request ids, reconcile-before-create)."""
    Job = _job_model()
    now = now or timezone.now()
    return Job.objects.filter(state=Job.STATE_RUNNING,
                              locked_at__lt=now - STALE_RUNNING_AFTER).update(
        state=Job.STATE_RETRY, next_attempt_at=now,
        last_error='worker stopped before finishing; retrying')


def process_due(*, connection=None, limit=50, now=None):
    """Run due jobs. Returns {'run': n, 'succeeded': n, 'retry': n, 'dead': n}."""
    Job = _job_model()
    now = now or timezone.now()
    release_stale(now)
    qs = Job.objects.filter(state__in=(Job.STATE_QUEUED, Job.STATE_RETRY),
                            next_attempt_at__lte=now,
                            connection__is_active=True, connection__sync_enabled=True)
    if connection is not None:
        qs = qs.filter(connection=connection)
    counts = {'run': 0, Job.STATE_SUCCEEDED: 0, Job.STATE_RETRY: 0, Job.STATE_DEAD: 0}
    for job_id in list(qs.order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:limit]):
        job = run_job(job_id, now=now)
        if job is None:
            continue
        counts['run'] += 1
        counts[job.state] = counts.get(job.state, 0) + 1
    return counts


def run_job(job_or_id, *, force=False, now=None):
    """Claim and run one job. `force` runs a waiting retry before its time
    (the "Retry now" button). Returns the job, or None if another worker
    holds it or it is not runnable."""
    Job = _job_model()
    pk = getattr(job_or_id, 'pk', job_or_id)
    now = now or timezone.now()
    runnable = Q(state__in=(Job.STATE_QUEUED, Job.STATE_RETRY))
    if not force:
        runnable &= Q(next_attempt_at__lte=now)
    claimed = Job.objects.filter(runnable, pk=pk).update(
        state=Job.STATE_RUNNING, locked_at=now, attempts=F('attempts') + 1)
    if claimed != 1:
        return None
    job = Job.objects.select_related('connection', 'invoice', 'payment').get(pk=pk)
    try:
        outcome = _dispatch(job)
    except Exception as exc:  # a bug, or an unexpected provider shape
        logger.exception('accounting job %s raised', job.pk)
        outcome = {'success': False, 'error': f'{type(exc).__name__}: {exc}', 'retry': True}
    _finish(job, outcome)
    return job


def _finish(job, outcome):
    Job = _job_model()
    now = timezone.now()
    job.locked_at = None
    job.last_http_status = outcome.get('http_status')
    if outcome.get('payload') is not None:
        job.payload = outcome['payload']
    if outcome.get('external_id'):
        job.external_id = str(outcome['external_id'])[:120]
    if outcome.get('success'):
        job.state = Job.STATE_SUCCEEDED
        job.last_error = ''
        job.resolution_note = (outcome.get('note') or '')[:500]
        job.completed_at = now
        _after_success(job)
    elif outcome.get('cancel'):
        job.state = Job.STATE_CANCELLED
        job.resolution_note = (outcome.get('error') or '')[:500]
        job.completed_at = now
    elif outcome.get('retry') and job.attempts < job.max_attempts:
        job.state = Job.STATE_RETRY
        job.last_error = str(outcome.get('error') or '')[:4000]
        job.next_attempt_at = now + backoff_for(job.attempts)
    else:
        job.state = Job.STATE_DEAD
        err = str(outcome.get('error') or 'failed')
        if outcome.get('retry'):
            err = f'gave up after {job.attempts} attempts: {err}'
        job.last_error = err[:4000]
        job.completed_at = now
        _after_dead(job)
    job.save()


def classify(result):
    """Provider result -> queue outcome (adds 'retry' for transient failures)."""
    result = dict(result or {})
    if result.get('success'):
        return result
    if result.get('preflight'):
        result['retry'] = False
        return result
    status = result.get('http_status')
    if result.get('ambiguous'):
        result['retry'] = True
    elif status is None:
        result['retry'] = True          # network / token refresh: transient
    else:
        result['retry'] = status in (408, 409, 429) or status >= 500
    return result


def _source_record(job):
    if not job.source_type or not job.source_id:
        return None
    from django.apps import apps
    try:
        app_label, model = job.source_type.split('.', 1)
        return apps.get_model(app_label, model).objects.filter(pk=job.source_id).first()
    except (LookupError, ValueError):
        return None


def _after_success(job):
    Job = _job_model()
    if job.kind in (Job.KIND_POST_PAYMENT, Job.KIND_POST_REFUND):
        from payments.accounting import mark_posted
        record = _source_record(job)
        if record is not None:
            mark_posted(record)


def _after_dead(job):
    Job = _job_model()
    if job.kind in (Job.KIND_POST_PAYMENT, Job.KIND_POST_REFUND):
        from payments.accounting import mark_failed
        record = _source_record(job)
        if record is not None:
            mark_failed(record, job.last_error)
    if job.kind == Job.KIND_PUSH_VENDOR_BILL:
        _vendor_bill_dead(job)
    if job.invoice_id and job.kind in (Job.KIND_UPDATE_INVOICE, Job.KIND_VOID_INVOICE,
                                       Job.KIND_PUSH_CREDIT_MEMO):
        from psa.models import Invoice
        Invoice.objects.filter(pk=job.invoice_id).update(
            last_push_error=f'{job.get_kind_display()} needs review: {job.last_error}'[:500])


def retry_job(job, *, user=None):
    """Operator "Retry now": put a waiting or dead job back in the queue.
    Attempts are reset so backoff starts again. Safe for every kind (request
    ids are kept; creates reconcile first)."""
    Job = _job_model()
    if job.state not in (Job.STATE_RETRY, Job.STATE_DEAD, Job.STATE_QUEUED):
        return False
    Job.objects.filter(pk=job.pk).update(
        state=Job.STATE_QUEUED, next_attempt_at=timezone.now(), attempts=0,
        completed_at=None,
        resolution_note=f'requeued by {getattr(user, "username", "operator")}'[:500])
    job.refresh_from_db()
    return True


def close_job(job, state, *, user=None, note=''):
    """Cancel (still open) or mark resolved by hand (dead or open)."""
    Job = _job_model()
    if state not in (Job.STATE_CANCELLED, Job.STATE_RESOLVED):
        raise ValueError(state)
    if job.state in (Job.STATE_SUCCEEDED, Job.STATE_CANCELLED, Job.STATE_RESOLVED,
                     Job.STATE_RUNNING):
        return False
    Job.objects.filter(pk=job.pk).update(
        state=state, completed_at=timezone.now(),
        resolved_by=user if getattr(user, 'pk', None) else None,
        resolution_note=(note or '')[:500])
    job.refresh_from_db()
    return True


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def _dispatch(job):
    Job = _job_model()
    provider = get_accounting_provider(job.connection)
    if provider is None:
        return {'success': False, 'error': 'provider class not registered', 'retry': False}
    handler = {
        Job.KIND_PUSH_INVOICE: _run_push_invoice,
        Job.KIND_UPDATE_INVOICE: _run_update_invoice,
        Job.KIND_VOID_INVOICE: _run_void_invoice,
        Job.KIND_PUSH_CREDIT_MEMO: _run_credit_memo,
        Job.KIND_POST_PAYMENT: _run_post_payment,
        Job.KIND_POST_REFUND: _run_post_refund,
        Job.KIND_WEBHOOK_REFRESH: _run_webhook_refresh,
        Job.KIND_PUSH_VENDOR_BILL: _run_vendor_bill,
    }.get(job.kind)
    if handler is None:
        return {'success': False, 'error': f'unknown job kind {job.kind}', 'retry': False}
    return handler(job, provider)


def _run_push_invoice(job, provider):
    from integrations.services.invoice_push import push_invoice_safely
    inv = job.invoice
    if inv is None:
        return {'success': False, 'error': 'invoice deleted', 'cancel': True}
    if inv.requires_approval:
        return {'success': False, 'retry': False,
                'error': f'{inv.invoice_number} requires approval before it is pushed'}
    res = push_invoice_safely(inv, job.connection, provider, user=job.created_by)
    outcome = res.get('outcome')
    if outcome in ('created', 'adopted', 'already_pushed'):
        return {'success': True, 'external_id': res.get('invoice_id'), 'note': outcome}
    # in_flight / unknown / reconcile_error: the next run reconciles first.
    return {'success': False, 'error': res.get('error') or outcome,
            'retry': outcome in ('in_flight', 'unknown', 'reconcile_error')}


def _run_update_invoice(job, provider):
    inv = job.invoice
    if inv is None:
        return {'success': False, 'error': 'invoice deleted', 'cancel': True}
    if inv.status == 'void':
        return {'success': False, 'error': 'invoice was voided; the void job replaces this update',
                'cancel': True}
    return classify(provider.update_invoice(inv, request_id=job.request_id))


def _run_void_invoice(job, provider):
    inv = job.invoice
    if inv is None:
        return {'success': False, 'error': 'invoice deleted', 'cancel': True}
    return classify(provider.void_invoice(inv, request_id=job.request_id))


def _run_credit_memo(job, provider):
    memo = job.invoice
    if memo is None:
        return {'success': False, 'error': 'credit memo deleted', 'cancel': True}
    if memo.accounting_external_id:
        return {'success': True, 'external_id': memo.accounting_external_id,
                'note': 'already in the accounting system'}
    payload = dict(job.payload or {})
    key = payload.get('key') or f'CS-CM-{memo.pk}-{secrets.token_hex(4)}'
    payload['key'] = key
    if payload.get('tried'):
        # An earlier attempt may have landed: look for it before creating.
        found = provider.find_credit_memo_by_key(memo, key)
        if found.get('status') == 'found' and found.get('external_id'):
            provider._adopt_memo(memo, found['external_id'])
            return {'success': True, 'external_id': found['external_id'],
                    'note': 'adopted the credit memo created by an earlier attempt',
                    'payload': payload}
        if found.get('status') != 'absent':
            return {'success': False, 'retry': True, 'payload': payload,
                    'error': f'could not confirm whether an earlier attempt created it: '
                             f'{found.get("error")}'}
    payload['tried'] = True
    _job_model().objects.filter(pk=job.pk).update(payload=payload)
    out = classify(provider.push_credit_memo(memo, idempotency_key=key,
                                             request_id=job.request_id))
    out['payload'] = payload
    return out


def _vendor_bill_dead(job):
    from psa.models import VendorBill
    if job.source_type == 'psa.VendorBill' and job.source_id:
        VendorBill.objects.filter(pk=job.source_id).update(
            last_push_error=f'Push vendor bill needs review: {job.last_error}'[:500])


def _adopt_vendor_bill(bill, provider, ext):
    from psa.models import VendorBill
    VendorBill.objects.filter(pk=bill.pk).update(
        accounting_provider=provider.provider_type, accounting_external_id=str(ext)[:120], last_push_error='')


def _vendor_bill_precheck(bill):
    if bill is None:
        return {'success': False, 'error': 'vendor bill deleted', 'cancel': True}
    if bill.accounting_external_id:
        return {'success': True, 'external_id': bill.accounting_external_id,
                'note': 'already in the accounting system'}
    if bill.status != 'approved':
        return {'success': False, 'retry': False, 'error': f'the bill is {bill.status}, not approved'}
    return None


def _reconcile_vendor_bill(bill, provider, key, payload):
    """After an earlier attempt: adopt the bill it created, or None to create."""
    found = provider.find_vendor_bill_by_key(bill, key)
    if found.get('status') == 'found' and found.get('external_id'):
        _adopt_vendor_bill(bill, provider, found['external_id'])
        return {'success': True, 'external_id': found['external_id'], 'payload': payload,
                'note': 'adopted the bill created by an earlier attempt'}
    if found.get('status') != 'absent':
        return {'success': False, 'retry': True, 'payload': payload,
                'error': f'could not confirm whether an earlier attempt created it: {found.get("error")}'}
    return None


def _run_vendor_bill(job, provider):
    """73.7: push one approved vendor bill. Reconciles before creating
    whenever an earlier attempt was made, so a retry never books it twice."""
    bill = _source_record(job)
    pre = _vendor_bill_precheck(bill)
    if pre is not None:
        return pre
    payload = dict(job.payload or {})
    key = payload.setdefault('key', f'CS-VB-{bill.pk}-{secrets.token_hex(4)}')
    if payload.get('tried'):
        done = _reconcile_vendor_bill(bill, provider, key, payload)
        if done is not None:
            return done
    payload['tried'] = True
    _job_model().objects.filter(pk=job.pk).update(payload=payload)
    out = classify(provider.push_vendor_bill(bill, idempotency_key=key, request_id=job.request_id))
    out['payload'] = payload
    if out.get('success') and out.get('external_id'):
        _adopt_vendor_bill(bill, provider, out['external_id'])
    return out


def _payment_precheck(job):
    payment = job.payment
    if payment is None:
        return {'success': False, 'error': 'local payment deleted', 'retry': False}
    if payment.accounting_external_id:
        return {'success': True, 'external_id': payment.accounting_external_id,
                'note': 'already linked to a provider payment'}
    if not payment.invoice.accounting_external_id:
        return {'success': False, 'retry': True,
                'error': f'invoice {payment.invoice.invoice_number} is not in the accounting system yet'}
    return None


def _link_payment(job, provider, ext):
    from psa.models import Payment
    if ext:
        Payment.objects.filter(pk=job.payment_id).update(
            accounting_provider=provider.provider_type, accounting_external_id=str(ext)[:120])


def _run_post_payment(job, provider):
    pre = _payment_precheck(job)
    if pre is not None:
        return pre
    res = provider.record_payment(job.payment, request_id=job.request_id)
    if res.get('skipped'):
        return {'success': False, 'retry': False, 'error': res.get('reason') or 'skipped'}
    out = classify(res)
    if out.get('success'):
        out['external_id'] = res.get('payment_id') or ''
        _link_payment(job, provider, out['external_id'])
    return out


def _run_post_refund(job, provider):
    pre = _payment_precheck(job)
    if pre is not None:
        return pre
    payload = dict(job.payload or {})
    key = payload.get('key') or f'CS-PAY-{job.payment_id}-{secrets.token_hex(4)}'
    payload['key'] = key
    res = provider.record_refund(job.payment, idempotency_key=key, request_id=job.request_id,
                                 state=payload.get('state'))
    payload['state'] = res.get('state') or payload.get('state') or {}
    out = classify(res)
    out['payload'] = payload
    if out.get('success'):
        _link_payment(job, provider, out.get('external_id'))
    return out


def _run_webhook_refresh(job, provider):
    """Re-read what the webhook said changed. Reads only: the local invoice
    state is reconciled the same way the hourly sync does it, and payments are
    pulled for a window around the event (the pull is idempotent)."""
    from integrations.ownership import invoices_for_connection
    from integrations.services.accounting_sync import refresh_invoice, sync_payments
    conn = job.connection
    entity = (job.payload or {}).get('entity', '')
    ext = (job.payload or {}).get('id', '')
    notes = []
    if entity in ('Invoice', 'INVOICE'):
        inv = (invoices_for_connection(conn)
               .filter(accounting_provider=provider.provider_type, accounting_external_id=ext)
               .first())
        if inv is None:
            return {'success': True, 'note': 'not an invoice raised here; nothing to refresh'}
        result = refresh_invoice(conn, provider, inv)
        if result.errors:
            return {'success': False, 'retry': True, 'error': '; '.join(result.errors)}
        notes.append(f'invoice {inv.invoice_number} refreshed')
    pay = sync_payments(conn, provider, since=job.created_at - timedelta(days=1), limit=200)
    if pay.errors:
        return {'success': False, 'retry': True, 'error': '; '.join(pay.errors)}
    notes.append(f'payments: {pay.summary()}')
    return {'success': True, 'note': '; '.join(notes)}


# ---------------------------------------------------------------------------
# 71.10 — integrity / duplicate detection report
# ---------------------------------------------------------------------------

def integrity_report(connection=None):
    """Everything that suggests a billing event reached (or may reach) the
    accounting system twice, or not at all. Read-only and local: it never
    calls a provider."""
    from integrations.models import InvoicePushAttempt
    from psa.models import Invoice, Payment
    Job = _job_model()

    jobs = Job.objects.all()
    attempts = InvoicePushAttempt.objects.all()
    if connection is not None:
        jobs = jobs.filter(connection=connection)
        attempts = attempts.filter(connection=connection)

    # Two local invoices claiming the same provider invoice.
    shared_ids = list(
        Invoice.objects.exclude(accounting_external_id='')
        .values('accounting_provider', 'accounting_external_id')
        .annotate(n=Count('pk')).filter(n__gt=1).order_by('-n')[:50])
    for row in shared_ids:
        row['invoices'] = list(Invoice.objects.filter(
            accounting_provider=row['accounting_provider'],
            accounting_external_id=row['accounting_external_id'])
            .values_list('invoice_number', flat=True)[:10])

    # One local invoice whose pushes produced more than one provider invoice.
    multi_created = list(
        attempts.filter(state=InvoicePushAttempt.STATE_SUCCEEDED).exclude(external_id='')
        .values('invoice_id', 'invoice__invoice_number')
        .annotate(n=Count('external_id', distinct=True)).filter(n__gt=1)[:50])

    # Local payments that look entered twice (same invoice, amount, date,
    # reference) — e.g. typed by hand and also imported from the provider.
    dup_payments = list(
        Payment.objects.values('invoice_id', 'invoice__invoice_number', 'amount', 'paid_on',
                               'reference')
        .annotate(n=Count('pk')).filter(n__gt=1).order_by('-n')[:50])

    unknown_pushes = list(
        attempts.filter(state=InvoicePushAttempt.STATE_UNKNOWN)
        .select_related('invoice', 'connection').order_by('-requested_at')[:50])

    refused = jobs.filter(duplicate_hits__gt=0)
    return {
        'shared_external_ids': shared_ids,
        'multi_created': multi_created,
        'duplicate_payments': dup_payments,
        'unknown_pushes': unknown_pushes,
        'refused_duplicates': refused.aggregate(n=Sum('duplicate_hits'))['n'] or 0,
        'refused_duplicate_jobs': list(refused.order_by('-duplicate_hits')[:20]),
        'dead_jobs': jobs.filter(state=Job.STATE_DEAD).count(),
        'open_jobs': jobs.filter(state__in=Job.OPEN_STATES).count(),
        'problems': (len(shared_ids) + len(multi_created) + len(dup_payments)
                     + len(unknown_pushes)),
    }
