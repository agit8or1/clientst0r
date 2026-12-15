"""External exposure inventory (118.5): one ExternalService per externally
accessible service, linked to the records Clientst0r already holds, its
external safeguards (ControlAssessments scoped to the service), its own risk
score from the engine with an expandable "why", and the exposure table with
filtering, sorting and CSV export.

Access: threat_view_details to read, threat_create_assessments to add,
threat_edit_assessments to change, threat_verify_controls to record a
safeguard as verified effective, threat_view_sensitive for network detail
(IP addresses, ports, firewall and NAT rules), threat_export for the CSV.
The pages need the "External exposure inventory" switch.
"""
from __future__ import annotations

import io
from functools import wraps

from django.contrib import messages
from django.db import transaction
from django.db.models import Max, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, audit, prefill, recalc, vocab
from .forms_profile import SENSITIVE_FIELDS, ExternalServiceForm
from .inputs import CONTROL_KINDS, SERVICE_TYPE_ONLY, service_criticality
from .models import ControlAssessment, ControlDefinition, ExternalService
from .scoring import constants as C
from .views_profile import EDIT, VERIFY, VIEW, _perms, _snapshot, score_context

try:  # 117.50 audit-first export guard
    from audit.guard import audited_export
except ImportError:  # pragma: no cover - exercised only before 117.50 is merged
    audited_export = None

CREATE = 'threat_create_assessments'
SENSITIVE = 'threat_view_sensitive'
EXPORT = 'threat_export'

# Exposure table columns backed by safeguard controls (first answered wins).
COLUMN_CONTROLS = (
    ('geo', 'Geo restrictions', ('external-exposure-geographic-restrictions',
                                 'external-exposure-geographic-allowlisting')),
    ('ip_reputation', 'IP reputation', ('external-exposure-inbound-ip-reputation-blocking',)),
    ('waf', 'WAF', ('external-exposure-web-application-firewall',)),
    ('mfa', 'MFA', ('external-exposure-mfa-enforced',)),
    ('patch', 'Patch status', ('external-exposure-current-security-patches',)),
    ('monitoring', 'Monitoring', ('external-exposure-security-alerting', 'external-exposure-central-logging')),
)
COLUMN_KEYS = {k for _c, _l, keys in COLUMN_CONTROLS for k in keys}
GEO_KEYS = {'external-exposure-geographic-restrictions', 'external-exposure-geographic-allowlisting'}
STATE_LABELS = dict(vocab.CONTROL_STATES)
STATE_TONE = {
    'verified_effective': 'active', 'enabled_unverified': 'info', 'partially_implemented': 'info',
    'compensating_control': 'info', 'monitoring_only': 'warn', 'stale': 'warn', 'accepted_risk': 'warn',
    'missing': 'danger', 'failed': 'danger', 'misconfigured': 'danger', 'unknown': 'neutral',
    'not_applicable': 'done',
}
BAND_TONE = {'minimal': 'active', 'low': 'active', 'moderate': 'info', 'elevated': 'warn', 'high': 'danger',
             'critical': 'danger', C.BAND_INSUFFICIENT: 'neutral'}
SORTS = {
    'name': lambda r: r['svc'].name.lower(),
    'criticality': lambda r: -r['crit_level'],
    'risk': lambda r: (r['svc'].risk_score is None, -(r['svc'].risk_score or 0)),
    'verified': lambda r: (r['last_verified'] is None, -(r['last_verified'].timestamp() if r['last_verified'] else 0)),
    'hosting': lambda r: r['svc'].get_hosting_type_display(),
    'exposure': lambda r: r['svc'].get_exposure_display(),
}
EXPORT_HEADER = ['Application', 'Application type', 'Hosting location', 'Business criticality', 'Exposure type',
                 'Intended audience', 'Geo restrictions', 'IP reputation', 'WAF', 'MFA', 'Patch status',
                 'Monitoring', 'Risk score (higher = more risk)', 'Risk band', 'Last verified']


def require_inventory():
    """404 while the "External exposure inventory" switch is off (called
    first in every view, after access.require_org_perm)."""
    if not access.feature_enabled('external_inventory_enabled'):
        raise Http404('The external exposure inventory is turned off.')


def _band(score):
    from .models import ScoringConfig
    if score is None:
        return C.BAND_INSUFFICIENT
    return vocab.band_for(score, ScoringConfig.get().band_thresholds)


def band_label(score):
    return vocab.BAND_LABELS[_band(score)]


def _cell(svc, rows_by_key, keys, customer_rows):
    if keys & GEO_KEYS and svc.public_access_purpose == C.PURPOSE_WORLDWIDE_PUBLIC:
        return {'state': 'not_applicable', 'label': 'Not needed (worldwide public)', 'tone': 'done'}
    for key in keys:
        row = rows_by_key.get(key) or customer_rows.get(key)
        if row is not None and row.state != 'unknown':
            st = row.display_state
            return {'state': st, 'label': STATE_LABELS.get(st, st), 'tone': STATE_TONE.get(st, 'neutral')}
    return {'state': 'unknown', 'label': 'Unknown', 'tone': 'neutral'}


def table_rows(org, services):
    ids = [s.pk for s in services]
    rows = ControlAssessment.objects.filter(organization=org, external_service_id__in=ids,
                                            control__key__in=COLUMN_KEYS).select_related('control')
    by_service = {}
    for r in rows:
        by_service.setdefault(r.external_service_id, {})[r.control.key] = r
    customer_rows = {r.control.key: r for r in ControlAssessment.objects.filter(
        organization=org, scope_kind='customer', control__key__in=COLUMN_KEYS).select_related('control')}
    verified = dict(ControlAssessment.objects.filter(organization=org, external_service_id__in=ids)
                    .values('external_service_id').annotate(m=Max('last_verified_at'))
                    .values_list('external_service_id', 'm'))
    out = []
    for s in services:
        crit_key = service_criticality(s)
        lv = [d for d in (s.last_verified_at, verified.get(s.pk)) if d]
        out.append({
            'svc': s, 'crit_key': crit_key, 'crit_label': dict(vocab.CRITICALITY_CHOICES).get(crit_key, 'Not rated'),
            'crit_level': vocab.CRITICALITY_LEVEL.get(crit_key, 0),
            'hosting': (str(s.location) if s.location_id else '') or s.hosting_provider or s.get_hosting_type_display(),
            'cells': [(code, label, _cell(s, by_service.get(s.pk, {}), set(keys), customer_rows))
                      for code, label, keys in COLUMN_CONTROLS],
            'band': _band(s.risk_score), 'band_label': band_label(s.risk_score),
            'band_tone': BAND_TONE.get(_band(s.risk_score), 'neutral'), 'last_verified': max(lv) if lv else None,
        })
    return out


def _filtered(request, org):
    qs = ExternalService.objects.filter(organization=org).select_related('location', 'service')
    g = request.GET
    qs = qs.filter(is_archived=g.get('archived') == '1')
    if g.get('q'):
        q = g['q'].strip()
        qs = qs.filter(Q(name__icontains=q) | Q(description__icontains=q) | Q(hosting_provider__icontains=q))
    for field, choices in (('app_type', vocab.EXTERNAL_APP_TYPES), ('hosting_type', vocab.HOSTING_TYPES),
                           ('exposure', vocab.EXPOSURE_CHOICES), ('public_access_purpose', vocab.PUBLIC_ACCESS_PURPOSES)):
        v = g.get(field)
        if v and v in dict(choices):
            qs = qs.filter(**{field: v})
    rows = table_rows(org, list(qs))
    crit = g.get('criticality')
    if crit and crit in dict(vocab.CRITICALITY_CHOICES):
        rows = [r for r in rows if r['crit_key'] == crit]
    band = g.get('band')
    if band:
        rows = [r for r in rows if r['band'] == band]
    sort = g.get('sort') or 'risk'
    desc = sort.startswith('-')
    key = SORTS.get(sort.lstrip('-'), SORTS['risk'])
    rows.sort(key=key, reverse=desc)
    return rows, sort


@access.require_org_perm(VIEW)
def exposure_list(request, org_id):
    require_inventory()
    org = request.threat_org
    rows, sort = _filtered(request, org)
    from customer360.models import CustomerHostname
    linked = set(ExternalService.hostnames.through.objects.filter(
        externalservice__organization=org).values_list('customerhostname_id', flat=True))
    suggestions = list(CustomerHostname.objects.filter(organization=org, is_internal=False, is_archived=False)
                       .exclude(pk__in=linked).order_by('fqdn')[:15])
    from .models import RecalculationRequest
    params = request.GET.copy()
    params.pop('sort', None)
    return render(request, 'threat_exposure/exposure/list.html', dict(
        _perms(request, org), org=org, rows=rows, sort=sort, columns=[(c, label) for c, label, _k in COLUMN_CONTROLS],
        filters=request.GET, query=params.urlencode(), suggestions=suggestions,
        app_types=vocab.EXTERNAL_APP_TYPES, hosting_types=vocab.HOSTING_TYPES, exposures=vocab.EXPOSURE_CHOICES,
        purposes=vocab.PUBLIC_ACCESS_PURPOSES, criticalities=vocab.CRITICALITY_CHOICES,
        bands=[(k, label) for k, label, _lo in vocab.DEFAULT_BANDS] + [(C.BAND_INSUFFICIENT, 'Insufficient data')],
        queued=RecalculationRequest.objects.filter(organization=org).first(), **score_context(org)))


def _export_csv(request, org_id):
    from core import csv_safe
    org = request.threat_org
    rows, _sort = _filtered(request, org)
    buf = io.StringIO()
    w = csv_safe.writer(buf)
    w.writerow(EXPORT_HEADER)
    for r in rows:
        s = r['svc']
        cells = {code: cell['label'] for code, _l, cell in r['cells']}
        w.writerow([s.name, s.get_app_type_display(), r['hosting'], r['crit_label'], s.get_exposure_display(),
                    s.get_public_access_purpose_display() if s.public_access_purpose else 'Not documented',
                    cells['geo'], cells['ip_reputation'], cells['waf'], cells['mfa'], cells['patch'],
                    cells['monitoring'], s.risk_score if s.risk_score is not None else 'Insufficient data',
                    r['band_label'], r['last_verified'].strftime('%Y-%m-%d') if r['last_verified'] else 'Never'])
    resp = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="external-exposure-{org.pk}-{timezone.localdate():%Y%m%d}.csv"'
    resp['X-Export-Rows'] = str(len(rows))
    return resp


def _audit_first(view):
    """Fallback for the 117.50 guard: the export entry is written first and
    the file is not sent when it cannot be written."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        from audit.guard import AuditUnavailable, require_audit
        response = view(request, *args, **kwargs)
        if response.status_code >= 300:
            return response
        try:
            require_audit('threat_exposure_export', request=request, user=request.user, action='export',
                          organization=request.threat_org, object_type='threat_exposure.ExternalService',
                          object_repr=f'External exposure of {request.threat_org}'[:255],
                          description='External exposure table exported (CSV)',
                          extra_data={'rows': response.get('X-Export-Rows'), 'query': dict(request.GET.items())})
        except AuditUnavailable as exc:
            return HttpResponse(str(exc), status=503, content_type='text/plain')
        return response
    return wrapped


_guarded = (audited_export('threat_exposure_export', object_type='threat_exposure.ExternalService')(_export_csv)
            if audited_export is not None else _audit_first(_export_csv))


@access.require_org_perm(EXPORT)
def exposure_export(request, org_id):
    """CSV of the exposure table; needs threat_export; the audit entry is
    written before the file leaves (117.50 guard)."""
    require_inventory()
    return _guarded(request, org_id=org_id)


def _form_initial(request, org):
    """Pre-fill a new service from a documented record (?hostname= / ?application=)."""
    from customer360.models import BusinessApplication, CustomerHostname
    initial = {}
    hid = request.GET.get('hostname')
    if hid and hid.isdigit():
        h = CustomerHostname.objects.filter(organization=org, pk=int(hid)).first()
        if h is not None:
            initial.update(name=h.fqdn, hostnames=[h.pk], exposure=C.EXPOSURE_INTERNET_FACING)
            if h.domain_id:
                initial['domains'] = [h.domain_id]
            if h.asset_id:
                initial['assets'] = [h.asset_id]
            for f in ('hosting_service', 'cloud_service'):
                if getattr(h, f'{f}_id', None):
                    initial[f] = getattr(h, f'{f}_id')
            if getattr(h, 'application_id', None):
                app = BusinessApplication.objects.filter(pk=h.application_id, service__organization=org).first()
                if app is not None:
                    initial['business_application'] = app.pk
            if h.purpose == 'website':
                initial['app_type'] = 'public_website'
    aid = request.GET.get('application')
    if aid and aid.isdigit():
        app = BusinessApplication.objects.filter(service__organization=org, pk=int(aid)).select_related('service').first()
        if app is not None:
            initial.update(name=app.service.name, business_application=app.pk, service=app.service_id,
                           app_version=app.version, assets=[a.pk for a in app.server_assets.all()])
            if app.vendor_account_id:
                initial['responsible_vendor'] = app.vendor_account_id
    return initial


FORM_FIELDS = ExternalServiceForm.Meta.fields


def _save_service(request, org, svc, form, created):
    before = {} if created else _snapshot(svc, FORM_FIELDS)
    with transaction.atomic():
        obj = form.save(commit=False)
        if form.cleaned_data.get('verified'):
            obj.set_provenance('technician_verified', [])
            obj.confirmed_by = request.user
            obj.confirmed_at = timezone.now()
            obj.last_verified_at = timezone.now()
            obj.verified_by = request.user
        else:
            src = []
            if created and request.GET.get('hostname'):
                src = [{'type': 'customer360.CustomerHostname', 'id': int(request.GET['hostname'])}]
            obj.set_provenance('manual', src)
        if created:
            obj.created_by = request.user
        obj.updated_by = request.user
        obj.save()
        form.save_m2m()
        after = _snapshot(obj, FORM_FIELDS)
        changes = audit.diff(before, after)
        # Never write network detail values into the audit log of a user who cannot see them.
        for name in SENSITIVE_FIELDS:
            if name in changes:
                changes[name] = {'changed': True}
        if changes or created:
            audit.record(request.user, 'create' if created else 'update', obj,
                         f'External service "{obj.name}" {"added" if created else "changed"}',
                         event='threat_external_service_changed', request=request, changes=changes)
        prefill.prefill_service(obj, request.user, request)
        recalc.request(org, 'external service changed', request.user)
    return obj


@access.require_org_perm(CREATE)
def service_create(request, org_id):
    require_inventory()
    org = request.threat_org
    sensitive = access.has_perm(request.user, org, SENSITIVE)
    can_verify = access.has_perm(request.user, org, VERIFY)
    svc = ExternalService(organization=org)
    if request.method == 'POST':
        form = ExternalServiceForm(request.POST, instance=svc, org=org, sensitive=sensitive, can_verify=can_verify)
        if form.is_valid():
            obj = _save_service(request, org, svc, form, True)
            messages.success(request, f'"{obj.name}" added. Record its external safeguards next.')
            return redirect('threat_exposure:service_safeguards', org_id=org.pk, pk=obj.pk)
    else:
        form = ExternalServiceForm(instance=svc, org=org, sensitive=sensitive, can_verify=can_verify,
                                   initial=_form_initial(request, org))
    return render(request, 'threat_exposure/exposure/form.html', {'org': org, 'form': form, 'svc': None,
                                                                   'sensitive': sensitive})


@access.require_org_perm(EDIT)
def service_edit(request, org_id, pk):
    require_inventory()
    org = request.threat_org
    svc = get_object_or_404(ExternalService, organization=org, pk=pk)
    sensitive = access.has_perm(request.user, org, SENSITIVE)
    can_verify = access.has_perm(request.user, org, VERIFY)
    if request.method == 'POST':
        form = ExternalServiceForm(request.POST, instance=svc, org=org, sensitive=sensitive, can_verify=can_verify)
        if form.is_valid():
            _save_service(request, org, svc, form, False)
            messages.success(request, 'Service saved.')
            return redirect('threat_exposure:service_detail', org_id=org.pk, pk=svc.pk)
    else:
        form = ExternalServiceForm(instance=svc, org=org, sensitive=sensitive, can_verify=can_verify)
    return render(request, 'threat_exposure/exposure/form.html', {'org': org, 'form': form, 'svc': svc,
                                                                   'sensitive': sensitive})


def service_controls(svc):
    """External exposure safeguards that apply to this service type."""
    out = []
    for c in ControlDefinition.objects.filter(category='external_exposure', is_active=True).order_by('sort_order'):
        if c.default_scope != 'service':
            continue
        only = SERVICE_TYPE_ONLY.get(c.key)
        if only is not None and svc.app_type not in only:
            continue
        out.append(c)
    return out


def _safeguard_rows(svc):
    existing = {r.control_id: r for r in ControlAssessment.objects.filter(
        organization=svc.organization, external_service=svc).select_related('control', 'confirmed_by')}
    groups = []
    for c in service_controls(svc):
        row = existing.get(c.pk)
        context_na = bool(svc.public_access_purpose
                          and CONTROL_KINDS.get(c.key) in C_CONTEXT.get(svc.public_access_purpose, ()))
        st = row.display_state if row else 'unknown'
        item = {'control': c, 'row': row, 'state': row.state if row else 'unknown', 'display_state': st,
                'state_label': STATE_LABELS.get(st, st), 'tone': STATE_TONE.get(st, 'neutral'),
                'context_na': context_na}
        if groups and groups[-1][0] == c.group:
            groups[-1][1].append(item)
        else:
            groups.append((c.group, [item]))
    return groups


def _context_map():
    from .scoring import DEFAULT_MODEL
    return dict(DEFAULT_MODEL.context_not_applicable)


C_CONTEXT = _context_map()


@access.require_org_perm(VIEW)
def service_detail(request, org_id, pk):
    require_inventory()
    org = request.threat_org
    svc = get_object_or_404(ExternalService.objects.select_related(
        'location', 'hosting_service', 'cloud_service', 'business_application__service', 'service',
        'business_owner', 'technical_owner', 'responsible_vendor__vendor', 'responsible_technician',
        'network_segment', 'firewall_asset'), organization=org, pk=pk)
    sensitive = access.has_perm(request.user, org, SENSITIVE)
    why = (svc.detail or {}).get('score') or {}
    crit = service_criticality(svc)
    from . import acceptance
    from .models import RiskException
    decisions = list(RiskException.objects.filter(organization=org).filter(acceptance.q_for_service(svc))
                     .distinct().order_by('-created_at')[:10])
    return render(request, 'threat_exposure/exposure/detail.html', dict(
        _perms(request, org), org=org, svc=svc, sensitive=sensitive, why=why, groups=_safeguard_rows(svc),
        crit_label=dict(vocab.CRITICALITY_CHOICES).get(crit, 'Not rated'),
        band=_band(svc.risk_score), band_label=band_label(svc.risk_score),
        band_tone=BAND_TONE.get(_band(svc.risk_score), 'neutral'),
        classes=[dict(vocab.DATA_CLASSIFICATIONS).get(k, k) for k in svc.data_classifications or []],
        state_labels=STATE_LABELS, decisions=decisions,
        can_request_decision=acceptance.enabled() and acceptance.can_request(request.user, org),
        hosts=prefill.host_protection_rows(svc), ladder=vocab.PROTECTION_STATES))


@access.require_org_perm(EDIT)
def service_safeguards(request, org_id, pk):
    """Record every external safeguard of a service: state, evidence, when it
    was observed, compensating, and the justification a "Not applicable"
    needs. "Verified effective" needs threat_verify_controls."""
    require_inventory()
    org = request.threat_org
    svc = get_object_or_404(ExternalService, organization=org, pk=pk)
    can_verify = access.has_perm(request.user, org, VERIFY)
    groups = _safeguard_rows(svc)
    if request.method == 'POST':
        errors = []
        changed = []
        valid_states = {k for k, _l in vocab.TECHNICAL_STATES}
        with transaction.atomic():
            for _g, items in groups:
                for item in items:
                    c = item['control']
                    p = f'c{c.pk}-'
                    state = request.POST.get(p + 'state', item['state'])
                    if state not in valid_states:
                        errors.append(f'{c.title}: unknown state.')
                        continue
                    evidence = (request.POST.get(p + 'evidence') or '').strip()[:2000]
                    justification = (request.POST.get(p + 'justification') or '').strip()[:2000]
                    compensating = request.POST.get(p + 'compensating') == 'on'
                    verified = can_verify and request.POST.get(p + 'verified') == 'on'
                    observed = (request.POST.get(p + 'observed') or '').strip()
                    row = item['row']
                    old = ({'state': row.state, 'evidence': row.evidence_summary, 'justification': row.justification,
                            'compensating': row.compensating,
                            'observed': row.observed_at.date().isoformat() if row.observed_at else ''}
                           if row else {'state': 'unknown', 'evidence': '', 'justification': '', 'compensating': False,
                                        'observed': ''})
                    new = {'state': state, 'evidence': evidence, 'justification': justification,
                           'compensating': compensating, 'observed': observed}
                    if new == old and not verified:
                        continue
                    if state == 'verified_effective' and not can_verify and old['state'] != 'verified_effective':
                        errors.append(f'{c.title}: recording "Verified effective" needs the "Mark controls verified" '
                                      'permission.')
                        continue
                    if state == 'not_applicable' and not justification:
                        errors.append(f'{c.title}: "Not applicable" needs a justification.')
                        continue
                    if row is None:
                        row = ControlAssessment(organization=org, control=c, scope_kind='service',
                                                external_service=svc, created_by=request.user)
                    observed_at = None
                    if observed:
                        try:
                            from datetime import date, datetime, time
                            observed_at = timezone.make_aware(datetime.combine(date.fromisoformat(observed), time(12)))
                        except ValueError:
                            errors.append(f'{c.title}: the observed date is not a date.')
                            continue
                    row.state = state
                    row.evidence_summary = evidence
                    row.justification = justification
                    row.compensating = compensating
                    row.observed_at = observed_at or (timezone.now() if state != 'unknown' else None)
                    row.evidence_source = 'technician'
                    row.source_connected = None
                    row.detail = {k: v for k, v in (row.detail or {}).items() if k != 'source'}
                    if state == 'not_applicable':
                        row.not_applicable_by = request.user
                    if verified:
                        row.set_provenance('technician_verified', row.provenance_sources)
                        row.confirmed_by = request.user
                        row.confirmed_at = timezone.now()
                        row.last_verified_at = timezone.now()
                        row.verified_by = request.user
                    else:
                        row.set_provenance('manual', [])
                    row.updated_by = request.user
                    row.full_clean()
                    row.save()
                    changes = audit.diff(old, new)
                    if verified:
                        changes['verified'] = {'from': False, 'to': True}
                    audit.record(request.user, 'update', row, f'Safeguard "{c.title}" on "{svc.name}" recorded',
                                 event='threat_control_changed', request=request, changes=changes)
                    changed.append(c.key)
            if errors:
                transaction.set_rollback(True)
            elif changed:
                recalc.request(org, 'external safeguards changed', request.user)
        if errors:
            for e in errors[:12]:
                messages.error(request, e)
        else:
            messages.success(request, f'{len(changed)} safeguard(s) saved.' if changed else 'Nothing changed.')
            return redirect('threat_exposure:service_detail', org_id=org.pk, pk=svc.pk)
    return render(request, 'threat_exposure/exposure/safeguards.html', {
        'org': org, 'svc': svc, 'groups': groups, 'states': vocab.TECHNICAL_STATES, 'can_verify': can_verify})


@require_POST
@access.require_org_perm(EDIT)
def service_archive(request, org_id, pk):
    require_inventory()
    org = request.threat_org
    svc = get_object_or_404(ExternalService, organization=org, pk=pk)
    restore = request.POST.get('restore') == '1'
    with transaction.atomic():
        ExternalService.objects.filter(pk=svc.pk).update(is_archived=not restore, updated_by=request.user,
                                                         updated_at=timezone.now())
        audit.record(request.user, 'update', svc, f'External service "{svc.name}" {"restored" if restore else "archived"}',
                     event='threat_external_service_changed', request=request,
                     changes={'is_archived': {'from': restore, 'to': not restore}})
        recalc.request(org, 'external service archived', request.user)
    messages.success(request, 'Service restored.' if restore else 'Service archived. Its history is kept.')
    return redirect('threat_exposure:exposure_list', org_id=org.pk)
