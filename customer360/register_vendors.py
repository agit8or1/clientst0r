"""Vendors section on the customer page (116.5)."""
from .sections import register_section


def _visible(request, org):
    from . import vendor_accounts as va
    if not va.can_view(request, org):
        return False
    if va.can_edit(request, org):
        return True
    from .models import CustomerVendorAccount
    return CustomerVendorAccount.objects.filter(organization=org, archived=False).exists()


def _context(request, org):
    from .vendors_section import section_context
    return section_context(request, org) or {}


register_section('vendors', 'Vendors', 'fa-handshake', 'customer360/_section_vendors.html', order=85,
                 visible=_visible, context=_context, group='business')
