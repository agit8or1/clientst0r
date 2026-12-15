"""OPTIONAL AI threat intelligence assists (119.27, spec section 20).

Drafts only, on an explicit POST by a person; nothing runs while a page
renders, nothing is sent, and the AI never confirms, dismisses, closes or
changes a match, a finding, a ticket or a score (no code path here writes
anything but the AIDraft and its audit record).

Two groups, each behind its own default-off switch on top of
``psa_ai_enabled`` and "AI assistance" (access.intel_feature_enabled):

* public advisory text ("AI on public advisory text",
  ``intel_public_ai_enabled``): a threat summary with plain-English and
  technical explanations, and a suggested remediation and verification
  checklist. The facts are the public advisory record only (title,
  description, scores, exploitation, affected product names and fixed
  versions, references); no customer name, inventory or evidence is sent.
* customer impact ("AI processing", ``intel_ai_enabled``): a customer
  impact summary, missing information and a customer notification draft.
  The facts add this one customer's current matches for the threat (status,
  confidence, evidence state, exposure, the product and version seen, the
  "why flagged" lines and safeguards) and the customer's campaign target, and
  need "View customer impact" at the customer as well. Private inventory is
  therefore sent only after an administrator turns this switch on.

Both use the existing AI layer through threat_exposure.ai.core: the
customer's AI policy and exclusion, its model profile and budget (usage
tracking), the vault-secret scrub, redaction of free text, the untrusted
content envelope around every fact (advisory text and feed content are
untrusted: prompt injection cannot trigger an action because there is
none to trigger), the output filter, and citations that must name records
the facts contained. Generating needs ``threat_ai_generate`` at the
customer. Every draft is audited.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied

from .. import access, audit
from . import core

PUBLIC_SWITCH = 'intel_public_ai_enabled'
CUSTOMER_SWITCH = 'intel_ai_enabled'
FACT_TEXT = 1200

TASKS = {
    'ti_summary': (PUBLIC_SWITCH, (
        'Summarise this public threat advisory for an MSP technician: first a short plain-English explanation of '
        'what the threat is and who should care, then a technical explanation (attack vector, prerequisites, '
        'affected products and versions, exploitation status, available fixes). Use only the advisory facts; '
        'say "not stated in the advisory" where a fact is missing.')),
    'ti_remediation': (PUBLIC_SWITCH, (
        'Suggest a remediation checklist and verification steps for this public threat advisory: concrete steps a '
        'technician can follow (update to a fixed version, apply the listed security updates or mitigations) and '
        'how to verify each one. These are suggestions for a person to review; never state that anything is '
        'fixed or verified.')),
    'ti_customer_impact': (CUSTOMER_SWITCH, (
        'Summarise what this threat means for this customer from its recorded matches: which items are '
        'confirmed or potentially affected, how confident the evidence is, exposure and safeguards. Keep the '
        'recorded statuses exactly; never upgrade a potential match to confirmed or call anything compromised, '
        'remediated or not affected unless the facts say so.')),
    'ti_missing_info': (CUSTOMER_SWITCH, (
        'List the information missing to decide whether this customer is affected by this threat (unknown '
        'versions, patch status, configuration prerequisites, stale or conflicting evidence), most important '
        'first, with where a technician could find it.')),
    'ti_customer_message': (CUSTOMER_SWITCH, (
        'Draft a short, calm notification to this customer about this threat in business language: what it is, '
        'whether their systems may be affected according to the recorded statuses, what the MSP is doing and '
        'whether anything is needed from them. It is a draft a technician edits and sends; it is never sent '
        'automatically. Do not include asset names, versions or internal evidence.')),
}
KINDS = tuple(TASKS)
PUBLIC_KINDS = tuple(k for k, (s, _t) in TASKS.items() if s == PUBLIC_SWITCH)
CUSTOMER_KINDS = tuple(k for k, (s, _t) in TASKS.items() if s == CUSTOMER_SWITCH)
SCHEMA = '{"text": "<plain text with short headings and bullet points, at most 400 words>", "refs": ["<ref>"]}'
MATCH_LIMIT = 40


def switch_on(kind):
    return access.intel_feature_enabled(TASKS[kind][0])


def any_on():
    """True while either intelligence AI switch is effective (needs
    psa_ai_enabled, the module, "Threat intelligence" and AI assistance)."""
    return access.intel_feature_enabled(PUBLIC_SWITCH) or access.intel_feature_enabled(CUSTOMER_SWITCH)


def available(user, org, kind):
    """May `user` generate `kind` for `org` now?"""
    if kind not in TASKS or not switch_on(kind):
        return False
    if not access.has_perm(user, org, core.GENERATE_PERM):
        return False
    return kind in PUBLIC_KINDS or access.has_perm(user, org, access.INTEL_IMPACT_PERM)


def _public_facts(threat, book):
    from ..models import Advisory
    data = {'threat': {
        'ref': book.add('threat', threat.pk, threat.canonical_key), 'id': core.clean(threat.canonical_key, 80),
        'title': core.clean(threat.title, 300), 'summary': core.clean(threat.summary, FACT_TEXT),
        'kind': threat.kind, 'severity': threat.severity,
        'cvss_score': str(threat.cvss_score) if threat.cvss_score is not None else None,
        'cvss_vector': core.clean(threat.cvss_vector, 120),
        'epss_probability': str(threat.epss_probability) if threat.epss_probability is not None else None,
        'known_exploited': bool(threat.kev_listed), 'exploitation': threat.exploitation_status,
        'ransomware_use': threat.kev_ransomware, 'patch_available': threat.patch_available,
        'withdrawn': threat.withdrawn}}
    advs = []
    for a in (Advisory.objects.filter(threat=threat, organization__isnull=True)
              .prefetch_related('affected_products').order_by('pk')[:5]):
        advs.append({
            'ref': book.add('advisory', a.pk, a.key), 'key': core.clean(a.key, 80),
            'title': core.clean(a.title, 300), 'description': core.clean(a.description, FACT_TEXT),
            'severity': a.severity, 'remediation': core.clean(a.remediation, 600),
            'fixed_version': core.clean(a.fixed_version, 80),
            'affected': [{'vendor': core.clean(p.vendor_text, 120), 'product': core.clean(p.product_text, 160),
                          'versions': [core.clean(v, 80) for v in (p.version_ranges or [])[:6]],
                          'fixed': [core.clean(v, 80) for v in (p.fixed_versions or [])[:6]],
                          'security_updates': [core.clean(v, 40) for v in (p.security_updates or [])[:6]],
                          'configuration_prerequisites': [core.clean(v, 160)
                                                          for v in (p.configuration_prerequisites or [])[:4]]}
                         for p in list(a.affected_products.all())[:10]],
            'references': [core.clean(r, 300) for r in (a.references or [])[:5]]})
    data['advisories'] = advs
    return data


def _customer_facts(org, threat, book, data):
    from ..models import AdvisoryMatch, CampaignTarget
    data['customer'] = {'name': core.clean(org.name, 200), 'ref': book.add('customer', org.pk, org.name)}
    rows = (AdvisoryMatch.objects.filter(organization=org, threat=threat, is_current=True)
            .order_by('status', 'pk')[:MATCH_LIMIT])
    data['matches'] = [{
        'ref': book.add('match', m.pk, m.inventory_label), 'item': core.clean(m.inventory_label, 160),
        'product_seen': core.clean(f'{m.vendor_seen} {m.product_seen}'.strip(), 200),
        'version_seen': core.clean(m.detected_version, 80) or None, 'status': m.status,
        'confidence': m.confidence, 'evidence_state': m.evidence_state, 'exposure': m.exposure,
        'why_flagged': [core.clean(x.get('text'), 300) for x in (m.explanation or [])[:8] if isinstance(x, dict)],
        'safeguards': [core.clean(s.get('name'), 120) for s in (m.safeguards or [])[:5] if isinstance(s, dict)]}
        for m in rows]
    target = (CampaignTarget.objects.filter(organization=org, campaign__threat=threat)
              .select_related('campaign').order_by('-pk').first())
    if target is not None:
        data['campaign'] = {'ref': book.add('campaign_target', target.pk, target.campaign.title),
                            'status': target.status, 'priority': target.campaign.priority,
                            'deadline': str(target.campaign.deadline or '')}
    return data


def facts(org, threat, kind):
    book = core.RefBook()
    data = _public_facts(threat, book)
    if kind in CUSTOMER_KINDS:
        _customer_facts(org, threat, book, data)
    return data, book


def run(user, org, threat, kind, request=None):
    """Generate one draft. Returns the AIDraft (ok, blocked or failed).
    Raises core.Refused when AI is off or not allowed."""
    from ..models import AIDraft
    if kind not in TASKS:
        raise core.Refused('Unknown assist.')
    if not switch_on(kind):
        raise core.Refused('This AI assist is turned off.')
    if not available(user, org, kind):
        raise PermissionDenied('This needs the "Draft with AI" permission (and "View customer impact" for '
                               'customer drafts) for this customer.')
    data, book = facts(org, threat, kind)
    system, user_text = core.prompt(TASKS[kind][1], data, SCHEMA)
    text, model_label, phash = core.call(user, org, system, user_text)
    draft = AIDraft(organization=org, kind=kind, threat=threat, model_label=model_label,
                    prompt_version=core.PROMPT_VERSION, payload_hash=phash, created_by=user, updated_by=user)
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
                 event='threat_intel_ai_assist', request=request,
                 extra={'kind': kind, 'model': model_label, 'status': draft.status,
                        'threat': threat.canonical_key, 'customer_data_sent': kind in CUSTOMER_KINDS})
    return draft
