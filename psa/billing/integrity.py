"""Phase 102.10-102.16: invoice integrity before and after posting.

Read-only helpers (nothing here changes an invoice, a charge or a count):

  provenance      where each invoice line came from (102.10): the agreement
                  and period, the time entry and who approved its timesheet,
                  the item, the account charge and who raised it, the device
                  or seat count with its source and the date it was taken
                  (snapshotted on the line when it was written), a line typed
                  by hand and who added it, and the Ready for Billing
                  decision that approved it.
  changes         an agreement invoice against the previous invoice of the
                  same agreement (102.11): lines added or gone, quantity and
                  price changes, the change in total, and the agreement's
                  audited edits since.
  stale counts    device / seat counts whose source reading is older than
                  Settings -> Billing "Count is stale after" (102.12).
  reconciliation  per agreement and month: expected (the agreement's fixed
                  recurring lines at today's terms plus the usage counted
                  independently from the customer's inventory, 92.2 -- never
                  the invoice's own usage), invoiced and what the accounting
                  system holds (102.13). Usage that cannot be counted
                  independently is marked as not checked.
  history         who approved, held, sent, pushed or changed the invoice
                  and the decisions on its lines (102.14).
  sync failures   invoices whose accounting push failed or whose outcome is
                  unknown, and dead or waiting accounting jobs (102.15). The
                  retry is the invoice's own push (psa.views
                  .invoice_push_to_accounting: its permission checks, and
                  integrations.services.invoice_push, which reconciles before
                  it creates, so a retry never makes a second invoice).
  review flags    what to look at before a draft is posted (102.16).

Nothing is posted, sent or pushed from here: a person still approves and
sends every invoice as before.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db.models import Q
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

ZERO = Decimal('0')
STALE_DEFAULT_DAYS = 7
UNUSUAL_DEFAULT_PCT = 25

COUNT_SOURCES = [
    ('manual', 'Entered by hand'),
    ('rmm', 'RMM device sync'),
    ('mdm', 'MDM device sync'),
    ('psa', 'PSA sync'),
    ('directory', 'Directory / user sync'),
    ('import', 'Import'),
    ('api', 'API'),
    ('backup', 'Backup system sync'),
    ('license', 'Licence sync'),
    ('inventory', 'Endpoint inventory (RMM, MDM and backup)'),
]
COUNT_SOURCE_LABELS = dict(COUNT_SOURCES)


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _who(user):
    if user is None:
        return ''
    return user.get_full_name() or user.get_username()


def _iso(value):
    if value is None:
        return ''
    return value.isoformat()


def _parse_dt(raw):
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def thresholds(ss=None):
    """(stale-after days, unusual change percent) from Settings -> Billing."""
    if ss is None:
        from core.models import SystemSetting
        ss = SystemSetting.get_settings()
    days = getattr(ss, 'billing_stale_count_days', STALE_DEFAULT_DAYS)
    pct = getattr(ss, 'billing_unusual_change_pct', UNUSUAL_DEFAULT_PCT)
    return (STALE_DEFAULT_DAYS if days is None else int(days),
            UNUSUAL_DEFAULT_PCT if pct is None else int(pct))


# --- provenance snapshots written with recurring lines -----------------------------

def contract_snapshot(contract, on_date, proration=1.0):
    return {'kind': 'contract', 'contract_id': contract.pk, 'contract': contract.name,
            'period': _iso(on_date), 'proration': str(proration)}


def meter_snapshot(meter, quantity):
    return {'kind': 'meter', 'meter_id': meter.pk, 'meter': meter.name, 'unit': meter.unit,
            'count': str(quantity), 'count_source': meter.count_source or 'manual',
            'count_as_of': _iso(meter.count_as_of)}


def bundle_snapshot(item):
    return {'kind': 'bundle', 'bundle_item_id': item.pk, 'item': item.name, 'quantity': str(item.quantity),
            'unit': item.unit_label, 'quantity_as_of': _iso(item.updated_at)}


def manual_snapshot(user):
    return {'kind': 'manual', 'added_by': _who(user), 'added_by_id': getattr(user, 'pk', None),
            'added_at': timezone.now().isoformat()}


def _qty_price(qty, price):
    try:
        return f'{Decimal(str(qty)):g} × {Decimal(str(price)):.2f}'
    except Exception:
        return f'{qty} × {price}'


def record_line_edit(line, user, old_qty, old_price, new_qty, new_price):
    """Note a hand change of quantity or price on the line's provenance
    (the caller saves the line). At most the last ten edits are kept."""
    prov = dict(line.provenance or {})
    edits = list(prov.get('edits') or [])
    edits.append({'by': _who(user), 'at': timezone.now().isoformat(),
                  'from': _qty_price(old_qty, old_price), 'to': _qty_price(new_qty, new_price)})
    prov['edits'] = edits[-10:]
    line.provenance = prov


# --- 102.10 line provenance --------------------------------------------------------

@dataclass
class LineOrigin:
    line: object
    kind: str
    summary: str
    url: str = ''
    details: list = field(default_factory=list)   # [(label, value)]
    approved: str = ''
    count_as_of: object = None
    stale: bool = False


def _ints(ids):
    out = []
    for v in ids:
        s = str(v)
        if s.isdigit():
            out.append(int(s))
    return out


def describe_lines(invoice, *, now=None, stale_days=None):
    """[LineOrigin] for every line of `invoice`, in line order."""
    from psa.models import BillingQueueDecision, Charge, TicketExpense, TicketTimeEntry
    now = now or timezone.now()
    if stale_days is None:
        stale_days = thresholds()[0]
    lines = list(invoice.line_items.select_related('ticket').order_by('sort_order', 'pk'))
    by_src = {}
    for ln in lines:
        by_src.setdefault(ln.source, []).append(ln.source_id)
    entries = {e.pk: e for e in TicketTimeEntry.objects.filter(pk__in=_ints(by_src.get('time', ())))
               .select_related('ticket', 'user', 'submission', 'submission__decided_by')}
    expenses = {e.pk: e for e in TicketExpense.objects.filter(pk__in=_ints(by_src.get('expense', ())))
                .select_related('ticket')}
    charges = {c.pk: c for c in Charge.objects.filter(pk__in=_ints(by_src.get('charge', ())))
               .select_related('created_by', 'ticket')}
    keys = Q(pk__in=[])
    for ln in lines:
        if ln.source in ('time', 'expense', 'fee', 'charge') and ln.source_id:
            keys |= Q(source=ln.source, source_id=ln.source_id)
        elif ln.source == 'manual' and str(ln.source_id).startswith('milestone:'):
            keys |= Q(source='milestone', source_id=str(ln.source_id).split(':', 1)[1])
    decisions = {(d.source, d.source_id): d for d in
                 BillingQueueDecision.objects.filter(keys).select_related('decided_by')}

    def decision_text(src, sid):
        d = decisions.get((src, str(sid)))
        if d is None or d.state != 'approved':
            return ''
        return f'Approved in Ready for Billing by {_who(d.decided_by) or "someone"} on {timezone.localtime(d.decided_at):%Y-%m-%d}'

    out = []
    for ln in lines:
        snap = ln.provenance or {}
        sid = str(ln.source_id or '')
        o = LineOrigin(line=ln, kind=ln.get_source_display(), summary='')
        if ln.source == 'time':
            e = entries.get(int(sid)) if sid.isdigit() else None
            if e is None:
                o.summary = 'Time entry (no longer on file)'
            else:
                o.summary = f'Time on {e.ticket.ticket_number}' if e.ticket_id else 'Time entry'
                o.url = _url('psa:ticket_detail', e.ticket.ticket_number) if e.ticket_id else ''
                o.details = [('Technician', _who(e.user) or '—'),
                             ('Worked', f'{timezone.localtime(e.started_at):%Y-%m-%d %H:%M}'),
                             ('Minutes', e.duration_minutes)]
                sub = e.submission
                if sub is not None and sub.status == 'approved':
                    o.approved = (f'Timesheet approved by {_who(sub.decided_by) or "someone"}'
                                  + (f' on {timezone.localtime(sub.decided_at):%Y-%m-%d}' if sub.decided_at else ''))
            o.approved = '; '.join(x for x in (o.approved, decision_text('time', sid)) if x)
        elif ln.source == 'expense':
            e = expenses.get(int(sid)) if sid.isdigit() else None
            o.summary = (f'Item on {e.ticket.ticket_number}' if e is not None and e.ticket_id
                         else 'Item / expense')
            if e is not None and e.ticket_id:
                o.url = _url('psa:ticket_detail', e.ticket.ticket_number)
            o.approved = decision_text('expense', sid)
        elif ln.source == 'fee':
            parts = sid.split(':')
            o.summary = f'{parts[0].title()} fee from the billing rule' if parts and parts[0] else 'Billing-rule fee'
            if ln.price_source:
                o.details = [('Rule', ln.price_source)]
            o.approved = decision_text('fee', sid)
        elif ln.source == 'charge':
            c = charges.get(int(sid)) if sid.isdigit() else None
            if c is None:
                o.summary = 'Account charge (no longer on file)'
            else:
                o.summary = 'Adjustment' if c.adjustment_reason else 'Account charge'
                o.details = [('Raised by', _who(c.created_by) or '—'), ('Charge date', c.charge_date)]
                if c.adjustment_reason:
                    o.details.append(('Reason', c.adjustment_reason))
                if c.ticket_id:
                    o.url = _url('psa:ticket_detail', c.ticket.ticket_number)
            o.approved = decision_text('charge', sid)
        elif ln.source == 'contract':
            kind = snap.get('kind') or ('meter' if sid.startswith('meter:') else
                                        'bundle' if sid.startswith('bundle:') else 'contract')
            cid = snap.get('contract_id') or (int(sid) if sid.isdigit() else invoice.source_contract_id)
            if cid:
                o.url = _url('psa:contract_detail', cid)
            if kind == 'meter':
                o.summary = f'Usage count: {snap.get("meter") or "meter"}'
                as_of = _parse_dt(snap.get('count_as_of'))
                src = COUNT_SOURCE_LABELS.get(snap.get('count_source') or '', 'Not recorded')
                o.details = [('Count', snap.get('count') or ln.quantity), ('Count source', src),
                             ('Count taken', f'{timezone.localtime(as_of):%Y-%m-%d %H:%M}' if as_of else 'Not recorded')]
                o.count_as_of = as_of
                o.stale = as_of is None or (now - as_of) > timedelta(days=stale_days)
            elif kind == 'bundle':
                o.summary = f'Bundled service: {snap.get("item") or ln.description}'
                as_of = _parse_dt(snap.get('quantity_as_of'))
                o.details = [('Quantity', snap.get('quantity') or ln.quantity),
                             ('Quantity source', 'Agreement line (entered by hand)'),
                             ('Quantity last changed', f'{timezone.localtime(as_of):%Y-%m-%d}' if as_of else 'Not recorded')]
                o.count_as_of = as_of
            else:
                o.summary = f'Agreement fee{": " + snap["contract"] if snap.get("contract") else ""}'
                if snap.get('period'):
                    o.details = [('Period starting', snap['period'])]
        elif ln.source == 'quote_line':
            o.summary = 'Accepted quote line'
            if invoice.source_quote_id:
                o.url = _url('psa:quote_detail', invoice.source_quote_id)
        else:  # manual
            if sid.startswith('milestone:'):
                o.summary = 'Project milestone'
                o.approved = decision_text('milestone', sid.split(':', 1)[1])
            elif snap.get('added_by'):
                added = _parse_dt(snap.get('added_at'))
                o.summary = 'Typed on the invoice'
                o.details = [('Added by', snap['added_by'])]
                if added:
                    o.details.append(('Added', f'{timezone.localtime(added):%Y-%m-%d %H:%M}'))
            else:
                o.summary = 'Typed on the invoice'
                o.details = [('Added by', 'Not recorded (line written before line history was kept)')]
        for e in snap.get('edits') or ():
            at = _parse_dt(e.get('at'))
            o.details.append(('Changed by hand', f"{e.get('from')} → {e.get('to')} by {e.get('by') or 'someone'}"
                              + (f' on {timezone.localtime(at):%Y-%m-%d}' if at else '')))
        out.append(o)
    return out


# --- 102.11 changes since the last invoice ------------------------------------------

def agreement_of(invoice):
    if invoice.source_contract_id:
        return invoice.source_contract_id
    for sid in invoice.line_items.filter(source='contract').values_list('source_id', flat=True):
        if str(sid).isdigit():
            return int(sid)
    return None


def previous_invoice(invoice):
    from psa.models import Invoice
    cid = agreement_of(invoice)
    if not cid:
        return None
    qs = (Invoice.objects.filter(Q(source_contract_id=cid) | Q(line_items__source='contract',
                                                             line_items__source_id=str(cid)))
          .exclude(pk=invoice.pk).exclude(status='void').filter(is_credit_memo=False)
          .filter(Q(invoice_date__lt=invoice.invoice_date)
                  | Q(invoice_date=invoice.invoice_date, pk__lt=invoice.pk))
          .distinct().order_by('-invoice_date', '-pk'))
    return qs.first()


@dataclass
class Changes:
    previous: object = None
    lines: list = field(default_factory=list)    # [{'what', 'description', 'before', 'after'}]
    edits: list = field(default_factory=list)    # audit rows on the agreement since the previous invoice
    total_before: Decimal = ZERO
    total_after: Decimal = ZERO

    @property
    def delta(self):
        return self.total_after - self.total_before

    @property
    def delta_pct(self):
        if not self.total_before:
            return None
        return (self.delta / self.total_before * 100).quantize(Decimal('0.1'))

    @property
    def quantity_or_price_changed(self):
        return bool(self.lines)


def _agreement_lines(invoice):
    out = {}
    for ln in invoice.line_items.filter(source='contract'):
        out[str(ln.source_id)] = ln
    return out


def changes_since_previous(invoice):
    """Changes against the previous invoice of the same agreement, or None
    when the invoice is not an agreement invoice or is the first one."""
    from audit.models import AuditLog
    prev = previous_invoice(invoice)
    if prev is None:
        return None
    ch = Changes(previous=prev, total_before=Decimal(prev.subtotal or 0), total_after=Decimal(invoice.subtotal or 0))
    before, after = _agreement_lines(prev), _agreement_lines(invoice)
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key), after.get(key)
        label = (a or b).description
        if b is None:
            ch.lines.append({'what': 'Added', 'description': label, 'before': '—',
                             'after': f'{a.quantity:g} × {a.unit_price}'})
        elif a is None:
            ch.lines.append({'what': 'No longer billed', 'description': label,
                             'before': f'{b.quantity:g} × {b.unit_price}', 'after': '—'})
        else:
            if a.quantity != b.quantity:
                ch.lines.append({'what': 'Quantity changed', 'description': label,
                                 'before': f'{b.quantity:g}', 'after': f'{a.quantity:g}'})
            if a.unit_price != b.unit_price:
                ch.lines.append({'what': 'Price changed', 'description': label,
                                 'before': f'{b.unit_price}', 'after': f'{a.unit_price}'})
    cid = agreement_of(invoice)
    ch.edits = list(AuditLog.objects.filter(object_type__iexact='psa.Contract', object_id=cid,
                                            timestamp__gt=prev.created_at, timestamp__lte=invoice.created_at
                                            if invoice.status != 'draft' else timezone.now())
                    .order_by('timestamp')[:50])
    return ch


# --- 102.16 review flags --------------------------------------------------------------

@dataclass
class Flag:
    kind: str
    label: str
    detail: str = ''


FLAG_LABELS = {
    'stale_count': 'Stale device or seat count',
    'quantity_change': 'Quantities or prices changed since the last invoice',
    'unusual_delta': 'Unusual change in total',
    'sync_failed': 'Accounting sync failed',
    'approval_hold': 'Held for approval',
}


def sync_problem(invoice, attempts=None, jobs=None):
    """A short reason when the invoice's accounting sync failed or is
    unresolved, else ''."""
    if invoice.last_push_error:
        return invoice.last_push_error[:300]
    if attempts:
        return f'The last push outcome is {attempts[0]} — it is reconciled before anything is created again.'
    if jobs:
        return f'An accounting job for this invoice is {jobs[0]}.'
    return ''


def review_flags(invoice, *, origins=None, changes=None, stale_days=None, pct=None, attempts=None, jobs=None):
    if stale_days is None or pct is None:
        d, p = thresholds()
        stale_days = d if stale_days is None else stale_days
        pct = p if pct is None else pct
    flags = []
    if origins is None:
        origins = describe_lines(invoice, stale_days=stale_days)
    stale = [o for o in origins if o.stale]
    if stale:
        flags.append(Flag('stale_count', FLAG_LABELS['stale_count'],
                          '; '.join(f'{o.summary} (taken {o.count_as_of:%Y-%m-%d})' if o.count_as_of
                                    else f'{o.summary} (date not recorded)' for o in stale)
                          + f'. Counts older than {stale_days} days need a fresh reading before billing.'))
    if changes is None:
        changes = changes_since_previous(invoice)
    if changes is not None:
        if changes.quantity_or_price_changed:
            flags.append(Flag('quantity_change', FLAG_LABELS['quantity_change'],
                              f'{len(changes.lines)} change(s) against {changes.previous.invoice_number}.'))
        dp = changes.delta_pct
        if pct and dp is not None and abs(dp) >= pct:
            flags.append(Flag('unusual_delta', FLAG_LABELS['unusual_delta'],
                              f'{changes.total_before} → {changes.total_after} ({dp:+}%) against '
                              f'{changes.previous.invoice_number}; the threshold is {pct}%.'))
    if attempts is None or jobs is None:
        a, j = _sync_state([invoice.pk])
        attempts = a.get(invoice.pk, []) if attempts is None else attempts
        jobs = j.get(invoice.pk, []) if jobs is None else jobs
    reason = sync_problem(invoice, attempts, jobs)
    if reason:
        flags.append(Flag('sync_failed', FLAG_LABELS['sync_failed'], reason))
    if invoice.requires_approval:
        flags.append(Flag('approval_hold', FLAG_LABELS['approval_hold'], invoice.approval_reason or ''))
    return flags


def _sync_state(invoice_ids):
    """({invoice id: [unresolved push states]}, {invoice id: [problem job states]})."""
    from integrations.models import AccountingSyncJob, InvoicePushAttempt
    attempts, jobs = {}, {}
    latest = {}
    for inv_id, state, pk in (InvoicePushAttempt.objects.filter(invoice_id__in=invoice_ids)
                              .order_by('invoice_id', '-requested_at', '-pk')
                              .values_list('invoice_id', 'state', 'pk')):
        latest.setdefault(inv_id, state)
    for inv_id, state in latest.items():
        if state in (InvoicePushAttempt.STATE_UNKNOWN, InvoicePushAttempt.STATE_FAILED):
            attempts.setdefault(inv_id, []).append(state)
    for inv_id, state in (AccountingSyncJob.objects.filter(
            invoice_id__in=invoice_ids,
            state__in=(AccountingSyncJob.STATE_DEAD, AccountingSyncJob.STATE_RETRY))
            .values_list('invoice_id', 'state')):
        jobs.setdefault(inv_id, []).append(state)
    return attempts, jobs


# --- scoping ----------------------------------------------------------------------------

def scoped_invoices(user):
    """Invoices of the customers `user` may see billing for (MSP staff with
    billing_view_invoices), or none."""
    from psa.billing import queue as bq
    from psa.models import Invoice
    allowed = bq.allowed_customers(user, bq.VIEW)
    qs = Invoice.objects.all()
    if allowed is None:
        return qs
    return qs.filter(client_org_id__in=allowed)


def can_view(user):
    from psa.billing import queue as bq
    allowed = bq.allowed_customers(user, bq.VIEW)
    return allowed is None or bool(allowed)


# --- 102.16 the before-posting list ------------------------------------------------------

REVIEW_LIMIT = 200


def needs_review(user, *, now=None):
    """[{'invoice', 'flags'}] for draft invoices with at least one flag."""
    stale_days, pct = thresholds()
    drafts = list(scoped_invoices(user).filter(status='draft', is_credit_memo=False)
                  .select_related('client_org', 'source_contract').order_by('invoice_date', 'pk')[:REVIEW_LIMIT])
    attempts, jobs = _sync_state([i.pk for i in drafts])
    out = []
    for inv in drafts:
        flags = review_flags(inv, stale_days=stale_days, pct=pct, attempts=attempts.get(inv.pk, []),
                             jobs=jobs.get(inv.pk, []))
        if flags:
            out.append({'invoice': inv, 'flags': flags})
    return out


def stale_meters(user, *, now=None):
    """Active usage meters on active agreements whose count is older than
    the threshold (or has no recorded date) — before the next billing run."""
    from psa.billing import queue as bq
    from psa.models import ContractMeter
    now = now or timezone.now()
    days, _pct = thresholds()
    qs = (ContractMeter.objects.filter(is_active=True, contract__status='active')
          .exclude(contract__billing_frequency='none')
          .filter(Q(count_as_of__isnull=True) | Q(count_as_of__lt=now - timedelta(days=days)))
          .select_related('contract', 'contract__client_org').order_by('count_as_of', 'pk'))
    allowed = bq.allowed_customers(user, bq.VIEW)
    if allowed is not None:
        qs = qs.filter(contract__client_org_id__in=allowed)
    return list(qs[:REVIEW_LIMIT]), days


def sync_failures(user):
    """Invoices whose accounting push failed or is unresolved."""
    from integrations.models import AccountingSyncJob, InvoicePushAttempt
    base = scoped_invoices(user)
    ids = set(base.exclude(last_push_error='').values_list('pk', flat=True)[:REVIEW_LIMIT])
    ids |= set(InvoicePushAttempt.objects.filter(
        invoice__in=base, state__in=(InvoicePushAttempt.STATE_UNKNOWN, InvoicePushAttempt.STATE_FAILED))
        .values_list('invoice_id', flat=True)[:REVIEW_LIMIT])
    ids |= set(AccountingSyncJob.objects.filter(
        invoice__in=base, state__in=(AccountingSyncJob.STATE_DEAD, AccountingSyncJob.STATE_RETRY))
        .values_list('invoice_id', flat=True)[:REVIEW_LIMIT])
    invoices = list(base.filter(pk__in=ids).select_related('client_org').order_by('-updated_at')[:REVIEW_LIMIT])
    attempts, jobs = _sync_state([i.pk for i in invoices])
    rows = []
    for inv in invoices:
        reason = sync_problem(inv, attempts.get(inv.pk, []), jobs.get(inv.pk, []))
        if not reason:
            continue
        rows.append({'invoice': inv, 'reason': reason,
                     'has_job': bool(jobs.get(inv.pk)),
                     # A push is retried with the invoice's own Push button
                     # (re-checked there). An invoice with a provider id is
                     # retried through its accounting job, never re-pushed here.
                     'can_retry_push': not inv.accounting_external_id and not inv.requires_approval})
    return rows


# --- 102.13 reconciliation ------------------------------------------------------------------

@dataclass
class ReconRow:
    contract: object
    period: date = None
    expected: Decimal = ZERO
    invoice: object = None
    invoiced: Decimal = ZERO
    synced: object = None       # Decimal | None
    status: str = ''
    note: str = ''
    # 92.2: usage expected from independent counts (UsageSnapshot), the
    # usage on the invoice, and whether every usage meter could be checked.
    usage_expected: object = None   # Decimal | None
    usage_invoiced: Decimal = ZERO
    usage_verified: bool = True
    usage_note: str = ''


def _fixed_expected(contract, period):
    """The agreement's fixed recurring lines for `period` at today's terms
    (usage meters are not expected amounts: they are what was counted)."""
    try:
        lines = contract.recurring_period_lines(period)
    except Exception:  # noqa: BLE001 - shown as a note, never raised from a report
        return None
    # Each line rounded half-up as the invoice line will be (core.money,
    # FIN-05): rounding the unrounded sum once, banker's, flagged correct
    # invoices as differing by a cent.
    from core.money import line_total
    total = Decimal('0.00')
    for ln in lines:
        if str(ln.get('source_id', '')).startswith('meter:'):
            continue
        total += line_total(ln['quantity'], ln['unit_price'])
    return total


def _meter_total(invoice):
    total = ZERO
    for ln in invoice.line_items.filter(source='contract', source_id__startswith='meter:'):
        total += ln.line_total
    return total


def _latest_reliable(meters, period):
    from psa.models import UsageSnapshot
    snaps = {}
    for snap in (UsageSnapshot.objects.filter(meter__in=meters, period_start=period, status__in=UsageSnapshot.RELIABLE,
                                              observed_quantity__isnull=False).order_by('meter_id', '-taken_at', '-pk')):
        snaps.setdefault(snap.meter_id, snap)
    return snaps


def _usage_expected(contract, period):
    """(expected usage amount | None, note) for the agreement's usage meters
    in `period`, from the latest reliable independent count of each
    (psa.billing.usage). None when a meter is counted by hand or has no
    reliable count for the period: the usage cannot be checked."""
    from core.money import line_total
    meters = list(contract.meters.filter(is_active=True))
    manual = [m.name for m in meters if m.count_basis == 'manual']
    if manual:
        return None, f'Usage counted by hand, not checked: {", ".join(manual)}.'
    snaps = _latest_reliable(meters, period)
    missing = [m.name for m in meters if m.pk not in snaps]
    if missing:
        return None, f'No current independent count for: {", ".join(missing)}.'
    return sum((line_total(m.billable_quantity(snaps[m.pk].observed_quantity), m.unit_price) for m in meters),
               Decimal('0.00')), ''


def _set_expected(r, fixed, invoice_usage):
    """Expected = fixed lines + independently counted usage; when usage
    cannot be checked, the invoice's own usage (so only fixed differences
    show) and the row says so."""
    usage, note = _usage_expected(r.contract, r.period)
    r.usage_invoiced = invoice_usage
    if usage is None:
        r.usage_verified, r.usage_note = False, note
        r.usage_expected = None
        r.expected = fixed + invoice_usage
    else:
        r.usage_expected = usage
        r.expected = fixed + usage


def reconciliation(user, start, end, *, today=None):
    """Rows for agreement periods starting in [start, end) plus totals."""
    from psa.billing import queue as bq
    from psa.models import Invoice
    today = today or timezone.localdate()
    allowed = bq.allowed_customers(user, bq.VIEW)
    invs = (Invoice.objects.filter(source_contract__isnull=False, billing_period_start__gte=start,
                                   billing_period_start__lt=end, is_credit_memo=False)
            .exclude(status='void').select_related('source_contract', 'source_contract__client_org',
                                                    'client_org'))
    if allowed is not None:
        invs = invs.filter(client_org_id__in=allowed)
    rows = []
    seen = set()
    for inv in invs.order_by('client_org__name', 'source_contract__name', 'billing_period_start'):
        c = inv.source_contract
        seen.add((c.pk, inv.billing_period_start))
        r = ReconRow(contract=c, period=inv.billing_period_start, invoice=inv,
                     invoiced=Decimal(inv.subtotal or 0))
        fixed = _fixed_expected(c, inv.billing_period_start)
        if fixed is None:
            r.note = 'The agreement could not be priced for this period.'
            r.expected = None
        else:
            _set_expected(r, fixed, _meter_total(inv))
        if inv.accounting_external_id:
            r.synced = inv.provider_total_amount
        rows.append(r)
    rows.extend(_due_rows(start, end, today, allowed, seen))
    for r in rows:
        r.status, r.note = _recon_status(r)
    return rows, _recon_totals(rows)


def _due_rows(start, end, today, allowed, seen):
    """Agreement periods due in [start, end) that have no invoice yet."""
    from psa.models import Contract
    due = (Contract.objects.filter(status='active', next_billing_date__gte=start, next_billing_date__lt=end,
                                   next_billing_date__lte=today, paused_at__isnull=True)
           .exclude(billing_frequency='none').select_related('client_org'))
    if allowed is not None:
        due = due.filter(client_org_id__in=allowed)
    out = []
    for c in due:
        fixed = None if (c.pk, c.next_billing_date) in seen else _fixed_expected(c, c.next_billing_date)
        if fixed is None:
            continue
        r = ReconRow(contract=c, period=c.next_billing_date)
        _set_expected(r, fixed, ZERO)
        if r.expected:
            out.append(r)
    return out


def _recon_totals(rows):
    totals = {'expected': ZERO, 'invoiced': ZERO, 'synced': ZERO, 'problems': 0, 'underbilled': ZERO,
              'overbilled': ZERO, 'unverified': 0}
    for r in rows:
        expected = r.expected or ZERO
        totals['expected'] += expected
        totals['invoiced'] += r.invoiced
        totals['synced'] += r.synced or ZERO
        totals['problems'] += r.status != 'ok'
        totals['unverified'] += not r.usage_verified
        if r.status in ('underbilled', 'overbilled'):
            totals[r.status] += abs(expected - r.invoiced)
    return totals


RECON_LABELS = {
    'ok': 'Agrees',
    'not_invoiced': 'Not invoiced yet',
    'differs': 'Invoiced amount differs from the agreement',
    'underbilled': 'Under-billed: counted usage is more than invoiced',
    'overbilled': 'Over-billed: invoiced usage is more than counted',
    'not_synced': 'Not in the accounting system yet',
    'not_read_back': 'Pushed; total not read back yet',
    'sync_differs': 'Accounting total differs',
}


def _difference_status(r):
    """Under- or over-billed when the independently counted usage differs
    from the invoice's usage; otherwise the agreement's terms differ."""
    gap = (r.usage_expected - r.usage_invoiced) if r.usage_verified and r.usage_expected is not None else ZERO
    if abs(gap) >= Decimal('0.01'):
        state = 'underbilled' if gap > 0 else 'overbilled'
        return state, f'Counted usage {r.usage_expected}, invoiced {r.usage_invoiced}.'
    return 'differs', r.note or 'The agreement\'s terms changed since, or the invoice was edited.'


def _recon_status(r):
    if r.invoice is None:
        return 'not_invoiced', r.note or 'The period is due and has no invoice.'
    if r.expected is not None and abs(r.expected - r.invoiced) >= Decimal('0.01'):
        return _difference_status(r)
    inv = r.invoice
    if inv.status == 'draft':
        return 'ok', 'Draft: not posted yet.'
    if not inv.accounting_external_id:
        if inv.last_push_error:
            return 'not_synced', inv.last_push_error[:200]
        return 'not_synced', ''
    if r.synced is None:
        return 'not_read_back', ''
    if abs(Decimal(r.synced) - Decimal(inv.total or 0)) >= Decimal('0.01'):
        return 'sync_differs', f'Accounting total {r.synced}, ours {inv.total} (including tax).'
    return 'ok', r.note


# --- 102.14 approval history -------------------------------------------------------------

def approval_history(invoice, origins=None):
    """[{'when', 'who', 'what'}] oldest first: the invoice's audit trail
    (created, approved, held, sent, pushed, edited) and the approvals on its
    lines (timesheets, Ready for Billing decisions)."""
    from audit.models import AuditLog
    events = []
    if invoice.created_at:
        events.append({'when': invoice.created_at, 'who': _who(invoice.created_by) or 'System',
                       'what': 'Invoice created'})
    for a in (AuditLog.objects.filter(object_type__iexact='psa.Invoice', object_id=invoice.pk)
              .order_by('timestamp')[:200]):
        events.append({'when': a.timestamp, 'who': a.username or _who(a.user) or 'System',
                       'what': a.description or a.get_action_display()})
    if invoice.approved_at and not any('pprov' in e['what'] for e in events):
        events.append({'when': invoice.approved_at, 'who': _who(invoice.approved_by), 'what': 'Approved'})
    for o in origins or ():
        if o.approved:
            events.append({'when': None, 'who': '', 'what': f'{o.summary}: {o.approved}'})
    dated = sorted((e for e in events if e['when']), key=lambda e: e['when'])
    return dated + [e for e in events if not e['when']]


def invoice_panel(invoice):
    """Everything the staff invoice page shows about the invoice's integrity."""
    stale_days, pct = thresholds()
    origins = describe_lines(invoice, stale_days=stale_days)
    changes = changes_since_previous(invoice)
    flags = review_flags(invoice, origins=origins, changes=changes, stale_days=stale_days, pct=pct)
    return {'origins': origins, 'changes': changes, 'flags': flags,
            'history': approval_history(invoice, origins), 'stale_days': stale_days, 'pct': pct}
