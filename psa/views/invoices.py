"""Invoices, payments, billing review, accounting handoff, client account, charges and aging."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from core.tenancy import is_cross_tenant_user
from django.db import models
from django.core.exceptions import PermissionDenied
from ..visibility import is_msp_staff
from django.contrib import messages
from audit.models import AuditLog
from core.decorators import require_form_write, require_write, require_admin
from django.views.decorators.http import require_http_methods
from django.utils import timezone
from ..models import Ticket, TicketTimeEntry, TicketExpense
from django.http import Http404, JsonResponse
from django.urls import reverse
from ._common import (
    _client_ip, _customer_orgs, _for_customer, _is_msp_staff, _member_org_ids, _new_targets, _require_org_perm,
    _require_perm_at, _staff_reach, logger,
)


# ---------------------------------------------------------------------------
# Phase 8 — Invoices + Payments + Accounting integration handoff
# ---------------------------------------------------------------------------


INVOICE_PAGE_SIZE = 50


def _invoice_scope(request, qs):
    """The invoices of `qs` this user may list: the selected customer (or
    Global View with every-customer reach), billing_view_invoices for the
    billed (or booking) customer, and a customer user's own customers."""
    org = get_request_organization(request)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(request.user, 'billing_view_invoices')
    if allowed is not None:
        qs = qs.filter(models.Q(client_org_id__in=allowed) | models.Q(organization_id__in=allowed))
    return _invoices_for_customer(request, qs)


IMPORTED_LIST_SIZE = 50


def _imported_history(request, client, q):
    """Roadmap 95.8: imported invoice history for the list's separate
    section, under the same scope and customer / search filters."""
    from ..models import Invoice
    qs = _invoice_scope(request, Invoice.history.select_related('client_org'))
    if client:
        qs = qs.filter(client_org_id=int(client))
    if q:
        qs = qs.filter(models.Q(import_source_number__icontains=q) | models.Q(title__icontains=q))
    return _history_page(qs)


def _history_page(qs):
    """{rows, count}: one query unless there are more than a page."""
    qs = qs.order_by('-invoice_date', '-pk')
    rows = list(qs[:IMPORTED_LIST_SIZE + 1])
    count = len(rows) if len(rows) <= IMPORTED_LIST_SIZE else qs.count()
    return {'rows': rows[:IMPORTED_LIST_SIZE], 'count': count}


@login_required
@require_psa_enabled
def invoice_list(request):
    from ..models import Invoice
    qs = _invoice_scope(request, Invoice.objects.select_related('client_org', 'created_by'))
    status = request.GET.get('status')
    if status in {'draft', 'sent', 'partial', 'paid', 'overdue', 'void'}:
        qs = qs.filter(status=status)
    # Billed-customer filter and search (saved views:
    # core.workspace SAVED_VIEW_LISTS['invoices']). Choices come from the
    # already-scoped list, so a filter can only hide rows.
    client_ids = set(qs.values_list('client_org_id', flat=True).distinct()) - {None}
    client = request.GET.get('client') or ''
    if client.isdigit() and int(client) in client_ids:
        qs = qs.filter(client_org_id=int(client))
    else:
        client = ''
    q = (request.GET.get('q') or '').strip()[:100]
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(invoice_number__icontains=q) | Q(title__icontains=q))
    clients = []
    if len(client_ids) > 1:
        from core.models import Organization
        clients = list(Organization.objects.filter(pk__in=client_ids).order_by('name').values('pk', 'name'))
    # Paginated (153.13, OPT-010): the list stopped at the newest 200, so
    # older invoices could not be reached from it at all.
    page_obj = Paginator(qs.order_by('-invoice_date', '-created_at', '-pk'), INVOICE_PAGE_SIZE).get_page(
        request.GET.get('page'))
    keep = {k: v for k, v in (('status', status if status in {'draft', 'sent', 'partial', 'paid', 'overdue', 'void'}
                                         else ''), ('client', client), ('q', q)) if v}
    return render(request, 'psa/invoice_list.html', {
        'invoices': page_obj.object_list,
        'page_obj': page_obj,
        'page_query': urlencode(keep) + '&' if keep else '',
        'status_filter': status or '',
        'client_filter': client,
        'clients': clients,
        'q': q,
        'has_filters': bool(status or client or q),
        # Read-only history from a migration, never counted in the totals above.
        'imported': None if status else _imported_history(request, client, q),
    })


def _invoices_for_customer(request, qs):
    """Customer users reach only invoices billed to their own customers,
    whatever customer (or Global View) the session is on. MSP staff
    are bounded by their reach (117.1)."""
    if _is_msp_staff(request):
        reach = _staff_reach(request)
        if reach is None:
            return qs
        from django.db.models import Q
        return qs.filter(Q(client_org_id__in=reach) | Q(organization_id__in=reach))
    return qs.filter(client_org_id__in=_member_org_ids(request))


def _require_invoice_view(request, invoice):
    """403 unless the user holds `billing_view_invoices` for the customer
    billed (or the customer the invoice is booked under). Superusers, and
    MSP staff without a global role, keep the access they always had
    (accounts.permission_utils.orgs_with_perm)."""
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, 'billing_view_invoices')
            or has_perm_for_org(request.user, invoice.organization_id, 'billing_view_invoices')):
        raise PermissionDenied("You don't have the 'billing_view_invoices' permission for this customer.")


def _require_invoice_flag(request, invoice, flag):
    """403 unless the user holds `flag` for the customer billed (or the
    customer the invoice is booked under); `_require_invoice_view`'s rule
    for the other billing flags."""
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, flag)
            or has_perm_for_org(request.user, invoice.organization_id, flag)):
        raise PermissionDenied(f"You don't have the '{flag}' permission for this customer.")


@login_required
@require_psa_enabled
def invoice_detail(request, pk):
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.select_related('client_org', 'source_quote', 'source_ticket', 'source_contract')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = _invoices_for_customer(request, qs).filter(pk=pk).first()
    if item is None:
        return _imported_invoice_detail(request, pk)
    _require_invoice_view(request, item)
    from .. import doc_views
    from ..billing import integrity, presentation
    from ..visibility import is_msp_staff
    staff = is_msp_staff(request.user) or request.user.is_superuser
    return render(request, 'psa/invoice_detail.html', {
        'item': item,
        'line_items': item.line_items.all(),
        'present': presentation.build(item, detail=True),
        'brand': presentation.branding(item),
        'payments': item.payments.all(),
        'doc_progress': doc_views.progress(item, 'invoice') if is_msp_staff(request.user) else None,
        # Phase 102.10-102.16: line provenance, changes since the last
        # invoice, review flags and approval history (MSP staff only).
        'integrity': integrity.invoice_panel(item) if staff else None,
    })


def _queue_accounting_change(request, invoice):
    """Phase 71.4: a pushed invoice that changed (edited while draft, or
    voided) is queued for the accounting system. Best effort: queuing never
    blocks the save; the sync queue page shows what is waiting."""
    if not invoice.accounting_external_id:
        return
    try:
        from integrations.services.accounting_queue import on_invoice_changed
        job = on_invoice_changed(invoice, user=request.user)
    except Exception:
        logger.exception('could not queue accounting change for invoice %s', invoice.pk)
        return
    if job is not None:
        messages.info(request, f'{job.get_kind_display()} of {invoice.invoice_number} queued for the '
                               f'accounting system.')


# Statuses in which an invoice has left draft: its amounts are fixed and
# change only through a credit memo or a payment.
_INVOICE_LOCKED_STATUSES = ('sent', 'partial', 'paid', 'overdue', 'void')


def _parse_decimal(raw, default):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(raw).strip()) if str(raw or '').strip() else Decimal(default)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _parse_line_decimal(raw, current, malformed, label):
    """A line's quantity or price: blank → `current`, malformed → `current`
    (noted in `malformed`), otherwise the posted value."""
    from decimal import Decimal, InvalidOperation
    text = str(raw or '').strip()
    if not text:
        return current
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        value = None
    if value is None or not value.is_finite():
        if malformed is not None:
            malformed.append(label)
        return current
    return value


def _sync_invoice_lines(invoice, descs, qtys, prices, ids, malformed=None, item_refs=None, actor=None):
    """Apply the invoice form's line rows to `invoice` by line id.

    A row carrying the id of one of this invoice's lines updates that line in
    place (source, source_id, is_taxable and gl_account_code untouched). A row
    with no id — or an id that is not this invoice's — becomes a new manual
    line. Lines whose id no row carries, or whose row was blanked, are
    deleted. A quantity or price that is blank or not a number keeps the
    line's saved value (1 and 0 for a new line).
    """
    from decimal import Decimal
    from ..models import InvoiceLineItem
    from pricing import catalog as _catalog
    existing = {li.pk: li for li in invoice.line_items.all()}
    kept = set()
    n = len(descs)
    qtys = list(qtys) + [''] * (n - len(qtys))
    prices = list(prices) + [''] * (n - len(prices))
    ids = list(ids) + [''] * (n - len(ids))
    # 68.3: the item picker posts li_item per row. Not posted: links untouched.
    refs_posted = bool(item_refs)
    refs = list(item_refs or []) + [''] * (n - len(item_refs or []))

    def _link(line, ref):
        """Set / change / clear the line's price book item; an unchanged
        link keeps its snapshot (nothing re-prices a line)."""
        if not refs_posted:
            return
        ref = (ref or '').strip()
        if not ref:
            if line.price_book_item_id:
                _catalog.clear_link(line)
            return
        if line.price_book_item_id and str(line.price_book_item_id) == ref:
            return
        pbi = _catalog.item_for_client(ref, invoice.client_org)
        if pbi is None:
            if malformed is not None:
                malformed.append('price book item')
            return
        _catalog.link_line(line, pbi, invoice.client_org)

    for i, (d, q, p, raw_id, ref) in enumerate(zip(descs, qtys, prices, ids, refs)):
        d = (d or '').strip()
        if not d:
            continue
        try:
            line_id = int(raw_id)
        except (TypeError, ValueError):
            line_id = None
        line = existing.get(line_id)
        qty = _parse_line_decimal(q, line.quantity if line is not None else Decimal('1'),
                                  malformed, 'line quantity')
        price = _parse_line_decimal(p, line.unit_price if line is not None else Decimal('0'),
                                    malformed, 'line unit price')
        if line is not None and line_id not in kept:
            if actor is not None and (line.quantity != qty or line.unit_price != price):
                # Phase 102.10: a hand change to a line's quantity or price
                # stays visible on the line's provenance.
                from ..billing.integrity import record_line_edit
                record_line_edit(line, actor, line.quantity, line.unit_price, qty, price)
            line.sort_order = i
            line.description = d[:300]
            line.quantity = qty
            line.unit_price = price
            _link(line, ref)
            line.save(update_fields=['sort_order', 'description',
                                     'quantity', 'unit_price', 'price_book_item', 'unit_cost',
                                     'list_price_snapshot', 'price_source', 'price_resolved_at',
                                     'provenance'])
            kept.add(line_id)
        else:
            new_line = InvoiceLineItem(
                invoice=invoice, sort_order=i, description=d[:300],
                quantity=qty, unit_price=price, source='manual')
            if actor is not None:
                from ..billing.integrity import manual_snapshot
                new_line.provenance = manual_snapshot(actor)
            _link(new_line, ref)
            new_line.save()
    stale = [pk for pk in existing if pk not in kept]
    if stale:
        InvoiceLineItem.objects.filter(invoice=invoice, pk__in=stale).delete()


def _invoice_form_locked_post(request, item, render_form):
    """POST to the invoice form for an invoice no longer in draft.

    Accepts a status change and internal notes; refuses everything else
    (client, title, dates, currency, tax, line items) so a sent or paid
    invoice cannot be rewritten after the customer has it. Fields the form
    renders read-only are simply not posted; a field that *is* posted with a
    different value is an attempted change and the whole save is refused.
    Every accepted change is audit-logged with before and after values.
    """
    from decimal import Decimal
    post = request.POST
    attempted = []

    def _differs(name, current):
        if name not in post:
            return False
        return (post.get(name) or '').strip() != (current or '').strip()

    checks = [
        ('client_org_id', str(item.organization_id)),
        ('client_org', str(item.client_org_id)),
        ('title', item.title),
        ('description', item.description),
        ('invoice_date', item.invoice_date.isoformat() if item.invoice_date else ''),
        ('due_date', item.due_date.isoformat() if item.due_date else ''),
        ('currency', item.currency),
    ]
    attempted += [name for name, cur in checks if _differs(name, cur)]
    if 'tax_rate' in post and _parse_decimal(post.get('tax_rate'), '0') != Decimal(str(item.tax_rate or 0)):
        attempted.append('tax_rate')
    if 'li_description' in post:
        posted = [
            ((d or '').strip()[:300], _parse_decimal(q, '1'), _parse_decimal(p, '0'))
            for d, q, p in zip(post.getlist('li_description'),
                               post.getlist('li_quantity'),
                               post.getlist('li_unit_price'))
            if (d or '').strip()
        ]
        current = [(li.description, Decimal(str(li.quantity)), Decimal(str(li.unit_price)))
                   for li in item.line_items.all()]
        if posted != current:
            attempted.append('line items')

    if attempted:
        messages.error(
            request,
            f'{item.invoice_number} is {item.get_status_display().lower()}; '
            f'{", ".join(attempted)} can no longer be changed. Issue a credit '
            f'memo or record a payment instead.')
        return render_form()

    new_status = post.get('status') or item.status
    if new_status not in dict(item.STATUS_CHOICES):
        new_status = item.status
    if new_status != item.status:
        if new_status == 'draft':
            messages.error(request, f'{item.invoice_number} has left draft and cannot be moved back to it.')
            return render_form()
        if item.status == 'void':
            messages.error(request, f'{item.invoice_number} is void; its status cannot be changed.')
            return render_form()

    new_notes = (post.get('notes') or '').strip() if 'notes' in post else item.notes
    changes = []
    if new_status != item.status:
        changes.append(f'status {item.status} → {new_status}')
    if new_notes != (item.notes or ''):
        changes.append(f'notes {item.notes!r} → {new_notes!r}')
    if changes:
        before = {'status': item.status, 'notes': item.notes}
        status_changed = item.status != new_status
        item.status = new_status
        item.notes = new_notes
        item.save(update_fields=['status', 'notes', 'updated_at'])
        if status_changed and new_status == 'void':
            _queue_accounting_change(request, item)
        AuditLog.log(
            user=request.user, action='update',
            organization=item.organization,
            object_type='psa.Invoice', object_id=item.pk,
            object_repr=item.invoice_number,
            description=f'Updated invoice {item.invoice_number}: ' + '; '.join(changes),
            ip_address=_client_ip(request), path=request.path,
            extra_data={'before': before,
                        'after': {'status': item.status, 'notes': item.notes}},
        )
    messages.success(request, f'Saved {item.invoice_number}.')
    return redirect('psa:invoice_detail', pk=item.pk)


@login_required
@require_form_write('billing_send_invoices')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def invoice_form(request, pk=None):
    from ..models import Invoice
    from core.models import Organization, SystemSetting
    from ..billing.presentation import LAYOUTS
    # Creating or editing an invoice needs `billing_send_invoices` (there is
    # no separate invoice-edit flag) for its customer; customer users reach
    # only their own customers' invoices.
    from accounts.permission_utils import orgs_with_perm
    may_bill = orgs_with_perm(request.user, 'billing_send_invoices')
    if pk:
        item = get_object_or_404(
            _invoices_for_customer(request, _for_customer(request, Invoice.objects.all())), pk=pk)
        _require_invoice_flag(request, item, 'billing_send_invoices')
        org = item.organization
    else:
        if may_bill is not None and not may_bill:
            raise PermissionDenied("You don't have the 'billing_send_invoices' permission.")
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')
    if may_bill is not None:
        client_orgs = client_orgs.filter(pk__in=may_bill)

    # An invoice that has gone to the customer (or been voided) is a record,
    # not a draft: its amounts and details change only through a credit memo
    # or a payment. The form still accepts a status change (marking it paid
    # by hand, voiding it) and internal notes, each audit-logged.
    locked = item is not None and item.status in _INVOICE_LOCKED_STATUSES

    def _render(selected_org_id=None):
        settings = SystemSetting.get_settings()
        default_tax_rate = settings.psa_default_tax_rate if not item else item.tax_rate
        default_currency = settings.psa_default_currency if not item else item.currency
        return render(request, 'psa/invoice_form.html', {
            'item': item,
            'locked': locked,
            'client_orgs': client_orgs,
            'status_choices': Invoice.STATUS_CHOICES,
            'line_items': item.line_items.select_related('price_book_item') if item else [],
            'default_tax_rate': default_tax_rate,
            'default_currency': default_currency,
            'presentation_choices': LAYOUTS,
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST' and locked:
        return _invoice_form_locked_post(request, item, _render)

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this invoice.')
            return _render()

        # On an edit, a POST that does not carry the title or client keeps
        # the saved ones; posting either blank is still refused.
        title = (request.POST.get('title', item.title if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not title or not client_org_id:
            messages.error(request, 'Title and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)
        # Both the customer billed and the one it is booked under: a right to
        # bill one customer never addresses an invoice to another.
        _require_perm_at(request, 'billing_send_invoices', *_new_targets(item, item_org, client_org))

        if item is None:
            item = Invoice(organization=item_org, client_org=client_org, title=title,
                           invoice_date=timezone.localdate(), created_by=request.user)
        else:
            item.organization = item_org
            item.client_org = client_org
            item.title = title
        # A field the POST does not carry keeps the saved value; a malformed
        # one keeps it too and is reported. Only a field posted blank clears
        # (see psa/form_fields.py).
        from decimal import Decimal
        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        item.description = f.text('description', item.description or '')
        # Only drafts reach this path (see `locked` above). The invoice is
        # saved as a draft first and moved to the requested status only after
        # its totals — and so the approval gate — have been re-evaluated.
        requested_status = f.choice('status', 'draft', dict(Invoice.STATUS_CHOICES))
        item.status = 'draft'
        item.invoice_date = f.date('invoice_date', item.invoice_date, blank=item.invoice_date)
        item.due_date = f.date('due_date', item.due_date, blank=None)
        if pk:
            default_currency = item.currency or 'USD'
            default_tax = item.tax_rate
        else:
            _settings = SystemSetting.get_settings()
            default_currency = getattr(_settings, 'psa_default_currency', None) or 'USD'
            from tax.document_hooks import default_tax_rate
            default_tax = default_tax_rate(item_org)
        item.currency = (f.text('currency', default_currency) or default_currency)[:8]
        item.tax_rate = f.decimal('tax_rate', default_tax, minimum=Decimal('0'), maximum=Decimal('1'))
        item.notes = f.text('notes', item.notes or '')
        from ..billing.presentation import LAYOUT_KEYS
        item.presentation = f.choice('presentation', item.presentation or '', ('',) + LAYOUT_KEYS)
        total_before = item.total if pk else None
        item.save()

        # Sync line items by id. Lines the form carries back keep their
        # source/source_id (time entry, expense, contract period...), so an
        # edit does not make billed work look unbilled; new rows are manual;
        # rows removed from the form are deleted.
        #
        # No `li_description` at all means the line editor was not submitted:
        # the lines stay as they are. The editor always posts at least one row
        # (removing the last one blanks it), so clearing every line is a
        # single blank row. Columns of different lengths cannot be matched
        # row by row, so such a submission leaves the lines untouched too.
        descs = request.POST.getlist('li_description')
        if descs:
            qtys = request.POST.getlist('li_quantity')
            prices = request.POST.getlist('li_unit_price')
            ids = request.POST.getlist('li_id')
            item_refs = request.POST.getlist('li_item')
            if (len(qtys) != len(descs) or len(prices) != len(descs) or (ids and len(ids) != len(descs))
                    or (item_refs and len(item_refs) != len(descs))):
                f.malformed.append('line items')
            else:
                _sync_invoice_lines(item, descs, qtys, prices, ids, actor=request.user, malformed=f.malformed,
                                    item_refs=item_refs)
        item.recompute_totals()
        from tax.document_hooks import on_document_saved
        on_document_saved(item, request)

        # An approval covers the amount that was approved. If the total moves
        # afterwards, the invoice goes back on hold.
        if (pk and item.approved_at and total_before is not None
                and item.total != total_before):
            item.requires_approval = True
            item.approval_reason = (
                f'Edited after approval (total {total_before} → {item.total})')[:200]
            item.approved_at = None
            item.approved_by = None
            item.save(update_fields=['requires_approval', 'approval_reason',
                                     'approved_at', 'approved_by', 'updated_at'])

        status_note = ''
        if requested_status != 'draft':
            # Voiding never needs approval; anything that bills does.
            from tax.document_hooks import gate_send
            if item.requires_approval and requested_status != 'void':
                messages.error(
                    request,
                    f'{item.invoice_number} requires approval before it can be '
                    f'marked {requested_status} '
                    f'({item.approval_reason or "no reason given"}); saved as draft.')
                status_note = f'; status change to {requested_status} refused (approval pending)'
            elif requested_status != 'void' and not gate_send(item, request):
                # Tax could not be determined (tax.services.finalize_document):
                # never billed at a silent zero.
                status_note = f'; status change to {requested_status} refused (tax not determined)'
            else:
                item.status = requested_status
                fields = ['status', 'updated_at']
                if requested_status == 'sent' and not item.sent_at:
                    item.sent_at = timezone.now()
                    fields.append('sent_at')
                item.save(update_fields=fields)
                status_note = f'; status draft → {requested_status}'
        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Invoice', object_id=item.pk,
            object_repr=item.invoice_number,
            description=f'{"Updated" if pk else "Created"} invoice {item.invoice_number}{status_note}',
            ip_address=_client_ip(request), path=request.path,
        )
        f.warn(request, f'Saved {item.invoice_number}')
        messages.success(request, f'Saved {item.invoice_number}.')
        if pk:
            _queue_accounting_change(request, item)
        return redirect('psa:invoice_detail', pk=item.pk)

    return _render()


def _ticket_billing_notes(request, info):
    """Tell the person invoicing what was left off and why (Phase 101.4)."""
    if info.get('awaiting_approval'):
        n = len(info['awaiting_approval'])
        messages.warning(request, f'{n} time entr{"y is" if n == 1 else "ies are"} under prepaid hours and '
                                  f'not approved yet; approve the timesheet to invoice '
                                  f'{"it" if n == 1 else "them"}.')
    if info.get('needs_choice'):
        n = len(info['needs_choice'])
        messages.warning(request, f'{n} time entr{"y needs" if n == 1 else "ies need"} an agreement choice '
                                  f'(several agreements cover the date) before invoicing.')
    if info.get('no_rate'):
        n = len(info['no_rate'])
        messages.warning(request, f'{n} time entr{"y has" if n == 1 else "ies have"} no labor rate (no rate '
                                  f'card line and no agreement rate) and {"was" if n == 1 else "were"} left off; '
                                  f'add a rate card line to bill {"it" if n == 1 else "them"}.')
    if info.get('needs_classification'):
        n = len(info['needs_classification'])
        messages.warning(request, f'{n} time entr{"y needs" if n == 1 else "ies need"} classification '
                                  f'(awaiting classification, or "covered" with no agreement) and '
                                  f'{"was" if n == 1 else "were"} left off.')
    if info.get('unused_stock'):
        n = len(info['unused_stock'])
        messages.warning(request, f'{n} reserved stock item{"" if n == 1 else "s"} not marked used '
                                  f'{"was" if n == 1 else "were"} left off; mark {"it" if n == 1 else "them"} '
                                  f'used to bill.')
    if info.get('before_cutoff'):
        n = len(info['before_cutoff'])
        messages.info(request, f'{n} time entr{"y" if n == 1 else "ies"} worked before the billing upgrade '
                               f'{"was" if n == 1 else "were"} invoiced the old way (no agreement: no charge). '
                               f'Tick "include earlier unbilled time" to price them from the rate cards.')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_from_ticket(request, ticket_number):
    """Generate a draft invoice from a ticket's billable time + expenses.

    Bills only work not already on a live invoice, and under a contract with
    an hours allowance bills only the overage — see
    `Ticket.uninvoiced_billing_lines` for the rules.
    """
    org = get_request_organization(request)
    qs = Ticket.objects.select_related('organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    # Same flag as creating an invoice by hand (invoice_form); this path
    # checked none, so any write role could raise invoices.
    _require_org_perm(request, ticket.organization_id, 'billing_send_invoices')
    if org is not None and org.pk != ticket.organization_id:
        _require_org_perm(request, org, 'billing_send_invoices')

    # Phase 102.1: one transaction under the customer's billing lock (and the
    # ticket row), re-reading what is unbilled after taking it; a concurrent
    # writer that billed a line first rolls this one back.
    from ..billing.billed import DoubleBilling, draft_ticket_invoice
    include_earlier = request.POST.get('include_before_cutoff') in ('1', 'on', 'true')
    try:
        invoice, info, contract = draft_ticket_invoice(
            ticket, actor=request.user, msp_org=org, include_before_cutoff=include_earlier)
    except DoubleBilling:
        messages.error(request, f'{ticket.ticket_number} was being invoiced at the same time; nothing was added. '
                                'Check its invoices.')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    _ticket_billing_notes(request, info)
    if invoice is None:
        messages.info(
            request,
            f'Nothing to invoice on {ticket.ticket_number}: all billable '
            f'time and expenses are already on an invoice or waiting (see above).')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    if info['covered_minutes']:
        messages.info(
            request,
            f'{info["covered_minutes"] / 60:.2f}h covered'
            + (f' by {contract.name}' if contract else '') + ' (shown at no charge); '
            f'{info["overage_minutes"] / 60:.2f}h billed as overage.')
    messages.success(request, f'Draft invoice {invoice.invoice_number} created from {ticket.ticket_number}. '
                              f'Review it before sending.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def payment_add(request, pk):
    """Record a payment. Needs `billing_record_payments` for the invoice's
    customer; customer users reach only their own customers' invoices."""
    from ..models import Invoice, Payment
    org = get_request_organization(request)
    qs = _invoices_for_customer(request, _for_customer(request, Invoice.objects.all()))
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(qs, pk=pk)
    _require_invoice_flag(request, invoice, 'billing_record_payments')
    from core.money import parse_amount
    amount = parse_amount(request.POST.get('amount')) or 0  # FIN-06: Decimal, never float
    if amount <= 0:
        messages.error(request, 'Amount must be positive.')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    Payment.objects.create(
        invoice=invoice, amount=amount,
        paid_on=request.POST.get('paid_on') or timezone.localdate(),
        method=request.POST.get('method') or 'ach',
        reference=(request.POST.get('reference') or '')[:120],
        notes=(request.POST.get('notes') or '').strip(),
        created_by=request.user,
    )
    messages.success(request, f'Payment of {amount:.2f} recorded.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_approve(request, pk):
    """
    Phase 36 v2 (v3.17.228): clear the pre-invoice approval gate. Sets
    `approved_by` + `approved_at`, clears `requires_approval`. Logs the
    action to AuditLog. Restricted to admin/owner roles.
    """
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    # SR-04: only MSP staff clear the approval gate, never a customer user
    # (even a customer administrator holding the billing flag for their own
    # organization), and not the person who created the invoice while
    # another staff member could approve it instead.
    if not is_msp_staff(request.user):
        raise PermissionDenied('Only MSP staff can approve invoices.')
    _require_invoice_flag(request, item, 'billing_send_invoices')
    _require_invoice_flag(request, item, 'billing_approve_invoices')  # 64.8
    if not item.requires_approval:
        messages.info(request, f'Invoice {item.invoice_number} does not require approval.')
        return redirect('psa:invoice_detail', pk=item.pk)
    self_approval = bool(item.created_by_id and item.created_by_id == request.user.pk)
    if self_approval:
        from django.contrib.auth import get_user_model
        from ..visibility import msp_staff_q
        others = (get_user_model().objects.filter(msp_staff_q(), is_active=True)
                  .exclude(pk=request.user.pk).exists())
        if others:
            AuditLog.log(
                user=request.user, action='update',
                organization=org or item.organization,
                object_type='psa.Invoice', object_id=item.pk,
                object_repr=item.invoice_number,
                description=f'Refused: {request.user} tried to approve invoice {item.invoice_number} they created',
                ip_address=_client_ip(request), path=request.path,
            )
            raise PermissionDenied('You created this invoice, so another staff member has to approve it.')
    item.approve(user=request.user)
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Invoice', object_id=item.pk,
        object_repr=item.invoice_number,
        description=(f'Approved invoice {item.invoice_number} (was: {item.approval_reason or "manual hold"})'
                     + (' — approved by its creator, the only active staff member' if self_approval else '')),
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Approved invoice {item.invoice_number}.')
    return redirect('psa:invoice_detail', pk=item.pk)


def _tc_queue(user):
    from ..billing.ticket_charges import billing_queue
    return billing_queue(user)


# 153.151: customers and tickets per page of the billing review.
READY_PER_PAGE = 25
TICKETS_PER_PAGE = 50


def _customer_filter(request):
    raw = request.GET.get('customer') or ''
    return int(raw) if raw.isdigit() else None


def _ready_for_billing(request, customer):
    """Ready for Billing, one page of customers at a time; with a customer
    chosen, that customer in full. The totals are those of the customers
    shown: with more than one page the page asks billing_queue_totals for the
    totals of all of them."""
    from ..billing import queue as bq
    page = Paginator(bq.waiting_customers(request.user, customer), READY_PER_PAGE).get_page(request.GET.get('page'))
    groups = bq.queue_page(request.user, page.object_list)
    tickets = Paginator(_tc_queue(request.user), TICKETS_PER_PAGE).get_page(request.GET.get('tickets'))
    return {
        # Phase 101.7: tickets sent to billing / flagged on close (per-customer billing_view_invoices).
        'ticket_queue': tickets,
        # Phase 102.3: the lines of those tickets, account charges and milestones
        # per customer, with approve / hold / exclude / adjust.
        'ready_queue': groups, 'ready_page': page, 'ready_summary': bq.summary(groups), 'customer_filter': customer,
    }


def _billing_review_contracts(request):
    from ..models import Contract
    org = get_request_organization(request)
    qs = Contract.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not request.user.is_superuser:
        qs = qs.none()
    return qs


@login_required
@require_admin
@require_psa_enabled
def billing_review(request):
    """Phase 36: per-cycle agreement billing review — included hours
    consumed, overage and the draft invoice for every agreement, with
    approve / hold feeding the pre-invoice approval gate."""
    from dateutil.relativedelta import relativedelta
    from .. import billing_review as br
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        raise Http404
    _require_org_perm(request, get_request_organization(request), 'billing_view_invoices')
    start, end = br.parse_cycle(request.GET.get('period'))
    rows = br.build_rows(br.contracts_for_cycle(_billing_review_contracts(request), start, end), start, end)
    state = request.GET.get('state') or ''
    shown = [r for r in rows if not state or r.state == state
             or (state == 'overage' and r.overage_minutes)
             or (state == 'none' and r.invoice is None)]
    return render(request, 'psa/billing_review.html', {
        'rows': shown, 'summary': br.summary(rows), 'cycle_start': start,
        'cycle_end': end - relativedelta(days=1), 'period': f'{start:%Y-%m}',
        'prev_period': f'{start - relativedelta(months=1):%Y-%m}',
        'next_period': f'{end:%Y-%m}', 'state': state,
        **_ready_for_billing(request, _customer_filter(request)),
        'page_base': urlencode([(k, v) for k, v in (('period', f'{start:%Y-%m}'), ('state', state),
                                                    ('customer', _customer_filter(request))) if v]) + '&',
    })


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['GET'])
def billing_queue_totals(request):
    """Totals of the whole Ready for Billing queue as JSON (153.151). Apart
    from the page because every waiting line is priced for it. Same access as
    the page; only customers the user may bill are counted."""
    from ..billing import queue as bq
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        raise Http404
    _require_org_perm(request, get_request_organization(request), 'billing_view_invoices')
    totals = bq.summary(bq.iter_queue(request.user))
    response = JsonResponse({key: value if isinstance(value, int) else str(value) for key, value in totals.items()})
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def billing_review_decide(request, pk):
    """Approve or hold one agreement's draft invoice from the billing review."""
    from .. import billing_review as br
    from ..models import Invoice
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        raise Http404
    period = (request.POST.get('period') or '')[:7]
    back = redirect(reverse('psa:billing_review') + (f'?period={period}' if period else ''))
    contract_ids = _billing_review_contracts(request).values_list('pk', flat=True)
    invoice = get_object_or_404(Invoice.objects.filter(source_contract_id__in=contract_ids,
                                                       is_credit_memo=False), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')
    decision = request.POST.get('decision') or ''
    note = (request.POST.get('note') or '').strip()[:150]
    if invoice.status != 'draft':
        messages.error(request, f'{invoice.invoice_number} is already {invoice.get_status_display().lower()}; '
                                'only draft invoices are reviewed here.')
        return back
    if decision == 'approve':
        _require_invoice_flag(request, invoice, 'billing_approve_invoices')  # 64.8
        was = invoice.approval_reason if invoice.requires_approval else ''
        br.approve(invoice, user=request.user)
        description = (f'Approved invoice {invoice.invoice_number} at billing review'
                       + (f' (was: {was})' if was else '') + (f' — {note}' if note else ''))
        messages.success(request, f'Approved {invoice.invoice_number}.')
    elif decision == 'hold':
        reason = br.hold(invoice, user=request.user, note=note)
        description = f'Held invoice {invoice.invoice_number}: {reason}'
        messages.success(request, f'{invoice.invoice_number} is on hold; it cannot be sent until approved.')
    else:
        messages.error(request, 'Pick approve or hold.')
        return back
    AuditLog.log(
        user=request.user, action='update', organization=invoice.organization,
        object_type='psa.Invoice', object_id=invoice.pk, object_repr=invoice.invoice_number,
        description=description, ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'billing_review', 'decision': decision, 'period': period},
    )
    return back


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_request_approval(request, pk):
    """
    Phase 36 v2 (v3.17.228): manually flag an invoice as requiring
    approval before it can be sent. Used when the threshold-based auto
    flag missed an edge case (e.g. unusual customer, billing dispute).
    """
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, item, 'billing_send_invoices')
    reason = (request.POST.get('reason') or 'Manual hold').strip()[:200]
    item.requires_approval = True
    item.approval_reason = reason
    item.approved_by = None
    item.approved_at = None
    item.save(update_fields=['requires_approval', 'approval_reason',
                             'approved_by', 'approved_at', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Invoice', object_id=item.pk,
        object_repr=item.invoice_number,
        description=f'Flagged invoice {item.invoice_number} for approval: {reason}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Invoice {item.invoice_number} flagged for approval.')
    return redirect('psa:invoice_detail', pk=item.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_credit_memo(request, pk):
    """Phase 27 v3 (v3.17.264): issue a credit memo against this invoice.

    POST fields:
      - reason: optional, captured on the new memo's description
      - amount: optional decimal; when set, creates a single-line lump-sum
                credit. When blank, copies all source line items with
                negated unit_price (full credit).

    Forbidden against credit memos themselves (model raises ValueError).
    """
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')
    _require_invoice_flag(request, invoice, 'billing_issue_credit')  # 64.8

    reason = (request.POST.get('reason') or '').strip()[:500]
    amount_raw = (request.POST.get('amount') or '').strip()
    amount = None
    if amount_raw:
        try:
            from decimal import Decimal as _D
            amount = _D(amount_raw)
            if amount <= 0:
                raise ValueError('Amount must be positive')
        except Exception as e:
            messages.error(request, f'Invalid credit amount: {e}')
            return redirect('psa:invoice_detail', pk=invoice.pk)

    try:
        memo = invoice.create_credit_memo(user=request.user, reason=reason, amount=amount)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('psa:invoice_detail', pk=invoice.pk)

    AuditLog.log(
        user=request.user, action='create',
        organization=org or invoice.organization,
        object_type='psa.Invoice', object_id=memo.pk,
        object_repr=memo.invoice_number,
        description=f'Issued credit memo {memo.invoice_number} against {invoice.invoice_number} (total {memo.total})',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Credit memo {memo.invoice_number} created.')
    try:
        from integrations.services.accounting_queue import on_credit_memo_issued
        if on_credit_memo_issued(memo, user=request.user) is not None:
            messages.info(request, f'{memo.invoice_number} queued for the accounting system '
                                   f'(credited against {invoice.invoice_number}).')
    except Exception:
        logger.exception('could not queue credit memo %s for accounting', memo.pk)
    return redirect('psa:invoice_detail', pk=memo.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_push_to_accounting(request, pk):
    """Push the invoice to the configured accounting provider for this org."""
    from ..models import Invoice
    from integrations.providers.accounting import get_accounting_provider
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')

    # Phase 36 v2: block pushes when the approval gate is set.
    if invoice.requires_approval:
        messages.error(
            request,
            f'Invoice {invoice.invoice_number} requires approval before push '
            f'({invoice.approval_reason or "no reason given"}).',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    # v3.17.526: refuse to push an invoice that already carries a provider id.
    # The push is not idempotent — the provider creates a new invoice on every
    # call — so a double-click, a browser resend or an impatient second click
    # put duplicate invoices in front of the client's accounts payable. The
    # reconciliation report at /reports/accounting-reconciliation/ has only ever
    # caught these *after* they existed in the accounting system.
    #
    # A re-push is still possible (the invoice was deleted provider-side, say)
    # but it now has to be asked for explicitly rather than being one stray
    # click away.
    # v3.17.6xx: `force` is a deliberate, permissioned act. It no longer skips
    # anything else: the push service still checks the recorded provider copy
    # is gone and searches for one carrying our push key before creating.
    force = bool(request.POST.get('force'))
    if force and invoice.accounting_external_id:
        from ..visibility import is_msp_staff
        if not (is_msp_staff(request.user)
                and request.user.has_perm('psa.force_repush_invoice')):
            messages.error(
                request,
                'Re-pushing an invoice that already has an accounting id needs '
                'MSP staff with the "Can force re-push of an invoice to '
                'accounting" permission.')
            return redirect('psa:invoice_detail', pk=invoice.pk)
    if invoice.accounting_external_id and not force:
        pushed = invoice.pushed_to_accounting_at
        # `accounting_provider` is a plain CharField with no choices, so there
        # is no get_..._display() to call — format the stored slug instead.
        where = (invoice.accounting_provider or '').replace('_', ' ').title() \
            or 'an accounting provider'
        messages.warning(
            request,
            f'Invoice {invoice.invoice_number} was already pushed to {where} '
            f'as id {invoice.accounting_external_id}'
            + (f' on {pushed:%Y-%m-%d %H:%M}' if pushed else '')
            + '. Pushing again would create a second invoice there. Use '
              '"Re-push" if that is genuinely what you want.',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    # Phase 27 v7 (v3.17.279): when the invoice is pinned to a specific
    # connection (multi-entity / multi-book), use that. Otherwise fall
    # back to the first sync-enabled connection on the org.
    conn = invoice.target_connection
    if conn is not None and not (conn.is_active and conn.sync_enabled):
        messages.error(
            request,
            f'Pinned connection "{conn.name}" is inactive or sync-disabled. '
            f'Edit it in Integrations or unpin the invoice.',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if conn is None:
        # The customer's own connection, else the platform's — the platform
        # books only for MSP staff, never a customer's own admins.
        from integrations.ownership import accounting_connection_for
        from ..visibility import is_msp_staff
        conn = accounting_connection_for(invoice.organization,
                                         platform_fallback=is_msp_staff(request.user))
    if conn is None:
        messages.error(request, 'No active accounting connection with sync enabled. Configure one in Integrations.')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    provider = get_accounting_provider(conn)
    if provider is None:
        messages.error(request, 'Provider class not registered.')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    if invoice.is_credit_memo:
        # 71.4: a credit memo goes to the provider as a credit memo / credit
        # note (positive amounts, applied to the invoice it credits), never as
        # a negative invoice. Through the queue, so a failure stays visible
        # and retries without duplicating.
        from integrations.services.accounting_queue import enqueue_credit_memo, run_job
        job = enqueue_credit_memo(invoice, conn, user=request.user)
        ran = run_job(job, force=True)
        job.refresh_from_db()
        if job.state == 'succeeded':
            messages.success(request, f'Credit memo pushed to {conn.get_provider_type_display()} '
                                      f'(id {job.external_id or invoice.accounting_external_id}). '
                                      f'{job.resolution_note}')
        elif ran is None and job.is_open:
            messages.info(request, 'This credit memo is already queued; see the accounting sync queue.')
        else:
            messages.warning(request, f'Credit memo not pushed yet ({job.get_state_display().lower()}): '
                                      f'{job.last_error[:300]}')
        AuditLog.log(
            user=request.user, action='update', organization=invoice.organization,
            object_type='psa.Invoice', object_id=invoice.pk, object_repr=invoice.invoice_number,
            description=f'Accounting push of credit memo {invoice.invoice_number} to {conn.name}: {job.state}',
            ip_address=_client_ip(request), path=request.path,
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    from integrations.services.invoice_push import push_invoice_safely
    try:
        result = push_invoice_safely(invoice, conn, provider,
                                     user=request.user, force=force)
    except Exception as exc:
        messages.error(request, f'Push failed: {exc}')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    outcome = result.get('outcome')
    where = conn.get_provider_type_display()
    if outcome == 'created':
        messages.success(request, f'Pushed to {where} (id {result.get("invoice_id")}).')
    elif outcome == 'adopted':
        messages.success(
            request,
            f'Found this invoice already in {where} (id {result.get("invoice_id")}) '
            f'from an earlier push and linked it. No new invoice was created.')
    elif outcome in ('in_flight', 'unknown', 'already_pushed', 'exists'):
        messages.warning(request, result.get('error') or 'Not pushed.')
    else:
        messages.error(request, f'Push failed: {result.get("error") or "unknown"}')
    AuditLog.log(
        user=request.user, action='update',
        organization=invoice.organization,
        object_type='psa.Invoice', object_id=invoice.pk,
        object_repr=invoice.invoice_number,
        description=(f'Accounting push of {invoice.invoice_number} to {conn.name}'
                     f'{" (forced)" if force else ""}: {outcome}'
                     + (f' id {result.get("invoice_id")}' if result.get('invoice_id') else '')),
        ip_address=_client_ip(request), path=request.path,
    )
    return redirect('psa:invoice_detail', pk=invoice.pk)


# ---------------------------------------------------------------------------
# Phase 10 — Client account view + Charges + Aging report
def _imported_invoice_detail(request, pk):
    """Roadmap 95.8: an imported invoice, read-only (no actions at all)."""
    from ..models import Invoice
    item = get_object_or_404(_invoice_scope(request, Invoice.history.select_related('client_org')), pk=pk)
    _require_invoice_view(request, item)
    detail = item.import_detail or {}
    return render(request, 'psa/imported_invoice_detail.html', {
        'item': item, 'lines': detail.get('lines') or [], 'payments': detail.get('payments') or [],
    })


# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def client_account(request, org_id):
    """Per-client account summary: balance, aging, invoices, charges,
    payments, unbilled time + expenses ready to invoice."""
    from ..models import Charge, Invoice, Payment, get_psa_balance
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    from accounts.permission_utils import has_perm_for_org
    if not has_perm_for_org(request.user, client, 'billing_view_invoices'):
        raise PermissionDenied("You don't have the 'billing_view_invoices' permission for this customer.")

    org = get_request_organization(request)
    summary = get_psa_balance(client, msp_org=org)
    invoices = Invoice.objects.filter(client_org=client)
    charges = Charge.objects.filter(client_org=client)
    if org is not None:
        invoices = invoices.filter(organization=org)
        charges = charges.filter(organization=org)

    payments = Payment.objects.filter(invoice__client_org=client)
    if org is not None:
        payments = payments.filter(invoice__organization=org)

    # Unbilled work — billable time and items on this client's tickets that
    # are not on a live invoice. Phase 102.2: the same rule invoicing uses
    # (psa.billing.billed); this list used to show invoiced time too.
    from ..billing.billed import unbilled_expenses as _unbilled_exp, unbilled_time as _unbilled_time
    unbilled_time = (_unbilled_time(TicketTimeEntry.objects.filter(ticket__organization=client))
                     .select_related('ticket', 'user').order_by('-started_at')[:50])
    unbilled_expenses = (_unbilled_exp(TicketExpense.objects.filter(ticket__organization=client))
                         .select_related('ticket', 'user').order_by('-incurred_on')[:50])

    return render(request, 'psa/client_account.html', {
        'client': client,
        'summary': summary,
        'invoices': invoices.select_related('client_org').order_by('-invoice_date')[:100],
        'charges': charges.order_by('-charge_date')[:100],
        'payments': payments.select_related('invoice').order_by('-paid_on')[:50],
        'unbilled_time': unbilled_time,
        'unbilled_expenses': unbilled_expenses,
        # Roadmap 95.8: read-only history from a migration, in its own section.
        'imported': _client_imported(client, org),
    })


def _client_imported(client, org):
    from ..models import Invoice
    qs = Invoice.history.filter(client_org=client)
    if org is not None:
        qs = qs.filter(organization=org)
    return _history_page(qs.select_related('client_org'))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def charge_add(request, org_id):
    """Quick-add a one-off charge against a client's account."""
    from ..models import Charge
    org = get_request_organization(request)
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    # Charges become invoice lines: the invoice-writing flag, which this
    # path never checked.
    _require_org_perm(request, client, 'billing_send_invoices')
    _require_org_perm(request, client, 'billing_manage_charges')  # 64.8

    description = (request.POST.get('description') or '').strip()
    if not description:
        messages.error(request, 'Description is required.')
        return redirect('psa:client_account', org_id=org_id)
    from core.money import parse_amount
    amount = parse_amount(request.POST.get('amount')) or 0  # FIN-06: Decimal, never float
    if amount <= 0:
        messages.error(request, 'Amount must be positive.')
        return redirect('psa:client_account', org_id=org_id)

    Charge.objects.create(
        organization=org or client,
        client_org=client,
        description=description[:300],
        amount=amount,
        currency=(request.POST.get('currency') or 'USD')[:8],
        charge_date=request.POST.get('charge_date') or timezone.localdate(),
        is_credit=request.POST.get('is_credit') == 'on',
        is_recurring=request.POST.get('is_recurring') == 'on',
        recurrence=request.POST.get('recurrence') or 'once',
        notes=(request.POST.get('notes') or '').strip(),
        created_by=request.user,
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=org or client,
        object_type='psa.Charge', object_id=0,
        object_repr=description,
        description=f'{"Credit" if request.POST.get("is_credit") == "on" else "Charge"} {amount:.2f} on {client.name}: {description}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Recorded {"credit" if request.POST.get("is_credit") == "on" else "charge"} of {amount:.2f}.')
    return redirect('psa:client_account', org_id=org_id)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def charge_invoice(request, org_id):
    """Roll all uninvoiced charges + credits for this client into a new
    draft invoice. Marks each charge invoiced=True with invoice FK set."""
    org = get_request_organization(request)
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    _require_org_perm(request, client, 'billing_send_invoices')
    # Phase 102.1: one transaction under the customer's billing lock; each
    # charge is claimed only while still unbilled, so a double click or retry
    # bills nothing twice (psa.billing.billed.bundle_charges).
    from ..billing.billed import DoubleBilling, bundle_charges
    try:
        invoice, bundled = bundle_charges(client, actor=request.user, msp_org=org)
    except DoubleBilling:
        messages.error(request, 'These charges were being invoiced at the same time; nothing was added.')
        return redirect('psa:client_account', org_id=org_id)
    if invoice is None:
        messages.info(request, 'No uninvoiced charges or credits to bill.')
        return redirect('psa:client_account', org_id=org_id)
    messages.success(request, f'Bundled {bundled} item(s) into invoice {invoice.invoice_number}.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_psa_enabled
def aging_report(request):
    """Cross-client aging report. Sums each client's outstanding balance
    bucketed by 0-30 / 31-60 / 61-90 / 90+ days past due_date."""
    from ..models import Invoice, get_psa_balance
    from core.models import Organization
    from accounts.permission_utils import orgs_with_perm
    org = get_request_organization(request)
    # AR aging had no permission check: any signed-in user (a customer user
    # included) read it. It needs billing_view_aging, and lists only the
    # customers the user holds it for (customer users: their own).
    allowed = orgs_with_perm(request.user, 'billing_view_aging')
    if allowed is not None and not allowed:
        raise PermissionDenied("You don't have the 'billing_view_aging' permission.")

    # Find every client that has at least one non-void invoice
    client_ids = Invoice.objects.exclude(status='void').values_list('client_org', flat=True)
    if org is not None:
        client_ids = Invoice.objects.filter(organization=org).exclude(status='void').values_list('client_org', flat=True)
    client_ids = set(client_ids)
    if allowed is not None:
        client_ids &= allowed
    if not _is_msp_staff(request):
        client_ids &= set(_member_org_ids(request))
    client_ids = list(client_ids)
    rows = []
    totals = {'outstanding': 0, '0_30': 0, '31_60': 0, '61_90': 0, '90_plus': 0,
              'credit_total': 0, 'invoice_credits': 0, 'net_balance': 0}
    for client in Organization.objects.filter(pk__in=client_ids).order_by('name'):
        s = get_psa_balance(client, msp_org=org)
        # A client whose only balance is a credit memo has nothing
        # outstanding and no account credit, and would drop off the report
        # entirely — hiding the very thing that needs actioning.
        if (s['outstanding'] == 0 and s['credit_total'] == 0
                and s['invoice_credits'] == 0):
            continue
        rows.append({'client': client, 'summary': s})
        totals['outstanding'] += float(s['outstanding'])
        totals['credit_total'] += float(s['credit_total'])
        totals['invoice_credits'] += float(s['invoice_credits'])
        totals['net_balance'] += float(s['net_balance'])
        for k in ('0_30', '31_60', '61_90', '90_plus'):
            totals[k] += float(s['aging'][k])

    return render(request, 'psa/aging_report.html', {
        'rows': rows,
        'totals': totals,
    })
