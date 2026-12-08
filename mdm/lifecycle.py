"""Leaver and joiner MDM steps (106.5).

Adds device-management steps to the ticket's checklist (psa.TicketChecklistItem
through service_intelligence.workflows.add_step), so they are worked, approved
and audited exactly like every other checklist step:

Leaver (offboarding): for each current managed device assigned to the person
  1. MDM device review             (approval required)
  2. Authorized retirement         (approval + evidence; depends on the review)
then
  3. License recovery              (approval required)
  4. Documentation update          (approval required; the last step)

Joiner (onboarding):
  1. Device assignment             (approval required)
  2. Enrollment in the customer's MDM (approval; depends on assignment)
  3. Enrollment confirmed in MDM inventory (approval + evidence)
  4. Documentation update          (approval required; the last step)

Clientst0r never sends the retire or enrollment command itself: the step
records the request, its approval and the evidence, and the technician acts
in the provider's console (approved device actions are 106.4, later).
Re-running for a leaver adds steps only for devices not yet covered.
"""
from django.db import transaction
from django.urls import reverse

from .models import MdmConnection, MdmDevice, MdmLifecycleRun

KIND_FOR_STARTER = {'offboard': MdmLifecycleRun.KIND_LEAVER, 'new_employee': MdmLifecycleRun.KIND_JOINER}


def suggested(ticket):
    """(kind, email, name) suggested from the ticket's request form or contact."""
    kind, email, name = '', '', ''
    try:
        sub = ticket.service_request_submission
    except Exception:
        sub = None
    if sub is not None:
        starter = getattr(sub.catalog_item, 'starter_key', '') if sub.catalog_item_id else ''
        kind = KIND_FOR_STARTER.get(starter, '')
        rows = {r.get('key'): r for r in (sub.answers or []) if isinstance(r, dict)}
        emp = rows.get('employee')
        if emp and str(emp.get('value') or '').isdigit():
            from assets.models import Contact
            c = Contact.objects.filter(pk=int(emp['value']), organization_id=ticket.organization_id).first()
            if c is not None:
                email, name = c.email or '', str(c)
        if not email and rows.get('requested_email'):
            email = str(rows['requested_email'].get('value') or '')
            first = str((rows.get('first_name') or {}).get('value') or '')
            last = str((rows.get('last_name') or {}).get('value') or '')
            name = f'{first} {last}'.strip()
    if not email and ticket.contact_id and ticket.contact.email:
        email, name = ticket.contact.email, str(ticket.contact)
    return kind, (email or '').strip().lower(), name


def devices_for(ticket, email):
    if not email:
        return MdmDevice.objects.none()
    return (MdmDevice.objects.filter(organization_id=ticket.organization_id, removed_at__isnull=True,
                                     assigned_user_email__iexact=email.strip())
            .select_related('connection', 'asset').order_by('name'))


def _facts(d):
    enc = 'on' if d.encrypted else 'off' if d.encrypted is False else 'not reported'
    checkin = f'{d.last_checkin_at:%Y-%m-%d %H:%M} UTC' if d.last_checkin_at else 'not reported'
    return (f'{d.connection.get_provider_display()} ({d.connection.name}) · serial {d.serial_number or "not reported"}'
            f' · {d.get_platform_display()} {d.os_version} · compliance: {d.get_compliance_display()}'
            f' · encryption: {enc} · last check-in: {checkin}\nDevice page: {reverse("mdm:device_detail", args=[d.pk])}')


class LifecycleError(Exception):
    pass


@transaction.atomic
def add_steps(ticket, kind, email, *, user, name='', request=None):
    """Create (or extend) the run and its checklist steps. Returns (run, steps_added)."""
    from service_intelligence.workflows import WorkflowRuleError, add_step, can_work_ticket
    if kind not in dict(MdmLifecycleRun.KIND_CHOICES):
        raise LifecycleError('Choose leaver or joiner.')
    email = (email or '').strip().lower()
    if '@' not in email:
        raise LifecycleError('Enter the person\'s email address (as the MDM provider reports the assigned user).')
    if not can_work_ticket(user, ticket):
        raise LifecycleError('You may not change this ticket\'s checklist.')
    person = name or email
    run = MdmLifecycleRun.objects.select_for_update().filter(ticket=ticket, kind=kind).first()
    created = run is None
    if created:
        run = MdmLifecycleRun.objects.create(ticket=ticket, organization_id=ticket.organization_id, kind=kind,
                                             person_email=email, person_name=name[:255], created_by=user)
    elif run.person_email != email:
        raise LifecycleError(f'This ticket already has {run.get_kind_display().lower()} steps for {run.person_email}.')
    added = []

    def step(label, **kw):
        try:
            item = add_step(ticket, user=user, label=label[:300], request=request, requires_approval=True, **kw)
        except WorkflowRuleError as exc:
            raise LifecycleError(str(exc)) from exc
        added.append(item)
        return item

    covered = set(run.device_ids or [])
    if kind == MdmLifecycleRun.KIND_LEAVER:
        devices = [d for d in devices_for(ticket, email) if d.pk not in covered]
        for d in devices:
            asset = d.asset if d.asset_id and d.asset.organization_id == ticket.organization_id else None
            review = step(f'MDM device review: {d} ({person})', asset=asset,
                          description='Confirm the device, its user and whether data must be kept before retirement.',
                          instructions=_facts(d))
            step(f'Authorized retirement in {d.connection.get_provider_display()}: {d}', asset=asset,
                 depends_on=review, requires_evidence=True,
                 description='Retire or wipe only after this step is approved.',
                 instructions=('Clientst0r does not send the command. After approval, retire the device in the '
                               'provider console (the provider\'s own authorization applies) and record its '
                               'confirmation as evidence.'))
            covered.add(d.pk)
        if created:
            if not devices:
                step(f'MDM device review: no managed devices found for {person}',
                     description='No current device in the synced MDM inventory is assigned to this person. '
                                 'Check the provider directly for devices registered under another address.',
                     instructions=f'Searched assigned user {email} at {ticket.organization.name}.')
            step(f'License recovery for {person}',
                 description='Remove or reassign the person\'s device-management and app licenses.')
            step(f'Documentation update: devices and licenses of {person}',
                 description='Update the asset records, the customer documentation and the user list.')
    elif created:
        conns = list(MdmConnection.objects.filter(organization_id=ticket.organization_id, active=True)
                     .exclude(provider='mosyle'))
        assign = step(f'Device assignment for {person}',
                      description='Choose and prepare the device; record its asset tag or serial as evidence.',
                      requires_evidence=True)
        enroll = step(f'Enrollment in {" / ".join(c.get_provider_display() for c in conns) or "the customer MDM"} for {person}',
                      depends_on=assign,
                      instructions=('Enroll the device and assign it to ' + email + '. '
                                    'Clientst0r does not enroll devices; it confirms the result from the next sync.'))
        step(f'Enrollment confirmed in MDM inventory for {person}', depends_on=enroll, requires_evidence=True,
             instructions=('The device must appear on this ticket\'s device-management page assigned to '
                           + email + ' after the next sync.'))
        step(f'Documentation update: new device of {person}',
             description='Record the device on the asset list and in the customer documentation.')
    run.device_ids = sorted(covered)
    run.save(update_fields=['device_ids', 'updated_at'])
    from audit.models import AuditLog
    AuditLog.log(user=user, action='create', organization=ticket.organization, object_type='mdm.MdmLifecycleRun',
                 object_id=run.pk, object_repr=f'{ticket.ticket_number} {kind}',
                 description=f'Added {len(added)} device-management {kind} step(s) to {ticket.ticket_number}',
                 extra_data={'event': 'mdm_lifecycle_steps', 'kind': kind, 'devices': run.device_ids})
    return run, added
