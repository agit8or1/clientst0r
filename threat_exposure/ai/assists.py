"""OPTIONAL AI: the section 25 text assists (118.26).

Each assist is an on-demand action (explicit POST) that stores an AIDraft:
executive summary, plain-English explanation, technician and customer
recommendations, documentation gaps, evidence summary, remediation planning,
QBR narrative, customer communication draft, score-change explanation and
prioritised confirmed findings. The facts are the stored score results
("Why this score?" breakdowns), the answered controls, confirmed findings and
recent evidence of the customer; every draft lists the records it cites,
and a citation the facts did not contain fails the draft. A customer
communication is a draft only: there is no code path that sends it. Reports
(118.23) reuse the stored drafts.
"""
from __future__ import annotations

from .. import audit
from . import core

TASKS = {
    'executive_summary': 'Write an executive summary of the customer\'s security risk for a business owner.',
    'explanation': 'Explain in plain English what the current risk score means and what drives it.',
    'technician_recommendations': 'Recommend technical next steps for the MSP technician, most risk-reducing '
                                  'first.',
    'customer_recommendations': 'Recommend actions in business language the customer can decide on.',
    'documentation_gaps': 'List what is not documented or still unknown in the assessment, most important first.',
    'evidence_summary': 'Summarise the evidence recorded for the answered controls, noting stale or '
                        'self-reported evidence.',
    'remediation_plan': 'Propose a remediation sequence for the open gaps, grouped into phases.',
    'qbr_narrative': 'Draft a quarterly business review narrative about security posture and progress.',
    'customer_communication': 'Draft a message to the customer about their security posture. It is a draft '
                              'for a technician to edit; it will not be sent automatically.',
    'score_change': 'Explain why the score changed between the previous and the current result. Distinguish '
                    'posture changes from methodology changes (configuration revision or model version).',
    'finding_priorities': 'Prioritise the confirmed open findings and say why.',
}
KINDS = tuple(TASKS)
CONFIRMED_FINDING_STATUSES = ('confirmed', 'assigned', 'scheduled', 'in_progress', 'awaiting_customer',
                              'awaiting_vendor', 'pending_verification', 'accepted_risk', 'reopened')
SCHEMA = '{"text": "<plain text with short headings and bullet points, at most 400 words>", "refs": ["<ref>"]}'


def _score_facts(org, book, data):
    from ..models import ScoreResult
    results = list(ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk')[:2])
    out = []
    for r in results:
        ref = book.add('score_result', r.pk, f'Score result {r.computed_at:%Y-%m-%d %H:%M}')
        bd = r.breakdown or {}
        cats = [{'category': c.get('category'), 'label': c.get('label'), 'score': c.get('score'),
                 'top_gaps': [{'name': n.get('name'), 'state': n.get('state'), 'gap': n.get('gap')}
                              for n in (c.get('controls') or [])[:5]]}
                for c in (bd.get('categories') or [])[:13]]
        out.append({'ref': ref, 'final_score': r.final_score, 'engine_score': r.engine_score,
                    'insufficient_data': r.insufficient_data, 'provisional': r.provisional,
                    'completeness': float(r.completeness) if r.completeness is not None else None,
                    'confidence': float(r.confidence) if r.confidence is not None else None,
                    'model_version': r.model_version, 'config_revision': r.config_revision,
                    'override_floor': r.override_floor, 'categories': cats,
                    'overrides': [o.get('key') for o in (bd.get('overrides') or [])][:10]})
    data['score_results'] = out


def _findings(org, book, data):
    from ..models import Finding
    # Confirmed findings only: new and under-review ones are not confirmed yet.
    rows = (Finding.objects.filter(organization=org, status__in=CONFIRMED_FINDING_STATUSES)
            .order_by('-risk_contribution', 'pk'))
    data['findings'] = [{'title': core.clean(f.title, 160), 'severity': f.severity, 'status': f.status,
                         'category': f.category,
                         'risk_contribution': float(f.risk_contribution) if f.risk_contribution is not None
                         else None, 'ref': book.add('finding', f.pk, f.title)}
                        for f in rows[:core.LIST_LIMIT]]


def _evidence(org, book, data):
    from ..models import Observation
    rows = (Observation.objects.filter(organization=org, superseded_by__isnull=True)
            .select_related('control').order_by('-observed_at')[:core.LIST_LIMIT])
    data['evidence'] = [{'control': getattr(o.control, 'title', ''), 'source': o.source,
                         'status': o.normalized_status, 'observed_at': o.observed_at.date().isoformat(),
                         'fresh': o.is_fresh(), 'ref': book.add('observation', o.pk,
                                                               f'{getattr(o.control, "title", "")} evidence')}
                        for o in rows]


def facts(user, org, kind):
    data, book = core.build_facts(user, org, onboarding=False)
    _score_facts(org, book, data)
    if kind in ('technician_recommendations', 'customer_recommendations', 'remediation_plan', 'finding_priorities',
                'executive_summary', 'qbr_narrative', 'customer_communication'):
        _findings(org, book, data)
    if kind in ('evidence_summary', 'documentation_gaps'):
        _evidence(org, book, data)
    return data, book


def run(user, org, kind, request=None):
    """Generate one assist draft. Returns the AIDraft (status ok, blocked or
    failed). Raises core.Refused when AI is off or not allowed."""
    from ..models import AIDraft, ScoreResult
    if kind not in TASKS:
        raise core.Refused('Unknown assist.')
    if not core.available(user, org):
        raise core.Refused('AI assistance is off, or you lack the "Draft with AI" permission.')
    data, book = facts(user, org, kind)
    system, user_text = core.prompt(TASKS[kind], data, SCHEMA)
    text, model_label, phash = core.call(user, org, system, user_text)
    draft = AIDraft(organization=org, kind=kind, model_label=model_label, prompt_version=core.PROMPT_VERSION,
                    payload_hash=phash, created_by=user, updated_by=user,
                    result=ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk').first())
    try:
        out = core.parse_json(text)
        body = out.get('text')
        refs = book.valid(out.get('refs'))
        if not isinstance(body, str) or not body.strip():
            raise core.BadOutput('The answer held no text.')
        if refs is None:
            raise core.BadOutput('The answer cited no records, or records the facts did not contain.')
        draft.status = 'ok'
        draft.text = body.strip()[:20000]
        draft.cited_records = refs
    except core.BadOutput as exc:
        core.log.warning('AI %s draft for %s rejected: %s', kind, org.pk, exc)
        draft.status = 'blocked' if 'blocked pattern' in str(exc) else 'failed'
        draft.detail = {'rejected': [{'item': 'answer', 'reason': str(exc)[:300]}]}
    draft.save()
    audit.record(user, 'create', draft, f'AI draft: {draft.get_kind_display()} ({draft.get_status_display()})',
                 event='threat_ai_assist', request=request, extra={'kind': kind, 'model': model_label,
                                                                   'status': draft.status})
    return draft


def discard(user, draft, request=None):
    from .. import access
    if not access.has_perm(user, draft.organization, core.GENERATE_PERM):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied('Discarding AI drafts needs the "Draft with AI" permission.')
    draft.status = 'discarded'
    draft.updated_by = user
    draft.save(update_fields=['status', 'updated_by', 'updated_at'])
    audit.record(user, 'update', draft, 'AI draft discarded', event='threat_ai_draft_discarded', request=request)
    return draft
