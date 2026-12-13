"""119.5 Technology inventory pages.

* `/threat-exposure/intel/inventory/` - every customer the viewer may see
  (`threat_view_details`) with counts, stale and conflicting rows and the
  worst source state; the writers with their switches (install-wide
  `threat_manage_integrations`); "Refresh now" (queues the task; needs
  `threat_run_sync` for every customer); the open ownership reviews
  (install-wide `threat_manage_integrations`).
* `/threat-exposure/<customer>/intel/inventory/` - one customer: summary,
  source health (last sync, disconnected, stale), identified products,
  unidentified strings, gaps (missing firmware or patch information), open
  version conflicts, and the form to add a missing fact by hand.
* `/threat-exposure/<customer>/intel/inventory/product/<id>/` - one product at
  one customer: every observation with its asset, source, reported and
  normalized value, freshness and verification, versions and history.
* `/threat-exposure/<customer>/intel/inventory/assets/` - consolidated assets
  with their source records (serials and MAC addresses need
  `threat_view_sensitive`).

Every page is 404 while the module, "Threat intelligence" or "Customer impact
assessment" is off (data kept). Pages read stored rows only: nothing is
collected and nothing calls out during a request.
"""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, audit
from .inventory import collectors, manual, ownership, queries, runner
from .models import AdapterSetting, AssetIdentity, AssetIdentityLink, InventoryObservation, OwnershipReview, Product
from .models.inventory import OBSERVATION_KINDS

SWITCH = 'intel_impact_enabled'
VIEW_PERM = access.INTEL_IMPACT_PERM            # threat_view_details
SENSITIVE_PERM = access.INTEL_SENSITIVE_PERM    # threat_view_sensitive
EVIDENCE_PERM = manual.EVIDENCE_PERM            # threat_manage_evidence
INTEGRATIONS_PERM = 'threat_manage_integrations'
PAGE_SIZE = 50
MANUAL_KINDS = [k for k in OBSERVATION_KINDS if k[0] in ('os', 'software', 'firmware', 'hardware', 'service')]


def _on():
    if not access.intel_feature_enabled(SWITCH):
        raise Http404('Customer impact assessment is turned off.')


class ManualObservationForm(forms.Form):
    kind = forms.ChoiceField(choices=MANUAL_KINDS, initial='software')
    vendor = forms.CharField(max_length=200, required=False, label='Manufacturer')
    product = forms.CharField(max_length=300)
    version = forms.CharField(max_length=120, required=False)
    asset = forms.ModelChoiceField(queryset=None, required=False, label='Asset')
    subject_label = forms.CharField(max_length=200, required=False, label='Or what it runs on')

    def __init__(self, *args, org=None, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset
        self.fields['asset'].queryset = Asset.objects.filter(organization=org).order_by('name').only('pk', 'name')
        self.fields['asset'].widget.attrs['class'] = 'form-select form-select-sm'
        self.fields['asset'].label_from_instance = lambda a: a.name   # no per-option query

    def clean(self):
        data = super().clean()
        if not data.get('asset') and not (data.get('subject_label') or '').strip():
            raise ValidationError('Choose the asset or name what it runs on.')
        return data


# --- MSP-wide ---------------------------------------------------------------------------------------------------

@access.require_intel_perm(VIEW_PERM, SWITCH)
def overview(request):
    now = timezone.now()
    rows = queries.overview(request.threat_org_ids, now)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get('page'))
    can_integrations = access.can_manage_install(request.user, INTEGRATIONS_PERM)
    settings_rows = {s.adapter_key: s for s in AdapterSetting.objects.filter(adapter_key__startswith='inventory.')}
    writers = [{'writer': w, 'setting': settings_rows.get(collectors.setting_key(w.key)),
                'enabled': getattr(settings_rows.get(collectors.setting_key(w.key)), 'enabled', True)}
               for w in collectors.WRITERS]
    reviews, review_count = [], 0
    if can_integrations:
        open_reviews = OwnershipReview.objects.filter(status='open')
        review_count = open_reviews.count()
        reviews = [(r, ownership.review_url(r)) for r in open_reviews.order_by('-created_at')[:25]]
    return render(request, 'threat_exposure/inventory/overview.html', {
        'page': page, 'rows': page.object_list, 'writers': writers, 'now': now,
        'can_integrations': can_integrations,
        'can_refresh': access.can_manage_install(request.user, access.INTEL_RUN_SYNC_PERM),
        'reviews': reviews, 'review_count': review_count,
    })


@require_POST
@access.require_install_perm(access.INTEL_RUN_SYNC_PERM)
def refresh(request):
    _on()
    queued, msg = runner.request_refresh(request.user)
    (messages.success if queued else messages.warning)(request, msg)
    if queued:
        audit.record(request.user, 'update', request.user, 'Technology inventory refresh requested',
                     event='threat_inventory_refresh_requested', organization=None, request=request)
    return redirect('threat_exposure:ti_inventory')


@require_POST
@access.require_install_perm(INTEGRATIONS_PERM)
def writer_toggle(request, key):
    _on()
    if key not in collectors.BY_KEY:
        raise Http404('No such inventory source.')
    enable = request.POST.get('enabled') == '1'
    row, created = AdapterSetting.objects.get_or_create(adapter_key=collectors.setting_key(key))
    before = True if created else row.enabled
    if row.enabled != enable or created:
        row.enabled = enable
        row.updated_by = request.user
        row.save()
        audit.record(request.user, 'update', row, f'Inventory source {key} {"enabled" if enable else "disabled"}',
                     event='threat_inventory_writer_toggled', request=request,
                     changes={'enabled': {'from': before, 'to': enable}})
    messages.success(request, f'{collectors.BY_KEY[key].label} is {"on" if enable else "off"}. '
                     + ('' if enable else 'It writes nothing; its observations are kept and age into stale.'))
    return redirect('threat_exposure:ti_inventory')


# --- one customer -----------------------------------------------------------------------------------------------

@access.require_org_perm(VIEW_PERM)
def customer(request, org_id):
    _on()
    org = request.threat_org
    now = timezone.now()
    kind = request.GET.get('kind', '') if request.GET.get('kind', '') in dict(OBSERVATION_KINDS) else ''
    source = request.GET.get('source', '')
    if source not in collectors.BY_KEY and source != 'manual':
        source = ''
    state = request.GET.get('state', '') if request.GET.get('state', '') in dict(queries.STATES) else ''
    q = (request.GET.get('q') or '').strip()[:100]
    qs = queries.filtered(org.pk, kind=kind, source=source, state=state, q=q, now=now)
    page = Paginator(queries.product_rows(qs, now), PAGE_SIZE).get_page(request.GET.get('page'))
    can_edit = access.has_perm(request.user, org, EVIDENCE_PERM)
    form = ManualObservationForm(org=org) if can_edit else None
    query = '&'.join(f'{k}={v}' for k, v in (('kind', kind), ('source', source), ('state', state), ('q', q)) if v)
    return render(request, 'threat_exposure/inventory/customer.html', {
        'org': org, 'now': now, 'summary': queries.customer_summary(org.pk, now), 'sources': queries.sources(org.pk),
        'page': page, 'rows': page.object_list, 'unidentified': queries.unidentified_rows(qs),
        'manual_rows': list(InventoryObservation.objects.filter(organization=org, is_current=True, adapter_key='')
                            .select_related('product', 'asset').order_by('-observed_at')[:20]),
        'kinds': OBSERVATION_KINDS, 'writers': collectors.WRITERS, 'states': queries.STATES,
        'kind': kind, 'source': source, 'state': state, 'q': q, 'query': query,
        'can_edit': can_edit, 'form': form,
    })


@require_POST
@access.require_org_perm(EVIDENCE_PERM)
def add(request, org_id):
    _on()
    org = request.threat_org
    form = ManualObservationForm(request.POST, org=org)
    if form.is_valid():
        d = form.cleaned_data
        try:
            obs = manual.add(org, request.user, kind=d['kind'], product=d['product'], vendor=d['vendor'],
                             version=d['version'], asset=d['asset'], subject_label=d['subject_label'],
                             request=request)
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, '; '.join(getattr(exc, 'messages', [str(exc)])))
        else:
            messages.success(request, f'Added {obs}.' + ('' if obs.product_id else
                                                         ' It is not in the catalog yet and was sent to the '
                                                         'catalog review queue.'))
    else:
        messages.error(request, 'Not added: ' + '; '.join(e for errs in form.errors.values() for e in errs))
    return redirect('threat_exposure:ti_inventory_customer', org.pk)


def _obs(request, org_id, pk):
    return get_object_or_404(InventoryObservation.objects.select_related('organization'),
                             organization=request.threat_org, pk=pk)


@require_POST
@access.require_org_perm(EVIDENCE_PERM)
def observation_action(request, org_id, pk, action):
    _on()
    obs = _obs(request, org_id, pk)
    try:
        if action == 'verify':
            manual.verify(obs, request.user, request=request)
            messages.success(request, f'{obs} is verified.')
        elif action == 'remove':
            manual.retire(obs, request.user, request=request)
            messages.success(request, f'{obs} was removed (kept in the history).')
        else:
            raise Http404('No such action.')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    nxt = request.POST.get('next', '')
    if obs.product_id and nxt == 'product':
        return redirect('threat_exposure:ti_inventory_product', org_id, obs.product_id)
    return redirect('threat_exposure:ti_inventory_customer', org_id)


@access.require_org_perm(VIEW_PERM)
def product(request, org_id, product_id):
    _on()
    from .catalog import lifecycle
    org = request.threat_org
    now = timezone.now()
    prod = get_object_or_404(Product.objects.select_related('manufacturer'), pk=product_id)
    base = InventoryObservation.objects.filter(organization=org, product=prod)
    current = (base.filter(is_current=True).select_related('asset', 'external_service', 'asset_identity', 'edition',
                                                           'verified_by')
               .order_by('asset_identity__display_name', 'subject_label', 'adapter_key', 'pk'))
    page = Paginator(current, PAGE_SIZE).get_page(request.GET.get('page'))
    versions = list(base.filter(is_current=True).order_by().values('normalized_version')
                    .annotate(n=Count('pk'), stale=Count('pk', filter=queries.stale_q(now)))
                    .order_by('-n', 'normalized_version'))
    history = list(base.filter(is_current=False).order_by('-updated_at', '-pk')[:25])
    return render(request, 'threat_exposure/inventory/product.html', {
        'org': org, 'product': prod, 'now': now, 'page': page, 'rows': page.object_list, 'versions': versions,
        'history': history, 'lifecycle': lifecycle.LIFECYCLE_LABELS.get(lifecycle.lifecycle_state(prod), ''),
        'can_edit': access.has_perm(request.user, org, EVIDENCE_PERM),
    })


@access.require_org_perm(VIEW_PERM)
def assets(request, org_id):
    _on()
    org = request.threat_org
    status = request.GET.get('status', '')
    qs = AssetIdentity.objects.filter(organization=org).select_related('primary_asset')
    qs = qs.filter(status=status) if status in ('active', 'needs_review', 'retired') else qs.exclude(status='retired')
    qs = (qs.annotate(obs_count=Count('observations', filter=Q(observations__is_current=True), distinct=True))
          .prefetch_related(Prefetch('links', queryset=AssetIdentityLink.objects.filter(is_active=True)
                                     .order_by('adapter_key', 'source_record_id'), to_attr='active_links'))
          .order_by('display_name', 'pk'))
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/inventory/assets.html', {
        'org': org, 'page': page, 'rows': page.object_list, 'status': status,
        'query': f'status={status}' if status else '',
        'sensitive': access.has_perm(request.user, org, SENSITIVE_PERM),
    })
