"""Vendors section on the customer page (116.5), and customer vendor accounts
as verifiable records (116.41).

Verifying a vendor account needs the vendor accounts' own rule:
``assets_edit`` at the customer (the verify view's check) and
``vendor_accounts.can_edit`` for the record (MSP staff, client scope).
"""
from .sections import register_section
from .verification import register_verifiable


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


def _may_edit_account(request, account):
    from . import vendor_accounts as va
    return va.can_edit(request, account.organization)


def _register():
    from . import vendor_accounts as va
    from .models import CustomerVendorAccount
    register_verifiable(CustomerVendorAccount, lambda a: a.organization, 'Vendor account', edit_perm=va.EDIT_PERM,
                        default_frequency_days=180, object_check=_may_edit_account)


_register()
