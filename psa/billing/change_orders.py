"""Change orders on projects and agreements (roadmap 104.3).

A change order (psa.ChangeOrder) prices a change to a project or an
agreement: what changes, the amount (negative to reduce the price) and the
effective date. The original project or agreement is never edited.

Flow
----
draft -> `submit` -> pending: a client psa.PSAApproval is created and the
customer approves or declines it in the portal (Approvals), the same path
as extra work (102.9); `on_approval_decided` is the portal hook. Staff can
record a decision the customer gave elsewhere (`record_decision`, needs
`billing_manage_charges` and a note). The decision records who, when, how
and the content hash decided, so the approval covers exactly that revision.
Content cannot change once submitted (ChangeOrder.save); `revise` makes a
new revision linked to the previous one, which is superseded and its open
approval cancelled. An approved change order cannot be revised: a further
change is a new change order.

The customer can dispute an approved or pending change order from the
portal (`dispute`, with a reason). A disputed one is not billed until staff
resolve it (`resolve_dispute`: reinstate or withdraw).

Billing
-------
* project: an approved change order adds its amount to the project's
  billable total and is billed once, as a `change_order` line on the next
  project invoice (psa.billing.deposits, Project.generate_invoice);
* agreement (psa.Contract): approving it creates a one-time account charge
  (psa.Charge) dated at the effective date, billed by the existing charge
  paths exactly once.

An agreement change order can also be linked to a contract amendment
document (contracts app, `create_amendment`) when the agreement has a signed
contract document; the amendment is then signed through the contracts flow.
Cost is never stored or shown here.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from core.money import quantize_cents

APPROVAL_OBJECT_TYPE = 'psa.ChangeOrder'
RECORD_PERMISSION = 'billing_manage_charges'
MAX_AMOUNT = Decimal('99999999.99')


class ChangeOrderError(ValueError):
    """The action is not possible; the message is for the user."""


def _audit(actor, co, action, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(user=actor if getattr(actor, 'pk', None) else None, action=action, organization=co.client_org,
                 object_type=APPROVAL_OBJECT_TYPE, object_id=co.pk, object_repr=f'{co.number} {co.title}'[:255],
                 description=description[:500],
                 extra_data=dict({'event': 'change_order', 'status': co.status, 'revision': co.revision,
                                  'content_hash': co.content_hash}, **(extra or {})))


def parse_amount(raw):
    try:
        v = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ChangeOrderError('Enter the amount as a number (negative to reduce the price).')
    if not v.is_finite() or v == 0 or abs(v) > MAX_AMOUNT:
        raise ChangeOrderError('The amount must be a number other than zero.')
    return quantize_cents(v)


def _next_number():
    from psa.models import ChangeOrder
    prefix = f'CO-{timezone.localdate().year}-'
    last = (ChangeOrder.objects.filter(number__startswith=prefix).order_by('-number')
            .values_list('number', flat=True).first())
    try:
        n = int(last.rsplit('-', 1)[-1]) if last else 0
    except ValueError:
        n = 0
    return f'{prefix}{n + 1:05d}'


def create(*, user, title, amount, effective_date, description='', project=None, contract=None):
    from psa.models import ChangeOrder
    if (project is None) == (contract is None):
        raise ChangeOrderError('A change order belongs to one project or one agreement.')
    owner = project or contract
    if owner.client_org_id is None:
        raise ChangeOrderError('An internal project has no customer to approve a change order.')
    title = (title or '').strip()[:200]
    if not title:
        raise ChangeOrderError('Say what changes.')
    if effective_date is None:
        raise ChangeOrderError('Enter the effective date.')
    co = ChangeOrder(organization=owner.organization, client_org_id=owner.client_org_id, project=project,
                     contract=contract, title=title, description=(description or '').strip()[:5000],
                     amount=parse_amount(amount), effective_date=effective_date, number=_next_number(),
                     created_by=user if getattr(user, 'pk', None) else None)
    co.save()
    _audit(user, co, 'create', f'Change order {co.number} "{co.title}" ({co.amount}) drafted for {owner}')
    return co


@transaction.atomic
def submit(co, user):
    """Ask the customer to approve it (portal). Returns the change order."""
    from psa.models import ChangeOrder, PSAApproval
    co = ChangeOrder.objects.select_for_update().get(pk=co.pk)
    if co.status != 'draft':
        raise ChangeOrderError('Only a draft change order is sent to the customer.')
    approval = PSAApproval.objects.create(
        organization=co.client_org, kind='change', object_type=APPROVAL_OBJECT_TYPE, object_id=co.pk,
        object_repr=f'Change order {co.number}: {co.title} ({co.amount}, effective {co.effective_date})'[:300],
        requested_by=user if getattr(user, 'pk', None) else None, request_comment=co.description,
        is_client_approval=True)
    ChangeOrder.objects.filter(pk=co.pk).update(status='pending', approval=approval)
    co.refresh_from_db()
    _audit(user, co, 'update', f'Change order {co.number} sent to the customer for approval')
    return co


def _apply_decision(co, user, approved, note, via):
    """Atomic: only a pending change order is decided. True when decided."""
    from psa.models import ChangeOrder
    n = ChangeOrder.objects.filter(pk=co.pk, status='pending', content_hash=co.content_hash).update(
        status='approved' if approved else 'declined', decided_by=user if getattr(user, 'pk', None) else None,
        decided_at=timezone.now(), decision_note=(note or '')[:500], decision_via=via[:40],
        decided_content_hash=co.content_hash)
    if not n:
        return False
    co.refresh_from_db()
    if approved and co.contract_id:
        _agreement_charge(co, user)
    _audit(user, co, 'update', f'Customer {"approved" if approved else "declined"} change order {co.number} '
           f'({via})' + (f': {note}' if note else ''), {'via': via})
    return True


def _agreement_charge(co, user):
    from psa.models import ChangeOrder, Charge
    if co.charge_id:
        return
    charge = Charge.objects.create(
        organization=co.organization, client_org=co.client_org,
        description=f'Change order {co.number}: {co.title}'[:300], amount=abs(co.amount),
        is_credit=co.amount < 0, charge_date=co.effective_date,
        notes=f'Approved change order {co.number} (revision {co.revision}) to agreement {co.contract}.',
        created_by=user if getattr(user, 'pk', None) else None)
    ChangeOrder.objects.filter(pk=co.pk).update(charge=charge)
    co.charge = charge


def _close_approval(co, user, approved, comment):
    a = co.approval
    if a is not None and a.status in ('pending', 'blocked'):
        if approved is None:
            a.status = 'cancelled'
            a.decision_comment = comment[:5000]
            a.save(update_fields=['status', 'decision_comment'])
        else:
            a.decide(user=user, approved=approved, comment=comment)


def on_approval_decided(approval, user, approved, comment=''):
    """Portal hook: the customer decided the change order's client approval."""
    from psa.models import ChangeOrder
    co = ChangeOrder.objects.filter(pk=approval.object_id, approval=approval).first()
    if co is None:
        return False
    with transaction.atomic():
        return _apply_decision(co, user, approved, comment, 'customer portal')


def record_decision(co, actor, *, approved, note):
    """Staff record a decision the customer gave outside the portal."""
    from accounts.permission_utils import has_perm_for_org
    from psa.visibility import is_msp_staff
    if not (actor.is_superuser or (is_msp_staff(actor) and has_perm_for_org(actor, co.client_org_id,
                                                                            RECORD_PERMISSION))):
        raise PermissionDenied(f"Recording the customer's decision needs '{RECORD_PERMISSION}'.")
    note = (note or '').strip()
    if not note:
        raise ChangeOrderError('Say how and when the customer gave this decision.')
    with transaction.atomic():
        if not _apply_decision(co, actor, approved, note, 'recorded by staff'):
            raise ChangeOrderError('This change order is not waiting for a decision.')
        _close_approval(co, actor, approved, f'Recorded by staff: {note}')
    return co


@transaction.atomic
def revise(co, user, *, title=None, amount=None, effective_date=None, description=None):
    """New revision of a draft, pending, declined or disputed change order."""
    from psa.models import ChangeOrder
    co = ChangeOrder.objects.select_for_update().get(pk=co.pk)
    if co.status not in ('draft', 'pending', 'declined', 'disputed'):
        raise ChangeOrderError('Only a change order that is not approved can be revised; '
                               'raise a new change order for a further change.')
    if co.charge_id or _billed(co):
        raise ChangeOrderError('This change order was billed; raise a new change order instead.')
    new = ChangeOrder(organization=co.organization, client_org=co.client_org, project=co.project,
                      contract=co.contract, number=f'{co.number.split("-R")[0]}-R{co.revision + 1}',
                      revision=co.revision + 1, previous=co, title=(title or co.title).strip()[:200],
                      description=co.description if description is None else description.strip()[:5000],
                      amount=co.amount if amount is None else parse_amount(amount),
                      effective_date=effective_date or co.effective_date,
                      created_by=user if getattr(user, 'pk', None) else None)
    new.save()
    _close_approval(co, user, None, f'Superseded by revision {new.revision}.')
    ChangeOrder.objects.filter(pk=co.pk).update(status='superseded')
    _audit(user, new, 'create', f'Change order {new.number} revises {co.number}',
           {'previous': co.pk, 'previous_amount': str(co.amount)})
    return new


def _billed(co) -> bool:
    from psa.billing.billed import live_lines
    return live_lines('change_order').filter(source_id=str(co.pk)).exists()


@transaction.atomic
def dispute(co, user, reason):
    """The customer disputes a pending or approved change order (portal)."""
    from psa.models import ChangeOrder
    reason = (reason or '').strip()
    if not reason:
        raise ChangeOrderError('Tell us what you dispute.')
    co = ChangeOrder.objects.select_for_update().get(pk=co.pk)
    if co.status not in ('pending', 'approved'):
        raise ChangeOrderError('Only a pending or approved change order can be disputed.')
    if co.charge_id or _billed(co):
        raise ChangeOrderError('This change order is already on an invoice; please dispute the invoice.')
    _close_approval(co, user, None, f'Disputed by the customer: {reason}')
    ChangeOrder.objects.filter(pk=co.pk).update(status='disputed', dispute_reason=reason[:5000],
                                                disputed_at=timezone.now())
    co.refresh_from_db()
    _audit(user, co, 'update', f'Customer disputed change order {co.number}: {reason}')
    return co


@transaction.atomic
def resolve_dispute(co, user, *, reinstate, note):
    from psa.models import ChangeOrder
    co = ChangeOrder.objects.select_for_update().get(pk=co.pk)
    if co.status != 'disputed':
        raise ChangeOrderError('This change order is not disputed.')
    if not (note or '').strip():
        raise ChangeOrderError('Say how the dispute was resolved.')
    status = 'approved' if reinstate and co.decided_content_hash == co.content_hash else 'withdrawn'
    ChangeOrder.objects.filter(pk=co.pk).update(status=status, decision_note=note.strip()[:500])
    co.refresh_from_db()
    if status == 'approved' and co.contract_id:
        _agreement_charge(co, user)
    _audit(user, co, 'update', f'Dispute on change order {co.number} resolved: {status}: {note}')
    return co


@transaction.atomic
def withdraw(co, user, note=''):
    from psa.models import ChangeOrder
    co = ChangeOrder.objects.select_for_update().get(pk=co.pk)
    if co.status not in ('draft', 'pending', 'declined'):
        raise ChangeOrderError('Only a change order that is not approved can be withdrawn.')
    _close_approval(co, user, None, f'Withdrawn. {note}'.strip())
    ChangeOrder.objects.filter(pk=co.pk).update(status='withdrawn', decision_note=(note or '')[:500])
    co.refresh_from_db()
    _audit(user, co, 'update', f'Change order {co.number} withdrawn' + (f': {note}' if note else ''))
    return co


@transaction.atomic
def create_amendment(co, user):
    """Link an agreement amendment document (contracts app) to the change order."""
    from contracts import services as contract_services
    from psa.models import ChangeOrder
    co = ChangeOrder.objects.select_for_update().get(pk=co.pk)
    if co.contract_id is None:
        raise ChangeOrderError('Amendment documents are for agreement change orders.')
    if co.amendment_document_id:
        return co.amendment_document
    src = co.contract.contract_documents.filter(status='signed').order_by('-signed_at').first()
    if src is None:
        raise ChangeOrderError('The agreement has no signed contract document to amend.')
    doc = contract_services.amend(src, user)
    ChangeOrder.objects.filter(pk=co.pk).update(amendment_document=doc)
    _audit(user, co, 'update', f'Amendment {doc.reference} of {src.reference} drafted for change order {co.number}')
    return doc


def for_portal(client_org):
    """What the customer sees: title, description, amount, dates, status."""
    from psa.models import ChangeOrder
    return list(ChangeOrder.objects.filter(client_org=client_org).exclude(status__in=('draft', 'superseded'))
                .select_related('project', 'contract').order_by('-created_at', '-pk'))
