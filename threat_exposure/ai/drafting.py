"""OPTIONAL AI: "Generate assessment with AI" (118.26, owner direction 1).

The model drafts profile fields, data classifications, customer-wide control
states and coverage, and external-service details from the customer's
records and onboarding answers. The output is validated value by value
against the catalog and the allowed values:

* a value must cite references the facts contained;
* a control must be an active catalog control asked customer-wide; its state
  one of the technical states except *verified effective* and *not
  applicable*; coverage whole numbers with covered <= total;
* anything else in the answer (a score, a finding, evidence, a verification,
  an unknown field) is dropped.

Invalid values are dropped and logged (``AIDraft.detail['rejected']`` and the
``threat_exposure.ai`` logger), never stored. Valid values go through the
wizard answer path with provenance ``ai_suggested`` and their sources, which
never replaces an answer a person, a customer or an integration gave. The
engine computes the score from the answers; AI never sets it.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.dateparse import parse_date

from .. import audit, vocab
from ..wizard import answers, sections as S
from . import core

TASK = ('Draft answers for this customer\'s threat and exposure assessment from the facts. Draft only what the '
        'facts support; leave everything else out (unknown is better than a guess). For controls, give the '
        'technical state the records support and, for coverage controls, covered and total counts.')
SCHEMA = ('{"profile": {"<field>": {"value": ..., "refs": ["<ref>"]}}, '
          '"classifications": {"<class>": {"present": true|false, "refs": [...]}}, '
          '"controls": [{"key": "<control key>", "state": "<state>", "covered": int?, "total": int?, '
          '"reason": "...", "refs": [...]}], '
          '"services": [{"id": int, "exposure": "...", "public_access_purpose": "...", "refs": [...]}]}')
AI_STATES = tuple(k for k, _l in vocab.TECHNICAL_STATES if k not in answers.AI_FORBIDDEN_STATES)
PROFILE_TYPES = {
    'remote_employee_count': 'int', 'max_tolerable_downtime_hours': 'int', 'downtime_cost_per_hour': 'decimal',
    'operating_hours': 'text', 'internal_it_resources': 'text', 'continuity_requirements': 'text',
    'cyber_insurance_carrier': 'text', 'revenue_dependency': 'choice', 'has_cyber_insurance': 'bool',
    'cyber_insurance_renewal': 'date', 'regulatory_requirements': 'list',
}
EXPOSURES = {k for k, _l in vocab.EXPOSURE_CHOICES}
PURPOSES = {k for k, _l in vocab.PUBLIC_ACCESS_PURPOSES}


def catalog_controls(facts):
    out = {}
    for sec in S.SECTIONS.values():
        for c in S.controls_for(sec, facts):
            out[c.key] = c
    return out


def _profile_value(field, raw):
    kind = PROFILE_TYPES.get(field)
    if kind == 'int':
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0 or raw > 10_000_000:
            raise ValueError('not a whole number')
        return raw
    if kind == 'decimal':
        try:
            d = Decimal(str(raw))
        except InvalidOperation:
            raise ValueError('not a number')
        if d < 0 or d > Decimal('9999999999'):
            raise ValueError('out of range')
        return d.quantize(Decimal('0.01'))
    if kind == 'text':
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError('not text')
        return core.clean(raw, 255)
    if kind == 'choice':
        from ..models import BusinessProfile
        if raw not in {k for k, _l in BusinessProfile.REVENUE_DEPENDENCY} or raw == 'unknown':
            raise ValueError('not an allowed value')
        return raw
    if kind == 'bool':
        if not isinstance(raw, bool):
            raise ValueError('not yes or no')
        return raw
    if kind == 'date':
        d = parse_date(raw) if isinstance(raw, str) else None
        if d is None:
            raise ValueError('not a date')
        return d
    if kind == 'list':
        if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
            raise ValueError('not a list of names')
        return [core.clean(x, 100) for x in raw if x.strip()][:20]
    raise ValueError('not a field AI may draft')


def validate(output, org, book, facts):
    """(plan, rejected): plan = {'profile': ({field: value}, sources),
    'classifications': [(key, present, sources)], 'controls': [(control,
    values, sources)], 'services': [(svc, values, sources)]}."""
    from ..models import ExternalService
    rejected = []
    allowed_top = {'profile', 'classifications', 'controls', 'services'}
    for k in output:
        if k not in allowed_top:
            rejected.append({'item': str(k)[:60], 'reason': 'not something AI may draft (scores, findings, evidence '
                                                            'and verification are never taken from AI)'})
    plan = {'profile': ({}, []), 'classifications': [], 'controls': [], 'services': []}

    prof = output.get('profile') or {}
    if isinstance(prof, dict):
        values, sources = {}, []
        for field, item in prof.items():
            refs = book.valid(item.get('refs') if isinstance(item, dict) else None)
            if refs is None:
                rejected.append({'item': f'profile.{field}'[:80], 'reason': 'missing or unknown references'})
                continue
            try:
                values[field] = _profile_value(field, item.get('value'))
            except ValueError as exc:
                rejected.append({'item': f'profile.{field}'[:80], 'reason': str(exc)})
                continue
            sources += [s for s in refs if s not in sources]
        plan['profile'] = (values, sources)

    classes = output.get('classifications') or {}
    valid_classes = dict(vocab.DATA_CLASSIFICATIONS)
    if isinstance(classes, dict):
        for key, item in classes.items():
            refs = book.valid(item.get('refs') if isinstance(item, dict) else None)
            if key not in valid_classes:
                rejected.append({'item': f'class.{key}'[:80], 'reason': 'unknown data classification'})
            elif refs is None:
                rejected.append({'item': f'class.{key}', 'reason': 'missing or unknown references'})
            elif not isinstance(item.get('present'), bool):
                rejected.append({'item': f'class.{key}', 'reason': 'present must be true or false'})
            else:
                plan['classifications'].append((key, item['present'], refs))

    catalog = catalog_controls(facts)
    seen = set()
    for item in output.get('controls') or []:
        if not isinstance(item, dict):
            rejected.append({'item': 'controls[]', 'reason': 'not an object'})
            continue
        key = item.get('key')
        control = catalog.get(key) if isinstance(key, str) else None
        refs = book.valid(item.get('refs'))
        state = item.get('state')
        label = f'control.{key}'[:80]
        if control is None:
            rejected.append({'item': label, 'reason': 'not a customer-wide catalog control'})
        elif key in seen:
            rejected.append({'item': label, 'reason': 'duplicate'})
        elif refs is None:
            rejected.append({'item': label, 'reason': 'missing or unknown references'})
        elif state not in AI_STATES:
            rejected.append({'item': label, 'reason': f'state {str(state)[:30]!r} is not allowed for AI'})
        else:
            covered, total = item.get('covered'), item.get('total')
            values = {'state': state, 'evidence_summary': core.clean(item.get('reason') or '', 1000)}
            if covered is not None or total is not None:
                ok = all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (covered, total))
                if not ok or covered > total or not control.measures_coverage:
                    rejected.append({'item': label, 'reason': 'invalid coverage'})
                    continue
                values['coverage_numerator'], values['coverage_denominator'] = covered, total
            seen.add(key)
            plan['controls'].append((control, values, refs))

    services = {s.pk: s for s in ExternalService.objects.filter(organization=org, is_archived=False)}
    for item in output.get('services') or []:
        if not isinstance(item, dict):
            continue
        svc = services.get(item.get('id')) if isinstance(item.get('id'), int) else None
        refs = book.valid(item.get('refs'))
        label = f'service.{item.get("id")}'[:80]
        if svc is None:
            rejected.append({'item': label, 'reason': 'not one of the customer\'s services (AI never creates one)'})
            continue
        if refs is None:
            rejected.append({'item': label, 'reason': 'missing or unknown references'})
            continue
        values = {}
        if item.get('exposure') is not None:
            if item['exposure'] not in EXPOSURES:
                rejected.append({'item': label, 'reason': 'unknown exposure'})
                continue
            values['exposure'] = item['exposure']
        if item.get('public_access_purpose') is not None:
            if item['public_access_purpose'] not in PURPOSES:
                rejected.append({'item': label, 'reason': 'unknown public access purpose'})
                continue
            values['public_access_purpose'] = item['public_access_purpose']
        if values:
            plan['services'].append((svc, values, refs))
    return plan, rejected


def generate(user, org, request=None):
    """Run "Generate assessment with AI". Returns the AIDraft. Raises Refused."""
    from ..models import AIDraft
    from ..wizard import service
    if not core.available(user, org, drafting=True):
        raise core.Refused('AI-generated assessment drafts are off, or you lack the "Draft with AI" permission.')
    data, book = core.build_facts(user, org)
    system, user_text = core.prompt(TASK, dict(data, allowed_states=list(AI_STATES)), SCHEMA)
    text, model_label, phash = core.call(user, org, system, user_text)
    draft = AIDraft(organization=org, kind='assessment', model_label=model_label,
                    prompt_version=core.PROMPT_VERSION, payload_hash=phash, created_by=user, updated_by=user)
    try:
        output = core.parse_json(text)
    except core.BadOutput as exc:
        core.log.warning('AI assessment draft for %s rejected: %s', org.pk, exc)
        draft.status = 'failed'
        draft.detail = {'rejected': [{'item': 'answer', 'reason': str(exc)}], 'written': [], 'kept': []}
        draft.save()
        audit.record(user, 'create', draft, 'AI assessment draft rejected', event='threat_ai_draft_rejected',
                     request=request, extra={'reason': str(exc)[:300]})
        return draft
    plan, rejected = validate(output, org, book, data['applicability_facts'])
    assessment = service.current(org)
    written, kept = [], []
    values, sources = plan['profile']
    if values:
        try:
            _p, before = answers.save_profile(user, org, values, provenance='ai_suggested', sources=sources,
                                              request=request, only_empty=True)
            written.append({'type': 'profile', 'fields': {k: answers._plain(v) for k, v in before.items()}})
        except answers.Kept as exc:
            kept.append({'item': 'profile', 'reason': str(exc)})
    for key, present, refs in plan['classifications']:
        try:
            rec = answers.save_classification(user, org, key, present, provenance='ai_suggested', sources=refs,
                                              request=request)
            written.append({'type': 'classification', 'id': rec.pk, 'key': key})
        except answers.Kept as exc:
            kept.append({'item': f'class.{key}', 'reason': str(exc)})
    for control, vals, refs in plan['controls']:
        try:
            row = answers.save_control(user, org, control, vals, provenance='ai_suggested', sources=refs,
                                       assessment=assessment, request=request)
            written.append({'type': 'control', 'id': row.pk, 'key': control.key})
        except answers.Kept as exc:
            kept.append({'item': f'control.{control.key}', 'reason': str(exc)})
        except (ValidationError, PermissionDenied) as exc:
            rejected.append({'item': f'control.{control.key}', 'reason': str(exc)[:200]})
    for svc, vals, refs in plan['services']:
        try:
            before = answers.save_service_detail(user, org, svc, vals, sources=refs, request=request)
            written.append({'type': 'service', 'id': svc.pk, 'fields': {k: v for k, v in before.items()}})
        except answers.Kept as exc:
            kept.append({'item': f'service.{svc.pk}', 'reason': str(exc)})
    for r in rejected:
        core.log.warning('AI assessment draft for %s: dropped %s (%s)', org.pk, r['item'], r['reason'])
    draft.status = 'ok'
    draft.detail = {'written': written, 'kept': kept, 'rejected': rejected}
    draft.cited_records = list(book.refs.values())[:200]
    draft.text = f'{len(written)} value(s) drafted, {len(kept)} kept as answered, {len(rejected)} rejected.'
    draft.save()
    audit.record(user, 'create', draft, f'AI assessment draft: {draft.text}', event='threat_ai_draft_generated',
                 request=request, extra={'written': len(written), 'kept': len(kept), 'rejected': len(rejected),
                                         'model': model_label})
    return draft
