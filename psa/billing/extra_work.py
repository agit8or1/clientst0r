"""Phase 102.9: customer approval of extra work on a ticket.

A technician asks the customer to approve extra work (out-of-scope time
under an agreement, parts, a larger job) with an estimate. The request is a
psa.ExtraWorkRequest with a client approval (psa.PSAApproval,
`is_client_approval`), so the customer decides it in the portal exactly like
every other client approval. Time entries and item lines linked to the
request are not billed until it is approved (psa.billing.invoicing); once it
is, they bill as usual and show as customer-approved work in the Ready for
Billing queue.

Rules
-----
* Requesting, linking and withdrawing need `tickets_edit` at the ticket's
  customer (checked by the view); recording an approval the customer gave
  outside the portal (phone, e-mail) needs `billing_manage_charges` and a
  note saying how it was given.
* Lines already on a live invoice cannot be linked or unlinked.
* Only a pending request is decided; a second decision changes nothing.
* The estimate is the customer's price. Cost is never stored or shown here.
* Every change is written to the audit log.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

APPROVAL_OBJECT_TYPE = 'psa.ExtraWorkRequest'
RECORD_PERMISSION = 'billing_manage_charges'
MAX_AMOUNT = Decimal('9999999999.99')


class ExtraWorkError(ValueError):
    pass


def _dec(raw, name, *, places='0.01'):
    if raw is None or not str(raw).strip():
        return None
    try:
        v = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise ExtraWorkError(f'Enter the {name} as a number.')
    if not v.is_finite() or v < 0 or v > MAX_AMOUNT:
        raise ExtraWorkError(f'The {name} must be a positive number.')
    return v.quantize(Decimal(places))


def _audit(actor, req, action, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(user=actor if getattr(actor, 'pk', None) else None, action=action,
                 organization=req.client_org, object_type=APPROVAL_OBJECT_TYPE, object_id=req.pk,
                 object_repr=f'{req.ticket.ticket_number}: {req.title}'[:255], description=description[:500],
                 extra_data=dict({'event': 'extra_work', 'status': req.status,
                                  'ticket': req.ticket.ticket_number}, **(extra or {})))


def _live(source, ids):
    from .billed import live_lines
    ids = [str(i) for i in ids]
    if not ids:
        return set()
    return set(live_lines(source).filter(source_id__in=ids).values_list('source_id', flat=True))


def _rows(ticket, entry_ids, item_ids):
    entries = list(ticket.time_entries.filter(pk__in=[int(i) for i in entry_ids if str(i).isdigit()]))
    items = list(ticket.expenses.filter(pk__in=[int(i) for i in item_ids if str(i).isdigit()]))
    if _live('time', [e.pk for e in entries]) or _live('expense', [e.pk for e in items]):
        raise ExtraWorkError('Some of those lines are already on an invoice; they cannot need approval now.')
    return entries, items


def request_approval(ticket, actor, *, title, details='', estimate_amount=None, estimate_hours=None,
                     entry_ids=(), item_ids=()):
    """Create the request and its client approval; link the given lines.
    Returns the request."""
    from psa.models import ExtraWorkRequest, PSAApproval
    title = (title or '').strip()[:200]
    if not title:
        raise ExtraWorkError('Say what the extra work is.')
    amount = _dec(estimate_amount, 'estimate')
    hours = _dec(estimate_hours, 'estimated hours')
    with transaction.atomic():
        entries, items = _rows(ticket, entry_ids, item_ids)
        req = ExtraWorkRequest.objects.create(
            ticket=ticket, client_org=ticket.organization, title=title, details=(details or '').strip()[:5000],
            estimate_amount=amount, estimate_hours=hours, requested_by=actor)
        summary = title + (f' — estimate {amount}' if amount is not None else '') \
            + (f' ({hours}h)' if hours is not None else '')
        approval = PSAApproval.objects.create(
            organization=ticket.organization, kind='change', object_type=APPROVAL_OBJECT_TYPE,
            object_id=req.pk, object_repr=f'Extra work on {ticket.ticket_number}: {summary}'[:300],
            requested_by=actor, request_comment=req.details, related_ticket=ticket, is_client_approval=True)
        ExtraWorkRequest.objects.filter(pk=req.pk).update(approval=approval)
        req.approval = approval
        _link(req, entries, items)
        _audit(actor, req, 'create', f'Asked the customer to approve extra work on {ticket.ticket_number}: '
               f'{summary}; {len(entries)} time entr{"y" if len(entries) == 1 else "ies"}, '
               f'{len(items)} item line{"" if len(items) == 1 else "s"} wait for it',
               {'estimate': str(amount) if amount is not None else None,
                'entries': [e.pk for e in entries], 'items': [i.pk for i in items]})
    return req


def _link(req, entries, items):
    from psa.models import TicketExpense, TicketTimeEntry
    if entries:
        # update(): the approved-timesheet lock in TicketTimeEntry.save()
        # guards the work itself; linking only withholds it from billing.
        TicketTimeEntry.objects.filter(pk__in=[e.pk for e in entries]).update(extra_work=req)
    if items:
        TicketExpense.objects.filter(pk__in=[i.pk for i in items]).update(extra_work=req)


def link(req, actor, *, entry_ids=(), item_ids=()):
    if req.status != 'pending':
        raise ExtraWorkError('Only lines of a request still waiting for the customer can be added.')
    with transaction.atomic():
        entries, items = _rows(req.ticket, entry_ids, item_ids)
        if not entries and not items:
            raise ExtraWorkError('Select at least one line.')
        _link(req, entries, items)
        _audit(actor, req, 'update', f'Added {len(entries) + len(items)} line(s) to extra work "{req.title}"',
               {'entries': [e.pk for e in entries], 'items': [i.pk for i in items]})


def unlink(req, actor, *, entry_ids=(), item_ids=()):
    """Take lines off the request (they bill as ordinary work again)."""
    from psa.models import TicketExpense, TicketTimeEntry
    with transaction.atomic():
        entries, items = _rows(req.ticket, entry_ids, item_ids)
        n = TicketTimeEntry.objects.filter(pk__in=[e.pk for e in entries], extra_work=req).update(extra_work=None)
        n += TicketExpense.objects.filter(pk__in=[i.pk for i in items], extra_work=req).update(extra_work=None)
        if n:
            _audit(actor, req, 'update', f'Removed {n} line(s) from extra work "{req.title}"',
                   {'entries': [e.pk for e in entries], 'items': [i.pk for i in items]})
    return n


def _close_approval(req, user, approved, comment):
    a = req.approval
    if a is not None and a.status in ('pending', 'blocked'):
        if approved is None:
            a.status = 'cancelled'
            a.decision_comment = comment[:5000]
            a.save(update_fields=['status', 'decision_comment'])
        else:
            a.decide(user=user, approved=approved, comment=comment)


def withdraw(req, actor, note=''):
    """Withdraw a pending request (its lines stay withheld until unlinked or
    the lines are removed)."""
    from psa.models import ExtraWorkRequest
    with transaction.atomic():
        n = ExtraWorkRequest.objects.filter(pk=req.pk, status='pending').update(
            status='withdrawn', decided_by=actor, decided_at=timezone.now(), decision_note=(note or '')[:500])
        if not n:
            raise ExtraWorkError('Only a request still waiting for the customer can be withdrawn.')
        req.refresh_from_db()
        _close_approval(req, actor, None, f'Withdrawn by the support team. {note}'.strip())
        _audit(actor, req, 'update', f'Withdrew extra work request "{req.title}"' + (f': {note}' if note else ''))
    return req


def _decide(req, user, approved, note, via):
    """Atomic state change: only a pending request is decided (a double
    click or a second approver changes nothing). Returns True when decided."""
    from psa.models import ExtraWorkRequest
    n = ExtraWorkRequest.objects.filter(pk=req.pk, status='pending').update(
        status='approved' if approved else 'declined', decided_by=user, decided_at=timezone.now(),
        decision_note=(note or '')[:500])
    if not n:
        return False
    req.refresh_from_db()
    verdict = 'approved' if approved else 'declined'
    _audit(user, req, 'update', f'Customer {verdict} extra work "{req.title}" on {req.ticket.ticket_number} '
           f'({via})' + (f': {note}' if note else ''), {'via': via})
    return True


def record_customer_decision(req, actor, *, approved, note):
    """Staff records a decision the customer gave outside the portal."""
    from accounts.permission_utils import has_perm_for_org
    from psa.visibility import is_msp_staff
    if not (actor.is_superuser or (is_msp_staff(actor) and has_perm_for_org(actor, req.client_org_id,
                                                                            RECORD_PERMISSION))):
        raise PermissionDenied(f"Recording the customer's decision needs '{RECORD_PERMISSION}'.")
    note = (note or '').strip()
    if not note:
        raise ExtraWorkError('Say how and when the customer gave this decision.')
    with transaction.atomic():
        if not _decide(req, actor, approved, note, 'recorded by staff'):
            raise ExtraWorkError('This request has already been decided or withdrawn.')
        _close_approval(req, actor, approved, f'Recorded by staff: {note}')
        _comment(req, actor, approved, note, internal=True)
    return req


def on_approval_decided(approval, user, approved, comment=''):
    """Portal hook: the customer decided the request's client approval."""
    from psa.models import ExtraWorkRequest
    req = ExtraWorkRequest.objects.filter(pk=approval.object_id, approval=approval).select_related(
        'ticket', 'client_org').first()
    if req is None:
        return False
    with transaction.atomic():
        if _decide(req, user, approved, comment, 'customer portal'):
            _comment(req, user, approved, comment, internal=False)
            return True
    return False


def _comment(req, user, approved, note, *, internal):
    from psa.models import TicketComment
    who = user.get_full_name() or user.username
    verdict = 'approved' if approved else 'declined'
    body = f'[Extra work] {who} {verdict} "{req.title}"' + (
        f' (estimate {req.estimate_amount})' if req.estimate_amount is not None else '') + '.'
    if internal:
        body = f'[Extra work] Customer decision recorded by {who}: {verdict} "{req.title}".'
    if note:
        body += f'\n\n{note}'
    TicketComment.objects.create(ticket=req.ticket, author=user, body=body, is_internal=internal,
                                 source='web' if internal else 'portal', author_name=who,
                                 author_email=user.email or '')


def for_ticket(ticket):
    return list(ticket.extra_work_requests.select_related('requested_by', 'decided_by')
                .prefetch_related('time_entries', 'items').order_by('-requested_at', '-pk'))


def portal_requests(ticket):
    """What the customer sees: title, details, estimate and status (no cost)."""
    return list(ticket.extra_work_requests.exclude(status='withdrawn')
                .select_related('approval').order_by('-requested_at', '-pk'))
