"""116.24: customer context on the ticket.

A "Customer context" section of the Service Intelligence ticket panel
(115.15) summarising what a technician needs to know about the ticket's
customer without leaving the ticket. It is loaded with the panel (never on
the ticket page itself, which has a query budget) and is for MSP staff only.

Every group reads its own module and obeys that module's permission and
customer scope, through the same helper the module's customer page section
uses; a group the user may not see is left out (None), not emptied:

    profile        customer360.CustomerProfile         access.can_view (Customer 360)
    maintenance    statuspage.MaintenanceWindow         access.can_view; recurring windows
                   (upcoming, the customer's pages)    stay in the Support policy section
    vendors        customer360.CustomerVendorAccount    vendor_accounts.can_view (assets_view)
                   linked to the affected assets or to
                   services that depend on them
    standards      customer360 technology standards     standards_section.visible (assets_view)
                   applying to each affected asset,
                   deviations, approved overrides
    services       customer360.BusinessApplication      cloud.can_view
                   hosted on the affected assets;
                   assets.Service depending on them    vendor_accounts.can_view (assets_view)
    known_issues   psa.Problem linked to the ticket,    problem_view at the customer
                   and the customer's open problems /
                   known errors
    documents      docs.Document related to the         docs_view at the customer
                   affected assets (Relationship) or to
                   the applications shown; KB articles
                   already linked to the ticket are not
                   repeated
    proposals      customer360.DocumentationProposal    access.can_view (116.24 proposals)
                   raised from this ticket

The support policy itself (instructions, maintenance windows, approvals)
is the Support policy panel section (customer360.policies.panel_context);
this section links to it instead of repeating it.

The number of queries does not depend on how many rows exist: every group
is one bounded query (two for standards), whatever the customer holds.
"""
from __future__ import annotations

import logging

from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from . import access

logger = logging.getLogger('customer360.ticket_context')

LIMIT = 5
PROPOSAL_LIMIT = 10
OPEN_PROBLEM_STATUSES = ('investigating', 'known_error')
CRITICALITY_RANK = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}


def _rows(qs, limit=LIMIT):
    rows = list(qs[:limit + 1])
    return {'rows': rows[:limit], 'more': len(rows) > limit}


def _org_perm(user, org, perm):
    if user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org
    return bool(has_perm_for_org(user, org, perm))


# -- panel registration hooks ----------------------------------------------------------

def panel_visible(request, ticket):
    """Query-free (the panel asks on every ticket page): MSP staff only."""
    return access.is_staff(request.user)


def panel_context(request, ticket, page):
    if not access.is_staff(request.user):
        return {'c360_ticket_ctx': None}
    return {'c360_ticket_ctx': build(request, ticket)}


# -- the groups ----------------------------------------------------------------------

def build(request, ticket):
    """Everything the section shows, or {'denied': True} when the customer's
    documentation is outside this user's reach."""
    org = ticket.organization
    if not access.can_view(request, org):
        return {'denied': True}
    from psa.affected import ticket_assets
    assets = ticket_assets(ticket)
    asset_ids = [a.pk for a in assets]
    links = _asset_links(org, asset_ids)
    ctx = {
        'denied': False,
        'organization': org,
        'assets': assets,
        'profile': _profile(org),
        'maintenance': _maintenance(org),
        'policy_anchor': '#si-section-policy',
        'policy_url': reverse('customer360:policy_detail', args=[org.pk]),
    }
    ctx['vendors'] = _vendors(request, org, asset_ids, links['services']) if _assets_view(request, org) else None
    ctx['standards'] = _standards(request, org, ticket, asset_ids)
    ctx['services'] = _services(request, org, asset_ids, links['services'])
    ctx['known_issues'] = _known_issues(request, org, ticket)
    app_ids = [a.pk for a in (ctx['services'] or {}).get('applications', [])]
    ctx['documents'] = _documents(request, org, ticket, links['documents'], app_ids)
    ctx['proposals'] = _proposals(ticket)
    ctx['propose_url'] = reverse('customer360:doc_proposal_create', args=[ticket.ticket_number])
    ctx['proposal_list_url'] = reverse('customer360:doc_proposal_list', args=[org.pk])
    return ctx


def _assets_view(request, org):
    from . import vendor_accounts as va
    return va.can_view(request, org)


def _asset_links(org, asset_ids):
    """Services and documents linked to the affected assets through
    assets.Relationship (either direction), in one query."""
    out = {'services': set(), 'documents': set()}
    if not asset_ids:
        return out
    from assets.models import Relationship
    rows = (Relationship.objects.filter(organization=org)
            .filter(Q(source_type='asset', source_id__in=asset_ids, target_type__in=('service', 'document'))
                    | Q(target_type='asset', target_id__in=asset_ids, source_type__in=('service', 'document')))
            .values_list('source_type', 'source_id', 'target_type', 'target_id'))
    for s_type, s_id, t_type, t_id in rows:
        other_type, other_id = (t_type, t_id) if s_type == 'asset' else (s_type, s_id)
        if other_type == 'service':
            out['services'].add(other_id)
        elif other_type == 'document':
            out['documents'].add(other_id)
    return out


def _profile(org):
    from .models import CustomerProfile
    profile = CustomerProfile.objects.filter(organization=org).select_related('account_manager').first()
    return {'profile': profile,
            'url': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=profile'}


def _maintenance(org):
    """Upcoming scheduled maintenance announced on the customer's status
    pages (statuspage is MSP-staff only, like this section)."""
    try:
        from statuspage.models import MaintenanceWindow
    except Exception:  # noqa: BLE001 — optional app
        return None
    qs = (MaintenanceWindow.objects.filter(page__organization=org, is_cancelled=False,
                                           ends_at__gte=timezone.now())
          .select_related('page').order_by('starts_at'))
    return _rows(qs, 3)


def _vendors(request, org, asset_ids, service_ids):
    from . import vendor_accounts as va
    from .models import CustomerVendorAccount
    if not (asset_ids or service_ids):
        return {'rows': [], 'more': False}
    scope = Q()
    if asset_ids:
        scope |= Q(assets__in=asset_ids)
    if service_ids:
        scope |= Q(services__in=service_ids)
    ids = (CustomerVendorAccount.objects.filter(organization=org, archived=False).filter(scope)
           .values('pk').distinct())
    qs = (CustomerVendorAccount.objects.filter(pk__in=ids)
          .select_related('vendor', 'primary_contact', 'technical_contact')
          .order_by('vendor__name', 'pk'))
    out = _rows(qs)
    out['rows'] = [{'account': a, 'url': va.detail_path(a)} for a in out['rows']]
    return out


def _standards(request, org, ticket, asset_ids):
    from . import standards as engine
    from . import standards_section
    if not standards_section.visible(request, org):
        return None
    url = reverse('customer360:customer_standards', args=[org.pk])
    if not asset_ids:
        return {'rows': [], 'url': url, 'configured': None}
    effective = engine.load_effective(org)
    if not len(effective):
        return {'rows': [], 'url': url, 'configured': False}
    from assets.models import Asset
    from .models import StandardOverride
    assets = list(Asset.objects.filter(pk__in=asset_ids, organization=org)
                  .select_related('equipment_model__vendor'))
    order = {pk: n for n, pk in enumerate(asset_ids)}
    assets.sort(key=lambda a: order.get(a.pk, 0))
    rows, keys = [], set()
    for asset in assets:
        try:
            applies, deviations = engine.assess_asset(asset, effective)
        except Exception:  # noqa: BLE001 — a standards problem never breaks the panel
            logger.exception('Standards check failed for asset %s', asset.pk)
            continue
        keys.update(d.product_key for d in deviations)
        rows.append({'asset': asset, 'applies': applies, 'deviations': deviations})
    if keys:
        approved = {}
        for o in (StandardOverride.objects.filter(organization=org, product_key__in=keys)
                  .order_by('-created_at')):
            approved.setdefault((o.product_key, o.category_id), o)
        for row in rows:
            for d in row['deviations']:
                d.override = approved.get((d.product_key, d.category_id))
    return {'rows': rows, 'url': url, 'configured': True}


def _services(request, org, asset_ids, service_ids):
    """Business applications hosted on the affected assets (Customer 360
    access) and services that depend on them (assets_view). With no affected
    asset: the customer's high and critical services, so a technician still
    sees what matters most."""
    from . import cloud
    out = {'applications': [], 'applications_more': False, 'services': [], 'services_more': False,
           'fallback': not asset_ids}
    if cloud.can_view(request, org) and asset_ids:
        from .models import BusinessApplication
        ids = (BusinessApplication.objects.filter(service__organization=org, archived=False)
               .filter(Q(server_assets__in=asset_ids) | Q(database_assets__in=asset_ids))
               .values('pk').distinct())
        apps = _rows(BusinessApplication.objects.filter(pk__in=ids).select_related('service')
                     .order_by('service__name', 'pk'))
        out['applications'] = apps['rows']
        out['applications_more'] = apps['more']
        for app in out['applications']:
            app.ctx_url = reverse('customer360:app_detail', args=[org.pk, app.pk])
    if _assets_view(request, org):
        from assets.models import Service
        if asset_ids:
            qs = Service.objects.filter(organization=org, pk__in=service_ids) if service_ids else None
        else:
            qs = Service.objects.filter(organization=org, criticality__in=('critical', 'high'))
        if qs is not None:
            rows = list(qs.order_by('name')[:50])
            rows.sort(key=lambda s: (CRITICALITY_RANK.get(s.criticality, 9), s.name.lower()))
            out['services'] = rows[:LIMIT]
            out['services_more'] = len(rows) > LIMIT
    if not cloud.can_view(request, org) and not _assets_view(request, org):
        return None
    return out


def _known_issues(request, org, ticket):
    if not access.is_staff(request.user) or not _org_perm(request.user, org, 'problem_view'):
        return None
    from psa.models import Problem
    linked = Problem.related_tickets.through.objects.filter(problem_id=OuterRef('pk'), ticket_id=ticket.pk)
    qs = (Problem.objects.filter(organization=org)
          .filter(Q(status__in=OPEN_PROBLEM_STATUSES) | Q(related_tickets=ticket))
          .annotate(on_ticket=Exists(linked))
          .distinct()
          .order_by('-on_ticket', '-created_at'))
    out = _rows(qs.only('id', 'problem_number', 'title', 'status', 'priority', 'workaround', 'created_at',
                        'organization_id'))
    out['list_url'] = reverse('psa:problem_list')
    return out


def _documents(request, org, ticket, doc_ids, app_ids):
    if not _org_perm(request.user, org, 'docs_view'):
        return None
    if not (doc_ids or app_ids):
        return {'rows': [], 'more': False}
    from docs.models import Document
    scope = Q()
    if doc_ids:
        scope |= Q(pk__in=doc_ids)
    if app_ids:
        scope |= (Q(business_applications__in=app_ids) | Q(kb_business_applications__in=app_ids))
    ids = (Document.objects.filter(organization=org, is_global=False, is_archived=False, is_template=False)
           .filter(scope).exclude(psa_ticket_links__ticket=ticket).values('pk').distinct())
    return _rows(Document.objects.filter(pk__in=ids).only('id', 'title', 'slug', 'organization_id', 'is_published',
                                                           'is_draft').order_by('title'))


def _proposals(ticket):
    from .models import DocumentationProposal
    rows = list(DocumentationProposal.objects.filter(ticket=ticket).select_related('created_by', 'reviewed_by')
                .order_by('-created_at', '-pk')[:PROPOSAL_LIMIT])
    return rows
