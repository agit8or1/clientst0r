"""Who may view, upload or delete attachments on a record (117.41).

An attachment hangs off one record (an asset, contact, document, vault entry,
rack, vehicle). A grant that holds the files permission org-wide covers every
record of the customer, as before. A member whose grant is limited to their own
or assigned records keeps the files permission of their role on exactly the
records that scope reaches (accounts.permission_utils.can_act_on_record), never
on the customer's other records. Record types without an owner / assignee
field, MSP-wide records (vehicles) and unknown entity types need the org-wide
permission (fail closed)."""
from __future__ import annotations

# entity_type -> (app label, model, organization-scoped)
ENTITY_MODELS = {
    'asset': ('assets', 'Asset', True),
    'contact': ('assets', 'Contact', True),
    'document': ('docs', 'Document', True),
    'password': ('vault', 'Password', True),
    'rack': ('monitoring', 'Rack', True),
    'vehicle': ('vehicles', 'ServiceVehicle', False),
}


def entity_record(entity_type, entity_id, org_id):
    """The customer's record an attachment names, or None."""
    spec = ENTITY_MODELS.get(entity_type)
    if spec is None:
        return None
    from django.apps import apps
    app_label, model_name, org_scoped = spec
    try:
        model = apps.get_model(app_label, model_name)
    except LookupError:
        return None
    manager = getattr(model, 'all_objects', None) or model._default_manager
    try:
        qs = manager.filter(pk=int(entity_id))
    except (TypeError, ValueError):
        return None
    if org_scoped:
        qs = qs.filter(organization_id=org_id)
    return qs.first()


def record_files_perm(user, org_id, entity_type, entity_id, perm) -> bool:
    """May `user` use the files permission `perm` on the attachments of this
    record of customer `org_id`?"""
    from accounts.permission_utils import can_act_on_record, has_perm_for_org, user_has_org_perm
    if has_perm_for_org(user, org_id, perm):
        return True
    if org_id is None or not user_has_org_perm(user, org_id, perm):
        return False
    spec = ENTITY_MODELS.get(entity_type)
    if spec is None or not spec[2]:
        return False
    record = entity_record(entity_type, entity_id, org_id)
    return record is not None and can_act_on_record(user, record, perm)
