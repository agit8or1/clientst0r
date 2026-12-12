"""The 19 named queries of the MSP-wide dashboard (118.19, section 23).

Each query is a definition over stored rows only: control assessments,
external services, remote access methods and detections, endpoint protection
states, backup system records, findings, risk exceptions and assessments. No
query runs the engine, calls out or guesses: a customer with nothing recorded
matches nothing (unknown is not a confirmed failure).

    QUERIES                       key -> Query, in the spec's order
    customer_ids(query, allowed)  set of customer ids that match
    records(query, allowed, limit) list of Record rows, newest first per source

`allowed` is threat_exposure.access.org_ids(user, perm): None means every
customer, a set limits every source to those customers.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from .scoring import constants as C

# States that are a confirmed gap (unknown and stale are not).
GAP_STATES = (C.MISSING, C.MISCONFIGURED, C.FAILED)
PARTIAL_OR_GAP = GAP_STATES + (C.PARTIALLY_IMPLEMENTED,)
NEW_ADVISORY_DAYS = 30


@dataclass(frozen=True)
class Source:
    """One record type a query reads: `build(now)` returns the queryset
    (organization-scoped model), `describe(obj)` the (title, detail, url)."""
    kind: str
    build: object
    describe: object
    select: tuple = ()


@dataclass(frozen=True)
class Query:
    key: str
    label: str
    description: str
    sources: tuple


@dataclass
class Record:
    organization_id: int
    organization_name: str
    kind: str
    title: str
    detail: str
    url: str


def _url(name, **kw):
    try:
        return reverse(f'threat_exposure:{name}', kwargs=kw)
    except Exception:  # noqa: BLE001 - a missing route never breaks the list
        return ''


# --- sources ----------------------------------------------------------------------

def _controls(keys, states=GAP_STATES, extra=None):
    """Control assessment rows of `keys` in `states` (accepted risk still
    counts: accepting a risk never hides the technical state)."""
    def build(now):
        from .models import ControlAssessment
        q = Q(control__key__in=keys) & Q(state__in=states)
        if extra is not None:
            q = q | (Q(control__key__in=keys) & extra)
        return ControlAssessment.objects.filter(q)

    def describe(row):
        state = dict(C.CONTROL_STATE_LABELS).get(row.state, row.state)
        cov = ''
        if row.coverage_denominator:
            cov = f' · {row.coverage_numerator or 0} of {row.coverage_denominator} covered'
        where = '' if row.scope_kind == 'customer' else f' · {row.get_scope_kind_display()}'
        if row.external_service_id:
            where = f' · {row.external_service.name}'
        elif row.location_id:
            where = f' · {row.location.name}'
        return (row.control.title, f'{state}{cov}{where}' + (' · accepted risk' if row.accepted_risk else ''),
                category_url(row.organization_id, row.control.category))
    return Source('Control', build, describe, ('control', 'external_service', 'location'))


# Category -> the capture page that edits it (stage B pages).
_CATEGORY_PAGES = {
    'external_exposure': ('exposure_list', None), 'internal_network': ('network_matrix', None),
    'remote_access': ('remote_list', None), 'backup': ('backup_home', None), 'monitoring': ('monitoring_home', None),
    'third_party': ('governance_home', None), 'human': ('governance_home', None),
    'physical': ('governance_home', None), 'governance': ('governance_home', None),
    'identity': ('area', 'identity'), 'endpoint': ('area', 'endpoint'), 'email': ('area', 'email'),
    'cloud_saas': ('area', 'cloud'), 'data_protection': ('area', 'cloud'),
}


def category_url(org_id, category):
    name, area = _CATEGORY_PAGES.get(category, ('profile', None))
    return _url(name, org_id=org_id, area=area) if area else _url(name, org_id=org_id)


def _service_describe(svc):
    score = 'Insufficient data' if svc.risk_score is None else f'risk {svc.risk_score}/100'
    return (svc.name, f'{svc.get_app_type_display()} · {svc.get_exposure_display()} · {score}',
            _url('service_detail', org_id=svc.organization_id, pk=svc.pk))


def _services(q_fn):
    def build(now):
        from .models import ExternalService
        return ExternalService.objects.filter(is_archived=False).filter(q_fn(now))
    return Source('External service', build, _service_describe)


def _method_describe(m):
    return (m.name, f'{m.get_method_type_display()} · {m.get_public_accessibility_display()} · '
                    f'MFA {m.get_mfa_display().lower()} · {m.get_authorization_display()}',
            _url('remote_method_edit', org_id=m.organization_id, pk=m.pk))


def _methods(q):
    def build(now):
        from .models import RemoteAccessMethod
        return RemoteAccessMethod.objects.exclude(status='retired').filter(q)
    return Source('Remote access method', build, _method_describe)


def _endpoints(q_fn):
    def build(now):
        from .models import EndpointProtectionState
        return EndpointProtectionState.objects.filter(q_fn(now))

    def describe(e):
        bits = [e.get_product_kind_display()]
        if e.source_connected is False:
            bits.append('source disconnected (stale)')
        if e.definitions_out_of_date:
            bits.append('definitions out of date')
        if e.definitions_updated_at:
            bits.append(f'definitions {e.definitions_updated_at:%Y-%m-%d}')
        if e.failed_updates:
            bits.append(f'{e.failed_updates} failed updates')
        if e.stalled_updates:
            bits.append('stalled updates')
        if e.agent_last_seen:
            bits.append(f'agent last seen {e.agent_last_seen:%Y-%m-%d %H:%M}')
        return (f'{e.product} on {e.endpoint_name or e.endpoint_key}', ' · '.join(bits),
                category_url(e.organization_id, 'endpoint'))
    return Source('Endpoint protection', build, describe)


def _endpoint_policy():
    from .models import EndpointFreshnessPolicy
    return EndpointFreshnessPolicy.get()


def _stale_definitions(now):
    p = _endpoint_policy()
    return Q(source_connected__isnull=True) | Q(source_connected=True), (
        Q(definitions_out_of_date=True)
        | Q(definitions_updated_at__lt=now - timedelta(days=p.definitions_max_age_days)))


def _q_stale_definitions(now):
    connected, stale = _stale_definitions(now)
    return connected & stale


def _q_silent_agents(now):
    p = _endpoint_policy()
    return ((Q(source_connected__isnull=True) | Q(source_connected=True))
            & ((Q(is_server=True) & Q(agent_last_seen__lt=now - timedelta(hours=p.server_checkin_hours)))
               | (Q(is_server=False) & Q(agent_last_seen__lt=now - timedelta(hours=p.workstation_checkin_hours)))))


def _q_failed_updates(now):
    return ((Q(source_connected__isnull=True) | Q(source_connected=True))
            & (Q(failed_updates__gt=0) | Q(stalled_updates=True)))


def _backup_records(q):
    def build(now):
        from .models import BackupSystemRecord
        return BackupSystemRecord.objects.filter(q)

    def describe(r):
        name = r.name or (r.asset.name if r.asset_id else (r.application.name if r.application_id else 'System'))
        return (name, f'Coverage {r.get_coverage_display().lower()} · restore test '
                      f'{r.get_manual_restore_result_display().lower()}'
                      + (f' ({r.manual_restore_test_on:%Y-%m-%d})' if r.manual_restore_test_on else ''),
                _url('backup_home', org_id=r.organization_id))
    return Source('Backup system', build, describe, ('asset', 'application'))


def _detections(q):
    def build(now):
        from .models import RemoteToolDetection
        return RemoteToolDetection.objects.filter(status__in=('open', 'acknowledged')).filter(q)

    def describe(d):
        stale = ' · RMM data stale' if d.source_connected is False else ''
        return (d.tool_name, f'{d.get_classification_display()} · {d.device_count} device(s){stale}',
                _url('remote_list', org_id=d.organization_id))
    return Source('Remote tool detection', build, describe)


def _new_advisory_findings():
    def build(now):
        from . import vocab
        from .models import Finding
        return Finding.objects.filter(detection_source='threat_intel', status__in=vocab.OPEN_FINDING_STATUSES,
                                      first_identified_at__gte=now - timedelta(days=NEW_ADVISORY_DAYS))

    def describe(f):
        return (f.title, f'{f.get_severity_display()} · {f.get_status_display()} · identified '
                         f'{f.first_identified_at:%Y-%m-%d}', _url('profile', org_id=f.organization_id))
    return Source('Finding', build, describe)


def _advisory_matches():
    """118.25: current affected advisory matches of new advisories (empty while
    "Threat intelligence" is off)."""
    def build(now):
        from . import intel
        return intel.new_advisory_matches(now)

    def describe(m):
        adv = m.advisory
        exploited = ' · exploited in the wild' if adv.exploited else ''
        return (f'{adv.key}: {adv.title}', f'{m.get_status_display()} · {m.inventory_label}{exploited}',
                _url('intel_customer', org_id=m.organization_id))
    return Source('Advisory match', build, describe, ('advisory',))


def _exceptions(q_fn):
    def build(now):
        from .models import RiskException
        return RiskException.objects.filter(revoked_at__isnull=True).filter(q_fn(now))

    def describe(e):
        bits = [e.get_decision_display()]
        if e.decline_reason:
            bits.append(e.decline_reason[:120])
        if e.next_review_on:
            bits.append(f'review {e.next_review_on:%Y-%m-%d}')
        return (e.identified_risk, ' · '.join(bits), _url('profile', org_id=e.organization_id))
    return Source('Customer decision', build, describe)


def _overdue_assessments():
    def build(now):
        from .models import Assessment
        return Assessment.objects.filter(next_review_on__lt=now.date()).exclude(
            status__in=('archived',))

    def describe(a):
        return (a.title, f'{a.get_status_display()} · review was due {a.next_review_on:%Y-%m-%d}',
                _url('profile', org_id=a.organization_id))
    return Source('Assessment', build, describe)


ACTIVE_DECISIONS = ('approved', 'accepted_risk', 'temporary_exception', 'deferred', 'pending_approval')

QUERY_LIST = (
    Query('public_apps', 'Public-facing applications',
          'External services recorded as internet-facing (not archived).',
          (_services(lambda now: Q(exposure=C.EXPOSURE_INTERNET_FACING)),)),
    Query('missing_inbound_reputation', 'Missing inbound reputation filtering',
          'Inbound IP reputation blocking recorded as missing, misconfigured or failed on an external service.',
          (_controls(('external-exposure-inbound-ip-reputation-blocking',)),)),
    Query('missing_outbound_reputation', 'Missing outbound reputation filtering',
          'Outbound IP reputation blocking (services) or IP reputation filtering (locations, networks) recorded '
          'as missing, misconfigured or failed.',
          (_controls(('external-exposure-outbound-ip-reputation-blocking',
                      'internal-network-ip-reputation-filtering')),)),
    Query('missing_geo', 'Missing geographic restrictions',
          'Geographic restrictions recorded as missing on a service that is not meant for a worldwide public '
          'audience, or on remote access; remote access methods reachable from the internet with no '
          'geographic restriction.',
          (_controls(('external-exposure-geographic-restrictions',
                      'remote-access-geographic-restrictions-on-remote-access')),
           _methods(Q(public_accessibility='public', geo_restrictions='no')))),
    Query('unsupported_external', 'Unsupported external systems',
          'External services documented as unsupported or past end of life, or whose supported-software control '
          'is recorded as failed.',
          (_services(lambda now: Q(support_status='unsupported') | Q(end_of_life__lt=now.date())),
           _controls(('external-exposure-supported-software-and-operating-system',)))),
    Query('public_rdp', 'Public remote desktop exposure',
          'Public Remote Desktop methods reachable from the internet, internet-facing Remote Desktop services, '
          'and the public Remote Desktop controls recorded as failed.',
          (_methods(Q(method_type='public_rdp') & ~Q(public_accessibility='not_public')),
           _services(lambda now: Q(app_type='rdp', exposure=C.EXPOSURE_INTERNET_FACING)),
           _controls(('remote-access-no-public-remote-desktop-without-mfa',
                      'external-exposure-public-remote-desktop-restricted')))),
    Query('incomplete_mfa', 'Incomplete MFA',
          'MFA enrollment or enforcement that is partial, missing or failed, covers fewer than all users, or '
          'is enrolled or available but not enforced.',
          (_controls(('identity-mfa-enforcement', 'identity-mfa-enrollment', 'remote-access-remote-access-mfa-enforced'),
                     PARTIAL_OR_GAP,
                     extra=(Q(coverage_numerator__lt=F('coverage_denominator'))
                            | Q(enforcement__in=(C.ENFORCEMENT_ENROLLED_ONLY, C.ENFORCEMENT_AVAILABLE_ONLY)))),)),
    Query('missing_admin_mfa', 'Missing administrative MFA',
          'Administrative MFA enforcement or MFA on privileged cloud accounts that is partial, missing or failed, '
          'or covers fewer than all administrators.',
          (_controls(('identity-administrative-mfa-enforcement', 'cloud-saas-privileged-cloud-accounts-with-mfa'),
                     PARTIAL_OR_GAP, extra=Q(coverage_numerator__lt=F('coverage_denominator'))),)),
    Query('stale_av', 'Stale antivirus updates',
          'Endpoint security products whose definitions the product reports out of date or are older than the '
          'endpoint freshness policy (sources that are disconnected are listed under integration failures).',
          (_endpoints(_q_stale_definitions),)),
    Query('failed_updates', 'Failed security updates',
          'Endpoints with failed or stalled updates, and the update controls recorded as missing or failed.',
          (_endpoints(_q_failed_updates),
           _controls(('endpoint-no-failed-updates', 'endpoint-operating-system-security-updates',
                      'endpoint-no-stalled-updates')))),
    Query('missing_edr', 'Missing EDR',
          'EDR coverage recorded as partial, missing or failed, or covering fewer than all endpoints.',
          (_controls(('endpoint-edr-coverage',), PARTIAL_OR_GAP,
                     extra=Q(coverage_numerator__lt=F('coverage_denominator'))),)),
    Query('unresponsive_agents', 'Unresponsive security agents',
          'Security agents silent for longer than the endpoint freshness policy allows, and the agent '
          'controls recorded as missing or failed.',
          (_endpoints(_q_silent_agents),
           _controls(('endpoint-security-agent-operational', 'endpoint-agent-communication-current')))),
    Query('missing_backup', 'Missing backup coverage',
          'Critical systems recorded as not covered or partly covered by backups, and the backup coverage '
          'controls recorded as partial, missing or failed.',
          (_backup_records(Q(coverage__in=('not_covered', 'partial'))),
           _controls(('backup-critical-application-coverage', 'external-exposure-backup-coverage'),
                     PARTIAL_OR_GAP))),
    Query('overdue_restore', 'Overdue restore tests',
          'Systems whose restore was never tested or failed, and the restore test controls recorded as '
          'missing or failed.',
          (_backup_records(Q(manual_restore_result__in=('never', 'failed'))),
           _controls(('backup-restore-tested-recently', 'backup-restore-test-succeeded')))),
    Query('unauthorized_remote', 'Unauthorized remote access software',
          'Remote access tools seen in the RMM inventory and classified unauthorized (open or acknowledged), '
          'and remote access methods recorded as unauthorized.',
          (_detections(Q(classification='unauthorized')),
           _methods(Q(authorization='unauthorized')),
           _controls(('remote-access-no-unauthorized-remote-access-applications',
                      'endpoint-unauthorized-remote-support-tools-absent')))),
    Query('high_risk_vendor', 'High-risk vendor access',
          'Vendor and third-party support access that is reachable from the internet or has no enforced MFA, '
          'and the vendor access controls recorded as missing or failed.',
          (_methods(Q(method_type__in=('vendor', 'third_party_support'))
                    & (Q(public_accessibility='public') | Q(mfa__in=('none', 'available_only', 'enrolled_only')))),
           _controls(('third-party-vendor-administrative-access-controlled', 'third-party-vendor-mfa',
                      'remote-access-vendor-remote-access-controlled')))),
    Query('new_advisories', 'Customers affected by new advisories',
          f'Advisories published in the last {NEW_ADVISORY_DAYS} days that are confirmed or potentially affecting '
          'the customer\'s documented or synced inventory, and open findings raised from threat intelligence in '
          'that time (118.25; empty while "Threat intelligence" is off).',
          (_new_advisory_findings(), _advisory_matches())),
    Query('declined', 'Declined recommendations',
          'Recommendations the customer declined (not revoked).',
          (_exceptions(lambda now: Q(decision='declined')),)),
    Query('overdue_reviews', 'Overdue customer reviews',
          'Assessments whose next review date has passed, and open customer decisions past their review date.',
          (_overdue_assessments(),
           _exceptions(lambda now: Q(next_review_on__lt=now.date(), decision__in=ACTIVE_DECISIONS)))),
)
QUERIES = {q.key: q for q in QUERY_LIST}
assert len(QUERIES) == 19


def _scoped(qs, allowed):
    return qs if allowed is None else qs.filter(organization_id__in=allowed)


def customer_ids(query, allowed, now=None):
    """Customers matching `query` within `allowed` (one query per source)."""
    now = now or timezone.now()
    out = set()
    for src in query.sources:
        out.update(_scoped(src.build(now), allowed).values_list('organization_id', flat=True).distinct())
    return out


def records(query, allowed, limit=200, now=None, org_ids=None):
    """Matching records (at most `limit` per source), with the customer name.
    `org_ids` narrows to those customers (the filtered table)."""
    now = now or timezone.now()
    out = []
    for src in query.sources:
        qs = _scoped(src.build(now), allowed)
        if org_ids is not None:
            qs = qs.filter(organization_id__in=org_ids)
        qs = qs.select_related('organization', *src.select).order_by('organization__name', '-pk')[:limit]
        for obj in qs:
            title, detail, url = src.describe(obj)
            out.append(Record(obj.organization_id, obj.organization.name, src.kind, title, detail, url))
    return out
