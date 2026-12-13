"""116.19 Contracts, licensing and financial section; 116.20 roadmap rules.

Access (on top of customer360.access: MSP staff only, the customer inside
the user's reach, ``assets_edit`` to change records):

* Budget lines are financial records. Reading them needs the role
  permission FINANCE_PERM (``reports_view_financial``, "Profitability,
  effective rate, revenue leakage, margin analytics" — the existing
  financial-figures permission; Owner and Admin roles hold it, Editor and
  Read-Only do not) at the customer; changing them needs FINANCE_PERM and
  ``assets_edit``. Without FINANCE_PERM nothing about budget lines is shown
  (section, roadmap pages, conversion buttons) and the budget pages are 404.
* The section reads the other records through their own modules' rules and
  links to them; nothing is copied:
  - billing contracts (psa.Contract): PSA on and the contract list page
    open to this user (the customer page's Contracts tab rule);
  - contract documents (contracts.ContractDocument): the contracts module's
    own view rule and row scope; totals only with its pricing permission;
  - licences (licensing.LicenseSubscription): licensing.access.can_view;
  - warranties (assets.Asset.warranty_expiry): ``assets_view``;
  - vendor contracts (customer360.CustomerVendorAccount):
    customer360.vendor_accounts.can_view.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from . import access
from core.client_ip import get_client_ip

FINANCE_PERM = 'reports_view_financial'
EDIT_PERM = access.DEFAULT_EDIT_PERM

SECTION_ROWS = 8
RENEWAL_WINDOW_DAYS = 90


# -- access ------------------------------------------------------------------------

def can_view_budget(request, org):
    return access.can_view(request, org) and access.can_edit(request, org, FINANCE_PERM)


def can_edit_budget(request, org):
    return can_view_budget(request, org) and access.can_edit(request, org, EDIT_PERM)


def budget_org_or_404(request, org_id):
    from django.http import Http404
    org = access.get_org_or_404(request, org_id)
    if not can_view_budget(request, org):
        raise Http404('No such customer.')
    return org


def can_quote(request, org):
    """May this user draft a quote for `org`? The quote pages' own rule:
    PSA on for the customer, MSP staff, ``crm_manage_pipeline`` there."""
    if not access.can_view(request, org):
        return False
    try:
        from psa.feature_flags import is_psa_enabled_for_client
        if not is_psa_enabled_for_client(org):
            return False
        from psa.views import _org_perm
        return bool(_org_perm(request, org, 'crm_manage_pipeline'))
    except Exception:  # noqa: BLE001 — fail closed
        return False


def install_currency():
    from core.models import SystemSetting
    return (getattr(SystemSetting.get_settings_for_request(), 'psa_default_currency', '') or 'USD').upper()[:3]


def money(value, currency='USD'):
    from contracts.content import fmt_money
    return fmt_money(value or Decimal('0'), currency or 'USD')


# -- audit -------------------------------------------------------------------------

def audit(request, action, org, object_type, obj, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(
        user=request.user, action=action, organization=org, object_type=object_type,
        object_id=obj.pk, object_repr=str(obj)[:255], description=description,
        ip_address=get_client_ip(request) or None,
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
        extra_data={'event': f'customer360_{object_type}_{action}', **(extra or {})},
    )


# -- budget figures ----------------------------------------------------------------

def budget_totals(lines):
    """[{year, currency, by_status: {status: Decimal}, total}] over the
    non-cancelled lines (cancelled ones shown separately)."""
    groups = defaultdict(lambda: defaultdict(Decimal))
    for line in lines:
        groups[(line.fiscal_year, line.currency)][line.status] += line.amount or Decimal('0')
    out = []
    for (year, currency), by_status in sorted(groups.items()):
        total = sum((v for k, v in by_status.items() if k != 'cancelled'), Decimal('0'))
        out.append({
            'year': year, 'currency': currency,
            'rows': [{'status': s, 'label': lbl, 'amount': by_status.get(s, Decimal('0')),
                      'display': money(by_status.get(s, Decimal('0')), currency)}
                     for s, lbl in _status_choices()],
            'total': total, 'total_display': money(total, currency),
        })
    return out


def _status_choices():
    from .models import TechnologyBudgetLine
    return TechnologyBudgetLine.STATUS_CHOICES


# -- the section's record groups -----------------------------------------------------

def _psa_contracts_allowed(request):
    try:
        from psa.feature_flags import is_psa_enabled
        if not is_psa_enabled():
            return False
        from core.navigation import _PermProbe
        probe = _PermProbe({'request': request, 'user': request.user,
                            'is_staff_user': getattr(request, 'is_staff_user', False)})
        return bool(probe.allows(reverse('psa:contract_list')))
    except Exception:  # noqa: BLE001 — fail closed
        return False


def billing_contracts(request, org):
    if not _psa_contracts_allowed(request):
        return None
    from psa.models import Contract
    from psa.views import _for_customer
    qs = _for_customer(request, Contract.objects.filter(Q(organization=org) | Q(client_org=org)))
    rows = list(qs.only('id', 'name', 'contract_type', 'status', 'start_date', 'end_date')
                .order_by('-start_date')[:SECTION_ROWS + 1])
    return {'rows': rows[:SECTION_ROWS], 'more': len(rows) > SECTION_ROWS,
            'list_url': reverse('psa:contract_list') + f'?client={org.pk}'}


def contract_documents(request, org):
    from core.feature_gates import feature_on
    if not feature_on('contracts_enabled'):
        return None
    from contracts import permissions as perms
    from contracts.models import ContractDocument
    if not perms.has(request.user, perms.VIEW, org.pk):
        return None
    qs = perms.scope(ContractDocument.objects.filter(organization=org), request.user)
    rows = list(qs.only('id', 'reference', 'title', 'status', 'kind', 'expiration_date', 'auto_renew',
                        'currency', 'recurring_total', 'one_time_total', 'organization_id')
                .order_by('-updated_at')[:SECTION_ROWS + 1])
    return {'rows': rows[:SECTION_ROWS], 'more': len(rows) > SECTION_ROWS,
            'show_price': perms.has(request.user, perms.PRICING, org.pk)}


def licenses(request, org):
    from licensing import access as lic
    if not lic.can_view(request.user, org):
        return None
    from licensing.models import LicenseSubscription
    from .cloud import licensing_link_allowed
    rows = list(LicenseSubscription.objects.filter(organization=org).select_related('product')
                .only('id', 'organization_id', 'quantity_purchased', 'renewal_date', 'status', 'auto_renew',
                      'billing_frequency', 'product__id', 'product__name', 'product__vendor')
                .order_by('renewal_date', 'product__name')[:SECTION_ROWS + 1])
    return {'rows': rows[:SECTION_ROWS], 'more': len(rows) > SECTION_ROWS,
            'link': licensing_link_allowed(request, org)}


def warranties(request, org, today):
    from accounts.permission_utils import has_perm_for_org
    if not (request.user.is_superuser or has_perm_for_org(request.user, org, 'assets_view')):
        return None
    from assets.models import Asset
    from core.customer_ops import WARRANTY_WINDOW_DAYS
    qs = Asset.objects.filter(organization=org, warranty_expiry__isnull=False, replaced_by__isnull=True)
    rows = list(qs.only('id', 'name', 'asset_type', 'warranty_expiry', 'warranty_status', 'organization_id')
                .order_by('warranty_expiry')[:200])
    expired = [a for a in rows if a.warranty_expiry < today]
    soon = [a for a in rows if 0 <= (a.warranty_expiry - today).days <= WARRANTY_WINDOW_DAYS]
    return {'rows': (expired[-SECTION_ROWS:][::-1] + soon)[:SECTION_ROWS], 'count': len(rows),
            'expired': len(expired), 'expiring': len(soon), 'window': WARRANTY_WINDOW_DAYS,
            'today': today}


def vendor_contracts(request, org):
    from . import vendor_accounts as va
    if not va.can_view(request, org):
        return None
    from .models import CustomerVendorAccount
    rows = list(CustomerVendorAccount.objects.filter(organization=org, archived=False)
                .filter(Q(contract_end__isnull=False) | Q(contract_start__isnull=False))
                .select_related('vendor')
                .only('id', 'organization_id', 'account_number', 'contract_start', 'contract_end', 'auto_renew',
                      'is_active', 'vendor__id', 'vendor__name')
                .order_by('contract_end')[:SECTION_ROWS + 1])
    return {'rows': rows[:SECTION_ROWS], 'more': len(rows) > SECTION_ROWS}


def budget(request, org):
    if not can_view_budget(request, org):
        return None
    from .models import TechnologyBudgetLine
    lines = list(TechnologyBudgetLine.objects.filter(organization=org, archived=False)
                 .order_by('fiscal_year', 'fiscal_quarter', 'title'))
    year = timezone.localdate().year
    current = [ln for ln in lines if ln.fiscal_year >= year and ln.status != 'cancelled']
    return {'totals': [t for t in budget_totals(lines) if t['year'] >= year - 1],
            'rows': current[:SECTION_ROWS], 'more': len(current) > SECTION_ROWS, 'count': len(lines),
            'can_edit': can_edit_budget(request, org)}


def _renewals(data, today):
    """Dated ends within RENEWAL_WINDOW_DAYS across the groups shown."""
    horizon = today + timedelta(days=RENEWAL_WINDOW_DAYS)
    out = []

    def add(when, what, url):
        if when and when <= horizon:
            out.append({'date': when, 'what': what, 'url': url, 'passed': when < today})

    org_pk = data['organization'].pk
    for c in (data.get('billing_contracts') or {}).get('rows', []):
        if c.status == 'active':
            add(c.end_date, f'Billing contract: {c.name}', reverse('psa:contract_detail', args=[c.pk]))
    for d in (data.get('contract_documents') or {}).get('rows', []):
        if d.status == 'signed':
            add(d.expiration_date, f'Contract: {d.title}', reverse('contracts:detail', args=[d.pk]))
    lic = data.get('licenses') or {}
    for s in lic.get('rows', []):
        if s.status == 'active':
            add(s.renewal_date, f'Licence: {s.product}',
                reverse('licensing:subscription_detail', args=[s.pk]) if lic.get('link') else '')
    for v in (data.get('vendor_contracts') or {}).get('rows', []):
        if v.is_active:
            add(v.contract_end, f'Vendor contract: {v.vendor.name}',
                reverse('customer360:vendor_account_detail', args=[org_pk, v.pk]))
    out.sort(key=lambda r: r['date'])
    return out


# -- the section ------------------------------------------------------------------------

def section_visible(request, org):
    """A permission check and at most one query."""
    if not access.can_view(request, org):
        return False
    if access.can_edit(request, org, EDIT_PERM) or can_view_budget(request, org):
        return True
    from assets.models import Asset
    from core.models import Organization
    from licensing.models import LicenseSubscription
    from .models import CustomerVendorAccount
    me = OuterRef('pk')
    return Organization.objects.filter(pk=org.pk).filter(
        Exists(Asset.objects.filter(organization=me, warranty_expiry__isnull=False))
        | Exists(LicenseSubscription.objects.filter(organization=me))
        | Exists(CustomerVendorAccount.objects.filter(organization=me, archived=False, contract_end__isnull=False))
    ).exists()


def section_context(request, org):
    if not access.can_view(request, org):
        return {}
    today = timezone.localdate()
    data = {
        'organization': org,
        'billing_contracts': billing_contracts(request, org),
        'contract_documents': contract_documents(request, org),
        'licenses': licenses(request, org),
        'warranties': warranties(request, org, today),
        'vendor_contracts': vendor_contracts(request, org),
        'budget': budget(request, org),
    }
    data['renewals'] = _renewals(data, today)
    data['nothing'] = not any(data[k] for k in ('billing_contracts', 'contract_documents', 'licenses',
                                                'warranties', 'vendor_contracts', 'budget'))
    return data
