"""116.15 / 116.16 cloud services and line-of-business applications:
licence figures, renewal alerts, outage impact, credentials and audit.

Access follows customer360.access: MSP staff only, the customer inside the
user's reach (anything else is a 404), changes need ``assets_edit`` there.

Nothing here invents a number. Seat counts are read from linked
``licensing.LicenseSubscription`` rows through that model's own properties,
and assigned / available seats are shown only when the subscription carries
usage data (assignments or the vendor's consumed-unit figure). Every figure
is labelled with where it came from and when it was last synchronised.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, time, timedelta

from django.utils import timezone

from . import access
from . import vendor_accounts as va
from core.client_ip import get_client_ip

EDIT_PERM = access.DEFAULT_EDIT_PERM

# A synced subscription older than this is labelled stale.
SYNC_STALE_AFTER = timedelta(days=2)
# Bounds for the impact walk.
IMPACT_MAX_APPS = 200
IMPACT_MAX_USERS = 50


# -- access ------------------------------------------------------------------------

def can_view(request, org):
    return access.can_view(request, org)


def can_edit(request, org):
    return access.can_edit(request, org, EDIT_PERM)


# -- credentials (vault references; nothing secret is read) ---------------------------

credential_choices = va.credential_choices


def credential_reference(user, obj):
    """{'restricted': ...} / {'pk', 'title'} / None for a CloudService."""
    return va.credential_reference(user, obj)


def credential_references(user, app):
    """Vault entries linked to an application: the visible ones (title only)
    and how many others are linked that this user may not see."""
    from vault.models import Password
    from vault.permissions import visible_passwords
    linked = Password.objects.filter(business_applications=app, organization_id=app.service.organization_id,
                                     is_personal=False)
    ids = set(linked.values_list('pk', flat=True))
    visible = list(visible_passwords(user, linked).only(*va.PASSWORD_SAFE_FIELDS).order_by('title'))
    return {'visible': [{'pk': p.pk, 'title': p.title} for p in visible],
            'restricted': len(ids - {p.pk for p in visible})}


# -- licence figures ---------------------------------------------------------------------

def subscription_figures(sub, now=None):
    """What may be said about one subscription, from its own record."""
    now = now or timezone.now()
    has_usage = sub.has_usage_data
    if sub.source == 'manual':
        basis = 'Manual licensing record'
        as_of = sub.updated_at
        stale = False
    else:
        basis = f'Synced from {sub.get_source_display()}'
        as_of = sub.last_synced_at
        stale = as_of is None or (now - as_of) > SYNC_STALE_AFTER
    return {
        'subscription': sub,
        'product': str(sub.product),
        'status': sub.get_status_display(),
        'is_live': sub.is_live,
        'purchased': sub.quantity_purchased,
        'has_usage': has_usage,
        'assigned': sub.assigned if has_usage else None,
        'available': sub.available if has_usage else None,
        'over_allocated': sub.over_allocated if has_usage else None,
        'renewal_date': sub.renewal_date,
        'basis': basis,
        'as_of': as_of,
        'stale': stale,
    }


def license_hints(figures):
    """Unused or redundant hints, only from records that support them:

    * unused: a live subscription with usage data and available > 0;
    * redundant: the same product held in more than one live subscription
      among those linked.
    Each hint names its basis and date."""
    hints = []
    by_product = {}
    for f in figures:
        if not f['is_live']:
            continue
        by_product.setdefault(f['subscription'].product_id, []).append(f)
        if f['has_usage'] and f['available']:
            hints.append({
                'kind': 'unused',
                'text': f"{f['available']} of {f['purchased']} {f['product']} seats unassigned",
                'basis': f['basis'], 'as_of': f['as_of'], 'stale': f['stale'],
            })
    for rows in by_product.values():
        if len(rows) > 1:
            hints.append({
                'kind': 'redundant',
                'text': f"{rows[0]['product']} is held in {len(rows)} live subscriptions",
                'basis': 'Licensing records', 'as_of': max((r['as_of'] for r in rows if r['as_of']), default=None),
                'stale': any(r['stale'] for r in rows),
            })
    return hints


def service_license_figures(service):
    subs = (service.license_subscriptions.select_related('product').prefetch_related('assignments')
            .filter(organization_id=service.organization_id).order_by('product__vendor', 'product__name'))
    return [subscription_figures(s) for s in subs]


def licensing_link_allowed(request, org):
    """Link to the licensing pages only when the module is on and the user
    may read them; otherwise the figures are shown without a link."""
    try:
        from core.feature_gates import feature_on
        if not feature_on('licensing_enabled'):
            return False
        from licensing.access import can_view as lic_can_view
        return bool(lic_can_view(request.user, org))
    except Exception:  # noqa: BLE001 — a missing module only hides the link
        return False


# -- renewal alerts ------------------------------------------------------------------------

def detail_path(service):
    from django.urls import reverse
    return reverse('customer360:cloud_detail', args=[service.organization_id, service.pk])


def renewal_label(service):
    return f'{service.name} ({service.get_platform_display()}) renewal'[:255]


def sync_renewal(service):
    """Keep exactly one monitoring.Expiration row (type "license") for a cloud
    service that is active, not archived and has a renewal date; remove it
    otherwise. The Expirations page, dashboard panel and expiry e-mails
    (monitoring.expiry_notifications.check_cloud_service_renewals) read it."""
    from monitoring.models import Expiration

    current = Expiration.objects.filter(pk=service.expiration_id).first() if service.expiration_id else None
    wanted = bool(service.renewal_date and service.is_active and not service.archived)
    if not wanted:
        if current is not None:
            current.delete()
        if service.expiration_id:
            service.expiration = None
            type(service).objects.filter(pk=service.pk).update(expiration=None)
        return None

    values = {
        'organization_id': service.organization_id,
        'name': renewal_label(service),
        'expiration_type': 'license',
        'expires_at': timezone.make_aware(datetime.combine(service.renewal_date, time.min)),
        'warning_days': service.renewal_notice_days,
        'auto_renew': service.auto_renew,
        'notes': (f'Cloud service from Customer 360 ({detail_path(service)}). '
                  'Edit the cloud service to change it.'),
    }
    if current is None:
        current = Expiration.objects.create(**values)
        service.expiration = current
        type(service).objects.filter(pk=service.pk).update(expiration=current)
    else:
        changed = [k for k, v in values.items() if getattr(current, k) != v]
        if changed:
            for k in changed:
                setattr(current, k, values[k])
            current.save(update_fields=changed + ['updated_at'])
    return current


# -- outage impact ---------------------------------------------------------------------------

def _walk_dependents(app):
    """Applications that need `app`, directly or through other applications
    (breadth first, cycle-safe, bounded). Returns [(app, depth, via)]."""
    from .models import BusinessApplication
    org_id = app.service.organization_id
    seen = {app.pk}
    out = []
    queue = deque([(app.pk, 0)])
    names = {app.pk: app.service.name}
    while queue and len(out) < IMPACT_MAX_APPS:
        current, depth = queue.popleft()
        rows = (BusinessApplication.objects
                .filter(depends_on__pk=current, archived=False, service__organization_id=org_id)
                .select_related('service', 'license_subscription'))
        for row in rows:
            if row.pk in seen:
                continue
            seen.add(row.pk)
            names[row.pk] = row.service.name
            out.append((row, depth + 1, names[current]))
            queue.append((row.pk, depth + 1))
            if len(out) >= IMPACT_MAX_APPS:
                break
    return out


def impact(app, user=None):
    """What an outage of `app` touches, from recorded links only.

    needs:       servers, databases, other recorded service dependencies
                 (assets.Relationship rows of the service), the cloud
                 service it runs on, and the applications it depends on;
    affected:    applications that depend on it (transitively), assets that
                 record a dependency on its service, the sites that use it
                 or any affected application, and the people holding seats
                 of a linked licence subscription."""
    from assets.models import Asset, Relationship
    from licensing.models import LicenseAssignment
    from locations.models import Location

    service = app.service
    org_id = service.organization_id
    servers = list(app.server_assets.filter(organization_id=org_id).order_by('name'))
    databases = list(app.database_assets.filter(organization_id=org_id).order_by('name'))
    shown = {a.pk for a in servers} | {a.pk for a in databases}
    other_deps = [a for a in service.asset_dependencies() if a.pk not in shown]
    needs_apps = list(app.depends_on.filter(archived=False, service__organization_id=org_id)
                      .select_related('service').order_by('service__name'))

    dependents = _walk_dependents(app)
    all_apps = [app] + [d[0] for d in dependents]
    service_ids = [a.service_id for a in all_apps]

    asset_ids = (Relationship.objects
                 .filter(organization_id=org_id, source_type='asset', target_type='service',
                         target_id__in=service_ids, relation_type='depends')
                 .values_list('source_id', flat=True))
    dependent_assets = list(Asset.objects.filter(organization_id=org_id, pk__in=list(asset_ids)).order_by('name'))

    app_ids = [a.pk for a in all_apps]
    sites = list(Location.objects.filter(business_applications__pk__in=app_ids).distinct().order_by('name'))
    hosted_ids = list(shown)
    hosting_sites = list(Location.objects.filter(racks__rack_devices__asset_id__in=hosted_ids)
                         .distinct().order_by('name')) if hosted_ids else []

    sub_ids = {a.license_subscription_id for a in all_apps if a.license_subscription_id}
    users_qs = (LicenseAssignment.objects
                .filter(subscription_id__in=sub_ids, subscription__organization_id=org_id)
                .select_related('contact', 'subscription__product').order_by('assigned_to'))
    user_count = users_qs.count() if sub_ids else 0
    users = list(users_qs[:IMPACT_MAX_USERS]) if sub_ids else []

    return {
        'servers': servers,
        'databases': databases,
        'other_dependencies': other_deps,
        'cloud_service': app.cloud_service if app.cloud_service_id and not app.cloud_service.archived else None,
        'needs_apps': needs_apps,
        'dependent_apps': [{'app': a, 'depth': d, 'via': via} for a, d, via in dependents],
        'dependent_apps_truncated': len(dependents) >= IMPACT_MAX_APPS,
        'dependent_assets': dependent_assets,
        'sites': sites,
        'hosting_sites': hosting_sites,
        'users': users,
        'user_count': user_count,
        'users_truncated': user_count > len(users),
        'has_license_link': bool(sub_ids),
    }


# -- audit ---------------------------------------------------------------------------------------

def audit(request, action, org, object_type, obj, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(
        user=request.user, action=action, organization=org, object_type=object_type,
        object_id=obj.pk, object_repr=str(obj)[:255], description=description,
        ip_address=get_client_ip(request) or None,
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
        extra_data={'event': f'customer360_{object_type}_{action}', **(extra or {})},
    )


# -- section -------------------------------------------------------------------------------------

SECTION_ROWS = 10


def section_visible(request, org):
    """A permission check and at most one query."""
    if not can_view(request, org):
        return False
    if can_edit(request, org):
        return True
    from django.db.models import Q
    from core.models import Organization
    return Organization.objects.filter(pk=org.pk).filter(
        Q(cloud_services__archived=False) | Q(services__business_application__archived=False)).exists()


def section_context(request, org):
    if not can_view(request, org):
        return {}
    from .models import BusinessApplication, CloudService
    services = list(CloudService.objects.filter(organization=org, archived=False)
                    .only('id', 'organization_id', 'name', 'platform', 'is_active', 'renewal_date',
                          'renewal_notice_days', 'auto_renew', 'backup_coverage', 'auth_method')
                    .order_by('name')[:SECTION_ROWS + 1])
    apps = list(BusinessApplication.objects.filter(service__organization=org, archived=False)
                .select_related('service').order_by('service__name')[:SECTION_ROWS + 1])
    today = timezone.localdate()
    renewals = []
    for s in services:
        if s.is_active and s.renewal_date and (s.renewal_date - today).days <= s.renewal_notice_days:
            renewals.append({'service': s, 'days': (s.renewal_date - today).days,
                             'expired': s.renewal_date < today})
    return {
        'cloud_services': services[:SECTION_ROWS],
        'cloud_more': len(services) > SECTION_ROWS,
        'applications': apps[:SECTION_ROWS],
        'applications_more': len(apps) > SECTION_ROWS,
        'cloud_renewals_due': renewals,
        'can_edit': can_edit(request, org),
    }
