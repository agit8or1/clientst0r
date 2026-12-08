"""Customer 360 record pages in Favorites and Recent (116.27).

core.palette asks `describe(view_name, request, kwargs)` what a stored path
is for this user right now. Each reader runs the same customer and record
loaders the page's own view runs (they raise Http404 for anything out of
reach), so a starred page the user may no longer open drops out of the
menus without touching the stored row. Labels are built on every read and
never stored; no credential or vault data is read.

Returns (label, href, icon, kind, detail) or None.
"""
from django.http import Http404
from django.urls import reverse


def _site_sheet(request, kw):
    from . import sites
    org = sites.org_or_404(request, kw['org_id'])
    loc = sites.location_or_404(org, kw['location_id'])
    return (f'Site sheet: {loc.name}', reverse('customer360:site_sheet', args=[org.pk, loc.pk]),
            'fas fa-map-location-dot', 'Site sheet', org.name)


def _phone_system(request, kw):
    from . import phone
    from .views_phone import _system_or_404
    org = phone.org_or_404(request, kw['org_id'])
    obj = _system_or_404(org, kw['pk'])
    return (str(obj), reverse('customer360:phone_system_detail', args=[org.pk, obj.pk]),
            'fas fa-phone', 'Phone system', org.name)


def _vendor_account(request, kw):
    from . import vendor_accounts as va
    from .views_vendors import _account_or_404
    org = va.customer_or_404(request, kw['org_id'])
    obj = _account_or_404(org, kw['pk'])
    return (str(obj), reverse('customer360:vendor_account_detail', args=[org.pk, obj.pk]),
            'fas fa-handshake', 'Vendor account', org.name)


def _cloud(request, kw):
    from . import access
    from .views_cloud import _cloud_or_404
    org = access.get_org_or_404(request, kw['org_id'])
    obj = _cloud_or_404(org, kw['pk'])
    return (str(obj), reverse('customer360:cloud_detail', args=[org.pk, obj.pk]),
            'fas fa-cloud', 'Cloud service', org.name)


def _application(request, kw):
    from . import access
    from .views_cloud import _app_or_404
    org = access.get_org_or_404(request, kw['org_id'])
    obj = _app_or_404(org, kw['pk'])
    return (str(obj), reverse('customer360:app_detail', args=[org.pk, obj.pk]),
            'fas fa-window-maximize', 'Application', org.name)


def _roadmap(request, kw):
    from . import access
    from .views_finance import _item_or_404
    org = access.get_org_or_404(request, kw['org_id'])
    obj = _item_or_404(org, kw['pk'])
    return (str(obj), reverse('customer360:roadmap_detail', args=[org.pk, obj.pk]),
            'fas fa-road', 'Roadmap item', org.name)


READERS = {
    'customer360:site_sheet': _site_sheet,
    'customer360:phone_system_detail': _phone_system,
    'customer360:vendor_account_detail': _vendor_account,
    'customer360:cloud_detail': _cloud,
    'customer360:app_detail': _application,
    'customer360:roadmap_detail': _roadmap,
}


def describe(view_name, request, kwargs):
    reader = READERS.get(view_name)
    if reader is None:
        return None
    try:
        return reader(request, kwargs)
    except Http404:
        return None
