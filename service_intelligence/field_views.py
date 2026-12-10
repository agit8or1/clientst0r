"""Field Service Intelligence pages (115.9): prepare an onsite visit from a
dispatch appointment, edit the preparation, and the phone-first visit sheet
with step completion (also replayed later by the sheet's offline queue,
static/js/visit_sheet.js). No AI.

Every ticket is resolved through the PSA ticket scope
(psa.views._scoped_ticket_qs, 404 outside it) and every change needs
workflows.can_work_ticket; posted ids are looked up inside the ticket.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from core.decorators import require_write
from core.safe_redirect import redirect_to_current_path
from psa.feature_flags import require_psa_enabled

from . import field
from . import workflows as wf
from .workflows_views import _int, _ticket, perform_step_action


def _wants_json(request):
    return 'application/json' in (request.headers.get('Accept') or '')


def _ticket_for_work(request, ticket_number):
    ticket = _ticket(request, ticket_number)
    if not field.can_prepare(request.user, ticket):
        raise PermissionDenied("Your role does not include 'tickets_edit' for this customer.")
    return ticket


def _prep(ticket, pk):
    from .models import VisitPreparation
    return get_object_or_404(
        VisitPreparation.objects.select_related('appointment', 'appointment__technician',
                                                'appointment__technician__profile', 'appointment__site',
                                                'site_contact', 'template'),
        ticket=ticket, pk=pk)


def _sheet_url(prep, anchor=''):
    url = reverse('service_intelligence:visit_sheet', args=[prep.ticket.ticket_number, prep.pk])
    return url + (f'#{anchor}' if anchor else '')


# --- prepare ----------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def visit_prepare(request, ticket_number, appointment_pk):
    """Prepare an onsite appointment: pick the onsite checklist template."""
    from .models import VisitPreparation
    ticket = _ticket_for_work(request, ticket_number)
    appointment = get_object_or_404(ticket.appointments.select_related('technician', 'technician__profile',
                                                                       'site'), pk=appointment_pk)
    existing = VisitPreparation.objects.filter(appointment=appointment).first()
    if existing is not None:
        return redirect(_sheet_url(existing))
    try:
        field.check_appointment(ticket, appointment)
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    templates = list(field.onsite_templates(request.user))
    if request.method == 'POST':
        choice = request.POST.get('template') or ''
        template = None
        if choice != 'none':
            template = next((t for t in templates if t.pk == _int(choice)), None)
            if template is None:
                messages.error(request, 'Pick an approved onsite template, or prepare without one.')
                return redirect_to_current_path(request)
        try:
            prep, added = field.prepare_visit(ticket, appointment, template, user=request.user, request=request)
        except wf.WorkflowRuleError as exc:
            messages.error(request, str(exc))
            return redirect_to_current_path(request)
        prep.ticket = ticket
        if added:
            messages.success(request, f'Visit prepared: {len(added)} steps added from "{template.name}". '
                                      'Add access requirements, tools and parts below.')
        else:
            messages.success(request, 'Visit prepared. Add access requirements, tools and parts below.')
        return redirect('service_intelligence:visit_edit', ticket_number=ticket.ticket_number, pk=prep.pk)
    applied = set(ticket.checklist_items.exclude(source_template=None)
                  .values_list('source_template_id', flat=True))
    return render(request, 'service_intelligence/field/prepare.html', {
        'ticket': ticket, 'appointment': appointment, 'arrival': field.arrival(appointment),
        'templates': templates, 'applied': applied,
        'can_manage_templates': wf.can_manage_templates(request.user),
        'has_steps': ticket.checklist_items.exists(),
    })


# --- edit the preparation ----------------------------------------------------------

def _posted_parts(request):
    parts = []
    count = min(_int(request.POST.get('part_count')) or 0, field.MAX_PARTS + 5)
    for n in range(count):
        p = f'part-{n}-'
        if request.POST.get(p + 'remove'):
            continue
        qty = (request.POST.get(p + 'quantity') or '1').strip()
        if not qty.isdigit():
            raise wf.WorkflowRuleError('A part quantity must be a whole number.')
        parts.append({'description': request.POST.get(p + 'description') or '', 'quantity': int(qty),
                      'inventory_item_id': _int(request.POST.get(p + 'inventory_item')),
                      'replaces_asset_id': _int(request.POST.get(p + 'replaces_asset'))})
    return parts


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def visit_edit(request, ticket_number, pk):
    from core.middleware import get_request_organization
    ticket = _ticket_for_work(request, ticket_number)
    prep = _prep(ticket, pk)
    request_org = get_request_organization(request)
    form = None
    if request.method == 'POST':
        form = request.POST
        try:
            field.update_preparation(
                prep, user=request.user, request=request, request_org=request_org,
                expected_version=_int(request.POST.get('version')),
                access_requirements=request.POST.get('access_requirements'),
                tools=request.POST.get('tools'), notes=request.POST.get('notes'),
                site_contact_id=_int(request.POST.get('site_contact')),
                document_ids=request.POST.getlist('documents'),
                access_entry_ids=request.POST.getlist('access_entries'),
                parts=_posted_parts(request),
            )
            messages.success(request, 'Visit preparation saved.')
            return redirect(_sheet_url(prep))
        except wf.WorkflowRuleError as exc:
            messages.error(request, str(exc))
            if isinstance(exc, field.StaleChange):
                return redirect_to_current_path(request)
    parts = list(prep.parts.all())
    blank = [None] * 3
    selected_docs = set(prep.documents.values_list('pk', flat=True))
    selected_vault = set(prep.access_entries.values_list('pk', flat=True))
    if form is not None:
        selected_docs = {_int(x) for x in form.getlist('documents')}
        selected_vault = {_int(x) for x in form.getlist('access_entries')}
    return render(request, 'service_intelligence/field/edit.html', {
        'ticket': ticket, 'prep': prep, 'form': form,
        'part_rows': parts + blank, 'part_count': len(parts) + len(blank),
        'contacts': list(field.contact_choices(ticket)[:300]),
        'documents': list(field.document_choices(ticket).only('pk', 'title', 'is_global')[:300]),
        'vault_entries': list(field.vault_choices(request.user, ticket)[:300]),
        'inventory_items': list(field.inventory_choices(request.user, ticket, request_org)[:300]),
        'assets': list(field.asset_choices(ticket)[:300]),
        'selected_docs': selected_docs, 'selected_vault': selected_vault,
    })


# --- the visit sheet --------------------------------------------------------------

def _sheet_items(ticket):
    return list(ticket.checklist_items.select_related('depends_on', 'evidence_attachment', 'kb_article',
                                                      'asset', 'completed_by'))


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def visit_sheet(request, ticket_number, pk):
    """One page for the visit, phone first: where and when, who, access,
    tools, parts, documents, then the steps by phase."""
    from psa.views import ATTACHMENT_MAX_BYTES
    ticket = _ticket(request, ticket_number)
    prep = _prep(ticket, pk)
    items = _sheet_items(ticket)
    for i in items:
        i.token = field.step_token(i)
    appointment = prep.appointment
    location = (appointment.site if appointment is not None and appointment.site_id else None) or ticket.site
    contact = prep.site_contact or ticket.contact
    can_work = field.can_prepare(request.user, ticket)
    from customer360.sites import visit_summary  # 116.13: the location's site sheet
    site = visit_summary(request, ticket.organization, location)
    return render(request, 'service_intelligence/field/sheet.html', {
        'site': site,
        'ticket': ticket, 'prep': prep, 'appointment': appointment,
        'arrival': field.arrival(appointment) if appointment is not None else None,
        'location': location, 'address': field.site_address(location), 'contact': contact,
        'parts': list(prep.parts.select_related('inventory_item', 'replaces_asset')),
        'groups': field.grouped_steps(items), 'progress': wf.progress(items),
        'documents': field.documents_to_review(prep, ticket, items),
        'access_entries': field.visible_access_entries(prep, request.user),
        'hidden_access_entries': prep.access_entries.count() if can_work else 0,
        'can_work': can_work, 'is_closed': bool(ticket.status and ticket.status.is_terminal),
        'attachment_max_mb': ATTACHMENT_MAX_BYTES // (1024 * 1024),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def visit_step(request, ticket_number, pk, item_pk):
    """One change to one step from the visit sheet — online, or replayed from
    the sheet's offline queue. The same rules as the checklist page
    (perform_step_action), plus a stale check: `expected` is the step's
    version the phone saw (field.step_token); a step changed since is not
    touched and the user is told."""
    json_mode = _wants_json(request)
    try:
        ticket = _ticket_for_work(request, ticket_number)
    except PermissionDenied as exc:
        if json_mode:
            return JsonResponse({'ok': False, 'message': str(exc) or 'Not allowed.'}, status=403)
        raise
    prep = _prep(ticket, pk)
    item = get_object_or_404(ticket.checklist_items.select_related('ticket', 'depends_on'), pk=item_pk)
    status = 200
    try:
        field.check_step_token(item, request.POST.get('expected'))
        if ticket.status and ticket.status.is_terminal:
            raise wf.WorkflowRuleError('This ticket is closed.')
        changed = perform_step_action(request, ticket, item)
        item.refresh_from_db()
        ok, message = True, f'{item.label}: {item.get_status_display().lower()}.'
    except field.StaleChange as exc:
        item.refresh_from_db()
        changed, ok, message, status = [], False, str(exc), 409
    except wf.WorkflowRuleError as exc:
        item.refresh_from_db()
        changed, ok, message, status = [], False, f'{item.label}: {exc}', 400
    if not json_mode:
        (messages.success if ok else messages.error)(request, message)
        return redirect(_sheet_url(prep, f'step-{item.pk}'))
    items = list(ticket.checklist_items.all())
    by_id = {i.pk: i for i in items}
    touched = [item] + [by_id[c.pk] for c in changed if c.pk in by_id]
    return JsonResponse({
        'ok': ok, 'conflict': status == 409, 'message': message,
        'item': {'id': item.pk, 'status': item.status, 'status_label': item.get_status_display(),
                 'token': field.step_token(item), 'evidence_note': item.evidence_note,
                 'customer_acknowledged': item.customer_acknowledged},
        'tokens': {str(i.pk): field.step_token(i) for i in touched},
        'statuses': {str(i.pk): [i.status, i.get_status_display()] for i in touched},
        'progress': wf.progress(items),
    }, status=status)
