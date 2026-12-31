"""The versioned API of Cryptographic Security (158), at /api/crypto-security/v1/.

    GET  /                                    version, limits, resources
    GET  /customers/                          customers this key may read
    GET  /customers/<id>/<resource>/          one page of a resource (CUSTOMER below)
    GET  /customers/<id>/summary/             readiness, coverage and open findings
    GET  /customers/<id>/cbom/                CycloneDX 1.6
    GET  /customers/<id>/reports/<id>/        a stored report
    GET  /<resource>/                         policies, vendors, templates, settings (INSTALL below)
    POST /customers/<id>/evidence/            hand in inventory records
    POST /customers/<id>/assess/              assess now

Only an API key limited to the resource "Cryptographic Security" is accepted.
Every answer needs the permission its page in the application needs, held by
the owner of the key at that customer. A decision a person confirms with a
password (approving an authorization, an exception, a policy or a plan, or
changing settings) can't be made here. Nothing accepts an address to connect to.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from api.authentication import APIKeyAuthentication
from api.scoping import accessible_org_ids
from core.models import Organization

from . import (
    access,
    exporting,
    findings,
    importing,
    policies,
    readiness,
    reports,
    snapshots,
    switches,
)
from .models import (
    CollectionAuthorization,
    CryptoException,
    CryptoReport,
    CryptoSecuritySettings,
    CustomerRequest,
    Finding,
    FindingTicket,
    MigrationPlan,
    Observation,
    ReportSchedule,
    ReportTemplate,
    ScopeSwitch,
    Snapshot,
    StandardVersion,
    VendorProduct,
)
from .models.config import FEATURE_SWITCHES

API_VERSION, RESOURCE = '1', 'crypto_security'
PAGE, MAX_PAGE, MAX_RECORDS, MAX_BODY = 50, 200, 500, 1024 * 1024


@dataclass(frozen=True)
class Resource:
    perm: str
    rows: object            # organization -> queryset (newest or most important first)
    fields: tuple           # 'name', or 'name:path.to.value'
    about: str


def _own(model, *related):
    return lambda org: model.objects.filter(organization=org).select_related(*related)


FINDINGS, INVENTORY, AUTHORIZE = 'crypto_view_findings', 'crypto_view_inventory', 'crypto_manage_authorization'

CUSTOMER = {
    'inventory': Resource(INVENTORY, lambda org: exporting.records(org), (
        'id', 'asset_id', 'asset_name', 'category', 'component', 'component_version', 'vendor', 'protocol', 'protocol_version',
        'purpose', 'algorithm:algorithm_name', 'algorithm_key', 'parameter', 'conflicting', 'state:current.state',
        'confidence:current.confidence', 'source:current.source', 'first_seen_at', 'last_seen_at',
        'evidence_valid_until:current.fresh_until'), 'Records in use, with the evidence that counts now.'),
    'evidence': Resource(INVENTORY, lambda org: Observation.objects.filter(record__organization=org).order_by('-pk'), (
        'id', 'record_id', 'authorization_id', 'source', 'state', 'confidence', 'observed_at', 'last_seen_at', 'fresh_until'),
        'Everything that was seen, newest first.'),
    'findings': Resource(FINDINGS, _own(Finding), (
        'number', 'title', 'level', 'priority:points', 'status', 'algorithm:algorithm_name', 'purpose', 'policy:profile_key',
        'policy_version:profile_version', 'rule:rule_id', 'deadline', 'first_seen_at', 'last_seen_at', 'resolved_at'),
        'Findings of every state.'),
    'exceptions': Resource(FINDINGS, _own(CryptoException, 'finding'), (
        'id', 'finding:finding.number', 'status', 'effective_from', 'expires_on', 'responsible_owner', 'decided_at'),
        'Exceptions and requests for one.'),
    'authorizations': Resource(AUTHORIZE, _own(CollectionAuthorization), (
        'id', 'uid', 'status', 'source', 'location_id', 'all_assets', 'categories', 'data_classes', 'effective_from',
        'expires_at', 'min_interval_minutes', 'retention_days'), 'What may be collected.'),
    'assessments': Resource(FINDINGS, _own(Snapshot), (
        'id', 'taken_at', 'policy:profile_key', 'policy_version:profile_version', 'figures'), 'Results over time.'),
    'plans': Resource(FINDINGS, _own(MigrationPlan), (
        'id', 'name', 'scenario', 'status', 'location_id', 'approved_at', 'project_id'), 'Migration plans, without amounts.'),
    'remediation': Resource(FINDINGS, lambda org: FindingTicket.objects.filter(finding__organization=org).select_related(
        'finding', 'ticket__status').order_by('-pk'), (
        'finding:finding.number', 'ticket:ticket.ticket_number', 'ticket_status:ticket.status.name', 'created_at'),
        'Tickets made for findings.'),
    'questions': Resource(FINDINGS, _own(CustomerRequest), (
        'id', 'kind', 'title', 'status', 'due_on', 'created_at', 'answered_at'), 'Questions to the customer.'),
    'schedules': Resource('crypto_schedule_reports', _own(ReportSchedule), (
        'id', 'report:source_key', 'every', 'next_on', 'audience', 'publish', 'active', 'last_result'), 'Report schedules.'),
}
INSTALL = {
    'policies': Resource(FINDINGS, lambda _org: StandardVersion.objects.all(), (
        'id', 'key', 'version', 'title', 'origin', 'status', 'sha256', 'created_at', 'decided_at'), 'Versions of the policies.'),
    'vendors': Resource(FINDINGS, lambda _org: VendorProduct.objects.all(), (
        'id', 'vendor', 'product', 'status', 'post_quantum', 'hybrid', 'supported_versions', 'available_on', 'end_of_support',
        'end_of_life', 'documentation_url', 'source', 'confidence', 'verified_on'), 'What vendors state about their products.'),
    'templates': Resource(FINDINGS, lambda _org: ReportTemplate.objects.filter(organization=None), (
        'id', 'key', 'name', 'version', 'blocks', 'updated_at'), 'Shared report templates.'),
}


# --- answers -----------------------------------------------------------------------

def _value(row, path):
    for part in path.split('.'):
        row = getattr(row, part, None)
        if row is None:
            return None
    return row


def show(resource, row):
    pairs = [field.partition(':') for field in resource.fields]
    return {name: _value(row, path or name) for name, _colon, path in pairs}


def _count(value, default, most):
    if value is None:
        return default
    if not value.isdecimal() or not 1 <= int(value) <= most:
        raise Refused(400, 'bad_page', f'Use a number from 1 to {most}.')
    return int(value)


class Refused(Exception):
    def __init__(self, status, code, message, **more):
        super().__init__(message)
        self.status, self.body = status, {'code': code, 'message': message, **more}


class KeyThrottle(SimpleRateThrottle):
    scope = 'crypto_security'

    def get_cache_key(self, request, view):
        key = getattr(request, 'api_key', None)
        return self.cache_format % {'scope': self.scope, 'ident': f'key{key.pk}'} if key is not None else None


class AssessThrottle(KeyThrottle):
    scope = 'crypto_security_assess'


class Base(APIView):
    authentication_classes = [APIKeyAuthentication]
    permission_classes = [IsAuthenticated]
    api_resource = RESOURCE

    def get_throttles(self):
        return [*super().get_throttles(), KeyThrottle()]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not switches.module_enabled():
            raise Http404('Not found.')
        scopes = getattr(getattr(request, 'api_key', None), 'resource_scopes', None)
        level = scopes.get(RESOURCE) if isinstance(scopes, dict) else None
        if level not in ('read', 'write') or (request.method == 'POST' and level != 'write'):
            raise Refused(403, 'key_scope', 'Use an API key limited to "Cryptographic Security"'
                                            f'{" with write access" if request.method == "POST" else ""}.')

    def handle_exception(self, exc):
        if isinstance(exc, Refused):
            response = Response({'error': exc.body}, status=exc.status)
        else:
            response = super().handle_exception(exc)
            detail = response.data.get('detail', 'The request failed.') if isinstance(response.data, dict) else 'The request failed.'
            response.data = {'error': {'code': getattr(detail, 'code', 'error'), 'message': str(detail)}}
        response.exception = True
        return response

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        # An id for support, in the answer only. A value from the caller is never reflected.
        response['X-Request-ID'] = uuid.uuid4().hex
        response['Cache-Control'] = 'no-store, private'
        return response

    # --- who may see what ---

    def customer(self, org_id, perm):
        on = ScopeSwitch.objects.filter(organization_id=org_id, site_key=0, enabled=True).exists()
        org = Organization.objects.filter(pk=org_id).first() if on and org_id in set(accessible_org_ids(self.request)) else None
        if org is None or not access.has_perm(self.request.user, org, perm):
            raise Http404('Not found.')
        return org

    def customers(self, perm):
        held = access.org_ids(self.request.user, perm)
        ids = set(accessible_org_ids(self.request)) if held is None else set(accessible_org_ids(self.request)) & held
        return Organization.objects.filter(pk__in=ids & set(
            ScopeSwitch.objects.filter(site_key=0, enabled=True).values_list('organization_id', flat=True))).order_by('pk')

    def page(self, rows, shown):
        size = _count(self.request.query_params.get('page_size'), PAGE, MAX_PAGE)
        number = _count(self.request.query_params.get('page'), 1, 10_000)
        found = list(rows[(number - 1) * size:number * size + 1])
        return Response({'page': number, 'page_size': size, 'more': len(found) > size,
                         'results': [shown(row) for row in found[:size]]})


class Root(Base):
    def get(self, request):
        def listed(found):
            return {name: {'about': row.about, 'fields': [field.partition(':')[0] for field in row.fields]}
                    for name, row in found.items()}
        return Response({'api_version': API_VERSION, 'documentation': 'docs/CRYPTO_SECURITY_API.md', 'max_page_size': MAX_PAGE,
                         'max_records': MAX_RECORDS, 'customer_resources': listed(CUSTOMER), 'resources': listed(INSTALL),
                         'record_fields': list(importing.COLUMNS)})


class Customers(Base):
    def get(self, request):
        return self.page(self.customers(FINDINGS), lambda org: {'id': org.pk, 'name': org.name})


class Install(Base):
    def get(self, request, resource):
        if resource not in INSTALL:
            raise Http404('Not found.')
        found = INSTALL[resource]
        if not self.customers(found.perm).exists():
            raise Http404('Not found.')
        return self.page(found.rows(None), lambda row: show(found, row))


class Settings(Base):
    """Which features are on; read only."""

    def get(self, request):
        if not access.can_manage_install(request.user, access.SETTINGS_PERM):
            raise Http404('Not found.')
        conf = CryptoSecuritySettings.get()
        return Response({**{key: getattr(conf, key) for key, _label in FEATURE_SWITCHES},
                         'disabled_categories': conf.disabled_categories, 'stopped': conf.suspended_at is not None})


class List(Base):
    def get(self, request, org_id, resource):
        if resource not in CUSTOMER:
            raise Http404('Not found.')
        found = CUSTOMER[resource]
        return self.page(found.rows(self.customer(org_id, found.perm)), lambda row: show(found, row))


class Summary(Base):
    def get(self, request, org_id):
        org = self.customer(org_id, FINDINGS)
        report, policy = readiness.report(org), policies.profile_for(org)
        return Response({
            'policy': {'key': policy.key, 'version': policy.version, 'title': policy.title}, 'coverage': report['coverage'],
            'readiness': report['metrics'], 'statuses': dict(report['statuses']), 'compliance': report['compliance'],
            'open_findings': {row['key']: {'open': row['all'], 'accepted': row['accepted']} for row in findings.exposure(org)}})


class Places(Base):
    """Readiness place by place."""

    def get(self, request, org_id):
        rows = readiness.report(self.customer(org_id, INVENTORY))['places']
        return self.page(rows, lambda row: {**{key: row[key] for key in ('asset_id', 'asset', 'component', 'purpose', 'status',
                                                                          'remaining')},
                                            'vendor_status': row['vendor'].status if row['vendor'] else 'unknown'})


class Cbom(Base):
    def get(self, request, org_id):
        if not access.has_perm(request.user, self.customer(org_id, INVENTORY), reports.EXPORT):
            raise Http404('Not found.')
        return Response(exporting.cbom(self.customer(org_id, INVENTORY), timezone.now()))


class Reports(Base):
    def get(self, request, org_id):
        org = self.customer(org_id, FINDINGS)
        held = reports.sees(request.user, org)
        rows = [row for row in CryptoReport.objects.filter(organization=org).defer('content')[:MAX_PAGE * 5]
                if set(row.needs) <= held]
        return self.page(rows, lambda row: {
            'id': row.pk, 'report': row.source_key, 'title': row.title, 'audience': row.audience, 'status': row.status,
            'created_at': row.created_at, 'published_at': row.published_at, 'sha256': row.sha256})


class Report(Base):
    def get(self, request, org_id, pk):
        org = self.customer(org_id, reports.EXPORT)
        row = CryptoReport.objects.filter(organization=org, pk=pk).first()
        if row is None or not switches.feature_enabled('reports_enabled') or not reports.can_read(request.user, row):
            raise Http404('Not found.')
        return Response({'id': row.pk, 'sha256': row.sha256, 'content': row.content})


class Audit(Base):
    def get(self, request, org_id):
        from audit.models import AuditLog
        org = self.customer(org_id, 'crypto_view_audit')
        rows = AuditLog.objects.filter(organization=org, object_type__startswith='crypto_security.').order_by('-pk')
        return self.page(rows, lambda row: {
            'at': row.timestamp, 'person': row.username, 'action': row.action, 'description': row.description,
            'event': (row.extra_data or {}).get('event', '')})


# --- writing -----------------------------------------------------------------------

def _plain(row):
    """Only known columns with short, plain values."""
    return (isinstance(row, dict) and set(row) <= set(importing.COLUMNS)
            and not any(isinstance(value, (dict, list)) or len(str(value)) > 500 for value in row.values()))


def _records(body):
    records = body.get('records') if isinstance(body, dict) and set(body) <= {'records', 'dry_run'} else None
    if not isinstance(records, list) or not records:
        raise Refused(400, 'bad_body', 'Send {"records": [...]} and, if wanted, "dry_run".')
    if len(records) > MAX_RECORDS:
        raise Refused(413, 'too_many', f'At most {MAX_RECORDS} records at once.')
    bad = [n for n, row in enumerate(records, 1) if not _plain(row)]
    if bad:
        raise Refused(400, 'bad_records', 'These records have an unknown field or a value that is not plain text. '
                                          'Nothing was stored.', records=bad[:50])
    return records


class Evidence(Base):
    """GET: what was seen. POST: hand in records. They are stored like a file
    import and need an approved authorization for "File import". Sending the
    same records again changes nothing but their date."""

    def get(self, request, org_id):
        return List.get(self, request, org_id, 'evidence')

    def post(self, request, org_id):
        org = self.customer(org_id, 'crypto_import')
        if int(request.META.get('CONTENT_LENGTH') or 0) > MAX_BODY:
            raise Refused(413, 'too_large', 'At most 1 MB at once.')
        records = _records(request.data)
        try:
            result = importing.take_rows(org, records, dry_run=request.data.get('dry_run') is True)
        except importing.FileRefused as exc:
            raise Refused(400, 'key_material', str(exc)) from exc
        return Response(result)


class Assess(Base):
    def get_throttles(self):
        return [*super().get_throttles(), AssessThrottle()]

    def post(self, request, org_id):
        org = self.customer(org_id, 'crypto_run_assessments')
        try:
            outcome = snapshots.assess(org, user=request.user)
        except (findings.NotAllowed, ValidationError) as exc:
            raise Refused(409, 'not_allowed', str(exc)) from exc
        return Response({'created': outcome.created, 'reopened': outcome.reopened, 'resolved': outcome.resolved,
                         'open': outcome.open})
