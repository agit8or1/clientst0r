"""116.13: the site sheet as data, for the REST API (/api/customer360/site-sheets/)
and the mobile app API (/api/mobile/v1/customers/<id>/sites/<id>/).

Same content and the same rules as the web site sheet
(customer360.views_sites.site_sheet, customer360.sites): MSP staff, the
customer inside reach, ``assets_view`` to read; racks need
``monitoring_view``, diagrams ``docs_view``; access codes are vault
references the caller may see, title only (``{"id", "title"}``), with a count
of hidden ones — never a username or secret. Callers check access first.
"""
from __future__ import annotations

from . import sites


def _iso(value):
    return value.isoformat() if value else None


def _contact(c):
    return {'id': c.pk, 'name': f'{c.first_name} {c.last_name}'.strip(),
            'title': c.title or '', 'phone': c.phone or '', 'email': c.email or ''}


FACILITY_FIELDS = ('shipping_address', 'building_access', 'parking', 'office_hours', 'server_room',
                   'network_closets', 'demarc', 'wireless_notes', 'emergency_procedures', 'notes')


def location_summary(org, location, facility=None):
    address = ', '.join(p for p in (location.street_address, location.street_address_2, location.city,
                                    location.state, location.postal_code) if p)
    return {
        'id': location.pk, 'name': location.name, 'address': address,
        'phone': location.phone or '',
        'latitude': float(location.latitude) if location.latitude is not None else None,
        'longitude': float(location.longitude) if location.longitude is not None else None,
        'is_primary': bool(getattr(location, 'is_primary', False)),
        'shared': location.organization_id != org.pk,
        'facility_documented': bool(facility is not None and facility.has_details),
    }


def sheet_payload(request, org, location, *, allow_vault=True):
    """Everything the site sheet shows, as JSON-ready data. `allow_vault`
    False (an API key level without vault_view) reports access codes only as
    a count."""
    perms = {'monitoring': sites.has_perm(request, org, 'monitoring_view'),
             'docs': sites.has_perm(request, org, 'docs_view')}
    facility = sites.facility_for(org, location)
    data = {'organization': {'id': org.pk, 'name': org.name}, 'location': location_summary(org, location, facility)}
    fac = None
    if facility is not None:
        fac = {name: getattr(facility, name) for name in FACILITY_FIELDS}
        fac['updated_at'] = _iso(facility.updated_at)
        fac['onsite_contacts'] = [_contact(c) for c in facility.onsite_contacts.all()]
        ids = list(facility.access_codes.values_list('pk', flat=True))
        if allow_vault:
            refs, hidden = sites.vault_references(request.user, org, ids)
            fac['access_codes'] = [{'id': r['pk'], 'title': r['title']} for r in refs]
            fac['hidden_access_codes'] = hidden
        else:
            fac['access_codes'] = []
            fac['hidden_access_codes'] = len(set(ids))
        from . import verification as V
        info = V.verification_for(facility)
        fac['verification'] = {'status': info.status, 'last_verified_at': _iso(info.last_verified_at),
                               'stale': info.stale}
    data['facility'] = fac
    assets, truncated = sites.site_assets(org, location)
    data['equipment'] = [{'id': a.pk, 'name': a.name, 'type': a.asset_type, 'hostname': a.hostname or '',
                          'ip_address': a.ip_address or '', 'manufacturer': a.manufacturer or '',
                          'model': a.model or '', 'serial_number': a.serial_number or '',
                          'why': getattr(a, 'site_reason', '')} for a in assets]
    data['equipment_truncated'] = truncated
    data['wan'] = [{'id': w.pk, 'name': w.name, 'is_primary': w.is_primary, 'type': w.wan_type,
                    'provider': (w.vendor_account.vendor.name if w.vendor_account_id else '') or w.isp_name or '',
                    'circuit_id': w.circuit_id or '', 'support_phone': w.isp_support_phone or '',
                    'status': w.status} for w in sites.site_wans(org, location)]
    data['racks'] = ([{'id': r.pk, 'name': r.name, 'devices': r.device_count} for r in sites.site_racks(org, location)]
                     if perms['monitoring'] else None)
    floor_plans = sites.site_floor_plans(location)
    data['floor_plans'] = [{'id': fp.pk, 'floor': fp.floor_number, 'name': fp.floor_name or ''}
                           for fp in floor_plans]
    data['diagrams'] = ([{'id': d.pk, 'title': d.title, 'type': d.diagram_type}
                         for d in sites.site_diagrams(org, location, floor_plans)] if perms['docs'] else None)
    return data
