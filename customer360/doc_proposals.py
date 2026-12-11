"""116.24: propose a documentation update from a ticket.

    targets_for(request, ticket, context=None)   records offered on the form
    resolve_target(org, key, pk)                  (record, rule) or ValueError
    create(request, ticket, ...)                  a pending proposal + its review
    may_review(request, proposal)                 reviewer check (no side effects)
    decide(request, proposal, approve, note)      approve / reject
    withdraw(request, proposal)                   the proposer takes it back

The review is the existing generic approval, psa.PSAApproval (kind
``change``, related_ticket = the ticket), so it is listed in the Approvals
queue and My Work. A decision taken there comes back through
``decide_from_approval`` so the same rules apply wherever it is taken:

* the reviewer holds the target record's own edit permission at the customer
  (the permission it was registered with in customer360.verification, plus
  its per-record rule, e.g. a document's own edit rule; ``docs_create`` for new
  documentation) and is inside the customer's reach;
* nobody approves their own proposal (superusers excepted, as in the
  Approvals queue);
* approving records the decision only. The record is changed by the reviewer
  through its own page; nothing is applied automatically.

The proposal names its ticket and the ticket shows its proposals (Customer
context panel section and an internal system note), so they are linked both
ways. Every step writes an AuditLog entry.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import access
from core.client_ip import get_client_ip

NEW_DOC_KEY = ''
NEW_DOC_PERM = 'docs_create'
NEW_DOC_LABEL = 'New documentation for this customer'
APPROVAL_OBJECT_TYPE = 'customer360.DocumentationProposal'
APPROVAL_KIND = 'change'


@dataclass(frozen=True)
class TargetRule:
    key: str
    label: str
    edit_perm: str
    organization_getter: Callable
    object_check: Optional[Callable] = None
    model: object = None


def _rule_for_key(key) -> Optional[TargetRule]:
    """Registered verifiable records (customer360.verification), vendor
    accounts included since 116.41; the explicit vendor rule below stays as a
    fallback when the registration is not loaded."""
    from .verification import registration_by_key
    reg = registration_by_key(key)
    if reg is not None:
        return TargetRule(key=reg.key, label=reg.label, edit_perm=reg.edit_perm,
                          organization_getter=reg.organization_getter, object_check=reg.object_check,
                          model=reg.model)
    if key == 'customer360.customervendoraccount':
        from . import vendor_accounts as va
        from .models import CustomerVendorAccount
        return TargetRule(key=key, label='Vendor account', edit_perm=va.EDIT_PERM,
                          organization_getter=lambda a: a.organization, model=CustomerVendorAccount)
    return None


def _key(obj):
    return f'{obj._meta.app_label}.{obj._meta.model_name}'


def resolve_target(org, key, pk):
    """(record, rule) for a proposal target of customer `org`; (None, None)
    for new documentation. ValueError for anything else (unknown kind,
    another customer's record, a global document, a missing record)."""
    if not key:
        return None, None
    rule = _rule_for_key(key)
    if rule is None:
        raise ValueError('That kind of record cannot receive documentation proposals.')
    try:
        obj = rule.model.objects.get(pk=int(pk))
    except (rule.model.DoesNotExist, TypeError, ValueError):
        raise ValueError('That record no longer exists.')
    if any(getattr(obj, f, False) for f in ('is_global', 'archived', 'is_archived', 'is_template')):
        raise ValueError('That record cannot receive documentation proposals.')
    owner = rule.organization_getter(obj)
    if owner is None or owner.pk != org.pk:
        raise ValueError('That record belongs to another customer.')
    return obj, rule


def target_url(proposal_or_key, obj=None):
    """Where the record is read and changed."""
    if obj is None:
        return ''
    key = proposal_or_key if isinstance(proposal_or_key, str) else proposal_or_key.target_key
    org_id = getattr(obj, 'organization_id', None)
    if key == 'docs.document':
        return reverse('docs:document_detail', args=[obj.slug])
    if key == 'customer360.customervendoraccount':
        from . import vendor_accounts as va
        return va.detail_path(obj)
    if key == 'customer360.customerdomain':
        return reverse('customer360:domain_detail', args=[obj.pk])
    if key == 'customer360.businessapplication':
        return reverse('customer360:app_detail', args=[obj.service.organization_id, obj.pk])
    if key == 'customer360.cloudservice':
        from . import cloud
        return cloud.detail_path(obj)
    if key == 'customer360.supportpolicy':
        return reverse('customer360:policy_detail', args=[org_id])
    tab = {'customer360.customerprofile': 'profile', 'customer360.contactrole': 'roles'}.get(key, '')
    if org_id:
        url = reverse('accounts:organization_detail', args=[org_id])
        return f'{url}?tab={tab}' if tab else url
    return ''


def pending_link(request, obj):
    """{'count', 'url'} for a record's pending proposals when the viewer may
    read the customer's proposals and there are any; None otherwise. One query
    (the count) for a staff viewer of a customer record; none for anyone else.
    Used on pages outside Customer 360's verification badge (documents;
    vendor accounts carry the badge since 116.41)."""
    org = getattr(obj, 'organization', None) if getattr(obj, 'organization_id', None) else None
    if org is None or getattr(obj, 'is_global', False) or not access.can_view(request, org):
        return None
    from .models import DocumentationProposal
    key = _key(obj)
    count = DocumentationProposal.objects.filter(
        organization=org, target_key=key, target_id=obj.pk,
        status=DocumentationProposal.STATUS_PENDING).count()
    if not count:
        return None
    url = reverse('customer360:doc_proposal_list', args=[org.pk])
    return {'count': count, 'url': f'{url}?status=pending&target={key}&target_id={obj.pk}'}


def target_of(proposal):
    """The proposal's record, or None (new documentation, or gone)."""
    if not proposal.target_key:
        return None
    try:
        return resolve_target(proposal.organization, proposal.target_key, proposal.target_id)[0]
    except ValueError:
        return None


def targets_for(request, ticket, context=None):
    """[(value, label)] for the proposal form: new documentation, then the
    records the ticket's Customer context shows (the customer profile,
    support policy, vendor accounts, business applications, related
    documents). Value is "<key>:<pk>" ("new" for new documentation)."""
    from . import policies, ticket_context
    ctx = context if context is not None else ticket_context.build(request, ticket)
    out = [('new', NEW_DOC_LABEL)]
    if ctx.get('denied'):
        return out
    org = ticket.organization

    def add(obj, label):
        out.append((f'{_key(obj)}:{obj.pk}', label))

    profile = (ctx.get('profile') or {}).get('profile')
    if profile is not None:
        add(profile, 'Customer profile')
    policy = policies.current_policy(org)
    if policy is not None:
        add(policy, f'Support policy (v{policy.version})')
    for row in (ctx.get('vendors') or {}).get('rows', []):
        add(row['account'], f'Vendor account: {row["account"].vendor.name}')
    for app in (ctx.get('services') or {}).get('applications', []):
        add(app, f'Business application: {app.service.name}')
    for doc in (ctx.get('documents') or {}).get('rows', []):
        add(doc, f'Document: {doc.title}')
    return out


def parse_target(value):
    """"new" / "<key>:<pk>" -> (key, pk)."""
    value = (value or '').strip()
    if value in ('', 'new'):
        return NEW_DOC_KEY, None
    key, _sep, pk = value.rpartition(':')
    if not key or not pk.isdigit() or len(pk) > 18:
        raise ValueError('Choose a record.')
    return key, int(pk)


# -- audit ---------------------------------------------------------------------------

def _audit(request, action, proposal, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=proposal.organization,
                 object_type='documentation_proposal', object_id=proposal.pk, object_repr=str(proposal)[:255],
                 description=description[:1000], ip_address=get_client_ip(request) or None,
                 path=(request.path or '')[:500],
                 extra_data={'event': f'customer360_documentation_proposal_{action}',
                             'ticket': proposal.ticket_number, 'target': proposal.target_key or 'new',
                             'target_id': proposal.target_id, 'status': proposal.status, **extra})


def _ticket_note(ticket, user, body):
    if ticket is None:
        return
    from psa.models import TicketComment
    TicketComment.objects.create(ticket=ticket, author=user, body=body[:2000], is_internal=True, is_system=True)


# -- writing ---------------------------------------------------------------------------

def create(request, ticket, *, target_key, target_id, summary, proposed_change, reason=''):
    """A pending proposal for `ticket`'s customer and its review row. The
    caller has checked the proposer may see the ticket and the customer."""
    from psa.models import PSAApproval
    from .models import DocumentationProposal
    org = ticket.organization
    obj, rule = resolve_target(org, target_key, target_id)
    summary = (summary or '').strip()[:200]
    proposed_change = (proposed_change or '').strip()[:10000]
    if not summary or not proposed_change:
        raise ValueError('Say what should change and give the proposed update.')
    with transaction.atomic():
        proposal = DocumentationProposal.objects.create(
            organization=org, ticket=ticket, ticket_number=ticket.ticket_number,
            target_key=rule.key if rule else NEW_DOC_KEY, target_id=obj.pk if obj else None,
            target_label=(f'{rule.label}: {obj}' if rule else NEW_DOC_LABEL)[:255],
            summary=summary, proposed_change=proposed_change, reason=(reason or '').strip()[:4000],
            created_by=request.user)
        proposal.approval = PSAApproval.objects.create(
            organization=org, kind=APPROVAL_KIND, object_type=APPROVAL_OBJECT_TYPE, object_id=proposal.pk,
            object_repr=f'Documentation update #{proposal.pk}', requested_by=request.user,
            request_comment=summary, related_ticket=ticket)
        proposal.save(update_fields=['approval'])
    _ticket_note(ticket, request.user, f'Documentation update proposed (#{proposal.pk}) for '
                                       f'{proposal.target_label}: {summary}')
    _audit(request, 'create', proposal, f'Documentation update proposed from {ticket.ticket_number} for '
                                        f'{proposal.target_label}.', approval=proposal.approval_id)
    return proposal


def review_perm(proposal):
    if not proposal.target_key:
        return NEW_DOC_PERM
    rule = _rule_for_key(proposal.target_key)
    return rule.edit_perm if rule else access.DEFAULT_EDIT_PERM


def may_review(request, proposal) -> bool:
    """Reviewer rule, without the self-approval check (see decide)."""
    if not access.can_edit(request, proposal.organization, review_perm(proposal)):
        return False
    if proposal.target_key:
        rule = _rule_for_key(proposal.target_key)
        obj = target_of(proposal)
        if rule is None or obj is None:
            return False
        if rule.object_check is not None and not rule.object_check(request, obj):
            return False
    return True


def decide(request, proposal, approve, note='', *, from_approval=False):
    """Approve or reject a pending proposal. PermissionDenied when the user
    may not review it (or proposed it); ValueError when it is not pending."""
    from .models import DocumentationProposal
    if not proposal.is_pending:
        raise ValueError('This proposal has already been decided.')
    if not may_review(request, proposal):
        raise PermissionDenied('Your role may not change this record, so you cannot review its proposals.')
    if proposal.created_by_id == request.user.pk and not request.user.is_superuser:
        raise PermissionDenied('You proposed this update, so someone else has to review it.')
    note = (note or '').strip()[:4000]
    with transaction.atomic():
        locked = DocumentationProposal.objects.select_for_update().get(pk=proposal.pk)
        if not locked.is_pending:
            raise ValueError('This proposal has already been decided.')
        proposal.status = DocumentationProposal.STATUS_APPROVED if approve else DocumentationProposal.STATUS_REJECTED
        proposal.reviewed_by = request.user
        proposal.reviewed_at = timezone.now()
        proposal.review_note = note
        proposal.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note'])
        approval = proposal.approval
        if approval is not None and approval.status == 'pending':
            approval.decide(user=request.user, approved=bool(approve), comment=note)
    verb = 'approved' if approve else 'rejected'
    _ticket_note(proposal.ticket, request.user,
                 f'Documentation update #{proposal.pk} {verb}' + (f': {note}' if note else '.'))
    _audit(request, 'update', proposal, f'Documentation update #{proposal.pk} for {proposal.target_label} {verb}.',
           decision=verb, via='approvals' if from_approval else 'proposal')
    return proposal


def withdraw(request, proposal):
    from .models import DocumentationProposal
    if not proposal.is_pending:
        raise ValueError('This proposal has already been decided.')
    if proposal.created_by_id != request.user.pk:
        raise PermissionDenied('Only the person who proposed it can withdraw it.')
    with transaction.atomic():
        proposal.status = DocumentationProposal.STATUS_WITHDRAWN
        proposal.reviewed_at = timezone.now()
        proposal.save(update_fields=['status', 'reviewed_at'])
        approval = proposal.approval
        if approval is not None and approval.status == 'pending':
            approval.status = 'cancelled'
            approval.decided_at = timezone.now()
            approval.decision_comment = 'Withdrawn by the proposer.'
            approval.save(update_fields=['status', 'decided_at', 'decision_comment'])
    _ticket_note(proposal.ticket, request.user, f'Documentation update #{proposal.pk} withdrawn.')
    _audit(request, 'update', proposal, f'Documentation update #{proposal.pk} withdrawn.', decision='withdrawn')
    return proposal


def decide_from_approval(request, approval, approve, note=''):
    """psa.views.approval_decide hands documentation proposals here, so the
    Approvals queue applies the reviewer rule too."""
    from .models import DocumentationProposal
    proposal = (DocumentationProposal.objects.select_related('organization', 'ticket', 'approval')
                .filter(pk=approval.object_id, organization_id=approval.organization_id).first())
    if proposal is None:
        raise ValueError('The documentation proposal behind this approval no longer exists.')
    if not access.can_view(request, proposal.organization):
        raise PermissionDenied('This customer is outside your reach.')
    return decide(request, proposal, approve, note, from_approval=True)
