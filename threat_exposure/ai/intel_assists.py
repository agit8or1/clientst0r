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

Further assists (same switches, same layer):

* related advisories (public): the threat and at most RELATED_LIMIT other
  threats of the store sharing an affected catalog product, a vendor and
  product name or a CWE (public advisory facts only); the model explains
  which are related and how. Nothing is linked or merged;
* product mapping and category suggestions (public): the affected product
  names the catalog could not identify (unmatched, ambiguous or suggestion
  only) with at most MAPPING_CANDIDATES catalog products of similar name each,
  and the fixed threat category list; the model suggests a catalog product
  per name and a category. A suggestion is never applied: an administrator
  maps products in the catalog and categories stay deterministic;
* customer executive summary and weekly briefing (customer data, one
  customer, no threat): the customer's current matches over all threats
  (executive summary; at most CUSTOMER_MATCH_LIMIT, most severe first) or the
  matches first seen or changed in the last 7 days (weekly briefing). They
  need "View customer impact" at the customer and are generated from the
  customer's intelligence AI page.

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
    'ti_related': (PUBLIC_SWITCH, (
        'Explain which of the other listed threats are related to the main threat (same product, same weakness, '
        'same campaign or a fix for the same component) and how, most related first. Say when none is related. '
        'Do not invent threats that are not listed.')),
    'ti_mapping': (PUBLIC_SWITCH, (
        'For each affected product name the catalog could not identify, suggest which listed catalog product it '
        'most likely is (or "no match" when none fits) with a short reason, and suggest one threat category from '
        'the listed categories for the threat. These are suggestions an administrator reviews; never state that '
        'anything was mapped.')),
    'ti_customer_message': (CUSTOMER_SWITCH, (
        'Draft a short, calm notification to this customer about this threat in business language: what it is, '
        'whether their systems may be affected according to the recorded statuses, what the MSP is doing and '
        'whether anything is needed from them. It is a draft a technician edits and sends; it is never sent '
        'automatically. Do not include asset names, versions or internal evidence.')),
}
ORG_TASKS = {
    'ti_executive': (CUSTOMER_SWITCH, (
        'Write a short executive summary of this customer\'s current threat intelligence exposure for a business '
        'reader: how many threats confirmed or potentially affect them, the most important ones and why, and what '
        'the MSP recommends next. Keep the recorded statuses exactly; never call anything compromised, remediated '
        'or not affected unless the facts say so. No asset names or versions.')),
    'ti_weekly': (CUSTOMER_SWITCH, (
        'Write a weekly threat intelligence briefing for this customer\'s technician from the matches first seen '
        'or changed in the last 7 days: what is new, what changed, what needs attention first and what to verify. '
        'Keep the recorded statuses exactly. Say so plainly when nothing changed.')),
}
KINDS = tuple(TASKS)
ORG_KINDS = tuple(ORG_TASKS)
RELATED_LIMIT = 10
MAPPING_NAMES = 15
MAPPING_CANDIDATES = 5
CUSTOMER_MATCH_LIMIT = 60
WEEK_DAYS = 7
PUBLIC_KINDS = tuple(k for k, (s, _t) in TASKS.items() if s == PUBLIC_SWITCH)
CUSTOMER_KINDS = tuple(k for k, (s, _t) in TASKS.items() if s == CUSTOMER_SWITCH)
SCHEMA = '{"text": "<plain text with short headings and bullet points, at most 400 words>", "refs": ["<ref>"]}'
MATCH_LIMIT = 40


def switch_on(kind):
    return access.intel_feature_enabled((TASKS.get(kind) or ORG_TASKS[kind])[0])


def any_on():
    """True while either intelligence AI switch is effective (needs
    psa_ai_enabled, the module, "Threat intelligence" and AI assistance)."""
    return access.intel_feature_enabled(PUBLIC_SWITCH) or access.intel_feature_enabled(CUSTOMER_SWITCH)


def available(user, org, kind):
    """May `user` generate `kind` for `org` now?"""
    if kind not in TASKS and kind not in ORG_TASKS:
        return False
    if not switch_on(kind):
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


def _threat_brief(t, book):
    return {'ref': book.add('threat', t.pk, t.canonical_key), 'id': core.clean(t.canonical_key, 80),
            'title': core.clean(t.title, 300), 'summary': core.clean(t.summary, 400), 'kind': t.kind,
            'severity': t.severity, 'known_exploited': bool(t.kev_listed)}


def _related_product_cond(mine):
    """Q matching threats that share a catalog product or a vendor + product name."""
    from django.db.models import Q
    cond = Q()
    pids = {p for p, _v, _n in mine if p}
    if pids:
        cond |= Q(advisories__affected_products__product_id__in=pids)
    for _p, vendor, name in mine:
        if name:
            cond |= Q(advisories__affected_products__product_text__iexact=name,
                      advisories__affected_products__vendor_text__iexact=vendor or '')
    return cond


def _related_cwe_cond(threat):
    """Q matching threats that share one of the first five CWE ids."""
    from django.db.models import Q
    cond = Q()
    cwes = [c for c in (getattr(threat, 'cwe_ids', None) or []) if isinstance(c, str)][:5]
    for cwe in cwes:
        cond |= Q(cwe_ids__icontains=cwe)
    return cond


def _related_facts(threat, book, data):
    """Other threats sharing a catalog product, a vendor + product name or a
    CWE with `threat` (public advisory facts only; bounded)."""
    from ..models import AdvisoryAffected, Threat
    mine = list(AdvisoryAffected.objects.filter(advisory__threat=threat, advisory__organization__isnull=True)
                .values_list('product_id', 'vendor_text', 'product_text')[:50])
    cond = _related_product_cond(mine) | _related_cwe_cond(threat)
    others = []
    if cond:
        others = list(Threat.objects.filter(cond, merged_into__isnull=True, advisories__organization__isnull=True)
                      .exclude(pk=threat.pk).distinct().order_by('-last_material_change_at', 'pk')[:RELATED_LIMIT])
    data['other_threats'] = [_threat_brief(t, book) for t in others]
    return data


def _unidentified_names(threat):
    """Distinct cleaned (vendor, product) pairs of unresolved affected products, bounded."""
    from ..models import AdvisoryAffected
    names = []
    rows = (AdvisoryAffected.objects.filter(advisory__threat=threat, advisory__organization__isnull=True)
            .exclude(resolution='exact').values_list('vendor_text', 'product_text')[:200])
    for vendor, name in rows:
        pair = (core.clean(vendor, 120), core.clean(name, 160))
        if pair[1] and pair not in names:
            names.append(pair)
        if len(names) >= MAPPING_NAMES:
            break
    return names


def _mapping_entry(vendor, name, book, Product):
    """One unidentified product with similar catalog candidates."""
    words = [w for w in name.replace('-', ' ').split() if len(w) >= 3][:3]
    qs = Product.objects.all()
    for w in words:
        qs = qs.filter(name__icontains=w)
    cands = list(qs.select_related('manufacturer').order_by('name')[:MAPPING_CANDIDATES]) if words else []
    return {'vendor': vendor, 'product': name,
            'catalog_candidates': [{'ref': book.add('product', p.pk, p.name), 'name': core.clean(p.name, 160),
                                    'manufacturer': core.clean(getattr(p.manufacturer, 'name', ''), 120)}
                                   for p in cands]}


def _mapping_facts(threat, book, data):
    """Unidentified affected product names with similar catalog products,
    and the threat categories to choose from."""
    from ..models import Product, Threat
    names = _unidentified_names(threat)
    out = [_mapping_entry(vendor, name, book, Product) for vendor, name in names]
    data['unidentified_products'] = out
    data['categories'] = [k for k, _l in Threat._meta.get_field('kind').choices]
    return data


def facts(org, threat, kind):
    book = core.RefBook()
    data = _public_facts(threat, book)
    if kind in CUSTOMER_KINDS:
        _customer_facts(org, threat, book, data)
    elif kind == 'ti_related':
        _related_facts(threat, book, data)
    elif kind == 'ti_mapping':
        _mapping_facts(threat, book, data)
    return data, book


def _match_brief(m, book):
    return {'ref': book.add('match', m.pk, m.inventory_label), 'threat': m.threat.canonical_key,
            'threat_title': core.clean(m.threat.title, 200), 'severity': m.threat.severity,
            'known_exploited': bool(m.threat.kev_listed), 'status': m.status, 'confidence': m.confidence,
            'evidence_state': m.evidence_state, 'exposure': m.exposure,
            'first_seen': str(m.first_seen_at.date()) if getattr(m, 'first_seen_at', None) else None}


def org_facts(org, kind, now=None):
    """Facts of one customer (no other customer): its current matches
    (executive summary) or those first seen or changed this week."""
    from datetime import timedelta

    from django.utils import timezone

    from ..models import AdvisoryMatch
    from ..ti_impact import STATUS_ORDER
    now = now or timezone.now()
    book = core.RefBook()
    data = {'customer': {'name': core.clean(org.name, 200), 'ref': book.add('customer', org.pk, org.name)}}
    qs = AdvisoryMatch.objects.filter(organization=org, is_current=True).select_related('threat')
    if kind == 'ti_weekly':
        since = now - timedelta(days=WEEK_DAYS)
        qs = qs.filter(updated_at__gte=since)
        data['period'] = {'from': str(since.date()), 'to': str(now.date())}
    rows = sorted(qs[:2000], key=lambda m: (STATUS_ORDER.index(m.status) if m.status in STATUS_ORDER else 99,
                                            -(m.threat.cvss_score or 0), m.pk))
    data['matches'] = [_match_brief(m, book) for m in rows[:CUSTOMER_MATCH_LIMIT]]
    counts = {}
    for m in rows:
        counts[m.status] = counts.get(m.status, 0) + 1
    data['counts_by_status'] = counts
    return data, book


def run(user, org, threat, kind, request=None):
    """Generate one draft. Returns the AIDraft (ok, blocked or failed).
    Raises core.Refused when AI is off or not allowed. `threat` is None for
    the customer assists (ORG_KINDS)."""
    from ..models import AIDraft
    if kind not in TASKS and kind not in ORG_TASKS:
        raise core.Refused('Unknown assist.')
    if (kind in ORG_TASKS) != (threat is None):
        raise core.Refused('Unknown assist.')
    if not switch_on(kind):
        raise core.Refused('This AI assist is turned off.')
    if not available(user, org, kind):
        raise PermissionDenied('This needs the "Draft with AI" permission (and "View customer impact" for '
                               'customer drafts) for this customer.')
    data, book = facts(org, threat, kind) if threat is not None else org_facts(org, kind)
    system, user_text = core.prompt((TASKS.get(kind) or ORG_TASKS[kind])[1], data, SCHEMA)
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
                        'threat': threat.canonical_key if threat is not None else '',
                        'customer_data_sent': kind in CUSTOMER_KINDS or kind in ORG_KINDS})
    return draft
