"""Network topology data API (v1): push neighbour and switch-port tables.

    GET  /api/topology/v1/
    POST /api/topology/v1/organizations/<org>/locations/<location>/neighbours/
    POST /api/topology/v1/organizations/<org>/locations/<location>/ports/

Body: {"as_of": "<ISO 8601, optional>", "rows": [ {column: value, ...} ]} with
the columns of docs/NETWORK_TOPOLOGY_DATA.md. Rows are staged for review; the
topology changes only when a technician approves them. Nothing is collected
from any network. Checks, in order (fail closed): API key authentication
(session sign-in is not accepted); the module switch (404 while off); the key
is limited to resources and holds `topology` with write access; the customer is
one the key reaches and its owner holds "Edit assets" there, and the key's
level allows editing; the location belongs to the customer; schema and limits
(a structural error refuses the request; a bad row is reported in `errors`).
"""
from __future__ import annotations

from django.http import Http404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permission_utils import has_perm_for_org
from api.authentication import APIKeyAuthentication
from api.permissions import key_role_allows
from api.scoping import accessible_org_ids
from locations.models import Location

from . import topology_feeds as feeds
from .switch import enabled

API_VERSION = '1'
RESOURCE = 'topology'
MAX_BODY_BYTES = 2 * 1024 * 1024
ENDPOINT_KIND = {'neighbours': 'link', 'ports': 'port'}


def _error(status, message, **extra):
    return Response({'api_version': API_VERSION, 'ok': False, 'error': message, **extra}, status=status)


def _scoped(request, writing):
    """An error Response when the key's resource scope is not enough, else None."""
    scopes = getattr(request.api_key, 'resource_scopes', None)
    if not isinstance(scopes, dict) or scopes.get(RESOURCE) not in ('read', 'write'):
        return _error(403, 'Use an API key limited to the "Network topology data" resource; '
                           'unrestricted keys are not accepted by this API.')
    if writing and scopes.get(RESOURCE) != 'write':
        return _error(403, 'This API key may not change Network topology data.')
    return None


class _Base(APIView):
    authentication_classes = (APIKeyAuthentication,)
    permission_classes = (IsAuthenticated,)
    api_resource = RESOURCE
    writing = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if getattr(request, 'api_key', None) is None:
            from rest_framework.exceptions import NotAuthenticated
            raise NotAuthenticated('An API key is required.')
        if not enabled():
            raise Http404('Not found.')


class RootView(_Base):
    def get(self, request):
        refused = _scoped(request, False)
        if refused is not None:
            return refused
        return Response({
            'api_version': API_VERSION, 'max_body_bytes': MAX_BODY_BYTES,
            'max_rows': feeds.MAX_ROWS,
            'endpoints': {name: {'kind': kind, 'columns': list(feeds.COLUMNS[kind])}
                          for name, kind in ENDPOINT_KIND.items()},
            'documentation': 'docs/NETWORK_TOPOLOGY_DATA.md'})


class RowsView(_Base):
    writing = True

    def _authorise(self, request, org_id, location_id):
        refused = _scoped(request, True)
        if refused is not None:
            return refused, None, None
        if org_id not in set(accessible_org_ids(request)):
            raise Http404('Not found.')
        from core.models import Organization
        organization = Organization.objects.filter(pk=org_id).first()
        location = Location.objects.filter(pk=location_id, organization_id=org_id).first()
        if organization is None or location is None:
            raise Http404('Not found.')
        if not (has_perm_for_org(request.user, organization, 'assets_edit')
                and key_role_allows(request, 'assets_edit')):
            return _error(403, 'This key or its owner may not edit assets for this customer.'), None, None
        return None, organization, location

    def post(self, request, org_id, location_id, endpoint):
        kind = ENDPOINT_KIND.get(endpoint)
        if kind is None:
            raise Http404('Not found.')
        refused, organization, location = self._authorise(request, org_id, location_id)
        if refused is not None:
            return refused
        if int(request.META.get('CONTENT_LENGTH') or 0) > MAX_BODY_BYTES:
            return _error(413, 'The body is too large.')
        body = request.data
        if not isinstance(body, dict) or set(body) - {'as_of', 'rows'} or not isinstance(body.get('rows'), list):
            return _error(400, 'The body must be a JSON object with a "rows" array and an optional "as_of".')
        try:
            feed = feeds.stage(
                organization=organization, location=location, kind=kind, rows=body['rows'],
                source_kind='api', source_label=f'API key {request.api_key.name}'[:255],
                as_of=feeds.parse_as_of(body.get('as_of')), user=request.user)
        except feeds.FeedRefused as exc:
            return _error(400, str(exc))
        return Response({'api_version': API_VERSION, 'ok': True, 'feed_id': feed.pk, 'status': 'staged_for_review',
                         'rows': feed.row_count, 'accepted': feed.accepted_count, 'errors': feed.errors},
                        status=202)
