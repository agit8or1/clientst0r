"""Confirmation trail of answer provenance (owner direction 2026-12-11).

AI-suggested and customer self-reported values count in the score but stay
labelled until a technician confirms them. Confirming one or many values goes
through `confirm()`: it needs `threat_confirm_ai` at the customer, writes one
ValueConfirmation per value and one audit entry per call. The AI drafting
itself is 118.26; this module never creates a suggestion.
"""
from __future__ import annotations

import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from . import access, audit, vocab

CONFIRM_PERM = 'threat_confirm_ai'


def confirm(user, objs, note='', request=None):
    """Mark each unconfirmed Provenanced record technician-verified.

    All records must belong to one customer. Already confirmed records are
    skipped. Returns the ValueConfirmation rows written."""
    from django.contrib.contenttypes.models import ContentType

    from .models import ValueConfirmation
    objs = list(objs)
    if not objs:
        return []
    orgs = {o.organization_id for o in objs}
    if len(orgs) != 1:
        raise ValidationError('Confirm the values of one customer at a time.')
    org = objs[0].organization
    if not access.has_perm(user, org, CONFIRM_PERM):
        raise PermissionDenied('Confirming suggested values needs the "Confirm AI suggestions" permission.')
    batch = uuid.uuid4().hex if len(objs) > 1 else ''
    now = timezone.now()
    rows = []
    with transaction.atomic():
        for obj in objs:
            if obj.provenance not in vocab.UNCONFIRMED_PROVENANCE:
                continue
            before = obj.provenance
            sources = list(obj.provenance_sources or [])
            obj.provenance = 'technician_verified'
            obj.confirmed_by = user
            obj.confirmed_at = now
            obj.provenance_at = now
            obj.save(update_fields=['provenance', 'confirmed_by', 'confirmed_at', 'provenance_at', 'updated_at'])
            rows.append(ValueConfirmation.objects.create(
                organization=org, content_type=ContentType.objects.get_for_model(type(obj)), object_id=obj.pk,
                from_provenance=before, to_provenance='technician_verified', sources=sources, bulk_batch=batch,
                note=(note or '')[:255], created_by=user, updated_by=user))
        if rows:
            audit.record(user, 'update', rows[0], f'Confirmed {len(rows)} suggested value(s)',
                         event='threat_values_confirmed', organization=org, request=request,
                         extra={'count': len(rows), 'bulk_batch': batch,
                                'targets': [f'{r.content_type.model}:{r.object_id}' for r in rows]})
    return rows
