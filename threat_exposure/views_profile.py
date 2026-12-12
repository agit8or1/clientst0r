"""Business risk profile pages (118.4): business information, data
classification, criticality, dependencies, category applicability, the
industry template choice, and the install-wide template control emphasis
editor. Engine adapter actions (pre-fill, recalculate) live here too.

Every view goes through threat_exposure.access; every save is audited with
its before and after values and queues a background recalculation
(threat_exposure.recalc.request). These pages are the "edit at any time"
path; Customer 360 links them (118.16).
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.forms.models import model_to_dict
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, audit, prefill, recalc, vocab
from .forms_profile import BusinessProcessForm, BusinessProfileForm, DataClassificationForm
from .inputs import (criticality_maps, customer_locations, effective_counts, profile_facts,
                     record_counts)
from .models import (BusinessProcess, BusinessProfile, CategoryApplicabilityDecision, ControlDefinition,
                     CriticalityRating, DataClassificationRecord, IndustryTemplate, RecalculationRequest,
                     ScoreResult)

VIEW = 'threat_view_details'
EDIT = 'threat_edit_assessments'
VERIFY = 'threat_verify_controls'
APPROVE = 'threat_approve_exceptions'
TEMPLATES_PERM = 'threat_manage_templates'

CLASS_LABELS = dict(vocab.DATA_CLASSIFICATIONS)
CRIT_LABELS = dict(vocab.CRITICALITY_CHOICES)
# Assets listed on the criticality page by default (others with ?all=1).
KEY_ASSET_TYPES = ('server', 'firewall', 'router', 'switch', 'nas', 'san', 'load_balancer', 'gateway',
                   'backup_appliance', 'wireless_controller', 'pbx', 'voip_gateway', 'nvr', 'access_control')


def _perms(request, org):
    u = request.user
    return {'can_edit': access.has_perm(u, org, EDIT), 'can_verify': access.has_perm(u, org, VERIFY),
            'can_approve': access.has_perm(u, org, APPROVE),
            'can_sensitive': access.has_perm(u, org, 'threat_view_sensitive'),
            'can_export': access.has_perm(u, org, 'threat_export'),
            'can_create': access.has_perm(u, org, 'threat_create_assessments')}


def _snapshot(obj, fields):
    data = model_to_dict(obj, fields=fields)
    out = {}
    for k, v in data.items():
        if isinstance(v, list) and v and hasattr(v[0], 'pk'):
            v = sorted(x.pk for x in v)
        elif hasattr(v, 'pk'):
            v = v.pk
        out[k] = v if isinstance(v, (str, int, float, bool, list, dict, type(None))) else str(v)
    return out


def _mark_provenance(obj, user, verified):
    """A person's edit: manual, or technician verified when they say so and
    may verify."""
    if verified:
        obj.set_provenance('technician_verified', obj.provenance_sources)
        obj.confirmed_by = user
        obj.confirmed_at = timezone.now()
    else:
        obj.set_provenance('manual', [])


def latest_result(org):
    return ScoreResult.objects.filter(organization=org).order_by('-computed_at', '-pk').first()


def score_context(org):
    result = latest_result(org)
    return {'result': result, 'result_band': vocab.BAND_LABELS.get(result.band, result.band) if result else ''}


def _security_references(org):
    """Customer 360 security-profile entries that document insurance and
    regulation (shown as existing documentation, never copied)."""
    try:
        from customer360.models import SecurityControl
    except ImportError:  # pragma: no cover
        return []
    return list(SecurityControl.objects.filter(organization=org, area__in=('cyber_insurance', 'regulatory')))


@access.require_org_perm(VIEW)
def profile_overview(request, org_id):
    org = request.threat_org
    profile = BusinessProfile.objects.filter(organization=org).select_related('industry_template').first()
    counts = record_counts(org)
    records = {r.classification: r for r in DataClassificationRecord.objects.filter(organization=org)
               .prefetch_related('applications', 'systems')}
    classifications = [{'key': k, 'label': label, 'record': records.get(k)} for k, label in vocab.DATA_CLASSIFICATIONS]
    processes = list(BusinessProcess.objects.filter(organization=org)
                     .prefetch_related('services', 'assets', 'locations', 'vendor_accounts__vendor'))
    crit = criticality_maps(org)
    for p in processes:
        p.crit_label = CRIT_LABELS.get(crit.get(('process', p.pk)), 'Not rated')
    crit_summary = {}
    for (_kind, _pk), level in crit.items():
        crit_summary[level] = crit_summary.get(level, 0) + 1
    decisions = list(CategoryApplicabilityDecision.objects.filter(organization=org)
                     .select_related('created_by', 'decided_by').order_by('category', '-created_at'))
    facts = profile_facts(org, profile, counts)
    return render(request, 'threat_exposure/profile/overview.html', dict(
        _perms(request, org), org=org, profile=profile, counts=effective_counts(org, profile, counts),
        classifications=classifications, processes=processes,
        crit_summary=[(CRIT_LABELS[k], crit_summary.get(k, 0)) for k, _l in vocab.CRITICALITY_CHOICES],
        decisions=decisions, category_choices=[(k, vocab.CATEGORY_LABELS[k]) for k in vocab.CATEGORY_KEYS],
        facts=[(label, facts.get(k)) for k, label in vocab.APPLICABILITY_FACTS],
        **score_context(org), queued=RecalculationRequest.objects.filter(organization=org).first(),
        security_refs=_security_references(org)))


PROFILE_FIELDS = BusinessProfileForm.Meta.fields + ['count_overrides']


@access.require_org_perm(EDIT)
def profile_edit(request, org_id):
    org = request.threat_org
    profile = BusinessProfile.objects.filter(organization=org).first() or BusinessProfile(organization=org)
    can_verify = access.has_perm(request.user, org, VERIFY)
    counts = record_counts(org)
    if request.method == 'POST':
        before = _snapshot(profile, PROFILE_FIELDS) if profile.pk else {}
        form = BusinessProfileForm(request.POST, instance=profile, record_counts=counts, can_verify=can_verify)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                _mark_provenance(obj, request.user, form.cleaned_data.get('verified'))
                if obj.pk is None:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                changes = audit.diff(before, _snapshot(obj, PROFILE_FIELDS))
                if changes:
                    audit.record(request.user, 'update' if before else 'create', obj, 'Business risk profile saved',
                                 event='threat_profile_changed', request=request, changes=changes)
                    recalc.request(org, 'business profile changed', request.user)
            messages.success(request, 'Business risk profile saved.' if changes else 'Nothing changed.')
            return redirect('threat_exposure:profile', org_id=org.pk)
    else:
        form = BusinessProfileForm(instance=profile, record_counts=counts, can_verify=can_verify)
    from customer360.models import CustomerProfile
    return render(request, 'threat_exposure/profile/edit.html', {
        'org': org, 'form': form, 'profile': profile,
        'c360': CustomerProfile.objects.filter(organization=org).first()})


DC_FIELDS = [f for f in DataClassificationForm.Meta.fields]


@access.require_org_perm(EDIT)
def classification_edit(request, org_id, key):
    org = request.threat_org
    if key not in CLASS_LABELS:
        raise Http404('Unknown data classification.')
    record = (DataClassificationRecord.objects.filter(organization=org, classification=key).first()
              or DataClassificationRecord(organization=org, classification=key))
    can_verify = access.has_perm(request.user, org, VERIFY)
    if request.method == 'POST':
        before = _snapshot(record, DC_FIELDS) if record.pk else {}
        form = DataClassificationForm(request.POST, instance=record, org=org, can_verify=can_verify)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                _mark_provenance(obj, request.user, form.cleaned_data.get('verified'))
                if obj.pk is None:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                form.save_m2m()
                changes = audit.diff(before, _snapshot(obj, DC_FIELDS))
                if changes:
                    audit.record(request.user, 'update' if before else 'create', obj,
                                 f'Data classification "{CLASS_LABELS[key]}" saved', event='threat_profile_changed',
                                 request=request, changes=changes)
                    recalc.request(org, 'data classification changed', request.user)
            messages.success(request, f'{CLASS_LABELS[key]} saved.' if changes else 'Nothing changed.')
            return redirect('threat_exposure:profile', org_id=org.pk)
    else:
        form = DataClassificationForm(instance=record, org=org, can_verify=can_verify)
    return render(request, 'threat_exposure/profile/classification.html', {
        'org': org, 'form': form, 'record': record, 'label': CLASS_LABELS[key]})


def _criticality_targets(org, show_all):
    from assets.models import Asset, Service
    from customer360.models import CustomerVendorAccount
    crit = criticality_maps(org)
    assets = Asset.objects.filter(organization=org).order_by('name')
    if not show_all:
        rated = [pk for (kind, pk) in crit if kind == 'asset']
        from django.db.models import Q
        assets = assets.filter(Q(asset_type__in=KEY_ASSET_TYPES) | Q(pk__in=rated))
    services = list(Service.objects.filter(organization=org).order_by('name'))
    groups = [
        ('service', 'Applications and services', [(s.pk, s.name, crit.get(('service', s.pk)),
                                                    vocab.SERVICE_CRITICALITY_MAP.get(s.criticality, ''))
                                                   for s in services]),
        ('asset', 'Systems', [(a.pk, f'{a.name} ({a.get_asset_type_display()})', crit.get(('asset', a.pk)), '')
                              for a in assets[:500]]),
        ('location', 'Locations', [(loc.pk, loc.name, crit.get(('location', loc.pk)), '')
                                   for loc in customer_locations(org).order_by('name')]),
        ('vendor_account', 'Vendors', [(v.pk, str(v.vendor) if v.vendor_id else str(v), crit.get(('vendor_account', v.pk)),
                                        '') for v in CustomerVendorAccount.objects.filter(
                                            organization=org, archived=False).select_related('vendor')]),
        ('process', 'Business processes', [(p.pk, p.name, crit.get(('process', p.pk)), '')
                                           for p in BusinessProcess.objects.filter(organization=org)]),
    ]
    return groups


def _target_obj(org, kind, pk):
    from assets.models import Asset, Service
    from customer360.models import CustomerVendorAccount
    if kind == 'asset':
        return Asset.objects.filter(organization=org, pk=pk).first()
    if kind == 'service':
        return Service.objects.filter(organization=org, pk=pk).first()
    if kind == 'location':
        return customer_locations(org).filter(pk=pk).first()
    if kind == 'vendor_account':
        return CustomerVendorAccount.objects.filter(organization=org, pk=pk).first()
    if kind == 'process':
        return BusinessProcess.objects.filter(organization=org, pk=pk).first()
    return None


@access.require_org_perm(VIEW)
def criticality(request, org_id):
    org = request.threat_org
    show_all = request.GET.get('all') == '1'
    if request.method == 'POST':
        if not access.has_perm(request.user, org, EDIT):
            raise Http404('No such customer.')
        changed = 0
        valid = set(CRIT_LABELS)
        with transaction.atomic():
            for name, value in request.POST.items():
                if not name.startswith('crit-'):
                    continue
                try:
                    _p, kind, pk = name.split('-', 2)
                    pk = int(pk)
                except ValueError:
                    continue
                if kind not in CriticalityRating.TARGETS or (value and value not in valid):
                    continue
                target = _target_obj(org, kind, pk)
                if target is None:
                    continue
                rating = CriticalityRating.objects.filter(organization=org, **{kind: target}).first()
                current = rating.criticality if rating else ''
                if value == current:
                    continue
                if not value:
                    audit.record(request.user, 'delete', rating, f'Criticality of {target} cleared',
                                 event='threat_criticality_changed', request=request,
                                 changes={'criticality': {'from': current, 'to': ''}})
                    rating.delete()
                else:
                    if rating is None:
                        rating = CriticalityRating(organization=org, created_by=request.user, **{kind: target})
                    rating.criticality = value
                    rating.set_provenance('manual', [])
                    rating.updated_by = request.user
                    rating.full_clean()
                    rating.save()
                    audit.record(request.user, 'update', rating, f'Criticality of {target} set',
                                 event='threat_criticality_changed', request=request,
                                 changes={'criticality': {'from': current, 'to': value}})
                changed += 1
            if changed:
                recalc.request(org, 'criticality changed', request.user)
        messages.success(request, f'{changed} criticality rating(s) saved.' if changed else 'Nothing changed.')
        url = redirect('threat_exposure:profile_criticality', org_id=org.pk)
        if show_all:
            url['Location'] += '?all=1'
        return url
    return render(request, 'threat_exposure/profile/criticality.html', dict(
        _perms(request, org), org=org, groups=_criticality_targets(org, show_all), show_all=show_all,
        choices=vocab.CRITICALITY_CHOICES))


PROCESS_FIELDS = BusinessProcessForm.Meta.fields


@access.require_org_perm(EDIT)
def process_edit(request, org_id, pk=None):
    org = request.threat_org
    proc = get_object_or_404(BusinessProcess, organization=org, pk=pk) if pk else BusinessProcess(organization=org)
    if request.method == 'POST':
        before = _snapshot(proc, PROCESS_FIELDS) if proc.pk else {}
        form = BusinessProcessForm(request.POST, instance=proc, org=org)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.set_provenance('manual', [])
                if obj.pk is None:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                form.save_m2m()
                changes = audit.diff(before, _snapshot(obj, PROCESS_FIELDS))
                if changes:
                    audit.record(request.user, 'update' if before else 'create', obj,
                                 f'Business process "{obj.name}" saved', event='threat_profile_changed',
                                 request=request, changes=changes)
                    recalc.request(org, 'business process changed', request.user)
            messages.success(request, 'Business process saved.')
            return redirect('threat_exposure:profile_dependencies', org_id=org.pk)
    else:
        form = BusinessProcessForm(instance=proc, org=org)
    return render(request, 'threat_exposure/profile/process.html', {'org': org, 'form': form, 'process': proc})


@require_POST
@access.require_org_perm(EDIT)
def process_delete(request, org_id, pk):
    org = request.threat_org
    proc = get_object_or_404(BusinessProcess, organization=org, pk=pk)
    with transaction.atomic():
        audit.record(request.user, 'delete', proc, f'Business process "{proc.name}" deleted',
                     event='threat_profile_changed', request=request, extra=_snapshot(proc, PROCESS_FIELDS))
        proc.delete()
        recalc.request(org, 'business process deleted', request.user)
    messages.success(request, 'Business process deleted.')
    return redirect('threat_exposure:profile_dependencies', org_id=org.pk)


@access.require_org_perm(VIEW)
def dependencies(request, org_id):
    """Dependencies between systems, applications, locations, vendors and
    processes. System-to-system dependencies are assets.Relationship rows
    (relation "Depends On"); application dependencies are the Customer 360
    business application records; neither is copied."""
    from assets.models import Asset, Relationship
    from customer360.models import BusinessApplication
    org = request.threat_org
    if request.method == 'POST':
        if not access.has_perm(request.user, org, EDIT):
            raise Http404('No such customer.')
        action = request.POST.get('action')
        if action == 'add':
            try:
                src = Asset.objects.get(organization=org, pk=int(request.POST.get('source', 0)))
                dst = Asset.objects.get(organization=org, pk=int(request.POST.get('target', 0)))
            except (Asset.DoesNotExist, ValueError):
                messages.error(request, 'Pick two systems of this customer.')
                return redirect('threat_exposure:profile_dependencies', org_id=org.pk)
            if src.pk == dst.pk:
                messages.error(request, 'A system cannot depend on itself.')
            else:
                rel, created = Relationship.objects.get_or_create(
                    organization=org, source_type='asset', source_id=src.pk, target_type='asset', target_id=dst.pk,
                    relation_type='depends')
                if created:
                    audit.record(request.user, 'create', rel, f'{src} depends on {dst}', organization=org,
                                 event='threat_dependency_changed', request=request)
                    recalc.request(org, 'dependency added', request.user)
                messages.success(request, 'Dependency recorded.' if created else 'That dependency already exists.')
        elif action == 'remove':
            rel = Relationship.objects.filter(organization=org, pk=request.POST.get('relationship') or 0,
                                              relation_type='depends', source_type='asset',
                                              target_type='asset').first()
            if rel is not None:
                audit.record(request.user, 'delete', rel, 'Dependency removed', organization=org,
                             event='threat_dependency_changed', request=request,
                             extra={'source_id': rel.source_id, 'target_id': rel.target_id})
                rel.delete()
                recalc.request(org, 'dependency removed', request.user)
                messages.success(request, 'Dependency removed.')
        return redirect('threat_exposure:profile_dependencies', org_id=org.pk)
    names = dict(Asset.objects.filter(organization=org).values_list('pk', 'name'))
    rels = [(r, names.get(r.source_id, f'#{r.source_id}'), names.get(r.target_id, f'#{r.target_id}'))
            for r in Relationship.objects.filter(organization=org, relation_type='depends', source_type='asset',
                                                 target_type='asset').order_by('pk')]
    apps = list(BusinessApplication.objects.filter(service__organization=org)
                .select_related('service').prefetch_related('depends_on', 'server_assets', 'locations')[:200])
    processes = list(BusinessProcess.objects.filter(organization=org)
                     .prefetch_related('services', 'assets', 'locations', 'vendor_accounts__vendor'))
    return render(request, 'threat_exposure/profile/dependencies.html', dict(
        _perms(request, org), org=org, relationships=rels, applications=apps, processes=processes,
        assets=sorted(names.items(), key=lambda x: x[1].lower())))


@require_POST
@access.require_org_perm(EDIT)
def applicability(request, org_id):
    """Request, approve, reject or revoke a whole category as not applicable.
    Requesting needs threat_edit_assessments and a justification; deciding
    needs threat_approve_exceptions. Only an approved decision is scored."""
    org = request.threat_org
    action = request.POST.get('action')
    if action == 'request':
        category = request.POST.get('category', '')
        dec = CategoryApplicabilityDecision(organization=org, category=category,
                                            justification=(request.POST.get('justification') or '').strip(),
                                            created_by=request.user, updated_by=request.user)
        try:
            dec.full_clean(exclude=['organization'])
            dec.save()
        except (ValidationError, IntegrityError) as exc:
            messages.error(request, '; '.join(getattr(exc, 'messages', None) or
                                              ['This category already has an open decision.']))
            return redirect('threat_exposure:profile', org_id=org.pk)
        audit.record(request.user, 'create', dec, f'{dec.get_category_display()} requested as not applicable',
                     event='threat_category_na_requested', request=request,
                     extra={'justification': dec.justification[:500]})
        messages.success(request, 'Request recorded. It counts once someone holding "Approve risk exceptions" approves it.')
        return redirect('threat_exposure:profile', org_id=org.pk)
    dec = get_object_or_404(CategoryApplicabilityDecision, organization=org, pk=request.POST.get('decision') or 0)
    transitions = {'approve': ('pending', 'approved'), 'reject': ('pending', 'rejected'),
                   'revoke': ('approved', 'revoked')}
    if action not in transitions:
        raise Http404('Unknown action.')
    if action in ('approve', 'reject') and not access.has_perm(request.user, org, APPROVE):
        messages.error(request, 'Deciding needs the "Approve risk exceptions" permission.')
        return redirect('threat_exposure:profile', org_id=org.pk)
    if action == 'approve' and dec.created_by_id == request.user.pk and not request.user.is_superuser:
        messages.error(request, 'Someone other than the requester approves a not-applicable category.')
        return redirect('threat_exposure:profile', org_id=org.pk)
    frm, to = transitions[action]
    with transaction.atomic():
        dec = CategoryApplicabilityDecision.objects.select_for_update().get(pk=dec.pk)
        if dec.status != frm:
            messages.error(request, f'A {dec.get_status_display().lower()} decision cannot be changed that way.')
            return redirect('threat_exposure:profile', org_id=org.pk)
        dec.status = to
        dec.decided_by = request.user
        dec.decided_at = timezone.now()
        dec.decision_note = (request.POST.get('note') or '')[:255]
        dec.updated_by = request.user
        dec.save()
        audit.record(request.user, 'update', dec, f'{dec.get_category_display()} not applicable: {to}',
                     event=f'threat_category_na_{action}', request=request,
                     changes={'status': {'from': frm, 'to': to}})
        recalc.request(org, 'category applicability changed', request.user)
    messages.success(request, f'Decision {to}.')
    return redirect('threat_exposure:profile', org_id=org.pk)


@require_POST
@access.require_org_perm(EDIT)
def prefill_all(request, org_id):
    """Pre-fill the profile and every service from existing records; never
    overwrites an answer a person gave."""
    from .models import ExternalService
    org = request.threat_org
    written = []
    with transaction.atomic():
        profile = BusinessProfile.objects.filter(organization=org).first()
        if profile is None:
            profile = BusinessProfile(organization=org, created_by=request.user)
        written += prefill.prefill_profile(profile, request.user, request)
        for svc in ExternalService.objects.filter(organization=org, is_archived=False).prefetch_related(
                'website_monitors', 'hostnames', 'assets'):
            written += prefill.prefill_service(svc, request.user, request)
        if written:
            recalc.request(org, 'pre-filled from records', request.user)
    messages.success(request, f'{len(written)} value(s) pre-filled from records.' if written
                     else 'Nothing new to pre-fill from records.')
    target = 'threat_exposure:exposure_list' if request.POST.get('next') == 'exposure' else 'threat_exposure:profile'
    return redirect(target, org_id=org.pk)


@require_POST
@access.require_org_perm(EDIT)
def recalculate_now(request, org_id):
    org = request.threat_org
    row = recalc.recalculate(org, force=True, user=request.user)
    if row is None:
        raise Http404('Threat & Exposure Assessment is turned off.')
    audit.record(request.user, 'update', row, 'Threat score recalculated', event='threat_recalculated',
                 request=request, extra={'final_score': row.final_score, 'insufficient': row.insufficient_data})
    if row.insufficient_data:
        messages.info(request, 'Recalculated: insufficient data for a score yet.')
    else:
        messages.success(request, f'Recalculated: risk {row.final_score}/100.')
    nxt = request.POST.get('next')
    return redirect('threat_exposure:exposure_list' if nxt == 'exposure' else 'threat_exposure:profile',
                    org_id=org.pk)


# --- install-wide: template control emphasis -------------------------------------------------

def _template_controls(template):
    overrides = template.control_overrides or {}
    groups = []
    for key, label in [(k, vocab.CATEGORY_LABELS[k]) for k, _l in vocab.CATEGORY_CHOICES]:
        rows = []
        for c in ControlDefinition.objects.filter(category=key, is_active=True).order_by('sort_order', 'key'):
            spec = overrides.get(c.key) or {}
            rows.append({'control': c, 'applicability': spec.get('applicability') or '',
                         'weight': spec.get('weight') or ''})
        if rows:
            groups.append((key, label, rows))
    return groups


@access.require_install_perm(TEMPLATES_PERM)
def template_controls(request, pk):
    """Control emphasis of an industry template: per control, required /
    recommended / not applicable, and an optional weight 1-10 inside its
    category. A template is a starting point and never claims compliance."""
    template = get_object_or_404(IndustryTemplate, pk=pk)
    if request.method == 'POST':
        new = {}
        errors = []
        keys = set(ControlDefinition.objects.filter(is_active=True).values_list('key', flat=True))
        for key in keys:
            app = request.POST.get(f'app-{key}', '')
            weight = (request.POST.get(f'w-{key}') or '').strip()
            spec = {}
            if app in ('required', 'recommended', 'not_applicable'):
                spec['applicability'] = app
            if weight:
                if not weight.isdigit() or not 1 <= int(weight) <= 10:
                    errors.append(f'{key}: the weight must be a whole number from 1 to 10.')
                    continue
                spec['weight'] = int(weight)
            if spec:
                new[key] = spec
        # keep emphasis on controls that are currently inactive
        for key, spec in (template.control_overrides or {}).items():
            if key not in keys:
                new[key] = spec
        if errors:
            for e in errors[:10]:
                messages.error(request, e)
        else:
            with transaction.atomic():
                t = IndustryTemplate.objects.select_for_update().get(pk=pk)
                before = dict(t.control_overrides or {})
                changes = audit.diff(before, new)
                if changes:
                    t.control_overrides = new
                    t.updated_by = request.user
                    t.full_clean()
                    t.save()
                    audit.record(request.user, 'update', t, f'Control emphasis of "{t.name}" changed',
                                 event='threat_template_changed', request=request, changes=changes)
                    from .models import ScoringConfig
                    cfg = ScoringConfig.objects.select_for_update().filter(pk=1).first() or ScoringConfig.get()
                    cfg.revision = (cfg.revision or 0) + 1
                    cfg.updated_by = request.user
                    cfg.save()
            messages.success(request, f'{len(changes)} control(s) changed.' if changes else 'Nothing changed.')
            return redirect('threat_exposure:template_controls', pk=pk)
    return render(request, 'threat_exposure/profile/template_controls.html', {
        'template_obj': template, 'groups': _template_controls(template)})


@require_POST
@access.require_install_perm(TEMPLATES_PERM)
def template_duplicate(request, pk):
    """A custom copy of a template (weights, bands and control emphasis) to
    tailor; built-in templates stay as shipped."""
    source = get_object_or_404(IndustryTemplate, pk=pk)
    base = f'{source.key}-custom'[:50]
    key = base
    n = 1
    while IndustryTemplate.objects.filter(key=key).exists():
        n += 1
        key = f'{base}-{n}'
    copy = IndustryTemplate.objects.create(
        key=key, name=f'{source.name} (custom)'[:120], description=source.description,
        category_weights=dict(source.category_weights or {}), band_thresholds=dict(source.band_thresholds or {}),
        control_overrides=dict(source.control_overrides or {}), review_interval_days=source.review_interval_days,
        regulatory_notes=source.regulatory_notes, is_active=True, sort_order=source.sort_order + 1,
        updated_by=request.user)
    audit.record(request.user, 'create', copy, f'Industry template "{copy.name}" copied from "{source.name}"',
                 event='threat_template_changed', request=request, extra={'source': source.key})
    messages.success(request, f'"{copy.name}" created. It is a starting point to tailor, not a compliance claim.')
    return redirect('threat_exposure:template_edit', pk=copy.pk)

