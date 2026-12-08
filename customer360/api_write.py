"""116.28: write endpoints for Customer 360 records on /api/customer360/.

The read-only viewsets of customer360.api gain create (POST), update (PUT /
PATCH), soft delete (DELETE) and archive (POST .../archive/) for the record
types listed in customer360.record_types. Other record types stay read-only.

Writes are stricter than reads and than the web pages:

* everything the read endpoints require (MSP staff, key level allowing View
  assets, the section's read permission at the customer);
* the key's Permission Level must allow Edit assets AND the record's own edit
  permission (a Read-Only key never writes, whatever its owner may do);
* the key's user must hold the record's edit permission at that customer
  (customer360.access.can_edit, the web pages' own rule), and the customer
  must be inside the key's scope;
* input is validated by the record's own web form (same rules, related
  records limited to the customer); vault references cannot be set or
  changed over the API (``credential`` and similar fields are refused);
* DELETE is a soft delete: the record's snapshot is kept and can be restored
  from the customer's Deleted records page (customer360.history);
* every change is in the change history (source ``api``), passes the
  customer's change rules and fires the customer360.record.* webhooks.
"""
from __future__ import annotations

from django.db import transaction
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from api.permissions import key_level_label, key_role_allows
from api.scoping import accessible_org_ids

from . import access, history, record_types
from .api import ROUTES

KEY_WRITE_PERM = 'assets_edit'
VAULT_MODEL = 'vault.password'


class WritableMixin:
    record_type: record_types.RecordType = None

    # -- checks ---------------------------------------------------------------------

    def _require_write(self, org):
        request = self.request
        rt = self.record_type
        for perm in {KEY_WRITE_PERM, rt.edit_perm}:
            if not key_role_allows(request, perm):
                raise PermissionDenied(f"This API key's permission level ({key_level_label(request)}) does not "
                                       f"allow changing Customer 360 records.")
        if org.pk not in set(accessible_org_ids(request)):
            raise PermissionDenied('This customer is outside the API key\'s scope.')
        if not access.can_view(request, org):
            raise NotFound()
        if not all(access.can_edit(request, org, p) for p in rt.view_perms):
            raise NotFound()
        if not access.can_edit(request, org, rt.edit_perm):
            raise PermissionDenied('Your role may not change these records at this customer.')
        history.set_actor_from_request(request, source='api')

    def _org_of(self, obj):
        from core.models import Organization
        return Organization.objects.get(pk=history.organization_id_of(obj))

    def _create_org(self):
        from core.models import Organization
        raw = self.request.data.get('organization') or self.request.query_params.get('organization')
        if raw in (None, '', 'all'):
            raise ValidationError({'organization': ['Name the customer (id) the record belongs to.']})
        try:
            org = Organization.objects.get(pk=int(raw))
        except (TypeError, ValueError, Organization.DoesNotExist):
            org = Organization.objects.filter(slug=str(raw)).first()
        if org is None:
            raise ValidationError({'organization': ['No such customer.']})
        return org

    # -- input -------------------------------------------------------------------------

    def _data(self, form, base):
        body = self.request.data
        if not hasattr(body, 'items'):
            raise ValidationError({'detail': 'Send a JSON object.'})
        data = dict(base)
        unknown, refused = [], []
        for name, value in body.items():
            if name in ('organization', 'id'):
                continue
            if name not in form.fields:
                unknown.append(name)
                continue
            qs = getattr(form.fields[name], 'queryset', None)
            if qs is not None and qs.model._meta.label_lower == VAULT_MODEL:
                refused.append(name)
                continue
            data[name] = record_types.coerce(form, name, value)
        errors = {}
        for name in unknown:
            errors[name] = ['Not a writable field of this record.']
        for name in refused:
            errors[name] = ['Vault references cannot be set over the API; use the web page.']
        if errors:
            raise ValidationError(errors)
        return data

    def _save(self, org, instance=None):
        rt = self.record_type
        user = self.request.user
        blank = record_types.form_for(rt, org, user, instance=instance)
        base = (record_types.instance_data(blank) if instance is not None
                else record_types.defaults_data(rt, org, user))
        data = self._data(blank, base)
        form = record_types.form_for(rt, org, user, instance=instance, data=data)
        if not form.is_valid():
            raise ValidationError({k: [e['message'] for e in v] for k, v in form.errors.get_json_data().items()})
        with transaction.atomic():
            obj = record_types.save(rt, form, org, user)
        return obj

    def _out(self, obj, code=status.HTTP_200_OK):
        fresh = self.queryset_for([history.organization_id_of(obj)]).filter(pk=obj.pk).first()
        if fresh is None:   # archived and hidden by default: still answer with the record
            fresh = obj
        return Response(self.get_serializer(fresh).data, status=code)

    # -- actions -----------------------------------------------------------------------

    def create(self, request, *args, **kwargs):
        org = self._create_org()
        self._require_write(org)
        obj = self._save(org)
        return self._out(obj, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        org = self._org_of(instance)
        self._require_write(org)
        obj = self._save(org, instance=instance)
        return self._out(obj)

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        org = self._org_of(instance)
        self._require_write(org)
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def archive(self, request, *args, **kwargs):
        rt = self.record_type
        if not rt.archive_field:
            raise ValidationError({'detail': f'{rt.label} cannot be archived.'})
        # Archived rows are hidden from the default list; look them up too.
        qs = self.queryset_for_all()
        instance = qs.filter(pk=kwargs.get('pk')).first()
        if instance is None:
            raise NotFound()
        org = self._org_of(instance)
        self._require_write(org)
        archived = str(request.data.get('archived', 'true')).lower() not in ('0', 'false', 'no', 'off')
        record_types.archive(rt, instance, request.user, archived)
        return self._out(instance)

    def queryset_for_all(self):
        from api.scoping import resolve_scope_org_ids
        from accounts.permission_utils import filter_by_org_perm
        qs = self.model.objects.filter(**{f'{self.org_field}_id__in': list(resolve_scope_org_ids(self.request))})
        for perm in self.view_perms:
            qs = filter_by_org_perm(qs, self.request.user, perm, field=self.org_field)
        return qs


_WRITABLE = {rt.segment for rt in record_types.writable()}


def routes():
    """customer360.api.ROUTES with the writable record types swapped for
    write-capable subclasses of their read-only viewsets."""
    from rest_framework import mixins
    out = []
    for segment, viewset, basename in ROUTES:
        if segment in _WRITABLE:
            rt = record_types.get(segment)
            viewset = type(f'Writable{viewset.__name__}', (WritableMixin, mixins.CreateModelMixin,
                                                           mixins.UpdateModelMixin, mixins.DestroyModelMixin,
                                                           viewset),
                           {'record_type': rt, '__doc__': viewset.__doc__})
        out.append((segment, viewset, basename))
    return tuple(out)
