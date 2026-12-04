"""116.5 hand-off: the Vendors section of the Customer 360 page.

The section registry (116.2) calls `section_context(request, organization)` and
renders `customer360/_section_vendors.html` with the returned dict, or skips
the section when it returns None (user may not read this customer's vendor
accounts).

Cost: one database query for the data (the accounts with their vendor, capped
at SECTION_SCAN). The permission checks go through
accounts.permission_utils / core.tenancy, whose answers are memoised for the
request (accounts.authz_cache), so on the customer page — where the same
checks have already run — they add no queries; a cold call adds the user's
membership / profile reads once.
"""
from django.utils import timezone

from customer360 import vendor_accounts as va

SECTION_ROWS = 8
SECTION_SCAN = 200


def section_context(request, organization):
    if not va.can_view(request, organization):
        return None
    from customer360.models import CustomerVendorAccount

    rows = list(
        CustomerVendorAccount.objects
        .filter(organization=organization, archived=False)
        .select_related('vendor')
        .only('id', 'organization_id', 'account_number', 'is_active', 'contract_end', 'auto_renew',
              'renewal_notice_days', 'support_phone', 'vendor__id', 'vendor__name', 'vendor__category')
        .order_by('vendor__name', 'account_number')[:SECTION_SCAN + 1]
    )
    truncated = len(rows) > SECTION_SCAN
    rows = rows[:SECTION_SCAN]
    today = timezone.localdate()
    renewals = []
    for a in rows:
        if a.is_active and a.contract_end:
            days = (a.contract_end - today).days
            if days <= a.renewal_notice_days:
                renewals.append({'account': a, 'days': days, 'expired': days < 0})
    renewals.sort(key=lambda r: r['account'].contract_end)
    categories = sorted({a.vendor.get_category_display() for a in rows if a.vendor.category})
    return {
        'organization': organization,
        'vendor_accounts': rows[:SECTION_ROWS],
        'vendor_account_count': len(rows),
        'vendor_accounts_truncated': truncated,
        'vendor_renewals_due': renewals,
        'vendor_categories': categories,
        'can_edit_vendors': va.can_edit(request, organization),
    }
