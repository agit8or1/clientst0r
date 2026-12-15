"""Role flags for monitoring and asset writes (roles & permissions program, authz-tech).

`core.decorators.require_write` passes anyone holding *any* create flag in
the selected customer (vault, assets, docs, files or monitoring), so the
built-in Editor, whose role leaves out monitoring_delete, could delete
racks, subnets and monitors, and a role with only files_upload could
create them. The JSON rack/patch-panel endpoints had no write check at all.

`monitoring_perm(flag, owner=...)` checks the flag in the customer that owns
the record (`owner` resolves it from the URL kwargs), or in the selected
customer for creates. It also closes the unscoped "Global View" fallback
the views use when no customer is selected: only cross-tenant users
(superusers and MSP staff) get it.
"""
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse

from accounts.permission_utils import has_perm_for_org
from core.middleware import get_request_organization
from core.tenancy import is_cross_tenant_user


def owner(model, path='organization_id', kwarg='pk'):
    """Resolve the owning customer id of `model` from the view kwarg."""
    def _model():
        if isinstance(model, str):  # 'app_label.Model', resolved lazily
            from django.apps import apps
            return apps.get_model(model)
        return model

    def resolve(kwargs):
        pk = kwargs.get(kwarg)
        if pk is None:
            return None
        return _model().objects.filter(pk=pk).values_list(path, flat=True).first()

    def record(kwargs):
        """The record itself, when its customer is its own `organization` (117.41)."""
        pk = kwargs.get(kwarg)
        if pk is None or path != 'organization_id':
            return None
        return _model().objects.filter(pk=pk).first()
    resolve.record = record
    return resolve


# Flags that create a new record: a member limited to own / assigned records
# holds them at the customer (the new row is theirs, 117.41).
CREATE_FLAGS_SUFFIXES = ('_create',)
CREATE_FLAGS = frozenset({'files_upload'})


def _flag_allows(request, org_id, flag, owner, kwargs):
    """`flag` for this request: org-wide (every record of the customer), or
    117.41 for a member limited to own / assigned records: on the record named
    in the URL when one grant covers it, or a create flag at the customer."""
    if has_perm_for_org(request.user, org_id, flag):
        return True
    if org_id is None:
        return False
    from accounts.permission_utils import can_act_on_record, user_has_org_perm
    if owner is not None:
        fetch = getattr(owner, 'record', None)
        rec = fetch(kwargs) if fetch else None
        return rec is not None and can_act_on_record(request.user, rec, flag)
    if flag in CREATE_FLAGS or flag.endswith(CREATE_FLAGS_SUFFIXES):
        return user_has_org_perm(request.user, org_id, flag)
    return False


def monitoring_perm(flags=None, owner=None, json=False):
    """`flags`: a flag, a tuple of flags, a {method: flag(s)} dict, or None
    (only the Global View guard)."""
    def deco(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            org = get_request_organization(request)
            if org is None and not is_cross_tenant_user(request):
                raise Http404('Select a customer first.')
            wanted = flags.get(request.method) if isinstance(flags, dict) else flags
            if wanted:
                if isinstance(wanted, str):
                    wanted = (wanted,)
                org_id = owner(kwargs) if owner else (org.pk if org else None)
                if org_id is not None or owner is None:
                    for flag in wanted:
                        if not _flag_allows(request, org_id, flag, owner, kwargs):
                            if org is not None and owner is not None and org_id != org.pk:
                                # Another customer's record: the same 404 the
                                # scoped lookup gives, not a 403 that
                                # confirms it exists.
                                raise Http404('Not found.')
                            if json:
                                return JsonResponse(
                                    {'success': False,
                                     'error': f'Your role does not allow this here ({flag}).'},
                                    status=403)
                            raise PermissionDenied(f'Your role does not allow this here ({flag}).')
            return view(request, *args, **kwargs)
        return wrapped
    return deco


# The helper is not monitoring-specific; assets/ uses it under this name.
org_flag_required = monitoring_perm


def global_rows(request, qs, field='organization'):
    """Global view (no client selected): the rows of every client this user
    holds monitoring_view in, within their reach — the rule every other
    cross-client list applies (accounts.permission_utils.filter_by_org_perm,
    core.tenancy.accessible_org_ids). Before v3.17.681 global view returned
    every client's rows to anyone allowed into /monitoring/."""
    from accounts.permission_utils import filter_by_org_perm
    from core.tenancy import accessible_org_ids
    qs = filter_by_org_perm(qs, request.user, 'monitoring_view', field=field)
    reach = accessible_org_ids(request)
    if reach is not None:
        qs = qs.filter(**{f'{field}_id__in': reach})
    return qs


def visible_rows(request, qs, field='organization'):
    """117.4: the rows a monitoring list shows this request, for detail and
    JSON read pages to look records up in, so a record page gives its list's
    answer: with a customer selected, that customer's rows (the section gate
    has checked monitoring_view there); in global view, `global_rows` for
    superusers and MSP staff; nothing for anyone else (fail closed)."""
    org = get_request_organization(request)
    if org is not None:
        return qs.filter(**{field: org})
    user = request.user
    if user.is_superuser or getattr(request, 'is_staff_user', False):
        return global_rows(request, qs, field)
    return qs.none()
