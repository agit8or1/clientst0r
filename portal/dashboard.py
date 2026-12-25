"""Unified portal dashboard (roadmap 77.1): one landing page for a customer
portal user.

Every widget is built from the portal's own rules and is left out (not shown
empty) when the user's role or the customer's settings do not allow it:

  tickets     the portal ticket rule (portal_tickets: shared, own or
              organization-wide per role, limited by location, 77.3);
              needs the customer's PSA switched on
  approvals   client approvals this user may decide or see
              (portal.views approval rules); needs the approvals switch
  reviews     the customer's published business reviews (89.2)
  invoices    open invoices, only for billing contacts (portal_billing_contact)
  assets      the customer's assets and warranty dates, only for co-managed IT
              users (the only portal role that sees assets), limited by
              location

Nothing here reads MSP-internal data (internal notes, cost, other customers).
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.shortcuts import render
from django.utils import timezone

RECENT = 5
WARRANTY_DAYS = 90


def _tickets(request):
    from .views import portal_tickets
    if not request.portal_psa_enabled:
        return None
    qs = portal_tickets(request)
    open_qs = qs.filter(status__is_terminal=False)
    return {'open_count': open_qs.count(),
            'recent': list(open_qs.select_related('status').order_by('-updated_at')[:RECENT])}


def _approvals(request):
    from psa.models import PSAApproval

    from .views import (
        _portal_feature_enabled,
        _visible_approvals_q,
        can_decide_client_approval,
    )
    if not request.portal_psa_enabled or not _portal_feature_enabled('psa_portal_customer_approvals_enabled'):
        return None
    m = request.portal_membership
    pending = (PSAApproval.objects.filter(organization=m.organization, is_client_approval=True, status='pending')
               .filter(_visible_approvals_q(request)).select_related('related_ticket').order_by('-requested_at')[:50])
    mine = [a for a in pending if can_decide_client_approval(a, m, request.user)]
    return {'waiting_on_you': len(mine), 'recent': mine[:RECENT]}


def _reviews(request):
    from reports.models import BusinessReview
    org = request.portal_membership.organization
    rows = list(BusinessReview.objects.filter(organization=org, status=BusinessReview.STATUS_PUBLISHED)
                .only('pk', 'title', 'period_start', 'period_end', 'published_at')[:3])
    return {'recent': rows}


def _invoices(request):
    from payments.portal_views import OPEN_STATUSES, can_bill, portal_invoices
    if not can_bill(request):
        return None
    org = request.portal_membership.organization
    rows = [i for i in portal_invoices(org).filter(status__in=OPEN_STATUSES).order_by('due_date', 'pk')[:100]
            if not i.is_credit_memo]
    total = sum((i.net_balance_due for i in rows), Decimal('0.00'))
    return {'count': len(rows), 'outstanding': total, 'currency': rows[0].currency if rows else 'USD',
            'next_due': next((i.due_date for i in rows if i.due_date), None), 'recent': rows[:RECENT]}


def _assets(request):
    from . import comanaged as cm
    if cm.comanaged_access(request) is None:
        return None
    m = request.portal_membership
    today = timezone.localdate()
    qs = cm.assets_for(m.organization, m)
    soon = today + timedelta(days=WARRANTY_DAYS)
    return {'total': qs.count(),
            'warranty_expired': qs.filter(warranty_expiry__lt=today).count(),
            'warranty_soon': qs.filter(warranty_expiry__gte=today, warranty_expiry__lte=soon).count(),
            'no_warranty_date': qs.filter(warranty_expiry__isnull=True).count(), 'days': WARRANTY_DAYS}


def home(request):
    m = request.portal_membership
    from .locations import is_restricted
    from .views import _active_announcements
    return render(request, 'portal/home.html', {
        'organization': m.organization, 'current': 'home',
        'announcements': _active_announcements(request, m.organization),
        'tickets': _tickets(request), 'approvals': _approvals(request), 'reviews': _reviews(request),
        'invoices': _invoices(request), 'assets': _assets(request), 'limited': is_restricted(m)})
