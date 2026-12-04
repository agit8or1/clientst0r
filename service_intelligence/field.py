"""Field Service Intelligence (roadmap 115.9) — onsite visit preparation. No AI.

From an onsite dispatch appointment (``psa.TicketAppointment``, mode onsite)
a technician who may work the ticket's checklist prepares the visit: an
onsite checklist template is applied to the ticket (through
``service_intelligence.workflows.apply_template``, so every step rule,
version record and audit entry is the same as on the checklist page) and a
``VisitPreparation`` records which appointment it prepares, the site contact,
access requirements, tools, parts, documents to review and the vault entries
that authorise access.

Rules enforced here, on the server:

* the ticket comes from the caller's ticket scope (views use
  ``psa.views._scoped_ticket_qs``) and the caller may work its checklist
  (``workflows.can_work_ticket``: MSP staff with ``tickets_edit`` at the
  ticket's customer);
* the appointment belongs to that ticket, is onsite and not returned to the
  queue;
* only approved, active onsite templates can be applied, except that a
  template administrator may also apply a built-in example draft (to try it);
* every linked row (contact, document, vault entry, inventory item, asset) is
  looked up inside what that ticket and user may reach, never trusted;
* text fields refuse anything that looks like a credential (the 115.14
  redaction patterns): access is described in words and the vault entry is
  linked instead; vault entries are shown only to viewers the vault lets see
  them, and only as links;
* a preparation carries a ``version``; a save from an older copy is refused.
  Steps use their ``updated_at`` the same way (``step_token``), so a change
  queued offline on a phone cannot overwrite a newer one.
"""
from __future__ import annotations

from datetime import timezone as dt_timezone

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import workflows as wf
from .workflows import WorkflowRuleError

PHASE_ORDER = [
    ('pre', 'Before the visit', 'fa-clipboard-list'),
    ('onsite', 'On site', 'fa-building'),
    ('post', 'After the visit', 'fa-file-signature'),
    ('', 'Other steps', 'fa-list-check'),
]
MAX_PARTS = 50
MAX_LINKS = 50
TEXT_MAX = 5000


class StaleChange(WorkflowRuleError):
    """The record changed since the caller read it (a newer change won)."""


# --- permissions / lookups ---------------------------------------------------

def can_prepare(user, ticket) -> bool:
    return wf.can_work_ticket(user, ticket)


def onsite_templates(user):
    """Templates offered when preparing a visit: approved, active templates of
    category onsite; template administrators also see the built-in example
    drafts (marked as examples), so they can try them before approving."""
    from .models import ChecklistTemplate
    q = Q(status=ChecklistTemplate.STATUS_APPROVED, is_active=True)
    if wf.can_manage_templates(user):
        q |= Q(status=ChecklistTemplate.STATUS_DRAFT, is_example=True)
    return ChecklistTemplate.objects.filter(q, category='onsite').order_by('is_example', 'name', '-version')


def check_appointment(ticket, appointment):
    from psa.models import TicketAppointment
    if appointment is None or appointment.ticket_id != ticket.pk:
        raise WorkflowRuleError('That appointment is not on this ticket.')
    if appointment.mode != 'onsite':
        raise WorkflowRuleError('Only an onsite appointment can be prepared as a visit.')
    if appointment.status == TicketAppointment.STATUS_CANCELLED:
        raise WorkflowRuleError('That appointment was returned to the queue.')


def _audit(user, prep, description, *, request=None, action='update', extra=None):
    wf._audit(user, action, obj_type='service_intelligence.VisitPreparation', obj_id=prep.pk,
              obj_repr=f'{prep.ticket.ticket_number} visit', organization=prep.ticket.organization,
              description=f'{description} on {prep.ticket.ticket_number}', request=request, extra=extra)


# --- credentials never stored ---------------------------------------------------

def credential_problem(text) -> str:
    """A message when `text` looks like it holds a credential, else ''."""
    if not text:
        return ''
    from .ai_safety import redact
    counts: dict = {}
    redact(text, counts)
    if counts:
        return ('This looks like a password, key or token. Describe the access in words and link the '
                'vault entry instead.')
    return ''


def _clean_text(value, label):
    value = (value or '').strip()
    if len(value) > TEXT_MAX:
        raise WorkflowRuleError(f'{label} is too long (at most {TEXT_MAX} characters).')
    problem = credential_problem(value)
    if problem:
        raise WorkflowRuleError(f'{label}: {problem}')
    return value


# --- choices a preparation may link to -------------------------------------------

def contact_choices(ticket):
    from assets.models import Contact
    return Contact.objects.filter(organization_id=ticket.organization_id).order_by('last_name', 'first_name')


def document_choices(ticket):
    """Published documentation of the ticket's customer and the global KB."""
    from docs.models import Document
    return (Document.objects.published().exclude(content_type='file')
            .filter(Q(is_global=True) | Q(organization_id=ticket.organization_id))
            .order_by('-is_global', 'title'))


def vault_choices(user, ticket):
    """The customer's (non-personal) vault entries this user may see exist."""
    from vault.permissions import visible_passwords
    from vault.models import Password
    return (visible_passwords(user, Password.objects.filter(organization_id=ticket.organization_id,
                                                            is_personal=False))
            .only('pk', 'title', 'organization_id').order_by('title'))


def inventory_choices(user, ticket, request_org=None):
    """Inventory items of the ticket's customer or the organization the
    user is working in (inventory is MSP staff only)."""
    from inventory.access import is_inventory_staff
    from inventory.models import InventoryItem
    if not is_inventory_staff(user):
        return InventoryItem.objects.none()
    orgs = {ticket.organization_id}
    if request_org is not None:
        orgs.add(request_org.pk)
    return InventoryItem.objects.filter(organization_id__in=orgs).only('pk', 'name', 'sku').order_by('name')


def asset_choices(ticket):
    from assets.models import Asset
    return Asset.objects.filter(organization_id=ticket.organization_id).only('pk', 'name').order_by('name')


# --- prepare / update ---------------------------------------------------------------

@transaction.atomic
def prepare_visit(ticket, appointment, template, *, user, request=None):
    """Prepare `appointment` (an onsite appointment of `ticket`): apply the
    onsite `template` (None: the ticket's own steps are used as they are) and
    record the preparation. Returns (preparation, steps_added)."""
    from psa.models import TicketAppointment
    from .models import VisitPreparation
    if not can_prepare(user, ticket):
        raise WorkflowRuleError("You may not work on this ticket's checklist.")
    appointment = TicketAppointment.objects.select_for_update().get(pk=appointment.pk)
    check_appointment(ticket, appointment)
    existing = VisitPreparation.objects.filter(appointment=appointment).first()
    if existing is not None:
        return existing, []
    added = []
    if template is not None:
        if not onsite_templates(user).filter(pk=template.pk).exists():
            raise WorkflowRuleError('Pick an approved onsite template.')
        if not ticket.checklist_items.filter(source_template=template).exists():
            added = wf.apply_template(ticket, template, user=user, request=request, allow_example=True)
    prep = VisitPreparation.objects.create(
        ticket=ticket, appointment=appointment, template=template,
        template_version=template.version if template is not None else None,
        site_contact_id=ticket.contact_id if ticket.contact_id else None,
        prepared_by=user, updated_by=user,
    )
    _audit(user, prep, 'Prepared onsite visit', request=request, action='create',
           extra={'appointment': appointment.pk, 'template': template.pk if template else None,
                  'steps_added': len(added)})
    return prep, added


@transaction.atomic
def update_preparation(prep, *, user, expected_version, access_requirements='', tools='', notes='',
                       site_contact_id=None, document_ids=(), access_entry_ids=(), parts=(),
                       request_org=None, request=None):
    """Save the preparation's details. `parts`: [{'description', 'quantity',
    'inventory_item_id', 'replaces_asset_id'}]. Every id is checked against
    what the ticket and user may reach; a save from an older copy
    (`expected_version` != the stored version) is refused."""
    from .models import VisitPart, VisitPreparation
    prep = VisitPreparation.objects.select_for_update().select_related('ticket', 'ticket__organization') \
        .get(pk=prep.pk)
    ticket = prep.ticket
    if not can_prepare(user, ticket):
        raise WorkflowRuleError("You may not work on this ticket's checklist.")
    if expected_version is None or int(expected_version) != prep.version:
        raise StaleChange('Someone else changed this visit preparation after you opened it. '
                          'Your changes were not saved; reload to see the current version.')
    prep.access_requirements = _clean_text(access_requirements, 'Access requirements')
    prep.tools = _clean_text(tools, 'Tools and equipment')
    prep.notes = _clean_text(notes, 'Notes')

    if site_contact_id:
        contact = contact_choices(ticket).filter(pk=site_contact_id).first()
        if contact is None:
            raise WorkflowRuleError("That contact is not one of this customer's contacts.")
        prep.site_contact = contact
    else:
        prep.site_contact = None

    document_ids = {int(i) for i in document_ids if str(i).isdigit()}
    access_entry_ids = {int(i) for i in access_entry_ids if str(i).isdigit()}
    if len(document_ids) > MAX_LINKS or len(access_entry_ids) > MAX_LINKS:
        raise WorkflowRuleError(f'At most {MAX_LINKS} documents and {MAX_LINKS} vault entries.')
    docs = list(document_choices(ticket).filter(pk__in=document_ids))
    if len(docs) != len(document_ids):
        raise WorkflowRuleError('A document is not available for this ticket.')
    # Vault entries this user may see; links the user can't see stay as they were.
    visible = set(vault_choices(user, ticket).filter(pk__in=access_entry_ids).values_list('pk', flat=True))
    if visible != access_entry_ids:
        raise WorkflowRuleError('A vault entry is not available to you for this customer.')
    hidden_kept = set(prep.access_entries.exclude(
        pk__in=vault_choices(user, ticket).values('pk')).values_list('pk', flat=True))

    parts = list(parts)
    if len(parts) > MAX_PARTS:
        raise WorkflowRuleError(f'At most {MAX_PARTS} parts.')
    inv_ok = set(inventory_choices(user, ticket, request_org).filter(
        pk__in=[p.get('inventory_item_id') for p in parts if p.get('inventory_item_id')])
        .values_list('pk', flat=True))
    asset_ok = set(asset_choices(ticket).filter(
        pk__in=[p.get('replaces_asset_id') for p in parts if p.get('replaces_asset_id')])
        .values_list('pk', flat=True))
    rows = []
    for n, p in enumerate(parts):
        desc = (p.get('description') or '').strip()[:300]
        inv = p.get('inventory_item_id') or None
        asset = p.get('replaces_asset_id') or None
        if not desc and not inv:
            continue
        if inv and inv not in inv_ok:
            raise WorkflowRuleError('An inventory item is not available to you.')
        if asset and asset not in asset_ok:
            raise WorkflowRuleError("A replaced asset is not one of this customer's assets.")
        if credential_problem(desc):
            raise WorkflowRuleError(f'Part "{desc[:40]}": ' + credential_problem(desc))
        qty = p.get('quantity') or 1
        if not 1 <= int(qty) <= 10000:
            raise WorkflowRuleError('A part quantity must be between 1 and 10000.')
        rows.append(VisitPart(preparation=prep, description=desc, quantity=int(qty),
                              inventory_item_id=inv, replaces_asset_id=asset, sort_order=n))
    for row in rows:
        if not row.description and row.inventory_item_id:
            from inventory.models import InventoryItem
            row.description = InventoryItem.objects.only('name').get(pk=row.inventory_item_id).name[:300]

    prep.version += 1
    prep.updated_by = user
    prep.save()
    prep.documents.set(docs)
    prep.access_entries.set(access_entry_ids | hidden_kept)
    prep.parts.all().delete()
    VisitPart.objects.bulk_create(rows)
    _audit(user, prep, 'Updated onsite visit preparation', request=request,
           extra={'version': prep.version, 'parts': len(rows), 'documents': len(docs),
                  'vault_entries': len(access_entry_ids | hidden_kept)})
    return prep


# --- steps and concurrency ---------------------------------------------------------

def step_token(item) -> str:
    """The version a client saw: the step's last change (UTC, to the microsecond)."""
    if item.updated_at is None:
        return '0'
    return item.updated_at.astimezone(dt_timezone.utc).strftime('%Y%m%d%H%M%S%f')


def check_step_token(item, token):
    """Refuse a change made from an older copy of the step. An empty token
    (a plain form post without the field) is not checked."""
    if token in (None, ''):
        return
    if str(token) != step_token(item):
        raise StaleChange(
            f'"{item.label}" was changed by someone else after you loaded it '
            f'(it is now {item.get_status_display().lower()}). Your change was not applied; '
            f'check the step and try again.')


def grouped_steps(items):
    """[{'key', 'title', 'icon', 'items'}] in visit order, phases with steps
    only; inside a phase, steps keep the checklist's flow order."""
    ordered = wf.ordered_for_display(list(items))
    groups = []
    for key, title, icon in PHASE_ORDER:
        rows = [i for i in ordered if (i.phase or '') == key]
        if rows:
            groups.append({'key': key or 'other', 'title': title, 'icon': icon, 'items': rows})
    return groups


# --- presentation -------------------------------------------------------------------

def arrival(appointment):
    """The appointment start in the technician's own time zone (as the
    dispatch board reads working hours), with that zone's name."""
    from resourcing.shifts import user_tz
    tz = user_tz(appointment.technician) if appointment.technician_id else timezone.get_current_timezone()
    local = appointment.start.astimezone(tz)
    end = appointment.end.astimezone(tz)
    return {'start': local, 'end': end, 'tz': str(tz), 'tz_abbr': local.tzname() or str(tz)}


def documents_to_review(prep, ticket, items):
    """Linked documents, the ticket's related documentation and KB article,
    and the steps' KB articles — once each, only those available for the
    ticket's customer."""
    seen, out = set(), []
    candidates = list(prep.documents.all()) if prep is not None else []
    candidates += [ticket.related_documentation, ticket.related_kb_article]
    candidates += [i.kb_article for i in items if i.kb_article_id]
    for doc in candidates:
        if doc is None or doc.pk in seen:
            continue
        if doc.is_archived or not (doc.is_global or doc.organization_id == ticket.organization_id):
            continue
        seen.add(doc.pk)
        out.append(doc)
    return out


def visible_access_entries(prep, user):
    """The preparation's vault entries this viewer may see (titles and links
    only — never usernames, passwords or notes)."""
    if prep is None:
        return []
    return list(vault_choices(user, prep.ticket).filter(pk__in=prep.access_entries.values('pk')))


def site_address(location):
    if location is None:
        return ''
    parts = [location.street_address, getattr(location, 'street_address_2', '') or '',
             ' '.join(p for p in (location.city, location.state, location.postal_code) if p)]
    return ', '.join(p for p in parts if p)
