"""OPTIONAL AI wording for the technician handoff summary (roadmap 52.22).

Starts from the non-AI summary (psa/handoff.build_handoff) and asks the model
to rewrite it as a short note for the next technician. Same pipeline as the
other ticket AI features: master switch (psa_ai_enabled), subject blocklist,
per-user rate limit, daily token quota, the customer's AI policy (model, key,
budget and sharing rules) through the AI gateway, and the output filter.

What reaches the model: ticket number, subject, status, priority, age, SLA,
public replies and updates, open checklist items, and devices only as far as
the customer's sharing rules allow. Internal notes, device output and
time-entry notes are withheld (the summary marks them ``withhold``);
contact names and hostnames are masked unless shared; every string is
sanitised and wrapped as untrusted. Each wording is stored as an
AISuggestion(kind='handoff') for the audit trail; nothing is sent anywhere.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path

from . import policy_call
from .guardrails import (output_passes_filter, quota_exceeded, record_usage, sanitize_input,
                         subject_is_blocked, user_rate_exceeded, wrap_user_content)
from .reply_generator import SafetyFailure, prepare_policy_call, split_system_prompt

logger = logging.getLogger('psa_ai.handoff_generator')

SYSTEM_PROMPT_PATH = Path(__file__).resolve().parent.parent / 'prompts' / 'system_handoff.md'
KIND = 'handoff'


def _prompt_version():
    from .prompt_versions import prompt_version
    return prompt_version(SYSTEM_PROMPT_PATH.name)


def handoff_prompt(ticket, summary, policy):
    """The wrapped prompt text for `summary` under the customer's sharing
    rules. Public so the withholding can be tested without a model call."""
    from .tenant_rules import sharing_rules
    from .troubleshoot import _Masker, _contact_names
    rules = sharing_rules(policy)
    hosts = [d['hostname'] for d in summary['devices']] + [d['name'] for d in summary['devices']]
    names = _contact_names(ticket) if hasattr(ticket, 'requester_name') else []
    names += [a['by'] for a in summary['actions'] if a.get('by')]
    mask = _Masker(rules, names, hosts)

    def clean(text, n=300):
        return mask(sanitize_input(str(text or ''), max_chars=n), n)

    lines = [f"Ticket: {summary['number']}",
             f"Subject: {clean(summary['subject'])}",
             f"Status: {clean(summary['status'], 80)} | Priority: {clean(summary['priority'], 80)} | "
             f"Assigned: {clean(summary['assignee'], 120) if rules.contact_data else 'a technician'}",
             f"Age: {summary['age']} | SLA: {clean(summary['sla'], 80)}",
             'Last actions (newest first):']
    for a in summary['actions'] or []:
        when = f"{a['at']:%Y-%m-%d %H:%M}"
        if a.get('withhold'):
            lines.append(f"- {when} {a['kind']}: [withheld from AI]")
        else:
            lines.append(f"- {when} {a['kind']}: {clean(a['text'], 400)}")
    if not summary['actions']:
        lines.append('- none yet')
    lines.append('Open tasks:')
    lines += [f"- {clean(i['label'], 200)}" + ('' if i['required'] else ' (optional)')
              for i in summary['open_items']] or ['- none']
    if rules.device_data:
        lines.append('Devices:')
        for d in summary['devices']:
            host = clean(d['hostname'], 120) if rules.network_identifiers else ''
            lines.append(f"- {clean(d['name'], 120)}" + (f" ({d['type']}{', ' + host if host else ''})"
                                                         if d['type'] or host else ''))
        if not summary['devices']:
            lines.append('- none')
    return wrap_user_content('\n'.join(lines))


def latest_for(ticket):
    from psa_ai.models import AISuggestion
    return (AISuggestion.objects.filter(native_ticket=ticket, kind=KIND)
            .order_by('-created_at').first())


def generate_handoff_wording(ticket, *, user, request=None):
    """Persist and return one AISuggestion(kind='handoff'). SafetyFailure for
    refusals that leave no row (AI off, not a technician, limits, policy)."""
    from audit.models import AuditLog
    from core.models import SystemSetting
    from psa.handoff import build_handoff
    from psa_ai.models import AISuggestion

    ss = SystemSetting.get_settings()
    if not ss.psa_ai_enabled:
        raise SafetyFailure('PSA AI Assist is disabled in Settings.')
    summary = build_handoff(ticket, user)
    if summary is None:
        raise SafetyFailure('Handoff summaries are for technicians only.')
    org = ticket.organization

    def persist(state, body='', snapshot=None, model='', tin=0, tout=0):
        s = AISuggestion.objects.create(
            organization=org, native_ticket=ticket, kind=KIND, risk_level='low', review_state=state,
            model_name=model, confidence=Decimal('0.7') if state == 'draft' else 0,
            prompt_version=_prompt_version(), suggested_body=body, context_snapshot=snapshot or {},
            input_tokens=tin, output_tokens=tout, requested_by=user)
        AuditLog.log(user=user, action='ai_handoff_generated', organization=org,
                     object_type='psa_ai.AISuggestion', object_id=s.pk,
                     object_repr=f'AI handoff wording for {ticket.ticket_number}',
                     description=f'AI handoff wording: {state} (model={model or "—"}, tokens={tin}+{tout})',
                     success=state == 'draft', path=getattr(request, 'path', '') or '',
                     extra_data={'state': state, 'model': model, 'prompt_version': _prompt_version(),
                                 'input_tokens': tin, 'output_tokens': tout})
        return s

    blocked, reason = subject_is_blocked(ticket.subject or '', ss.psa_ai_blocked_subject_keywords or '')
    if blocked:
        return persist('blocked', snapshot={'reason': reason})
    over, reason = user_rate_exceeded(user, int(ss.psa_ai_per_user_rate_per_min or 0))
    if over:
        raise SafetyFailure(reason)
    over, reason = quota_exceeded(org, user, est_tokens=2500,
                                  org_limit=int(ss.psa_ai_daily_token_limit or 0),
                                  user_limit=int(ss.psa_ai_per_user_daily_limit or 0))
    if over:
        raise SafetyFailure(reason)

    policy, profile = prepare_policy_call(ticket, user)
    prompt = handoff_prompt(ticket, summary, policy)
    system = split_system_prompt(SYSTEM_PROMPT_PATH.read_text())
    model = policy_call.model_label(profile)
    try:
        body, tin, tout = policy_call.complete(ticket, policy, profile, system, prompt)
    except policy_call.PolicyRefused as exc:
        raise SafetyFailure(str(exc))
    except policy_call.ProviderFailed as exc:
        logger.warning('AI handoff call failed for ticket %s: %s', ticket.ticket_number, exc)
        return persist('failed', snapshot={'error': str(exc)[:500]}, model=model)
    body = (body or '').strip()
    record_usage(org, user, tin, tout)
    ok, reason = output_passes_filter(body)
    if not ok:
        return persist('blocked', snapshot={'reason': reason}, model=model, tin=tin, tout=tout)
    return persist('draft', body=body, model=model, tin=tin, tout=tout, snapshot={
        'actions': len(summary['actions']),
        'withheld': sum(1 for a in summary['actions'] if a.get('withhold')),
        'open_items': len(summary['open_items']), 'devices': len(summary['devices']),
    })
