"""Assessment services: starter template, answers, findings, estimates, quote lines.

Estimates are computed from stored findings with Decimal money (core.money) and
the pricing app's resolver. Nothing here sends, bills or approves anything.
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from core.money import line_total, money

from .models_assessment import (
    AssessmentAnswer,
    AssessmentEstimate,
    AssessmentEstimateLine,
    AssessmentFinding,
    AssessmentRule,
    AssessmentServiceMap,
    AssessmentTemplate,
)

SEVERITY_ORDER = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3, 'info': 4}
UNKNOWN = AssessmentAnswer.UNKNOWN

_YNU = 'yes_no_unknown'


def _q(key, label, qtype=_YNU, **kw):
    return dict(key=key, label=label, type=qtype, **kw)


STARTER_SECTIONS = [
    {'key': 'business', 'title': 'Business profile', 'questions': [
        _q('users', 'How many people use computers?', 'number'),
        _q('locations', 'How many locations?', 'number'),
        _q('regulated', 'Is the business subject to compliance requirements?'),
    ]},
    {'key': 'endpoints', 'title': 'Endpoints', 'questions': [
        _q('workstations', 'How many workstations and laptops?', 'number'),
        _q('endpoint_protection', 'Is managed endpoint protection on every device?'),
        _q('patching', 'Are operating systems patched on a schedule?'),
    ]},
    {'key': 'servers', 'title': 'Servers', 'questions': [
        _q('servers', 'How many servers?', 'number'),
        _q('server_monitoring', 'Are servers monitored?'),
    ]},
    {'key': 'network', 'title': 'Network', 'questions': [
        _q('firewalls', 'How many firewalls?', 'number'),
        _q('firewall_managed', 'Are firewalls managed and updated?'),
    ]},
    {'key': 'applications', 'title': 'Applications', 'questions': [
        _q('line_of_business', 'Are there line-of-business applications that need support?'),
    ]},
    {'key': 'security', 'title': 'Security', 'questions': [
        _q('mfa', 'Is multi-factor authentication enforced for e-mail and remote access?'),
        _q('awareness_training', 'Is security awareness training provided?'),
    ]},
    {'key': 'backup', 'title': 'Backup', 'questions': [
        _q('backup', 'Are backups running and tested?'),
        _q('backup_offsite', 'Is a copy of the backups kept off-site?'),
    ]},
    {'key': 'support', 'title': 'Current IT support', 'questions': [
        _q('it_support', 'Who supports IT today?', 'choice',
           choices=['none', 'in_house', 'other_provider', 'break_fix']),
    ]},
    {'key': 'financial', 'title': 'Business and financial', 'questions': [
        _q('it_budget_known', 'Is there a known annual IT budget?'),
    ]},
]


def _r(key, title, severity, q, op, value, service, label, qty_q='', detail='', rec=''):
    return dict(key=key, title=title, severity=severity, question_key=q, operator=op, value=value,
                service_key=service, service_label=label, quantity_question_key=qty_q,
                detail=detail, recommendation=rec)


STARTER_RULES = [
    _r('no-edr', 'Endpoints are not fully protected', 'high', 'endpoint_protection', 'ne', 'yes',
       'managed-endpoint', 'Managed endpoint protection (per device)', 'workstations',
       'Not every device runs managed protection.', 'Deploy managed endpoint protection.'),
    _r('no-patching', 'Patching is not scheduled', 'medium', 'patching', 'ne', 'yes',
       'patch-management', 'Patch management (per device)', 'workstations',
       'Operating systems are not patched on a schedule.', 'Enrol devices in patch management.'),
    _r('no-server-monitoring', 'Servers are not monitored', 'medium', 'server_monitoring', 'ne', 'yes',
       'server-monitoring', 'Server monitoring (per server)', 'servers',
       'Server failures may go unnoticed.', 'Monitor servers and alert on faults.'),
    _r('firewall-unmanaged', 'Firewalls are not managed', 'medium', 'firewall_managed', 'ne', 'yes',
       'firewall-management', 'Firewall management (per firewall)', 'firewalls',
       'Firewall firmware and rules are not reviewed.', 'Bring firewalls under management.'),
    _r('no-mfa', 'MFA is not enforced', 'critical', 'mfa', 'ne', 'yes',
       'mfa-rollout', 'MFA rollout (per user)', 'users',
       'Stolen passwords alone give access to e-mail and remote access.', 'Enforce MFA for every user.'),
    _r('no-training', 'No security awareness training', 'low', 'awareness_training', 'ne', 'yes',
       'awareness-training', 'Security awareness training (per user)', 'users',
       'Staff are not trained to spot phishing.', 'Provide recurring awareness training.'),
    _r('no-backup', 'Backups are not running or tested', 'critical', 'backup', 'ne', 'yes',
       'managed-backup', 'Managed backup (per server)', 'servers',
       'Data may not be recoverable after an incident.', 'Implement monitored, tested backups.'),
    _r('no-offsite-backup', 'No off-site backup copy', 'high', 'backup_offsite', 'ne', 'yes',
       'offsite-backup', 'Off-site backup copy (per server)', 'servers',
       'A site loss could destroy the only copies.', 'Keep an immutable off-site copy.'),
    _r('no-it-support', 'No dedicated IT support', 'medium', 'it_support', 'eq', 'none',
       'managed-service', 'Managed IT service (per user)', 'users',
       'Nobody is responsible for day-to-day IT.', 'Adopt a managed service plan.'),
]


@transaction.atomic
def install_starter_template(organization, user=None):
    """Create version 1 of the starter template once per MSP; returns the latest version."""
    existing = AssessmentTemplate.objects.filter(
        organization=organization, slug='technology-assessment').order_by('-version').first()
    if existing:
        return existing
    tpl = AssessmentTemplate.objects.create(
        organization=organization, slug='technology-assessment', name='Technology assessment',
        description='Business profile, endpoints, servers, network, applications, security, '
                    'backup, current IT support and financial questions.',
        sections=STARTER_SECTIONS, created_by=user)
    for spec in STARTER_RULES:
        AssessmentRule.objects.create(template=tpl, **spec)
    return tpl


def _norm_yes_no(question, raw):
    v = raw.lower()
    return (v, '') if v in ('yes', 'no') else ('', 'Answer yes, no or unknown.')


def _norm_number(question, raw):
    try:
        d = Decimal(raw)
    except InvalidOperation:
        return '', 'Enter a number or unknown.'
    if not d.is_finite() or d < 0:
        return '', 'Enter a number of zero or more.'
    return str(d.normalize() if d == d.to_integral() else d), ''


def _norm_choice(question, raw):
    return (raw, '') if raw in question.get('choices', []) else ('', 'Choose one of the listed options.')


_NORMALIZERS = {_YNU: _norm_yes_no, 'number': _norm_number, 'choice': _norm_choice}


def normalize_value(question, raw):
    """(value, error). Blank means unanswered; 'unknown' is explicit for every type."""
    raw = (raw or '').strip()
    if not raw:
        return '', ''
    if raw.lower() == UNKNOWN:
        return UNKNOWN, ''
    norm = _NORMALIZERS.get(question.get('type'))
    return norm(question, raw) if norm else (raw[:1000], '')


def _number(answer):
    if answer is None or answer.value in ('', UNKNOWN):
        return None
    try:
        return Decimal(answer.value)
    except InvalidOperation:
        return None


def rule_matches(rule, answer):
    value = answer.value if answer is not None else ''
    if rule.operator == 'unknown':
        return value in ('', UNKNOWN)
    # An unknown or missing answer never satisfies a comparison as "healthy" nor as a trigger.
    if value in ('', UNKNOWN):
        return rule.operator == 'ne'
    if rule.operator in ('eq', 'ne'):
        return (value == rule.value) == (rule.operator == 'eq')
    left, right = _number(answer), _dec(rule.value)
    if left is None or right is None:
        return False
    return {'gt': left > right, 'gte': left >= right, 'lt': left < right, 'lte': left <= right}[rule.operator]


def _dec(text):
    try:
        return Decimal(str(text))
    except InvalidOperation:
        return None


def finding_quantity(rule, answers):
    if not rule.quantity_question_key:
        return rule.quantity_fixed
    n = _number(answers.get(rule.quantity_question_key))
    return n if n is not None else rule.quantity_fixed


@transaction.atomic
def evaluate_findings(assessment):
    """Create or refresh findings from the answers; keeps each finding's include choice."""
    answers = {a.question_key: a for a in assessment.answers.all()}
    keep = set()
    for rule in assessment.template.rules.all():
        if not rule_matches(rule, answers.get(rule.question_key)):
            continue
        keep.add(rule.key)
        AssessmentFinding.objects.update_or_create(
            assessment=assessment, rule_key=rule.key,
            defaults=dict(rule=rule, severity=rule.severity, title=rule.title, detail=rule.detail,
                          recommendation=rule.recommendation, service_key=rule.service_key,
                          service_label=rule.service_label, quantity=finding_quantity(rule, answers)))
    assessment.findings.exclude(rule_key__in=keep).delete()
    return list(assessment.findings.all())


def _price_line(finding, mapping, client):
    item = mapping.get(finding.service_key)
    desc = (finding.service_label or finding.title)[:300]
    line = dict(finding=finding, description=desc, quantity=finding.quantity, price_book_item=item)
    if item is None:
        return dict(line, note='No price-book item is mapped to this service.')
    from pricing.services import resolve_price
    res = resolve_price(item, client=client, qty=finding.quantity)
    if res.missing or res.unit_price is None:
        return dict(line, note=(res.reason or 'No price available.')[:300])
    unit = money(res.unit_price)
    return dict(line, unit_price=unit, line_total=line_total(finding.quantity, unit),
                unit_cost=res.unit_cost, list_price=res.list_price)


@transaction.atomic
def build_estimate(assessment, user=None):
    """Price the included findings. Unpriced lines stay visible and are never counted as zero cost."""
    client = assessment.opportunity.client_org
    maps = {m.service_key: m.price_book_item for m in AssessmentServiceMap.objects.filter(
        organization=assessment.organization).select_related('price_book_item')}
    est = AssessmentEstimate.objects.create(assessment=assessment, created_by=user)
    total, unpriced = Decimal('0.00'), 0
    for f in assessment.findings.filter(included=True).exclude(service_key=''):
        spec = _price_line(f, maps, client)
        AssessmentEstimateLine.objects.create(estimate=est, **spec)
        if spec.get('line_total') is None:
            unpriced += 1
        else:
            total += spec['line_total']
    est.total, est.unpriced_count = total, unpriced
    est.save(update_fields=['total', 'unpriced_count'])
    return est


def add_estimate_lines_to_quote(estimate, quote):
    """Copy the selected, priced estimate lines onto a draft quote (existing line model)."""
    from psa.models import QuoteLineItem
    n = 0
    for i, ln in enumerate(estimate.lines.filter(is_selected=True, unit_price__isnull=False)):
        QuoteLineItem.objects.create(
            quote=quote, sort_order=i, description=ln.description, quantity=ln.quantity,
            unit_price=ln.unit_price, price_book_item=ln.price_book_item, unit_cost=ln.unit_cost,
            list_price_snapshot=ln.list_price, price_source='crm_assessment_estimate',
            price_resolved_at=timezone.now())
        n += 1
    quote.recompute_totals()
    return n


def sorted_findings(assessment):
    return sorted(assessment.findings.all(), key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.title))


def customer_summary(assessment):
    """Customer-safe data: findings, recommendations, selected totals; no cost, margin or internal notes."""
    est = assessment.estimates.first()
    lines = []
    if est is not None:
        lines = [dict(description=ln.description, quantity=ln.quantity, unit_price=ln.unit_price,
                      line_total=ln.line_total) for ln in est.lines.filter(is_selected=True)]
    return dict(
        title=assessment.title, client=assessment.opportunity.client_org.name,
        findings=[dict(severity=f.severity, title=f.title, detail=f.detail, recommendation=f.recommendation)
                  for f in sorted_findings(assessment)],
        lines=lines, total=sum((ln['line_total'] for ln in lines if ln['line_total'] is not None), Decimal('0.00')) if est else None,
        unpriced=sum(1 for ln in lines if ln['line_total'] is None))
