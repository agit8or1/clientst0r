"""Category pages of identity (118.7), endpoint (118.8), email (118.10) and
cloud, SaaS and data protection (118.11) under
/threat-exposure/<org_id>/<area>/.

These pages are where a technician records and edits every item of the four
spec sections at any time; 118.16 links them from Customer 360. Every view
goes through threat_exposure.access (module switch, customer scope,
permission); every save is audited (coverage.capture). Nothing here calls an
outside service: "Refresh from synced records" reads only Clientst0r's
database.
"""
from __future__ import annotations

from collections import OrderedDict

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import access, applicability, audit, vocab
from .coverage import capture, prefill_cloud, prefill_email, prefill_endpoint, refresh
from .coverage.capture import EDIT_PERM, SENSITIVE_PERM, VERIFY_PERM, VIEW_PERM, get_area, scope_kwargs
from .coverage.forms import (STATE_TONES, ControlAnswerForm, EmailProfileForm, FreshnessPolicyForm,
                             NewCoverageRowForm, ProtectionStateForm)
from .forms import CategoryNAForm


def _perms(request, org):
    u = request.user
    return {'can_edit': access.has_perm(u, org, EDIT_PERM), 'can_verify': access.has_perm(u, org, VERIFY_PERM),
            'can_sensitive': access.has_perm(u, org, SENSITIVE_PERM),
            'can_approve_na': access.has_perm(u, org, applicability.APPROVE_PERM)}


def _row_view(row):
    state = row.display_state
    return {'row': row, 'state': state, 'state_label': vocab.CONTROL_STATE_LABELS.get(state, state),
            'tone': STATE_TONES.get(state, 'neutral'), 'prefill': (row.detail or {}).get('prefill'),
            'scope_label': _scope_label(row)}


def _scope_label(row):
    if row.scope_kind == 'customer':
        return 'Whole customer'
    if row.scope_kind == 'population':
        return row.population
    if row.scope_kind == 'asset' and row.asset_id:
        return f'Asset: {row.asset.name}'
    return dict(vocab.SCOPE_KINDS).get(row.scope_kind, row.scope_kind)


def _groups(org, area):
    from .models import ControlAssessment
    rows = {}
    for r in (ControlAssessment.objects.filter(organization=org, control__category__in=area.categories)
              .select_related('control', 'asset').order_by('scope_key')):
        rows.setdefault(r.control_id, []).append(r)
    groups = OrderedDict()
    for c in capture.controls_for(area):
        mine = [_row_view(r) for r in rows.get(c.pk, [])]
        key = (vocab.CATEGORY_LABELS.get(c.category, c.category), c.group)
        groups.setdefault(key, []).append({'control': c, 'rows': mine})
    return [{'category': k[0], 'group': k[1], 'items': v} for k, v in groups.items()]


@access.require_org_perm(VIEW_PERM)
def area_page(request, org_id, area):
    org = request.threat_org
    area = get_area(area)
    ctx = {'org': org, 'area': area, 'areas': list(capture.AREAS.values()), 'groups': _groups(org, area),
           'sources': refresh.sources(area.slug, org),
           'na_rows': applicability.decisions(org, area.categories)[:20],
           'na_form': CategoryNAForm(categories=area.categories),
           'state_labels': vocab.CONTROL_STATE_LABELS}
    ctx.update(_perms(request, org))
    if area.slug == 'identity':
        ctx['coverage_form'] = NewCoverageRowForm(controls=[c for c in capture.controls_for(area)
                                                            if c.measures_coverage])
    elif area.slug == 'endpoint':
        from .models import EndpointFreshnessPolicy, EndpointProtectionState
        ctx['protection_rows'] = (EndpointProtectionState.objects.filter(organization=org)
                                  .select_related('asset')[:500])
        ctx['candidates'] = list(prefill_endpoint.finding_candidates(org)[:100])
        ctx['policy'] = EndpointFreshnessPolicy.get()
        ctx['can_manage_policy'] = access.can_manage_install(request.user, 'threat_manage_scoring')
    elif area.slug == 'email':
        from .models import EmailSecurityProfile
        prof = EmailSecurityProfile.objects.filter(organization=org).first()
        ctx['profile'] = prof
        ctx['profile_form'] = EmailProfileForm(initial={
            'email_provider': getattr(prof, 'email_provider', ''),
            'email_security_provider': getattr(prof, 'email_security_provider', ''),
            'notes': getattr(prof, 'notes', '')})
        ctx['domain_facts'] = prefill_email.domain_facts(org)
    elif area.slug == 'cloud':
        ctx['secure_scores'] = prefill_cloud.latest_secure_scores(org)
    return render(request, 'threat_exposure/identity/area.html', ctx)


def _scope_from(request, org):
    src = request.POST if request.method == 'POST' else request.GET
    kind = src.get('scope_kind') or 'customer'
    if kind == 'population':
        pop = (src.get('population') or '').strip()
        if not pop:
            raise Http404('Population missing.')
        return scope_kwargs('population', population=pop)
    if kind == 'asset':
        from assets.models import Asset
        asset = get_object_or_404(Asset, pk=src.get('asset'), organization=org)
        return scope_kwargs('asset', asset=asset)
    if kind != 'customer':
        raise Http404('This page edits customer, population and asset scopes.')
    return scope_kwargs()


@access.require_org_perm(VIEW_PERM)
def control_edit(request, org_id, area, control_key):
    from .models import ControlDefinition
    org = request.threat_org
    area = get_area(area)
    control = get_object_or_404(ControlDefinition, key=control_key, category__in=area.categories, is_active=True)
    perms = _perms(request, org)
    scope = _scope_from(request, org)
    row = capture.get_row(org, control, scope)
    identity = area.slug == 'identity'
    if request.method == 'POST':
        if not perms['can_edit']:
            raise PermissionDenied('Recording an answer needs the "Edit assessments" permission.')
        form = ControlAnswerForm(request.POST, control=control, identity=identity)
        if form.is_valid():
            try:
                capture.save_answer(request.user, org, control, scope, form.answer_values(),
                                    verify=form.cleaned_data.get('verify'), request=request,
                                    detail=form.detail_values() if identity else None)
            except PermissionDenied as exc:
                form.add_error(None, str(exc))
            except ValidationError as exc:
                for field, errs in getattr(exc, 'message_dict', {'__all__': exc.messages}).items():
                    form.add_error(field if field in form.fields else None, errs)
            else:
                messages.success(request, f'{control.title} saved.')
                return redirect('threat_exposure:area', org_id=org.pk, area=area.slug)
    else:
        initial = {'state': 'unknown', 'evidence_source': 'technician'}
        if row is not None:
            initial.update({f: getattr(row, f) for f in capture.ANSWER_FIELDS})
            initial.update({k: (row.detail or {}).get(k, '') for k in ('application', 'platform', 'account_type')})
        form = ControlAnswerForm(initial=initial, control=control, identity=identity)
    observations = []
    if row is not None and row.pk:
        observations = list(row.observations.order_by('-observed_at', '-pk')[:10])
    ctx = {'org': org, 'area': area, 'control': control, 'row': row, 'row_view': _row_view(row) if row else None,
           'form': form, 'scope': scope, 'scope_asset_id': getattr(scope['asset'], 'pk', ''),
           'observations': observations, 'areas': list(capture.AREAS.values())}
    ctx.update(perms)
    return render(request, 'threat_exposure/identity/control_edit.html', ctx)


@require_POST
@access.require_org_perm(EDIT_PERM)
def refresh_area(request, org_id, area):
    org = request.threat_org
    area = get_area(area)
    summary = refresh.run(area.slug, org, request.user, request=request)
    text = (f'Refreshed from synced records: {summary["updated"]} answer(s) updated, {summary["kept"]} kept because '
            f'a person recorded them, {summary["observations"]} observation(s) stored.')
    if 'candidates' in summary:
        text += f' {summary["candidates"]} new finding candidate(s), {summary["cleared"]} cleared.'
    if summary.get('secure_scores'):
        text += f' Secure Score stored for {summary["secure_scores"]} tenant(s).'
    if summary.get('services'):
        text += f' Host protection carried onto {summary["services"]} external service(s).'
        from . import recalc
        recalc.request(org, 'host protection carried onto services', request.user)
    messages.success(request, text)
    return redirect('threat_exposure:area', org_id=org.pk, area=area.slug)


@require_POST
@access.require_org_perm(EDIT_PERM)
def coverage_add(request, org_id, area):
    org = request.threat_org
    area = get_area(area)
    form = NewCoverageRowForm(request.POST, controls=[c for c in capture.controls_for(area) if c.measures_coverage])
    if not form.is_valid():
        messages.error(request, 'Pick a control and name the population.')
        return redirect('threat_exposure:area', org_id=org.pk, area=area.slug)
    url = reverse('threat_exposure:control_edit', args=[org.pk, area.slug, form.cleaned_data['control']])
    from urllib.parse import urlencode
    return redirect(url + '?' + urlencode({'scope_kind': 'population',
                                           'population': form.cleaned_data['population'].strip()}))


@require_POST
@access.require_org_perm(VIEW_PERM)
def category_na(request, org_id, area):
    """Request, approve, reject or revoke a whole category of this area as not
    applicable (threat_exposure.applicability enforces the rules)."""
    from .models import CategoryApplicabilityDecision
    org = request.threat_org
    area = get_area(area)
    action = request.POST.get('action')
    try:
        if action == 'request':
            form = CategoryNAForm(request.POST, categories=area.categories)
            if not form.is_valid():
                raise ValidationError('Pick the category and write a justification.')
            applicability.request_na(request.user, org, form.cleaned_data['category'],
                                     form.cleaned_data['justification'], request=request)
            messages.success(request, 'Request recorded. It counts once someone with "Approve exceptions" approves '
                                      'it.')
        elif action in applicability.DECISIONS:
            row = get_object_or_404(CategoryApplicabilityDecision, pk=request.POST.get('pk') or 0,
                                    organization=org, category__in=area.categories)
            row = applicability.decide(request.user, row, action, request.POST.get('note', ''), request=request)
            messages.success(request, str(row))
        else:
            raise Http404('Unknown action.')
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect('threat_exposure:area', org_id=org.pk, area=area.slug)


@access.require_org_perm(VIEW_PERM)
def protection_edit(request, org_id, pk=None):
    """Add or edit one product's protection ladder on one asset (endpoint)."""
    from assets.models import Asset

    from .models import EndpointProtectionState
    org = request.threat_org
    perms = _perms(request, org)
    row = get_object_or_404(EndpointProtectionState, pk=pk, organization=org) if pk else None
    assets = list(Asset.objects.filter(organization=org, asset_type__in=prefill_endpoint.ENDPOINT_ASSET_TYPES)
                  .order_by('name')[:1000])
    if request.method == 'POST':
        if not perms['can_edit']:
            raise PermissionDenied('Recording protection needs the "Edit assessments" permission.')
        form = ProtectionStateForm(request.POST, assets=assets, lock_endpoint=row is not None)
        verify = request.POST.get('verify') == 'on'
        if verify and not perms['can_verify']:
            raise PermissionDenied('Verifying needs the "Verify controls" permission.')
        if form.is_valid():
            d = form.cleaned_data
            with transaction.atomic():
                before = {} if row is None else _eps_snapshot(row)
                if row is None:
                    asset = get_object_or_404(Asset, pk=d['endpoint'], organization=org)
                    row = (EndpointProtectionState.objects.filter(organization=org, endpoint_key=f'asset:{asset.pk}',
                                                                  product=d['product'].strip()).first()
                           or EndpointProtectionState(organization=org, asset=asset, created_by=request.user,
                                                      endpoint_name=asset.name[:255],
                                                      is_server=asset.asset_type == 'server'))
                row.product = d['product'].strip()
                row.product_kind = d['product_kind']
                chosen = set(d.get('protection_states') or [])
                row.protection_states = [k for k in vocab.PROTECTION_STATE_KEYS if k in chosen]
                for f in ('agent_last_seen', 'definitions_updated_at', 'engine_updated_at', 'failed_updates',
                          'stalled_updates', 'pending_reboot'):
                    setattr(row, f, d.get(f))
                row.notes = d.get('notes') or ''
                row.observed_states = [s for s in (row.observed_states or []) if s in chosen]
                row.set_provenance('technician_verified' if verify else 'manual',
                                   [{'type': 'user', 'id': request.user.pk, 'label': request.user.get_username()}])
                if verify:
                    from django.utils import timezone
                    row.confirmed_by, row.confirmed_at = request.user, timezone.now()
                row.updated_by = request.user
                row.clean()
                row.save()
                audit.record(request.user, 'update' if before else 'create', row, f'{row} recorded',
                             event='threat_protection_state_saved', organization=org, request=request,
                             changes=audit.diff(before, _eps_snapshot(row)))
            messages.success(request, f'{row} saved. Refresh from synced records to update the coverage answers.')
            return redirect('threat_exposure:area', org_id=org.pk, area='endpoint')
    else:
        initial = {}
        if row is not None:
            initial = {f: getattr(row, f) for f in ('product', 'product_kind', 'protection_states', 'agent_last_seen',
                                                     'definitions_updated_at', 'engine_updated_at', 'failed_updates',
                                                     'stalled_updates', 'pending_reboot', 'notes')}
            initial['endpoint'] = str(row.asset_id or '')
        form = ProtectionStateForm(initial=initial, assets=assets, lock_endpoint=row is not None)
    ctx = {'org': org, 'row': row, 'form': form, 'area': get_area('endpoint'), 'areas': list(capture.AREAS.values())}
    ctx.update(perms)
    return render(request, 'threat_exposure/endpoint/protection_edit.html', ctx)


def _eps_snapshot(row):
    out = {f: getattr(row, f) for f in ('product', 'product_kind', 'protection_states', 'failed_updates',
                                        'stalled_updates', 'pending_reboot', 'notes', 'provenance')}
    for f in ('agent_last_seen', 'definitions_updated_at', 'engine_updated_at'):
        v = getattr(row, f)
        out[f] = v.isoformat() if v else None
    return out


@require_POST
@access.require_org_perm(EDIT_PERM)
def email_profile(request, org_id):
    from .models import EmailSecurityProfile
    org = request.threat_org
    form = EmailProfileForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Check the e-mail profile values.')
        return redirect('threat_exposure:area', org_id=org.pk, area='email')
    with transaction.atomic():
        prof = EmailSecurityProfile.objects.filter(organization=org).first() or EmailSecurityProfile(
            organization=org, created_by=request.user)
        before = {f: getattr(prof, f) for f in ('email_provider', 'email_security_provider', 'notes')}
        for f in before:
            setattr(prof, f, (form.cleaned_data.get(f) or '').strip())
        changes = audit.diff(before, {f: getattr(prof, f) for f in before})
        if changes or prof.pk is None:
            prof.set_provenance('manual', [{'type': 'user', 'id': request.user.pk,
                                            'label': request.user.get_username()}])
            prof.updated_by = request.user
            prof.save()
            audit.record(request.user, 'update', prof, 'E-mail profile saved', event='threat_email_profile_saved',
                         organization=org, request=request, changes=changes)
    messages.success(request, 'E-mail profile saved.' if changes else 'Nothing changed.')
    return redirect('threat_exposure:area', org_id=org.pk, area='email')


@access.require_install_perm('threat_manage_scoring')
def endpoint_freshness(request):
    """Install-wide endpoint freshness thresholds and escalation periods."""
    from .models import EndpointFreshnessPolicy
    policy = EndpointFreshnessPolicy.get()
    if request.method == 'POST':
        before = {f: getattr(policy, f) for f in FreshnessPolicyForm.Meta.fields}
        form = FreshnessPolicyForm(request.POST, instance=policy)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.pk = 1
                obj.updated_by = request.user
                obj.save()
                changes = audit.diff(before, {f: getattr(obj, f) for f in FreshnessPolicyForm.Meta.fields})
                if changes:
                    audit.record(request.user, 'update', obj, 'Endpoint freshness policy changed',
                                 event='threat_endpoint_freshness_changed', request=request, changes=changes,
                                 organization=None)
            messages.success(request, 'Freshness policy saved.' if changes else 'Nothing changed.')
            return redirect('threat_exposure:endpoint_freshness')
    else:
        form = FreshnessPolicyForm(instance=policy)
    return render(request, 'threat_exposure/endpoint/freshness.html', {'form': form})
