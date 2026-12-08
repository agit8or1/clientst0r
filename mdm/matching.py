"""One device record across sources (106.2 / 106.6).

The Asset is the device record. An MDM device is matched to an existing asset
of the same customer by a stable identifier — the hardware serial number —
reusing the RMM rules (integrations.rmm_association): placeholder serials are
ignored, duplicates go to review, nothing crosses customers. Matching never
creates an asset: no match leaves the device "unmatched", never duplicated.
When no asset carries the serial but an RMM device of the same customer does
and that RMM device is linked to an asset, that asset is used. The RMM device
of the same hardware is recorded too, so the device page shows asset, RMM and
MDM facts together. Technician decisions (confirmed / left unmatched) stick.
"""
from django.utils import timezone

from integrations.rmm_association import usable_serial

from .models import MdmDevice


def _rmm_by_serial(device):
    from integrations.models import RMMDevice
    if not usable_serial(device.serial_number):
        return []
    return [d for d in RMMDevice.objects.filter(organization_id=device.organization_id,
                                                serial_number__iexact=device.serial_number.strip())
            .select_related('linked_asset') if d.is_exposed]


def decide(device):
    """(status, asset, note, candidates) for this device. Never crosses customers."""
    from assets.models import Asset
    if device.organization_id is None:
        return '', None, 'Map this device to a customer first.', []
    linked = device.asset
    if linked is not None and linked.organization_id != device.organization_id:
        return '', None, f'The matched asset "{linked.name}" belongs to another customer, so the match was removed.', []
    if device.link_status in (MdmDevice.LINK_CONFIRMED,) and linked is not None:
        return MdmDevice.LINK_CONFIRMED, linked, device.link_note, []
    if device.link_status in (MdmDevice.LINK_UNLINKED, MdmDevice.LINK_REVIEW):
        return device.link_status, None, device.link_note, list(device.link_candidates or [])
    if not usable_serial(device.serial_number):
        return '', None, 'The provider reports no usable serial number, so it is not matched automatically.', []
    serial = device.serial_number.strip()
    if linked is not None and usable_serial(linked.serial_number) and linked.serial_number.strip().casefold() == serial.casefold():
        return MdmDevice.LINK_AUTO, linked, '', []
    by_serial = list(Asset.objects.filter(organization_id=device.organization_id, serial_number__iexact=serial))
    if len(by_serial) > 1:
        return (MdmDevice.LINK_REVIEW, None, f'{len(by_serial)} assets at this customer have serial {serial}. '
                                             f'Choose the correct one.', [a.pk for a in by_serial])
    if len(by_serial) == 1:
        asset = by_serial[0]
        clash = (MdmDevice.objects.filter(connection_id=device.connection_id, asset=asset, removed_at__isnull=True)
                 .exclude(pk=device.pk).first())
        if clash is not None:
            return (MdmDevice.LINK_REVIEW, None, f'"{asset.name}" is already matched to {clash} in this '
                                                 f'connection. It may be a re-enrolled device.', [asset.pk])
        return MdmDevice.LINK_AUTO, asset, '', []
    rmm_assets = {d.linked_asset_id for d in _rmm_by_serial(device) if d.linked_asset_id}
    if len(rmm_assets) == 1:
        asset = Asset.objects.filter(pk=rmm_assets.pop(), organization_id=device.organization_id).first()
        if asset is not None:
            return MdmDevice.LINK_AUTO, asset, 'Matched through the RMM device with the same serial.', []
    return '', None, f'No asset at this customer has serial {serial}.', []


def associate(device, save=True):
    status, asset, note, candidates = decide(device)
    device.link_status, device.asset = status, asset
    device.link_note, device.link_candidates = (note or '')[:500], candidates
    rmm = _rmm_by_serial(device) if device.organization_id else []
    if len(rmm) != 1 and asset is not None:
        from integrations.models import RMMDevice
        rmm = [d for d in RMMDevice.objects.filter(linked_asset=asset, organization_id=device.organization_id)
               if d.is_exposed]
    device.rmm_device = rmm[0] if len(rmm) == 1 else None
    if save:
        device.save(update_fields=['link_status', 'asset', 'link_note', 'link_candidates', 'rmm_device'])
    return device


def _audit(user, device, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='update', organization=device.organization,
                 object_type='mdm.MdmDevice', object_id=device.pk, object_repr=str(device)[:200],
                 description=description, extra_data={'event': 'mdm_device_match', **extra})


def confirm_asset(device, asset, user):
    if asset.organization_id != device.organization_id:
        raise ValueError('That asset belongs to another customer.')
    device.asset, device.link_status, device.link_note, device.link_candidates = asset, MdmDevice.LINK_CONFIRMED, \
        f'Matched by {user.get_username()} on {timezone.now():%Y-%m-%d}.', []
    device.save(update_fields=['asset', 'link_status', 'link_note', 'link_candidates'])
    associate(device)
    _audit(user, device, f'MDM device {device} matched to asset "{asset.name}"', asset=asset.pk)


def leave_unmatched(device, user):
    device.asset, device.link_status, device.link_candidates = None, MdmDevice.LINK_UNLINKED, []
    device.link_note = f'Left unmatched by {user.get_username()} on {timezone.now():%Y-%m-%d}.'
    device.save(update_fields=['asset', 'link_status', 'link_note', 'link_candidates'])
    _audit(user, device, f'MDM device {device} left unmatched')


def rematch(device, user):
    device.link_status, device.asset = '', None
    associate(device)
    _audit(user, device, f'MDM device {device} re-matched automatically', result=device.link_status)
