"""Texts written with AI (158, OPTIONAL AI).

Off by default, and the module works fully without it. A person starts every
call and sees before it exactly what is sent: figures and the policy's own
words, never names of customers, people, devices or sites, and never raw
records. The call goes through the customer's AI policy, its provider, its
budget and the usual redaction (psa_ai.services.policy_call).

The answer is only text. It never sets a class, a state, a date or a price,
and it is refused when it holds a figure that was not in the facts, or a claim
that something is broken that the facts don't make. A person has to approve it.
"""
from __future__ import annotations

import json
import re

from django.db import transaction
from django.utils import timezone

from . import access, plans, policies, readiness, switches
from .findings import exposure
from .models import AIText, MigrationPlan

PROMPT_VERSION = 'crypto-text-1'
GENERATE_PERM, APPROVE_PERM = 'crypto_generate_reports', 'crypto_publish_reports'
MAX_ANSWER, MAX_FIELD, MAX_ROWS = 6000, 600, 40

FOR_FINDING = ('explanation', 'customer_text', 'checklist', 'ticket_text', 'vendor_questions', 'guidance')
FOR_PLAN = ('plan_summary', 'comparison', 'project_summary', 'quote_text')
FOR_CUSTOMER = ('executive', 'business_review', 'documentation')
LABELS = dict(AIText.KINDS)

TASKS = {
    'explanation': 'Explain this finding to a technician who is new to cryptography.',
    'customer_text': 'Explain this finding to a business owner without technical terms. Do not cause alarm.',
    'checklist': 'Write a checklist for the work: preparation, change, check afterwards, way back. No commands.',
    'ticket_text': 'Write a ticket description: what was found, what has to be done, how it is checked afterwards.',
    'vendor_questions': 'Write questions to the vendor about support for the replacement. State nothing about the vendor.',
    'guidance': 'Explain what the policy text says and to whom it applies. Add no requirement of your own.',
    'executive': 'Write a summary for management: where the customer stands, what is not known, what comes next.',
    'business_review': 'Write a paragraph for a business review meeting: progress, open work, what is not known.',
    'documentation': 'Write a short section for the customer documentation about the state of its cryptography.',
    'plan_summary': 'Summarize this migration plan: order of the work, dates not met, what has to be cleared up.',
    'comparison': 'Compare the approaches in the facts, with advantages and disadvantages. Do not choose one.',
    'project_summary': 'Write a project description from this plan: goal, scope, phases, what is not included.',
    'quote_text': 'Write the introduction for a quote for this plan. Name prices only when they are in the facts.',
}
RULES = (
    'You write a draft for a managed service provider. A person checks it. You get facts as JSON.\n'
    '1. Use only these facts. Never add a figure, date, price, algorithm, product or requirement that is not in them.\n'
    '2. What the facts call unknown stays unknown. Never say that something is safe or compliant because it is unknown.\n'
    '3. Never say that an algorithm is broken or compromised unless the facts say so.\n'
    '4. Capability is not use: "can do" never means "is switched on".\n'
    '5. Decide nothing and approve nothing. Never describe an attack, and never give commands.\n'
    '6. Answer in plain text without a table, at most 400 words.'
)
CLAIMS = ('broken', 'compromised', 'cracked', 'insecure', 'hacked', 'breached')


STOPPED = 'The emergency stop is on. Nothing is written with AI until it is lifted.'


class Refused(Exception):
    """AI is off or not allowed, or the answer can't be used. The message is shown."""


def available(user, org) -> bool:
    return (switches.feature_enabled('ai_enabled') and not switches.suspended() and switches.scope_enabled(org.pk)
            and access.has_perm(user, org, 'crypto_view_findings') and access.has_perm(user, org, GENERATE_PERM))


def menu(user, org, kinds):
    return [(key, LABELS[key]) for key in kinds] if available(user, org) else []


# --- what is sent ------------------------------------------------------------------

def _clean(value):
    """Redacted and shortened text, at every depth."""
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(item) for item in value[:MAX_ROWS]]
    if isinstance(value, str):
        from psa_ai.services.evidence import redact
        return redact(value, max_chars=MAX_FIELD).replace('<<<', '').replace('>>>', '').strip()
    return value if value is None or isinstance(value, bool | int) else str(value)


def _finding(row):
    why, profile = row.explanation, policies.active(row.profile_key)
    return {
        'finding': f'CS-{row.number}', 'title': row.title, 'algorithm': row.algorithm_name, 'used for': row.get_purpose_display(),
        'class under the policy': row.get_level_display(), 'meaning': why.get('meaning', ''), 'why': why.get('why', ''),
        'policy': profile.title if profile else row.profile_key, 'policy version': row.profile_version,
        'policy applies to': profile.applicability if profile else '', 'policy text': why.get('note', ''),
        'what the policy asks': why.get('action', ''), 'source': (why.get('source') or {}).get('title', ''),
        'policy date': row.deadline.isoformat() if row.deadline else 'none stated',
        'date is only planned': bool(why.get('planned')), 'not known': why.get('missing', []),
        'places affected': row.impacts.filter(cleared_at=None).count(), 'state': row.get_status_display()}


def _customer(org):
    report, now = readiness.report(org, timezone.now()), timezone.localdate()
    profile = policies.profile_for(org)
    return {
        'day': now.isoformat(), 'policy': profile.title, 'policy applies to': profile.applicability,
        'open findings by class': {row['label']: row['all'] for row in exposure(org)},
        'assets with evidence': report['coverage']['covered'], 'assets': report['coverage']['assets'],
        'records that meet the policy': report['compliance']['compliant'], 'records': report['compliance']['records'],
        'records that can not be judged': report['compliance']['unknown'],
        'places that can do post-quantum or hybrid': report['metrics']['capable'],
        'places where it is switched on': report['metrics']['deployed'],
        'places where its use was seen': report['metrics']['verified'],
        'places left to migrate': report['metrics']['remaining']}


MONEY = ('known', 'monthly', 'first_year', 'unpriced')


def _work(phase, costs):
    keys = ('hours', 'price') if costs else ('hours',)
    return [{'title': work['title'], 'by': work['on'], **{key: work[key] or 'unknown' for key in keys}}
            for work in phase['work'][:MAX_ROWS]]


def _approaches(built, costs):
    return [{'approach': label, 'dates not met': len(item.unmet), 'serious findings left after a year': len(item.remaining),
             **({'known price in the first year': str(item.totals['first_year'])} if costs else {})}
            for _key, label, item in built]


def _calculated(plan):
    """(the approaches of a draft, the figures shown): the same as on the plan's page."""
    built, chosen = [], plan.approved_plan
    if plan.status == MigrationPlan.DRAFT:
        built = plans.scenarios(plan, plans.items(plan))
        chosen = plans.freeze(plan, next(item for key, _label, item in built if key == plan.scenario), plan.hourly_rate)
    if not chosen:
        raise Refused('This plan was withdrawn before it was approved.')
    return built, chosen


def _plan(plan, costs):
    built, chosen = _calculated(plan)
    found = {
        'approach': chosen['scenario'],
        'totals': {key: value for key, value in chosen['totals'].items() if costs or key not in MONEY},
        'phases': [{'phase': phase['label'], 'work': _work(phase, costs)} for phase in chosen['phases']],
        'dates not met': [f'{title}: {why}' for title, why in chosen['unmet']],
        'to clear up first': [f'{title}: {why}' for title, why in chosen['blockers']],
        'serious findings left after a year': len(chosen['remaining']), 'approaches': _approaches(built, costs)}
    if costs:
        found.update({'budget': 'none stated' if plan.budget is None else str(plan.budget), 'short by': chosen['shortfall']})
    return found


def facts(org, kind, finding=None, plan=None, costs=False):
    if kind in FOR_FINDING and finding is not None:
        found = _finding(finding)
    elif kind in FOR_PLAN and plan is not None:
        found = _plan(plan, costs)
    elif kind in FOR_CUSTOMER:
        found = _customer(org)
    else:
        raise Refused('This text needs a finding or a plan.')
    return _without_names(org, _clean(found))


def _without_names(org, value):
    """The name of the customer isn't needed, so it isn't sent, wherever someone wrote it."""
    body = json.dumps(value, ensure_ascii=False)
    name = json.dumps(org.name, ensure_ascii=False)[1:-1]
    return json.loads(re.sub(rf'(?<!\w){re.escape(name)}(?!\w)', 'the customer', body, flags=re.IGNORECASE)) if name else value


def prompt(kind, data):
    from psa_ai.services.guardrails import INJECTION_INSTRUCTIONS, wrap_user_content
    body = wrap_user_content(json.dumps(data, ensure_ascii=False, indent=1))
    return f'{RULES}\n{INJECTION_INSTRUCTIONS}', f'Task: {TASKS[kind]}\n\nFacts:\n{body}'


# --- the answer --------------------------------------------------------------------

_DATE = re.compile(r'\b\d{1,4}\.\d{1,2}\.\d{2,4}\b')
_NUMBER, _MARKER = re.compile(r'\d+(?:[.,]\d+)*'), re.compile(r'^\s*\d{1,2}[.)]\s', re.MULTILINE)


def _numbers(text):
    """Every figure, written one way: 1,200.00 is 1200, and a date is its three parts."""
    found = set()
    for number in _NUMBER.findall(_DATE.sub(lambda day: day.group().replace('.', ' '), text)):
        number = re.sub(r',(?=\d{3}(?!\d))', '', number).replace(',', '.')
        number = number.rstrip('0').rstrip('.') if '.' in number else number
        found.add(number.lstrip('0') or '0')
    return found


def problem(answer, data) -> str:
    """Why the answer can't be used, or ''."""
    from psa_ai.services.guardrails import output_passes_filter
    if not answer.strip():
        return 'The answer was empty.'
    if len(answer) > MAX_ANSWER:
        return 'The answer was too long.'
    if not output_passes_filter(answer)[0]:
        return 'The answer was held back by the output filter.'
    given = json.dumps(data, ensure_ascii=False)
    invented = sorted(_numbers(_MARKER.sub('', answer)) - _numbers(given))
    if invented:
        return f'The answer named figures that are not in the facts: {", ".join(invented[:5])}.'
    claims = [word for word in CLAIMS if re.search(rf'\b{word}\b', answer, re.IGNORECASE) and word not in given.lower()]
    return f'The answer claims something the facts don\'t say: {", ".join(claims)}.' if claims else ''


def write(user, org, kind, finding=None, plan=None, costs=False):
    """One call to the model. Returns the stored draft, or raises Refused."""
    from psa_ai.services import policy_call
    if switches.suspended():
        raise Refused(STOPPED)
    if not available(user, org):
        raise Refused('AI assistance is switched off or you may not use it here.')
    data = facts(org, kind, finding, plan, costs)
    try:
        policy, profile = policy_call.prepare_for_org(org, user)
        answer, _in, _out = policy_call.complete_for_org(org, policy, profile, *prompt(kind, data))
    except (policy_call.PolicyRefused, policy_call.ProviderFailed) as exc:
        raise Refused(str(exc)) from exc
    if switches.suspended():        # pressed while the model was writing
        raise Refused(f'{STOPPED} The answer was thrown away.')
    answer = (answer or '').strip()
    error = problem(answer, data)
    if error:
        raise Refused(f'{error} Nothing was stored. You can try again.')
    return AIText.objects.create(
        organization=org, kind=kind, finding=finding if kind in FOR_FINDING else None, plan=plan if kind in FOR_PLAN else None,
        text=answer, original=answer, facts=data, with_costs=costs and kind in FOR_PLAN,
        model_label=policy_call.model_label(profile), prompt_version=PROMPT_VERSION, created_by=user)


def change(row, user, text=None, status=None):
    """A person edits, approves or discards a draft. An approved text stays as it was approved."""
    with transaction.atomic():
        row = AIText.objects.select_for_update().get(pk=row.pk)
        if row.status == AIText.DISCARDED or (row.status == AIText.APPROVED and status != AIText.DISCARDED):
            raise Refused('This text was already decided.')
        if text is not None and row.status == AIText.DRAFT:
            if not text.strip():
                raise Refused('The text is empty.')
            row.text = text.strip()[:12000]
        if status:
            row.status, row.decided_by, row.decided_at = status, user, timezone.now()
        row.save()
    return row
