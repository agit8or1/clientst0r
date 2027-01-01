"""Pages of Cryptographic Security (158). Every view goes through access.py;
every change is written to the audit log."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.models import Organization
from customer360.sites import customer_locations, site_asset_ids
from tech_access.protected import confirm_identity

from . import (
    access,
    assessment,
    audit,
    authorization,
    collect,
    findings,
    guide,
    policies,
    switches,
    vocab,
)
from .forms import AuthorizationForm, SettingsForm
from .models import (
    AuthorizationEvent,
    CollectionAuthorization,
    CryptoRecord,
    CryptoSecuritySettings,
    FindingImpact,
    ScopeSwitch,
)

PAGE = 50
AUTHORIZE = 'crypto_manage_authorization'


def _page(request, rows):
    return Paginator(rows, PAGE).get_page(request.GET.get('page'))


def _refused(request, error):
    text = error.messages[0] if isinstance(error, ValidationError) else str(error)
    messages.error(request, text)


# --- all customers -----------------------------------------------------------------

@access.require_staff_perm('crypto_view')
def overview(request):
    orgs = Organization.objects.filter(is_active=True)
    if request.crypto_org_ids is not None:
        orgs = orgs.filter(pk__in=request.crypto_org_ids)
    query = request.GET.get('q', '').strip()[:100]
    if query:
        orgs = orgs.filter(name__icontains=query)
    page = _page(request, orgs.order_by('name', 'pk'))
    ids = [org.pk for org in page]
    enabled = set(ScopeSwitch.objects.filter(organization__in=ids, site_key=0, enabled=True)
                  .values_list('organization_id', flat=True))
    records = dict(CryptoRecord.objects.filter(organization__in=ids, retired_at=None).order_by()
                   .values_list('organization_id').annotate(Count('pk')))
    now = timezone.now()
    scopes = dict(CollectionAuthorization.objects.filter(
        organization__in=ids, status=CollectionAuthorization.APPROVED, effective_from__lte=now, expires_at__gt=now)
        .order_by().values_list('organization_id').annotate(Count('pk')))
    rows = [{'org': org, 'on': org.pk in enabled, 'records': records.get(org.pk, 0), 'scopes': scopes.get(org.pk, 0)}
            for org in page]
    can_findings, can_portfolio = (access.org_ids(request.user, perm) != set() for perm in ('crypto_view_findings', 'crypto_view_portfolio'))
    return render(request, 'crypto_security/overview.html', {
        'page': page, 'rows': rows, 'query': query, 'conf': CryptoSecuritySettings.get(),
        'can_findings': can_findings, 'can_portfolio': can_portfolio,
        'alerts_on': can_findings and switches.feature_enabled('notifications_enabled'),
        'portfolio_reports': can_portfolio and switches.feature_enabled('reports_enabled'),
        'can_settings': access.can_manage_install(request.user, access.SETTINGS_PERM)})


# --- settings and emergency stop ---------------------------------------------------

def _save_settings(request, form, before):
    """Save the settings and record what changed against `before`; returns the changes."""
    with transaction.atomic():
        conf = form.save(commit=False).save_only(before)
        changes = audit.diff(before, {name: getattr(conf, name) for name in before})
        if changes:
            audit.record(request, 'update', conf, 'Cryptographic Security settings changed',
                         event='crypto_settings_changed', changes=changes)
    return changes


@access.require_install_perm(access.SETTINGS_PERM)
def settings_view(request):
    conf = CryptoSecuritySettings.get()
    before = {name: getattr(conf, name) for name in SettingsForm.Meta.fields}
    locked = [name for name, perm in access.SWITCH_PERMS.items() if not access.can_manage_install(request.user, perm)]
    form = SettingsForm(request.POST or None, instance=conf, locked=locked)
    if request.method == 'POST' and form.is_valid():
        error = confirm_identity(request) if form.loosens else ''
        if error:
            messages.error(request, f'Longer periods, or approving without a second person, need your password. {error}')
            return redirect('crypto_security:settings')
        changes = _save_settings(request, form, before)
        messages.success(request, 'Settings saved.' if changes else 'Nothing changed.')
        return redirect('crypto_security:settings')
    return render(request, 'crypto_security/settings.html', {'form': form, 'conf': CryptoSecuritySettings.get()})


def _set_stop(request, stop):
    """Record the emergency stop, or its end, and who did it."""
    values = ({'suspended_at': timezone.now(), 'suspended_by': request.user,
               'suspended_reason': request.POST.get('reason', '').strip()[:300]} if stop else
              {'suspended_at': None, 'suspended_by': None, 'suspended_reason': ''})
    with transaction.atomic():
        conf = CryptoSecuritySettings.objects.select_for_update().get(pk=CryptoSecuritySettings.get().pk)
        for name, value in values.items():
            setattr(conf, name, value)
        conf.save_only(values)
        audit.record(request, 'update', conf, 'Emergency stop used' if stop else 'Emergency stop lifted',
                     event='crypto_suspended' if stop else 'crypto_resumed')


@access.require_install_perm(access.SETTINGS_PERM)
@require_POST
def emergency_stop(request):
    """Stopping takes one click; starting again needs the password."""
    stop = request.POST.get('action') == 'stop'
    error = '' if stop else confirm_identity(request)
    if error:
        messages.error(request, error)
        return redirect('crypto_security:settings')
    _set_stop(request, stop)
    messages.success(request, 'The emergency stop is on. This page says what stops and what goes on.' if stop else
                     'The emergency stop is lifted. Messages that waited go out within a few minutes.')
    return redirect('crypto_security:settings')


# --- one customer ------------------------------------------------------------------

def _pause(request, org, switch):
    """Whether alerts about this customer can be paused, and until when they are."""
    if switch is None or not switch.enabled or not switches.feature_enabled('notifications_enabled'):
        return {'pause': False}
    until = switch.alerts_paused_until
    return {'pause': access.has_perm(request.user, org, 'crypto_create_tickets'),
            'paused_until': until if until and until > timezone.now() else None}


@access.require_org_perm('crypto_view')
def customer(request, org_id):
    org = request.crypto_org
    records = CryptoRecord.objects.filter(organization=org, retired_at=None)
    switch, profile = ScopeSwitch.objects.filter(organization=org, site_key=0).first(), policies.profile_for(org)
    may = {perm: access.has_perm(request.user, org, f'crypto_{perm}')
           for perm in ('view_inventory', 'view_findings', 'manage_authorization', 'import', 'manage_policies',
                        'manage_retention')}
    return render(request, 'crypto_security/customer.html', {
        'org': org, 'may': may, 'profile': profile, 'reports_on': switches.feature_enabled('reports_enabled'),
        'portal_on': switches.feature_enabled('portal_enabled'), 'ai_on': switches.feature_enabled('ai_enabled'),
        **_pause(request, org, switch),
        'on': bool(switch and switch.enabled), 'assessed_at': switch and switch.assessed_at,
        'scopes': authorization.current(org.pk).count(), 'records': records.count(),
        'conflicts': records.filter(conflicting=True).count(),
        'summary': assessment.summary(org, profile) if may['view_findings'] else None,
        'exposure': findings.exposure(org) if may['view_findings'] else None, 'conf': CryptoSecuritySettings.get()})


@access.require_org_perm(AUTHORIZE)
@require_POST
def customer_switch(request, org_id):
    on = request.POST.get('enabled') == '1'
    with transaction.atomic():
        row, _created = ScopeSwitch.objects.update_or_create(
            organization=request.crypto_org, site_key=0, defaults={'enabled': on, 'updated_by': request.user})
        audit.record(request, 'update', row, f'Cryptographic Security switched {"on" if on else "off"} for a customer',
                     event='crypto_customer_switched', organization=request.crypto_org)
    messages.success(request, f'Switched {"on" if on else "off"} for {request.crypto_org}.')
    return redirect('crypto_security:customer', org_id=org_id)


@access.require_org_perm(AUTHORIZE)
def customer_sites(request, org_id):
    """Switch the module off at single sites. A site without a row follows the customer."""
    org = request.crypto_org
    places = customer_locations(org)
    if request.method == 'POST':
        chosen, on = request.POST.get('site', ''), request.POST.get('enabled') == '1'
        site = get_object_or_404(places, pk=chosen if chosen.isdigit() else 0)
        with transaction.atomic():
            row, _created = ScopeSwitch.objects.update_or_create(
                organization=org, site_key=site.pk, defaults={'location': site, 'enabled': on, 'updated_by': request.user})
            audit.record(request, 'update', row, f'Cryptographic Security switched {"on" if on else "off"} at a site',
                         event='crypto_site_switched', organization=org)
        messages.success(request, f'Switched {"on" if on else "off"} at {site.name}.')
        return redirect('crypto_security:customer_sites', org_id=org_id)
    page = _page(request, places)
    off = set(ScopeSwitch.objects.filter(organization=org, enabled=False).exclude(site_key=0).values_list('site_key', flat=True))
    return render(request, 'crypto_security/sites.html', {
        'org': org, 'page': page, 'on': switches.scope_enabled(org.pk),
        'sites': [{'site': site, 'off': site.pk in off, 'assets': len(site_asset_ids(org, site))} for site in page]})


@access.require_org_perm('crypto_view_inventory')
def inventory(request, org_id):
    rows = CryptoRecord.objects.filter(organization=request.crypto_org, retired_at=None).select_related('current')
    query = request.GET.get('q', '').strip()[:100]
    category = request.GET.get('category', '')
    if query:
        rows = rows.filter(Q(asset_name__icontains=query) | Q(component__icontains=query)
                           | Q(algorithm_name__icontains=query))
    if category in vocab.CATEGORY_KEYS:
        rows = rows.filter(category=category)
    page, profile = _page(request, rows), policies.profile_for(request.crypto_org)
    verdicts = assessment.assess(page.object_list, profile) if access.has_perm(
        request.user, request.crypto_org, 'crypto_view_findings') else {}
    return render(request, 'crypto_security/inventory.html', {
        'org': request.crypto_org, 'page': page, 'query': query, 'category': category,
        'can_export': access.has_perm(request.user, request.crypto_org, 'crypto_export'),
        'categories': vocab.COLLECTION_CATEGORIES, 'profile': profile,
        'rows': [{'record': r, 'verdict': verdicts.get(r.pk)} for r in page], 'now': timezone.now()})


@access.require_org_perm('crypto_view_inventory')
def record(request, org_id, pk):
    """One record with its whole evidence history."""
    org = request.crypto_org
    row = get_object_or_404(CryptoRecord.objects.select_related('current', 'asset'), organization=org, pk=pk)
    show = access.has_perm(request.user, org, 'crypto_view_findings')
    return render(request, 'crypto_security/record.html', {
        'org': org, 'record': row, 'page': _page(request, row.observations.all()), 'now': timezone.now(),
        'verdict': assessment.assess([row], policies.profile_for(org))[row.pk] if show else None,
        'sensitive': access.has_perm(request.user, org, 'crypto_view_sensitive'),
        'impacts': FindingImpact.objects.filter(record=row).select_related('finding') if show else []})


# --- authorizations ----------------------------------------------------------------

@access.require_org_perm(AUTHORIZE)
def scope_list(request, org_id):
    rows = CollectionAuthorization.objects.filter(organization=request.crypto_org).select_related(
        'location', 'approved_by')
    return render(request, 'crypto_security/scope_list.html', {
        'org': request.crypto_org, 'page': _page(request, rows), 'now': timezone.now()})


@access.require_org_perm(AUTHORIZE)
def scope_new(request, org_id):
    form = AuthorizationForm(request.POST or None, organization=request.crypto_org)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            row = form.save(commit=False)
            row.requested_by = request.user
            row.save()
            form.save_m2m()
            authorization.record_event(row, 'requested', request.user)
            audit.record(request, 'create', row, 'Collection authorization requested', event='crypto_scope_requested')
        messages.info(request, 'Check exactly what this covers, then approve it. Nothing is collected before that.')
        return redirect('crypto_security:scope_detail', org_id=org_id, pk=row.pk)
    return render(request, 'crypto_security/scope_form.html', {'org': request.crypto_org, 'form': form})


@access.require_org_perm(AUTHORIZE)
def scope_detail(request, org_id, pk):
    row = get_object_or_404(CollectionAuthorization, organization=request.crypto_org, pk=pk)
    shown = authorization.preview(row)
    conf = CryptoSecuritySettings.get()
    return render(request, 'crypto_security/scope_detail.html', {
        'org': request.crypto_org, 'row': row, 'page': _page(request, shown['assets']), 'excluded': shown['excluded'],
        'events': AuthorizationEvent.objects.filter(authorization=row).select_related('actor'), 'now': timezone.now(),
        'categories': [label for key, label in vocab.COLLECTION_CATEGORIES if key in row.categories],
        'classes': [label for key, label in vocab.DATA_CLASSES if key in row.data_classes],
        'needs_other': conf.two_person_approval and row.requested_by_id == request.user.pk,
        'collects': row.source in collect.READERS, 'next_time': collect.next_time(row),
        'can_collect': row.status == row.APPROVED and access.has_perm(request.user, request.crypto_org, 'crypto_run_assessments')})


@access.require_org_perm(AUTHORIZE)
@require_POST
def scope_collect(request, org_id, pk):
    """Collect now, within the interval of the authorization."""
    row = get_object_or_404(CollectionAuthorization, organization=request.crypto_org, pk=pk)
    if not access.has_perm(request.user, request.crypto_org, 'crypto_run_assessments'):
        raise PermissionDenied('This needs the permission to run assessments.')
    note = ''
    if switches.feature_enabled('collection_enabled') and row in collect.due(timezone.now()):
        note = collect.run_one(row)
    if note:
        audit.record(request, 'update', row, 'Evidence collected from existing records', event='crypto_collected', changes={'result': note})
        messages.success(request, note)
    else:
        messages.error(request, 'Nothing was collected: it is switched off, not approved, or was collected a short time ago.')
    return redirect('crypto_security:scope_detail', org_id=org_id, pk=pk)


@access.require_org_perm(AUTHORIZE)
@require_POST
def scope_decide(request, org_id, pk):
    """Approve (with the password) or revoke (at once)."""
    row = get_object_or_404(CollectionAuthorization, organization=request.crypto_org, pk=pk)
    back = redirect('crypto_security:scope_detail', org_id=org_id, pk=pk)
    approving = request.POST.get('action') == 'approve'
    error = confirm_identity(request) if approving else ''
    if error:
        messages.error(request, error)
        return back
    try:
        with transaction.atomic():
            if approving:
                authorization.approve(row, request.user)
            else:
                authorization.revoke(row, request.user, request.POST.get('note', '').strip())
            word = 'approved' if approving else 'revoked'
            audit.record(request, 'update', row, f'Collection authorization {word}', event=f'crypto_scope_{word}')
    except (ValidationError, PermissionDenied) as exc:
        _refused(request, exc)
        return back
    messages.success(request, 'Approved.' if approving else 'Revoked. Nothing more is collected under it.')
    return back


@access.require_org_perm('crypto_view')
def setup_guide(request, org_id):
    """What is set up at this customer, what comes next, and how common tasks go."""
    steps, done, first = guide.setup(request.user, request.crypto_org)
    return render(request, 'crypto_security/guide.html', {
        'org': request.crypto_org, 'steps': steps, 'done': done, 'next': first,
        'tasks': list(guide.tasks(request.user, request.crypto_org)), 'conf': CryptoSecuritySettings.get()})
