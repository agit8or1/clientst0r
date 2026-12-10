"""What applies to this ticket, and where it came from (115.19, 115.20).

The ticket page shows one compact "Applies to this ticket" strip above the
Service Intelligence panel. It is loaded after the page (the ticket page's
query budget stays unchanged) from service_intelligence:ticket_policies and
answers, for the technician looking at the ticket:

* Reply rules — which communication rules apply to *their* replies, which of
  them hold a reply for supervisor approval, and where each came from
  (installation, queue, category, priority, role, technician, customer,
  contact); held replies waiting on this ticket.
* Checklists and process flows — each checklist template on the ticket with
  its version and how it got there (the customer's support policy for this
  ticket type or queue, or added on the ticket), branches, and steps waiting
  for an approval.
* Closure requirements — each requirement and the scope that decided it.
* SLA targets — the response and resolution targets of the ticket's priority
  and where they come from (the customer's own or a parent customer's
  override, the active contract, or the priority default), the precedence of
  psa.sla.compute_due_dates.

Edit links appear only for people allowed to change that setting, using the
same permission helpers the edit pages use; everyone else gets the read-only
explanation (Why these rules?, the template, the closure preview). Nothing
here is AI: it works with AI switched off. MSP staff only; the caller resolves
the ticket through the user's ticket scope.
"""
from __future__ import annotations

import logging

from django.urls import NoReverseMatch, reverse

logger = logging.getLogger('service_intelligence.ticket_policies')


def _url(name, *args, query=''):
    try:
        return reverse(name, args=args) + query
    except NoReverseMatch:
        return ''


def _minutes_label(minutes):
    if not minutes:
        return 'none'
    minutes = int(minutes)
    if minutes % 1440 == 0:
        days = minutes // 1440
        return f'{days} day{"s" if days != 1 else ""}'
    if minutes % 60 == 0:
        hours = minutes // 60
        return f'{hours} h'
    if minutes > 60:
        return f'{minutes // 60} h {minutes % 60} min'
    return f'{minutes} min'


# ---------------------------------------------------------------------------
# Reply rules (115.1) and held replies
# ---------------------------------------------------------------------------

def reply_rules(request, ticket):
    from . import communication as comm
    from .models.communication import LEVEL_APPROVAL, LEVEL_RANK, HeldReply
    user = request.user
    effective = comm.effective_rules(ticket, user)
    can_manage = comm.can_manage_rules(user)
    rules = []
    for er in sorted(effective, key=lambda e: -LEVEL_RANK.get(e.rule.level, 0)):
        rule = er.rule
        rules.append({
            'name': rule.name,
            'check': comm.CHECKERS[rule.rule_key].label,
            'level': rule.level,
            'level_label': rule.get_level_display(),
            'holds': rule.level == LEVEL_APPROVAL,
            'source': er.source,
            'edit_url': _url('service_intelligence:communication_rule_edit', rule.pk) if can_manage else '',
        })
    holds = [r for r in rules if r['holds']]
    pending = list(HeldReply.objects.filter(ticket=ticket, status='pending')
                   .select_related('ticket__organization').order_by('created_at', 'pk')[:50])
    decidable = sum(1 for h in pending if comm.can_approve(user, h))
    mine = sum(1 for h in pending if h.author_id == user.pk)
    return {
        'rules': rules,
        'hold_rules': holds,
        'held_pending': len(pending),
        'held_decidable': decidable,
        'held_mine': mine,
        'held_url': _url('service_intelligence:communication_held'),
        'why_url': _url('service_intelligence:communication_preview',
                        query=f'?ticket={ticket.ticket_number}'),
        'manage_url': _url('service_intelligence:communication_rules') if can_manage else '',
    }


# ---------------------------------------------------------------------------
# Checklists and process flows (115.7 / 115.8, 116.12)
# ---------------------------------------------------------------------------

def _policy_rules_by_family(ticket):
    """{template_family: PolicyChecklistRule} for the customer's active rules
    matching this ticket (customer360.policies.matching_rules)."""
    try:
        from customer360.policies import matching_rules
    except Exception:  # noqa: BLE001 — the support-policy module is optional here
        return {}
    out = {}
    for rule in matching_rules(ticket):
        out.setdefault(rule.template_family, rule)
    return out


def _rule_scope(rule):
    parts = []
    if rule.ticket_type_id:
        parts.append(f'ticket type {rule.ticket_type}')
    if rule.queue_id:
        parts.append(f'queue {rule.queue}')
    return ' and '.join(parts) or 'every ticket'


def checklists(request, ticket, items):
    from . import workflows as wf
    user = request.user
    groups = {}
    manual = 0
    for item in items:
        if item.source_template_id:
            groups.setdefault(item.source_template_id, []).append(item)
        else:
            manual += 1
    templates = {}
    if groups:
        from .models import ChecklistTemplate
        templates = {t.pk: t for t in ChecklistTemplate.objects.filter(pk__in=list(groups))}
    by_family = _policy_rules_by_family(ticket) if groups else {}
    policy_edit_url = ''
    if by_family:
        try:
            from customer360 import access
            from customer360.policies import EDIT_PERM
            if access.can_edit(request, ticket.organization, EDIT_PERM):
                policy_edit_url = _url('customer360:policy_detail', ticket.organization_id)
        except Exception:  # noqa: BLE001
            logger.exception('support policy permission check failed')
    rows = []
    for template_id, steps in groups.items():
        template = templates.get(template_id)
        version = steps[0].source_template_version or getattr(template, 'version', None)
        rule = by_family.get(getattr(template, 'family', None))
        if rule is not None:
            origin = f'Customer support policy ({_rule_scope(rule)})'
            origin_key = 'customer_policy'
        else:
            origin = 'Added on this ticket'
            origin_key = 'ticket'
        rows.append({
            'name': getattr(template, 'name', None) or 'Checklist template',
            'version': version,
            'steps': len(steps),
            'origin': origin,
            'origin_key': origin_key,
            'template_url': _url('service_intelligence:workflow_template_detail', template_id) if template else '',
            'policy_url': policy_edit_url if rule is not None else '',
        })
    awaiting = [i for i in items if i.requires_approval and not i.approved_at and not i.is_completed
                and i.status == 'pending']
    return {
        'templates': rows,
        'manual_steps': manual,
        'progress': wf.progress(items) if items else None,
        'has_branches': any(i.branch_on for i in items),
        'awaiting_approval': len(awaiting),
        'can_approve_steps': bool(awaiting) and wf.can_approve_step(user, ticket),
        'checklist_url': _url('service_intelligence:ticket_checklist', ticket.ticket_number),
        'flow_url': _url('service_intelligence:ticket_checklist', ticket.ticket_number, query='?view=flow'),
        'templates_url': _url('service_intelligence:workflow_template_list'),
    }


# ---------------------------------------------------------------------------
# Closure requirements (115.11)
# ---------------------------------------------------------------------------

def closure(request, ticket):
    from . import quality
    can_manage = quality.can_manage_policies(request.user)
    rows = []
    for req in quality.applied_requirements(ticket):
        policy = req['policy']
        rows.append({
            'title': req['title'],
            'source': req['source_label'] + (' — mandatory' if req['mandatory'] else ''),
            'edit_url': _url('service_intelligence:quality_policy_edit', policy.pk) if can_manage else '',
        })
    return {
        'requirements': rows,
        'readiness_url': _url('service_intelligence:quality_ticket', ticket.ticket_number),
        'manage_url': _url('service_intelligence:quality_policies') if can_manage else '',
    }


# ---------------------------------------------------------------------------
# SLA targets (psa.sla.compute_due_dates precedence)
# ---------------------------------------------------------------------------

def sla(request, ticket):
    priority = ticket.priority if ticket.priority_id else None
    if priority is None:
        return {'priority': '', 'targets': [], 'note': 'No priority set, so no SLA targets apply.'}
    user = request.user
    org = ticket.organization
    code = priority.code or ''
    targets = {
        'response': [int(priority.response_target_minutes or 0) or None, 'Priority default', ''],
        'resolution': [int(priority.resolution_target_minutes or 0) or None, 'Priority default', ''],
    }
    if user.is_superuser:
        default_url = _url('admin:psa_ticketpriority_change', priority.pk)
        for t in targets.values():
            t[2] = default_url
    from psa.models import Contract
    contract = Contract.for_ticket(ticket)
    if contract is not None and isinstance(contract.sla_matrix, dict):
        entry = contract.sla_matrix.get(code) or contract.sla_matrix.get(code.lower())
        if isinstance(entry, dict):
            for key in targets:
                try:
                    value = int(entry.get(f'{key}_minutes') or 0)
                except (TypeError, ValueError):
                    value = 0
                if value > 0:
                    targets[key] = [value, f'Contract: {contract.name}',
                                    _url('psa:contract_detail', contract.pk)]
    can_edit_customer = False
    if org is not None:
        from accounts.permission_utils import user_has_org_perm
        try:
            sources = org.sla_override_sources(code)
        except Exception:  # noqa: BLE001 — a malformed override never breaks the strip
            sources = {}
        for key in targets:
            hit = sources.get(f'{key}_minutes')
            if hit:
                value, source_org = hit
                own = source_org.pk == org.pk
                if user_has_org_perm(user, source_org, 'org_manage_settings'):
                    edit = _url('accounts:organization_sla_overrides', source_org.pk)
                else:
                    edit = ''
                targets[key] = [value, ('Customer: ' if own else 'Parent customer: ') + source_org.name, edit]
        can_edit_customer = user_has_org_perm(user, org, 'org_manage_settings')
    return {
        'priority': f'{priority.code} {priority.name}'.strip(),
        'targets': [{'label': 'First response' if k == 'response' else 'Resolution',
                     'value': _minutes_label(v[0]), 'source': v[1], 'edit_url': v[2]}
                    for k, v in targets.items()],
        'customer_sla_url': (_url('accounts:organization_sla_overrides', org.pk)
                             if org is not None and can_edit_customer else ''),
        'note': '',
    }


# ---------------------------------------------------------------------------

def _guard(name, fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001 — one broken part never hides the others
        logger.exception('ticket policies: %s failed', name)
        return {'error': True}


def summary(request, ticket, items=None):
    """Everything the strip shows. `items`: the ticket's checklist rows when
    the caller already read them."""
    if items is None:
        items = list(ticket.checklist_items.all())
    from .switches import ai_feature_enabled
    org = ticket.organization if ticket.organization_id else None
    ai_note = _guard('ai', lambda: {'on': ai_feature_enabled('automatic_internal_notes', organization=org)
                                    or ai_feature_enabled('troubleshooting_suggestions', organization=org)})
    return {
        'ticket': ticket,
        'replies': _guard('replies', lambda: reply_rules(request, ticket)),
        'checklists': _guard('checklists', lambda: checklists(request, ticket, items)),
        'closure': _guard('closure', lambda: closure(request, ticket)),
        'sla': _guard('sla', lambda: sla(request, ticket)),
        'ai_notes': bool(ai_note.get('on')),
    }
