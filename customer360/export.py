"""116.28: export one customer's Customer 360 records as one JSON file.

The export is exactly what the read-only REST API (customer360.api) would
return for that customer, record type by record type: the same viewsets
build the rows, so the same rules apply — MSP staff only, each record type
needs its section's read permission at that customer, archived rows only
with ``?include_archived=1``, explicit fields only, and vault references as
a title for entries the user may see or ``{"restricted": true}``, never a
username or secret. A record type the user may not read is left out and
listed under ``omitted``.
"""
from __future__ import annotations

from django.utils import timezone

TRUE_VALUES = ('1', 'true', 'yes', 'on')


class _SessionUser:
    def __init__(self, user):
        self.user = user

    def authenticate(self, request):
        return (self.user, None)


def build(request, org):
    """{'format', 'organization', 'exported_at', 'records', 'omitted'}."""
    from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
    from rest_framework.request import Request

    from . import access
    from .api import ROUTES

    # The signed-in session user, as the viewsets expect a DRF request (a
    # bare Request() would authenticate nobody and reset request.user).
    drf_request = Request(request, authenticators=[_SessionUser(request.user)])
    records, omitted, counts = {}, [], {}
    for segment, viewset, _basename in ROUTES:
        # access.can_edit(request, org, perm) is the per-customer permission
        # test (has_perm_for_org); the queryset filters by it again.
        if not all(access.can_edit(request, org, perm) for perm in viewset.view_perms):
            omitted.append(segment)
            continue
        view = viewset(request=drf_request, format_kwarg=None, action='list', args=(), kwargs={})
        try:
            rows = list(view.queryset_for([org.pk]))
            data = view.get_serializer(rows, many=True).data
        except DRFPermissionDenied:
            omitted.append(segment)
            continue
        records[segment] = data
        counts[segment] = len(data)
    return {
        'format': 'clientst0r.customer360.export/1',
        'organization': {'id': org.pk, 'name': org.name, 'slug': getattr(org, 'slug', '')},
        'exported_at': timezone.now().isoformat(),
        'include_archived': (request.GET.get('include_archived') or '').lower() in TRUE_VALUES,
        'counts': counts,
        'records': records,
        'omitted': omitted,
    }
