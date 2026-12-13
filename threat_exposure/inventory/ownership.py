"""119.5 Unresolved customer ownership enters a review queue (spec 7).

The integrations keep their own ownership rules: an RMM device is counted for
a customer only while `ownership_status='resolved'` (integrations/ownership.py,
rmm_association.py); a device management device only while it is mapped to a
customer. The inventory respects them: such a device writes nothing for any
customer (its earlier observations are retired as "no longer reported" by
the writer, kept as history) and gets one open `OwnershipReview` row.

The decision itself stays where it is taken today (the RMM device page, the
device management mapping): when the device is resolved there, the review is
closed here with the customer it went to. Batched: a fixed number of queries
whatever the number of devices.
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone


def _rmm_unresolved():
    from integrations.models import RMMDevice
    rows = (RMMDevice.objects.exclude(ownership_status='resolved', organization__isnull=False)
            .values('pk', 'device_name', 'ownership_status', 'ownership_note', 'client_name'))
    labels = dict(RMMDevice.OWNERSHIP_CHOICES)
    out = {}
    for r in rows:
        reason = labels.get(r['ownership_status'], 'Customer not resolved')
        if r['ownership_status'] == 'resolved':
            reason = 'No customer recorded on the device'
        if r['client_name']:
            reason += f' (reported customer: {r["client_name"]})'
        out[f'rmm-device:{r["pk"]}'] = (r['pk'], r['device_name'], reason)
    return out


def _mdm_unresolved():
    from mdm.models import MdmDevice
    return {f'mdm-device:{r["pk"]}': (r['pk'], r['name'] or r['serial_number'],
                                      'Device management scope not mapped to a customer'
                                      + (f' ({r["scope_key"]})' if r['scope_key'] else ''))
            for r in MdmDevice.objects.filter(organization__isnull=True, removed_at__isnull=True)
            .values('pk', 'name', 'serial_number', 'scope_key')}


def _resolved_orgs(adapter, record_ids):
    """{record id: customer id} of devices that are now resolved."""
    from integrations.models import RMMDevice
    from mdm.models import MdmDevice
    pks = [int(r.split(':', 1)[1]) for r in record_ids]
    if adapter == 'rmm':
        qs = RMMDevice.objects.filter(pk__in=pks, ownership_status='resolved', organization__isnull=False)
        return {f'rmm-device:{pk}': org for pk, org in qs.values_list('pk', 'organization_id')}
    qs = MdmDevice.objects.filter(pk__in=pks, organization__isnull=False)
    return {f'mdm-device:{pk}': org for pk, org in qs.values_list('pk', 'organization_id')}


def sync(now=None):
    """Open a review per unresolved device; close the reviews of devices that
    were resolved (or removed). Returns {'opened', 'closed', 'open'}."""
    from django.contrib.contenttypes.models import ContentType
    from integrations.models import RMMDevice
    from mdm.models import MdmDevice

    from ..models import OwnershipReview
    now = now or timezone.now()
    wanted = {('rmm', k): v for k, v in _rmm_unresolved().items()}
    wanted.update({('mdm', k): v for k, v in _mdm_unresolved().items()})
    cts = {'rmm': ContentType.objects.get_for_model(RMMDevice).pk, 'mdm': ContentType.objects.get_for_model(MdmDevice).pk}
    open_rows = {(r.adapter_key, r.source_record_id): r for r in OwnershipReview.objects.filter(
        status='open', adapter_key__in=('rmm', 'mdm'))}
    create, update = [], []
    for key, (pk, label, reason) in wanted.items():
        row = open_rows.pop(key, None)
        if row is None:
            create.append(OwnershipReview(adapter_key=key[0], source_record_id=key[1], source_content_type_id=cts[key[0]],
                                          source_object_id=pk, device_label=str(label or '')[:200],
                                          reason=reason[:300], status='open'))
        elif row.reason != reason[:300] or row.device_label != str(label or '')[:200]:
            row.reason, row.device_label, row.updated_at = reason[:300], str(label or '')[:200], now
            update.append(row)
    closing = list(open_rows.values())          # resolved upstream, or the device is gone
    resolved_to = {}
    for adapter in ('rmm', 'mdm'):
        ids = [r.source_record_id for r in closing if r.adapter_key == adapter]
        if ids:
            resolved_to.update(_resolved_orgs(adapter, ids))
    for r in closing:
        r.status = 'resolved'
        r.resolved_at = now
        r.organization_id = resolved_to.get(r.source_record_id)
        r.reason = (r.reason + ('; resolved in the integration' if r.organization_id else '; the device was removed'))[:300]
        r.updated_at = now
    with transaction.atomic():
        if create:
            OwnershipReview.objects.bulk_create(create, batch_size=500, ignore_conflicts=True)
        if update:
            OwnershipReview.objects.bulk_update(update, ['reason', 'device_label', 'updated_at'], batch_size=500)
        if closing:
            OwnershipReview.objects.bulk_update(closing, ['status', 'resolved_at', 'organization', 'reason',
                                                          'updated_at'], batch_size=500)
    return {'opened': len(create), 'closed': len(closing), 'open': len(wanted)}


def review_url(review):
    from django.urls import reverse
    if review.adapter_key == 'rmm' and review.source_object_id:
        return reverse('integrations:rmm_device_detail', args=[review.source_object_id])
    if review.adapter_key == 'mdm' and review.source_object_id:
        return reverse('mdm:device_detail', args=[review.source_object_id])
    return ''
