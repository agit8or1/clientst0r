"""Customer support policies (116.10), critical instructions on tickets
(116.11) and policy checklists (116.12).

Reading
    current_policy(org)                 the current SupportPolicy or None
    sla_summary(org)                    targets per priority: default, contract, customer override
    authorized_requestors(org)          contacts holding the 116.4 "Authorized requestor" role
    ticket_notice(ticket, user)         what the ticket page, panel and mobile API show (ONE query)
    org_notice(org)                     the same for the new-ticket form (no ticket yet)

Writing (callers check permissions; every writer records an AuditLog entry)
    save_version(org, data, user)       a new version; the previous one stops being current
    acknowledge(ticket, user)           records that `user` read the critical instructions
    apply_policy_checklists(ticket)     attaches matching approved checklist templates (idempotent)

Closing: the attached steps are ordinary ticket checklist steps, so required
ones already block closing in psa.closeout.closeout_errors (52.28) and show in
Service Intelligence closure readiness (115.11). Nothing is re-implemented.
"""
from __future__ import annotations

import logging

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse

from . import access
from core.address_match import same_address
from core.client_ip import get_client_ip

logger = logging.getLogger('customer360.policies')

EDIT_PERM = access.DEFAULT_EDIT_PERM   # customer documentation, like the other Customer 360 records
HISTORY_LIMIT = 50


# -- audit ---------------------------------------------------------------------

def _audit(user, action, org, object_type, obj, description, request=None, **extra):
    from audit.models import AuditLog
    ip = path = None
    if request is not None:
        ip = get_client_ip(request) or None
        path = (request.path or '')[:500]
    AuditLog.log(user=user, action=action, organization=org, object_type=object_type,
                 object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255], description=description,
                 ip_address=ip, path=path or '', extra_data={'event': f'customer360_{object_type}_{action}', **extra})


# -- reading -------------------------------------------------------------------

def current_policy(org):
    from .models import SupportPolicy
    return (SupportPolicy.objects.filter(organization=org, is_current=True)
            .select_related(*[f'{k}_{t}' for k in ('onboarding', 'offboarding', 'provisioning', 'disposal')
                              for t in ('process', 'document')], 'created_by')
            .first())


def history(org):
    from .models import SupportPolicy
    return list(SupportPolicy.objects.filter(organization=org).select_related('created_by')
                .order_by('-version')[:HISTORY_LIMIT])


def authorized_requestors(org):
    from .models import ContactRole
    return [r.contact for r in ContactRole.objects.filter(organization=org, role=ContactRole.AUTHORIZED_REQUESTOR)
            .select_related('contact').order_by('contact__last_name', 'contact__first_name')]


def _active_contract(org):
    from django.utils import timezone
    from psa.models import Contract
    today = timezone.localdate()
    return (Contract.objects.filter(client_org=org, status='active', start_date__lte=today)
            .filter(Q(end_date__isnull=True) | Q(end_date__gte=today)).first())


def sla_summary(org):
    """Response / resolution targets per priority, read where they live: the
    priority default, the active contract's SLA matrix, and the customer's own
    SLA overrides (Organization.sla_overrides, inherited from a parent
    customer). Nothing is copied into the policy."""
    from psa.models import TicketPriority
    contract = _active_contract(org)
    matrix = contract.sla_matrix if contract is not None and isinstance(contract.sla_matrix, dict) else {}
    rows = []
    for p in TicketPriority.objects.order_by('sort_order', 'code'):
        entry = matrix.get(p.code) or matrix.get((p.code or '').lower())
        rows.append({
            'priority': p,
            'default': (p.response_target_minutes, p.resolution_target_minutes),
            'contract': (entry.get('response_minutes'), entry.get('resolution_minutes'))
            if isinstance(entry, dict) else None,
            'override': _pair(org.sla_override_for(p.code)),
        })
    return {'contract': contract, 'rows': rows}


def _pair(entry):
    if not isinstance(entry, dict):
        return None
    return (entry.get('response_minutes'), entry.get('resolution_minutes'))


def _requester_q(ticket):
    """ContactRole rows that make the ticket's requester authorized, or None
    when the ticket names no requester to check."""
    if ticket.contact_id:
        return Q(contact_id=ticket.contact_id)
    email = (ticket.requester_email or '').strip()
    if email:
        return same_address('contact__email', email)
    return None


def _requester_label(ticket):
    if ticket.contact_id and getattr(ticket, 'contact', None) is not None:
        return str(ticket.contact)
    return ticket.requester_name or ticket.requester_email or 'The requester'


def notice_flag_annotation():
    """{'c360_policy_flag': Exists(...)} for a Ticket queryset: does the
    ticket's customer have a current policy that could need a notice
    (critical instructions, or only authorized requestors). The ticket page
    adds it to the query that reads the ticket, so a customer without such a
    policy costs no query at all (core/tests/test_page_budgets.py)."""
    from .models import SupportPolicy
    worth = (Q(instructions_critical=True) & ~Q(technician_instructions='')) | Q(
        requestor_rule=SupportPolicy.REQUESTORS_AUTHORIZED)
    return {'c360_policy_flag': Exists(SupportPolicy.objects.filter(
        worth, organization_id=OuterRef('organization_id'), is_current=True))}


def ticket_notice(ticket, user):
    """What a technician must see on this ticket, or None.

    {'policy', 'critical' (text or ''), 'requester_not_authorized' (bool),
     'requester', 'acknowledged' (bool), 'ack_url', 'policy_url'}

    One query: the current policy with two EXISTS sub-queries (is the
    requester an authorized requestor; did `user` acknowledge it already);
    none when the ticket was read with notice_flag_annotation() and its
    customer has no such policy. Callers show it to MSP staff only."""
    from .models import ContactRole, PolicyInstructionAck, SupportPolicy
    if ticket is None or not ticket.organization_id:
        return None
    if getattr(ticket, 'c360_policy_flag', True) is False:
        return None   # read with notice_flag_annotation(): nothing to show, no query
    requester_q = _requester_q(ticket)
    qs = SupportPolicy.objects.filter(organization_id=ticket.organization_id, is_current=True)
    annotations = {'c360_acked': Exists(PolicyInstructionAck.objects.filter(
        ticket_id=ticket.pk, policy=OuterRef('pk'), user_id=getattr(user, 'pk', None)))}
    if requester_q is not None:
        annotations['c360_authorized'] = Exists(ContactRole.objects.filter(
            requester_q, organization_id=ticket.organization_id, role=ContactRole.AUTHORIZED_REQUESTOR))
    policy = (qs.annotate(**annotations)
              .only('pk', 'organization_id', 'version', 'requestor_rule', 'technician_instructions',
                    'instructions_critical', 'created_at').first())
    if policy is None:
        return None
    critical = policy.technician_instructions.strip() if policy.has_critical_instructions else ''
    not_authorized = bool(policy.requestor_rule == SupportPolicy.REQUESTORS_AUTHORIZED
                          and requester_q is not None and not policy.c360_authorized)
    if not critical and not not_authorized:
        return None
    return {
        'policy': policy,
        'critical': critical,
        'requester_not_authorized': not_authorized,
        'requester': _requester_label(ticket) if not_authorized else '',
        'acknowledged': bool(policy.c360_acked),
        'ack_url': reverse('customer360:policy_ack', args=[ticket.ticket_number]) if critical else '',
        'policy_url': reverse('customer360:policy_detail', args=[ticket.organization_id]),
    }


def notice_as_dict(notice):
    """The mobile API's view of ticket_notice (JSON-safe)."""
    if not notice:
        return None
    p = notice['policy']
    return {
        'policy_version': p.version,
        'critical_instructions': notice['critical'],
        'requester_not_authorized': notice['requester_not_authorized'],
        'requester': notice['requester'],
        'acknowledged': notice['acknowledged'],
        'can_acknowledge': bool(notice['critical']),
    }


def org_notice(org):
    """For the new-ticket form: the customer's critical instructions and,
    when only authorized requestors may ask for work, who they are."""
    from .models import SupportPolicy
    if org is None:
        return None
    policy = (SupportPolicy.objects.filter(organization=org, is_current=True)
              .only('pk', 'organization_id', 'version', 'requestor_rule', 'technician_instructions',
                    'instructions_critical').first())
    if policy is None:
        return None
    critical = policy.technician_instructions.strip() if policy.has_critical_instructions else ''
    restricted = policy.requestor_rule == SupportPolicy.REQUESTORS_AUTHORIZED
    if not critical and not restricted:
        return None
    return {'policy': policy, 'critical': critical, 'restricted': restricted,
            'requestors': authorized_requestors(org) if restricted else [],
            'organization': org}


# -- writing -------------------------------------------------------------------

def _value(policy, field):
    """A comparable value: the id for a link, the value otherwise."""
    if hasattr(policy, f'{field}_id'):
        return getattr(policy, f'{field}_id')
    return getattr(policy, field)


@transaction.atomic
def save_version(org, data, user, *, change_note='', request=None):
    """Add version N+1 of `org`'s policy from `data` (field -> value, the
    SupportPolicy.POLICY_FIELDS) and make it current. Returns (policy,
    changed field names). Nothing is written when nothing changed."""
    from .models import SupportPolicy
    previous = (SupportPolicy.objects.select_for_update().filter(organization=org, is_current=True).first())
    new = SupportPolicy(organization=org, created_by=user, change_note=(change_note or '')[:255])
    for field in SupportPolicy.POLICY_FIELDS:
        setattr(new, field, data.get(field, getattr(previous, field) if previous else getattr(new, field)))
    changed = [f for f in SupportPolicy.POLICY_FIELDS
               if previous is None or _value(previous, f) != _value(new, f)]
    if previous is not None and not changed:
        return previous, []
    last = SupportPolicy.objects.filter(organization=org).order_by('-version').values_list('version', flat=True).first()
    new.version = (last or 0) + 1
    if previous is not None:
        previous.is_current = False
        previous.save(update_fields=['is_current'])
    new.is_current = True
    new.save()
    _audit(user, 'create' if previous is None else 'update', org, 'support_policy', new,
           f'Support policy of {org.name} saved as version {new.version}.', request=request,
           version=new.version, previous_version=getattr(previous, 'version', None), fields=changed,
           change_note=new.change_note)
    return new, changed


def acknowledge(ticket, user, *, request=None):
    """Record that `user` read the current critical instructions on `ticket`.
    Returns the acknowledgment (existing or new), or None when there is
    nothing critical to acknowledge."""
    from .models import PolicyInstructionAck
    policy = current_policy(ticket.organization)
    if policy is None or not policy.has_critical_instructions:
        return None
    existing = PolicyInstructionAck.objects.filter(ticket=ticket, policy=policy, user=user).first()
    if existing is not None:
        return existing
    try:
        with transaction.atomic():
            ack = PolicyInstructionAck.objects.create(organization_id=ticket.organization_id, ticket=ticket,
                                                      policy=policy, user=user)
    except IntegrityError:
        return PolicyInstructionAck.objects.filter(ticket=ticket, policy=policy, user=user).first()
    _audit(user, 'update', ticket.organization, 'support_policy_ack', ack,
           f'Critical instructions of support policy v{policy.version} acknowledged on {ticket.ticket_number}.',
           request=request, ticket=ticket.ticket_number, policy_version=policy.version)
    return ack


# -- 116.12 policy checklists ----------------------------------------------------

def applicable_template(rule):
    """The approved, active version of the rule's template family, or None
    (a family with only drafts or retired versions is never applied)."""
    from service_intelligence.models import ChecklistTemplate
    return (ChecklistTemplate.objects.filter(family=rule.template_family, status=ChecklistTemplate.STATUS_APPROVED,
                                             is_active=True).order_by('-version').first())


def matching_rules(ticket):
    from .models import PolicyChecklistRule
    rules = (PolicyChecklistRule.objects.filter(organization_id=ticket.organization_id, is_active=True)
             .filter(Q(ticket_type__isnull=True) | Q(ticket_type_id=ticket.ticket_type_id))
             .filter(Q(queue__isnull=True) | Q(queue_id=ticket.queue_id)))
    return list(rules)


def apply_policy_checklists(ticket, user=None, *, request=None, rules=None):
    """Attach every matching rule's approved template to `ticket` through
    Service Intelligence's own apply_template (115.7). Idempotent: a family
    already on the ticket (any version) is skipped. Returns the templates
    applied. Never raises: a failing template is logged and skipped."""
    from service_intelligence import workflows as wf
    applied = []
    rules = matching_rules(ticket) if rules is None else rules
    if not rules:
        return applied
    present = set(ticket.checklist_items.filter(source_template__isnull=False)
                  .values_list('source_template__family', flat=True))
    for rule in rules:
        if rule.template_family in present:
            continue
        template = applicable_template(rule)
        if template is None:
            continue
        try:
            wf.apply_template(ticket, template, user=user, request=request)
        except wf.WorkflowRuleError as exc:
            logger.info('Policy checklist %s not applied to %s: %s', template.pk, ticket.ticket_number, exc)
            continue
        except Exception:  # noqa: BLE001 — a template problem never blocks the ticket
            logger.exception('Policy checklist %s failed on %s', template.pk, ticket.ticket_number)
            continue
        present.add(rule.template_family)
        applied.append(template)
    if applied:
        _audit(user, 'update', ticket.organization, 'support_policy_checklist', ticket,
               f'Support policy attached {len(applied)} checklist template(s) to {ticket.ticket_number}.',
               request=request, ticket=ticket.ticket_number,
               templates=[{'id': t.pk, 'name': t.name, 'version': t.version} for t in applied])
    return applied


# -- customer page section --------------------------------------------------------

def section_visible(request, org):
    """Cheap: the permission memo, then at most one exists()."""
    if not access.can_view(request, org):
        return False
    if access.can_edit(request, org, EDIT_PERM):
        return True
    from .models import SupportPolicy
    return SupportPolicy.objects.filter(organization=org).exists()


def _sla_edit_url(request, org):
    """Link to the customer's SLA override form (accounts), for users with the
    same right as the customer edit form (org_manage_settings)."""
    from accounts.permission_utils import user_has_org_perm
    if not access.is_staff(request.user) or not user_has_org_perm(request.user, org, 'org_manage_settings'):
        return ''
    return reverse('accounts:organization_sla_overrides', args=[org.pk])


def section_context(request, org):
    from .models import PolicyChecklistRule
    from .overview import business_hours
    from .verification import verification_for
    policy = current_policy(org)
    can_edit = access.can_edit(request, org, EDIT_PERM)
    return {
        'policy': policy,
        'verification': verification_for(policy) if policy is not None else None,
        'hours': business_hours(org),
        'sla': sla_summary(org),
        'requestors': authorized_requestors(org),
        'rules': list(PolicyChecklistRule.objects.filter(organization=org).select_related('ticket_type', 'queue')),
        'can_edit': can_edit,
        'detail_url': reverse('customer360:policy_detail', args=[org.pk]),
        'edit_url': reverse('customer360:policy_edit', args=[org.pk]) if can_edit else '',
        'sla_edit_url': _sla_edit_url(request, org),
        'return_to': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=policy',
    }


# -- Service Intelligence ticket panel (115.15) ------------------------------------

def panel_visible(request, ticket):
    """Query-free: the panel decides visibility on every ticket page."""
    return access.is_staff(request.user)


def panel_context(request, ticket, page):
    from .models import PolicyChecklistRule
    if not access.is_staff(request.user):
        return {'c360_policy': None}
    policy = current_policy(ticket.organization)
    rules = [r for r in PolicyChecklistRule.objects.filter(organization_id=ticket.organization_id, is_active=True)
             .select_related('ticket_type', 'queue') if r.matches(ticket)]
    return {'c360_policy': {
        'policy': policy,
        'notice': ticket_notice(ticket, request.user),
        'rules': rules,
        'detail_url': reverse('customer360:policy_detail', args=[ticket.organization_id]),
        'next': reverse('psa:ticket_detail', args=[ticket.ticket_number]),
    }}
