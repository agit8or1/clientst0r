"""Internal network security pages (118.6): the protection coverage matrix,
the cell drill-down (configuration, evidence, exceptions, remediation and the
answer form), per-scope capture, website category policies and the pre-fill
from existing records. Every view goes through threat_exposure.access; every
save is audited."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.safe_redirect import redirect_to_current_path, safe_redirect

from . import access, audit, network, vocab
from .forms_network import ControlAnswerForm, NetworkScopeDetailForm, WebCategoryPolicyForm
from .models import ControlDefinition, NetworkScopeDetail, WebCategoryPolicy
from .models.network import POLICY_OPTIONS, WEB_CATEGORIES, WEB_CATEGORY_LABELS

VIEW = network.VIEW_PERM
EDIT = network.EDIT_PERM
CELL_CATEGORIES = (network.CATEGORY, 'remote_access')


def _scope_or_404(org, token):
    try:
        return network.parse_scope(org, token)
    except ValidationError:
        raise Http404('No such scope.')


def _perms(request, org):
    u = request.user
    return {'can_edit': access.has_perm(u, org, EDIT), 'can_verify': access.has_perm(u, org, network.VERIFY_PERM),
            'can_sensitive': network.sensitive_allowed(u, org)}


def _require_edit(request, org):
    if not access.has_perm(request.user, org, EDIT):
        raise PermissionDenied('Editing assessments needs the "Edit assessments" permission.')


def _form_data(form):
    d = form.cleaned_data
    return {k: d.get(k) for k in network.CAPTURE_FIELDS}


@access.require_org_perm(VIEW)
def network_matrix(request, org_id):
    org = request.threat_org
    group = request.GET.get('group') or ''
    if group not in network.GROUPS:
        group = ''

    def url_for(control, scope):
        return reverse('threat_exposure:network_cell', args=[org.pk, control.pk, scope.token])

    matrix = network.build_matrix(org, group or None, url_for=url_for)
    return render(request, 'threat_exposure/network/matrix.html', {
        'org': org, 'matrix': matrix, 'groups': network.GROUPS, 'group': group, 'active': 'matrix',
        **_perms(request, org),
    })


@access.require_org_perm(VIEW)
def network_cell(request, org_id, control_id, scope):
    """One cell: configuration, evidence, exceptions and remediation, plus the
    answer form for holders of "Edit assessments"."""
    org = request.threat_org
    control = get_object_or_404(ControlDefinition, pk=control_id, category__in=CELL_CATEGORIES, is_active=True)
    sc = _scope_or_404(org, scope)
    perms = _perms(request, org)
    if request.method == 'POST':
        _require_edit(request, org)
        form = ControlAnswerForm(request.POST)
        if form.is_valid():
            try:
                _row, changes = network.save_control(
                    org, request.user, control, sc.fields(), _form_data(form), request=request,
                    verified=form.cleaned_data.get('verified'))
            except PermissionDenied as exc:
                form.add_error(None, str(exc))
            except ValidationError as exc:
                for f, errs in getattr(exc, 'message_dict', {'__all__': exc.messages}).items():
                    form.add_error(f if f in form.fields else None, errs)
            else:
                messages.success(request, 'Saved. The score is recalculated in the background.' if changes
                                 else 'Nothing changed.')
                return redirect_to_current_path(request)
    else:
        form = None
    ctx = network.cell_context(org, control, sc)
    if form is None:
        form = ControlAnswerForm(initial=ControlAnswerForm.initial_for(ctx['row']))
    detail = NetworkScopeDetail.objects.filter(organization=org, scope_key=sc.scope_key).first() \
        if control.category == network.CATEGORY else None
    back = (reverse('threat_exposure:remote_list', args=[org.pk]) if control.category == 'remote_access'
            else reverse('threat_exposure:network_matrix', args=[org.pk]))
    return render(request, 'threat_exposure/network/cell.html', {
        'org': org, 'control': control, 'scope': sc, 'form': form, 'detail': detail, 'back': back,
        'cell_label': network.CELL_LABELS[ctx['state']], 'cell_badge': network.CELL_BADGE[ctx['state']],
        'cell_icon': network.CELL_ICON[ctx['state']], 'state_labels': vocab.CONTROL_STATE_LABELS,
        'active': 'matrix' if control.category == network.CATEGORY else 'remote', **ctx, **perms,
    })


@access.require_org_perm(VIEW)
def network_scope(request, org_id, scope):
    """Capture every network control of one scope in one form, plus the
    descriptive network detail of the scope."""
    org = request.threat_org
    sc = _scope_or_404(org, scope)
    perms = _perms(request, org)
    controls = [c for c in network.network_controls() if network.control_applies(c, sc.kind)]
    from .models import ControlAssessment
    rows = {r.control_id: r for r in ControlAssessment.objects.filter(organization=org, scope_key=sc.scope_key,
                                                                      control__category=network.CATEGORY)}
    detail = NetworkScopeDetail.objects.filter(organization=org, scope_key=sc.scope_key).first()
    errors = {}
    detail_form = None
    if request.method == 'POST':
        _require_edit(request, org)
        section = request.POST.get('section')
        if section == 'controls':
            saved = 0
            for c in controls:
                prefix = f'c{c.pk}'
                form = ControlAnswerForm(request.POST, prefix=prefix)
                if not form.is_valid():
                    errors[c.pk] = '; '.join(e for errs in form.errors.values() for e in errs)
                    continue
                data = _form_data(form)
                row = rows.get(c.pk)
                unchanged = (row is None and data['state'] == 'unknown' and not data['evidence_summary']
                             and data['coverage_numerator'] is None) or (
                    row is not None and data['state'] == row.state
                    and data['coverage_numerator'] == row.coverage_numerator
                    and data['coverage_denominator'] == row.coverage_denominator
                    and (data['evidence_summary'] or '').strip() == row.evidence_summary)
                if unchanged:
                    continue
                keep = {'justification': row.justification, 'compensating': row.compensating,
                        'notes': row.notes} if row is not None else {}
                for k, v in keep.items():
                    if not data.get(k):
                        data[k] = v
                try:
                    _r, changes = network.save_control(org, request.user, c, sc.fields(), data, request=request)
                except (PermissionDenied, ValidationError) as exc:
                    errors[c.pk] = '; '.join(getattr(exc, 'messages', [str(exc)]))
                    continue
                saved += 1 if changes else 0
            if not errors:
                messages.success(request, f'{saved} control(s) saved.' if saved else 'Nothing changed.')
                return redirect_to_current_path(request)
            messages.error(request, f'{len(errors)} control(s) were not saved; see the rows marked below.')
        elif section == 'detail':
            before = {f: getattr(detail, f) for f in NetworkScopeDetailForm.Meta.fields} if detail else {}
            obj = detail or NetworkScopeDetail(organization=org, created_by=request.user, **sc.fields())
            detail_form = NetworkScopeDetailForm(request.POST, instance=obj, organization=org,
                                                 show_sensitive=perms['can_sensitive'])
            if detail_form.is_valid():
                with transaction.atomic():
                    obj = detail_form.save(commit=False)
                    obj.set_provenance('manual', [{'type': 'user', 'id': request.user.pk,
                                                   'label': request.user.get_username()}])
                    obj.updated_by = request.user
                    obj.full_clean()
                    obj.save()
                    after = {f: getattr(obj, f) for f in NetworkScopeDetailForm.Meta.fields}
                    changes = audit.diff({k: str(v) for k, v in before.items()}, {k: str(v) for k, v in after.items()})
                    for f in NetworkScopeDetail.SENSITIVE_FIELDS:
                        if f in changes:
                            changes[f] = {'from': '(sensitive)', 'to': '(sensitive)'}
                    audit.record(request.user, 'update' if before else 'create', obj,
                                 f'Network detail of {sc.label} saved', event='threat_network_detail_saved',
                                 organization=org, request=request, changes=changes)
                messages.success(request, 'Network detail saved.')
                return redirect_to_current_path(request)
    if detail_form is None:
        detail_form = NetworkScopeDetailForm(instance=detail, organization=org, show_sensitive=perms['can_sensitive'])
    items, current = [], None
    for c in controls:
        row = rows.get(c.pk)
        if current is None or current[0] != c.group:
            current = (c.group, [])
            items.append(current)
        bound = request.method == 'POST' and request.POST.get('section') == 'controls'
        form = ControlAnswerForm(request.POST if bound else None, prefix=f'c{c.pk}',
                                 initial=ControlAnswerForm.initial_for(row))
        state = network.cell_state(row)
        current[1].append({'control': c, 'row': row, 'form': form, 'error': errors.get(c.pk), 'state': state,
                           'label': network.CELL_LABELS[state], 'badge': network.CELL_BADGE[state],
                           'url': reverse('threat_exposure:network_cell', args=[org.pk, c.pk, sc.token])})
    return render(request, 'threat_exposure/network/scope.html', {
        'org': org, 'scope': sc, 'items': items, 'detail': detail, 'detail_form': detail_form,
        'scopes': network.scope_columns(org), 'states': vocab.TECHNICAL_STATES, 'active': 'scope', **perms,
    })


def _policy_rows(org, sc):
    existing = {p.category_key: p for p in WebCategoryPolicy.objects.filter(organization=org,
                                                                           scope_key=sc.scope_key)}
    rows = []
    for key, label, kind in WEB_CATEGORIES:
        p = existing.pop(key, None)
        rows.append({'key': key, 'label': label, 'kind': kind, 'policy': p,
                     'outcome': network.policy_outcome(p) if p else
                     {'key': 'unknown', 'label': 'Unknown', 'badge': 'neutral'}})
    for p in sorted(existing.values(), key=lambda x: x.label.lower()):
        rows.append({'key': p.category_key, 'label': p.label, 'kind': p.kind, 'policy': p,
                     'outcome': network.policy_outcome(p)})
    return rows


@access.require_org_perm(VIEW)
def network_categories(request, org_id):
    """Website category policies of one scope (?scope=)."""
    org = request.threat_org
    scopes = network.scope_columns(org, include_customer=True)
    token = request.GET.get('scope') or request.POST.get('scope') or scopes[0].token
    sc = _scope_or_404(org, token)
    perms = _perms(request, org)
    form = None
    if request.method == 'POST':
        _require_edit(request, org)
        category = request.POST.get('category')
        name = (request.POST.get('custom_name') or '').strip().lower()[:120]
        key = f'{category}:{name}' if category == 'custom' and name else category
        instance = WebCategoryPolicy.objects.filter(organization=org, scope_key=sc.scope_key,
                                                    category_key=key).first()
        before = {f: getattr(instance, f) for f in WebCategoryPolicyForm.Meta.fields} if instance else {}
        obj = instance or WebCategoryPolicy(organization=org, created_by=request.user, **sc.fields())
        form = WebCategoryPolicyForm(request.POST, instance=obj)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.set_provenance('manual', [{'type': 'user', 'id': request.user.pk,
                                               'label': request.user.get_username()}])
                obj.updated_by = request.user
                try:
                    obj.full_clean()
                except ValidationError as exc:
                    for f, errs in exc.message_dict.items():
                        form.add_error(f if f in form.fields else None, errs)
                else:
                    obj.save()
                    after = {f: getattr(obj, f) for f in WebCategoryPolicyForm.Meta.fields}
                    audit.record(request.user, 'update' if before else 'create', obj,
                                 f'Website category policy {obj.label} at {sc.label}: {obj.get_policy_display()}',
                                 event='threat_category_policy_saved', organization=org, request=request,
                                 changes=audit.diff(before, after))
                    network.apply_category_policies(org, sc, user=request.user)
                    messages.success(request, f'{obj.label}: {obj.get_policy_display()} saved.')
                    return safe_redirect(request, f'{request.path}?scope={sc.token}', '/')
    filtering = network.control_by_title(network.CATEGORY, 'Website category filtering')
    return render(request, 'threat_exposure/network/categories.html', {
        'org': org, 'scope': sc, 'scopes': scopes, 'rows': _policy_rows(org, sc), 'form': form,
        'policy_options': POLICY_OPTIONS, 'category_labels': WEB_CATEGORY_LABELS, 'active': 'categories',
        'filtering_url': reverse('threat_exposure:network_cell', args=[org.pk, filtering.pk, sc.token])
        if filtering else '',
        'filtering_label': network.CELL_LABELS[
            network.cell_state(network.get_row(org, filtering, sc)) if filtering else 'unknown'],
        **perms,
    })


@access.require_org_perm(VIEW)
def network_prefill(request, org_id):
    """Preview what existing records say (GET) and write it where nobody has
    answered yet (POST, "Edit assessments")."""
    org = request.threat_org
    perms = _perms(request, org)
    if request.method == 'POST':
        _require_edit(request, org)
        written, kept = network.apply_prefill(org, request.user, request=request)
        messages.success(request, f'Pre-fill: {written} value(s) written, {kept} kept because a person already '
                                  f'answered them.')
        return redirect('threat_exposure:network_prefill', org_id=org.pk)
    proposals, details = network.prefill_proposals(org)
    rows = []
    for p in sorted(proposals, key=lambda x: (x.scope.label, x.control_title)):
        control = network.control_by_title(network.CATEGORY, p.control_title)
        row = network.get_row(org, control, p.scope) if control else None
        rows.append({'p': p, 'control': control, 'row': row, 'writable': network.may_autofill(row, 'prefill_network'),
                     'url': reverse('threat_exposure:network_cell', args=[org.pk, control.pk, p.scope.token])
                     if control else ''})
    return render(request, 'threat_exposure/network/prefill.html', {
        'org': org, 'rows': rows, 'details': details, 'active': 'prefill', **perms,
    })

