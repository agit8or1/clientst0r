"""Customer 360 requirement kinds for documentation readiness (Phase 116.22).

Each check has the signature of the other readiness checks
(``(req, std, org, data, now) -> (status, explanation, records, fix, owner)``)
and is scored, excepted and shown exactly like them (readiness.scoring).
Data is loaded once per source for every customer being scored
(``data._get``), so the query count does not grow with the number of
customers or records.

Verification states (customer360.completeness) feed the results: a record
is fine only when it is verified and its re-verification is not overdue;
"never verified" (unknown), pending, missing and overdue are listed as gaps
with their state, and not applicable records are skipped.

"Support policy present" checks that the customer has a current support
policy version (customer360.SupportPolicy, 116.10); optionally that this
version is verified and not overdue, and that chosen policy fields are
filled in.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from core.org_handoff import with_org

from .models import StandardRequirement as R
from .params import C360_DOMAIN_FIELDS, C360_DOMAIN_DEFAULT_FIELDS

MET = 'met'
UNMET = 'unmet'
NOT_APPLICABLE = 'not_applicable'

ACTIVE_WAN_STATUSES = ('active', 'down', 'maintenance')
CRITICAL_SERVICE_LEVELS = ('high', 'critical')


def _record_cls():
    from .scoring import Record, Fix
    return Record, Fix


def _plural(n, word, plural=None):
    return f'{n} {word if n == 1 else (plural or word + "s")}'


def _why(req):
    d = (req.description or '').strip()
    return f' Why it matters: {d}' if d else ''


def _tab(org, tab):
    from customer360.completeness import tab_url
    return tab_url(org, tab)


def _by_org(rows, attr='organization_id'):
    out = defaultdict(list)
    for r in rows:
        out[getattr(r, attr)].append(r)
    return out


def _states(data, keys, now):
    from customer360.completeness import record_states
    keys = tuple(sorted(keys)) if keys else None
    return data._get(('c360_states', keys), lambda: record_states(data.org_ids, keys=keys, now=now))


# -- domains documented ---------------------------------------------------------------------------

def _domains(data):
    def load():
        from customer360.models import CustomerDomain
        return _by_org(CustomerDomain.objects.filter(organization_id__in=data.org_ids, is_archived=False)
                       .order_by('name'))
    return data._get('c360_domains', load)


def _domain_value(domain, field):
    if field == 'credential':
        return domain.credential_id
    return getattr(domain, field)


def check_domains(req, std, org, data, now):
    Record, Fix = _record_cls()
    p = req.params or {}
    need = p.get('min_count', 1)
    fields = p.get('domain_fields') or C360_DOMAIN_DEFAULT_FIELDS
    labels = dict(C360_DOMAIN_FIELDS)
    domains = _domains(data).get(org.pk, [])
    gaps = []
    for d in domains:
        missing = [labels[f].lower() for f in fields if not _domain_value(d, f)]
        if missing:
            gaps.append(Record('domain', d.pk, d.display_name,
                               reverse('customer360:domain_edit', kwargs={'pk': d.pk}),
                               'missing ' + ', '.join(missing)))
    wanted = ', '.join(labels[f].lower() for f in fields)
    problems = []
    if len(domains) < need:
        problems.append(f'{org.name} has {_plural(len(domains), "documented domain")}; {need} needed.')
    if gaps:
        problems.append(f'{len(gaps)} of {_plural(len(domains), "domain")} '
                        f'{"is" if len(gaps) == 1 else "are"} missing some of: {wanted}.')
    if not problems:
        return (MET, f'{_plural(len(domains), "domain")} documented with {wanted}.', [], None, None)
    if gaps:
        fix = Fix('Complete the domain', with_org(gaps[0].url, org))
    else:
        fix = Fix('Add a domain', reverse('customer360:domain_create', kwargs={'org_id': org.pk}))
    return (UNMET, ' '.join(problems) + _why(req), gaps, fix, None)


# -- ISP account for every WAN circuit --------------------------------------------------------------

def _wans(data):
    def load():
        from locations.models import WAN
        return _by_org(WAN.objects.filter(organization_id__in=data.org_ids, status__in=ACTIVE_WAN_STATUSES)
                       .select_related('vendor_account').order_by('name'))
    return data._get('c360_wans', load)


def check_isp_accounts(req, std, org, data, now):
    Record, Fix = _record_cls()
    wans = _wans(data).get(org.pk, [])
    if not wans:
        return (NOT_APPLICABLE, f'{org.name} has no active WAN circuit on record, so this does not apply.',
                [], None, None)
    gaps = []
    for w in wans:
        acct = w.vendor_account
        if acct is None:
            note = f'no ISP vendor account linked (ISP text: {w.isp_name or "none"})'
        elif acct.archived or not acct.is_active:
            note = 'the linked ISP vendor account is archived or inactive'
        else:
            continue
        gaps.append(Record('wan', w.pk, w.name,
                           reverse('locations:wan_edit', kwargs={'location_id': w.location_id, 'wan_id': w.pk}),
                           note))
    if not gaps:
        return (MET, f'All {_plural(len(wans), "WAN circuit")} are linked to an ISP vendor account.',
                [], None, None)
    return (UNMET, f'{len(gaps)} of {_plural(len(wans), "WAN circuit")} '
                   f'{"has" if len(gaps) == 1 else "have"} no current ISP vendor account.{_why(req)}',
            gaps, Fix('Link the ISP account', with_org(gaps[0].url, org)), None)


# -- records verified and current ----------------------------------------------------------------------

def check_records_verified(req, std, org, data, now):
    Record, Fix = _record_cls()
    from customer360.completeness import VERIFIED
    types = (req.params or {}).get('record_types') or None
    states = [s for s in _states(data, types, now).get(org.pk, []) if s.state != 'not_applicable']
    if not states:
        return (NOT_APPLICABLE, f'{org.name} has no record of these kinds, so there is nothing to verify.',
                [], None, None)
    gaps = [s for s in states if s.state != VERIFIED]
    if not gaps:
        return (MET, f'All {_plural(len(states), "record")} are verified and current.', [], None, None)
    counts = defaultdict(int)
    for s in gaps:
        counts[s.state_label] += 1
    detail = ', '.join(f'{n} {label}' for label, n in sorted(counts.items()))
    records = [Record('record', s.obj.pk, f'{s.label}: {s.obj}', s.url, s.note) for s in gaps]
    return (UNMET, f'{len(gaps)} of {_plural(len(states), "record")} '
                   f'{"is" if len(gaps) == 1 else "are"} not verified and current ({detail}).{_why(req)}',
            records, Fix('Verify the record', records[0].url), None)


# -- recovery plan for critical systems ----------------------------------------------------------------

def _recovery(data):
    def load():
        from assets.models import Relationship, Service
        from customer360.models import BusinessApplication, DisasterRecoveryPlan, RecoveryObjective
        services = list(Service.objects.filter(organization_id__in=data.org_ids,
                                               criticality__in=CRITICAL_SERVICE_LEVELS).order_by('name'))
        ids = [s.pk for s in services]
        depends = defaultdict(set)
        for sid, aid in Relationship.objects.filter(
                organization_id__in=data.org_ids, source_type='service', source_id__in=ids,
                relation_type='depends', target_type='asset').values_list('source_id', 'target_id'):
            depends[sid].add(aid)
        plans = list(DisasterRecoveryPlan.objects.filter(organization_id__in=data.org_ids, is_active=True))
        objectives = defaultdict(set)    # asset id -> plan ids
        for aid, pid in RecoveryObjective.objects.filter(plan__in=[p.pk for p in plans]).values_list(
                'asset_id', 'plan_id'):
            objectives[aid].add(pid)
        procedures = set(BusinessApplication.objects.filter(
            service_id__in=ids, archived=False, recovery_procedure__isnull=False).values_list('service_id', flat=True))
        return {'services': _by_org(services), 'depends': depends, 'plans': _by_org(plans),
                'objectives': objectives, 'procedures': procedures}
    return data._get('c360_recovery', load)


def check_recovery_plan(req, std, org, data, now):
    Record, Fix = _record_cls()
    from customer360.completeness import VERIFIED
    info = _recovery(data)
    services = info['services'].get(org.pk, [])
    if not services:
        return (NOT_APPLICABLE, f'{org.name} has no high or critical service on record, so this does not apply.',
                [], None, None)
    plans = {p.pk: p for p in info['plans'].get(org.pk, [])}
    uncovered, covering = [], set()
    for s in services:
        plan_ids = set()
        for aid in info['depends'].get(s.pk, ()):
            plan_ids |= info['objectives'].get(aid, set()) & set(plans)
        if plan_ids:
            covering |= plan_ids
        elif s.pk not in info['procedures']:
            uncovered.append(s)
    states = {}
    if plans:
        states = {st.obj.pk: st for st in _states(data, ('customer360.disasterrecoveryplan',), now).get(org.pk, [])}
    backup_tab = _tab(org, 'backup')
    plan_records = [Record('dr_plan', pid, plans[pid].name, backup_tab,
                           states[pid].note if pid in states else 'never verified') for pid in sorted(plans)]
    svc_records = [Record('service', s.pk, s.name, _tab(org, 'cloud'),
                          f'{s.get_criticality_display()} service: no system in an active DR plan and no '
                          'recovery procedure') for s in uncovered]
    problems = []
    if uncovered:
        if not plans:
            problems.append(f'{org.name} has no active disaster recovery plan;')
        problems.append(f'{len(uncovered)} of {_plural(len(services), "high or critical service")} '
                        f'{"has" if len(uncovered) == 1 else "have"} no recovery plan or procedure.')
    if (req.params or {}).get('require_verified'):
        unverified = [pid for pid in covering if not (pid in states and states[pid].state == VERIFIED)]
        if unverified:
            problems.append(f'{_plural(len(unverified), "DR plan")} covering them '
                            f'{"is" if len(unverified) == 1 else "are"} not verified and current.')
    if not problems:
        return (MET, f'All {_plural(len(services), "high or critical service")} have a recovery plan or '
                     f'procedure.', plan_records, None, None)
    return (UNMET, ' '.join(problems) + _why(req), svc_records + plan_records,
            Fix('Open Backup & DR', backup_tab), None)


# -- security profile reviewed --------------------------------------------------------------------------

def _security(data, now):
    def load():
        from django.db.models import Max
        from customer360.models import SecurityAssessment, SecurityControl, SecurityException
        today = timezone.localdate(now)
        excs = defaultdict(dict)
        for e in SecurityException.objects.filter(organization_id__in=data.org_ids, revoked_at__isnull=True):
            slot = excs[e.organization_id]
            cur = slot.get(e.area)
            if cur is None or e.expires_on > cur.expires_on:
                slot[e.area] = e
        latest = dict(SecurityAssessment.objects.filter(organization_id__in=data.org_ids)
                      .values('organization_id').annotate(last=Max('assessed_on'))
                      .values_list('organization_id', 'last'))
        return {'controls': _by_org(SecurityControl.objects.filter(organization_id__in=data.org_ids)
                                    .order_by('area')),
                'exceptions': excs, 'assessed': latest, 'today': today}
    return data._get('c360_security', load)


def check_security_reviewed(req, std, org, data, now):
    Record, Fix = _record_cls()
    from customer360.models import SecurityControl as SC
    info = _security(data, now)
    tab = _tab(org, 'security')
    controls = [c for c in info['controls'].get(org.pk, []) if c.requirement != SC.REQ_UNKNOWN]
    if not controls:
        return (UNMET, f'No security requirement is recorded for {org.name}, so its security profile has not '
                       f'been reviewed.{_why(req)}', [], Fix('Open the security profile', tab), None)
    today = info['today']
    excs = info['exceptions'].get(org.pk, {})
    required = [c for c in controls if c.requirement == SC.REQ_REQUIRED]
    gaps = []
    for c in required:
        exc = excs.get(c.area)
        if exc is not None and exc.expires_on >= today:
            continue                        # an approved deviation, still valid
        if c.verification_result != SC.VER_UNVERIFIED and c.verified_at is not None:
            if not c.verification_expired(now):
                continue
            note = f'verification expired {c.verification_expires_at:%Y-%m-%d}'
        else:
            note = 'never verified'
        if exc is not None:
            note += f'; exception expired {exc.expires_on:%Y-%m-%d}'
        gaps.append(Record('security_control', c.pk, c.area_label, tab, note))
    problems = []
    if gaps:
        problems.append(f'{len(gaps)} of {_plural(len(required), "required control area")} '
                        f'{"is" if len(gaps) == 1 else "are"} not verified.')
    max_age = (req.params or {}).get('max_age_days')
    if max_age:
        last = info['assessed'].get(org.pk)
        if last is None:
            problems.append('No security assessment is recorded.')
        elif last < today - timedelta(days=max_age):
            problems.append(f'The latest security assessment ({last:%Y-%m-%d}) is older than {max_age} days.')
    if not problems:
        what = (f'all {_plural(len(required), "required control area")} verified or excepted'
                if required else f'{_plural(len(controls), "control area")} with a recorded requirement')
        return (MET, f'Security profile reviewed: {what}.', [], None, None)
    return (UNMET, ' '.join(problems) + _why(req), gaps, Fix('Open the security profile', tab), None)


# -- support policy present ------------------------------------------------------------------------------

POLICY_STATE_KEY = 'customer360.supportpolicy'


def _policies(data):
    def load():
        from customer360.models import SupportPolicy
        return {p.organization_id: p for p in SupportPolicy.objects.filter(organization_id__in=data.org_ids,
                                                                           is_current=True)}
    return data._get('c360_policies', load)


def _policy_value(policy, field):
    if hasattr(policy, f'{field}_id'):          # a procedure link
        return getattr(policy, f'{field}_id')
    value = getattr(policy, field)
    return value.strip() if isinstance(value, str) else value


def check_support_policy(req, std, org, data, now):
    Record, Fix = _record_cls()
    from customer360.completeness import VERIFIED
    from .params import support_policy_field_choices
    p = req.params or {}
    policy = _policies(data).get(org.pk)
    edit_url = reverse('customer360:policy_edit', kwargs={'org_id': org.pk})
    if policy is None:
        return (UNMET, f'{org.name} has no support policy.{_why(req)}', [], Fix('Write the support policy', edit_url),
                None)
    labels = dict(support_policy_field_choices())
    problems, notes = [], []
    missing = [labels[f].lower() for f in p.get('required_fields') or () if f in labels
               and not _policy_value(policy, f)]
    if missing:
        problems.append(f'The support policy (version {policy.version}) is missing: {", ".join(missing)}.')
        notes.append('missing ' + ', '.join(missing))
    state = next((st for st in _states(data, (POLICY_STATE_KEY,), now).get(org.pk, [])
                  if st.obj.pk == policy.pk), None)
    state_note = state.note if state is not None else 'never verified'
    if p.get('require_verified') and (state is None or state.state != VERIFIED):
        problems.append(f'The current version ({policy.version}) is not verified and current ({state_note}).')
        notes.append(state_note)
    detail_url = reverse('customer360:policy_detail', kwargs={'org_id': org.pk})
    if not problems:
        record = Record('support_policy', policy.pk, f'Support policy v{policy.version}', detail_url, state_note)
        what = ' and verified' if p.get('require_verified') else ''
        return (MET, f'Support policy version {policy.version} is in place{what}.', [record], None, None)
    record = Record('support_policy', policy.pk, f'Support policy v{policy.version}', detail_url, '; '.join(notes))
    fix = Fix('Complete the support policy', edit_url) if missing else Fix('Verify the support policy', detail_url)
    return (UNMET, ' '.join(problems) + _why(req), [record], fix, None)


CHECKS = {
    R.KIND_C360_DOMAINS: check_domains,
    R.KIND_C360_ISP_ACCOUNTS: check_isp_accounts,
    R.KIND_C360_RECORDS_VERIFIED: check_records_verified,
    R.KIND_C360_RECOVERY_PLAN: check_recovery_plan,
    R.KIND_C360_SECURITY_REVIEWED: check_security_reviewed,
    R.KIND_C360_SUPPORT_POLICY: check_support_policy,
}
