"""Contracts."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from ..models import Contract, TicketPriority
from core.tenancy import is_cross_tenant_user
from core.decorators import WRITE_PERMS, require_form_write
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_http_methods
from audit.models import AuditLog
from django.contrib import messages
from django.utils import timezone
from ._common import (
    _client_ip, _customer_orgs, _for_customer, _is_msp_staff, _may_see_margin, _org_perm, _require_write_at,
)


# ---------------------------------------------------------------------------
# Phase 4 — Contracts + Email Ingestion
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def contract_list(request):
    """Tenant-scoped contract list."""
    org = get_request_organization(request)
    qs = Contract.objects.select_related('client_org')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    return render(request, 'psa/contract_list.html', {
        'contracts': qs.order_by('-start_date')[:200],
    })


# 75.5: contract form fields only MSP staff change.
_CONTRACT_COMMERCIAL_KEYS = ('total_hours', 'hourly_rate', 'overage_rate', 'payment_terms_days',
                             'bill_bundle_items', 'bundle_items_json')


# 117.42: MSP staff change a billing contract with billing_send_invoices (the
# permission a contract created from a quote needs, quote_contract) or, as
# before, one of the generic create permissions - at the contract's customer,
# not only at the customer selected when the form opened.
_CONTRACT_FORM_PERMS = ('billing_send_invoices', *WRITE_PERMS)


def _require_contract_writer(request, *orgs):
    """403 unless MSP staff hold one of _CONTRACT_FORM_PERMS at every
    customer in `orgs`, and customer users a writing membership at each (a
    Read-Only membership opens no contract form)."""
    if request.user.is_superuser:
        return
    if not _is_msp_staff(request):
        _require_write_at(request, *orgs)
        return
    for org in orgs:
        if org is not None and not any(_org_perm(request, org, p) for p in _CONTRACT_FORM_PERMS):
            raise PermissionDenied("Your role does not include 'billing_send_invoices' for this customer.")


# 117.136: contract_form's steps, moved out of the view unchanged.

def _contract_check_activation(request, item):
    """Activation needs the customer's e-signature (psa.contract_terms)."""
    if item.status == 'active' and (not item.pk or not Contract.objects.filter(pk=item.pk, status='active').exists()):
        esign = item.esign_status()
        if not esign['satisfied']:
            messages.error(request, f'Not activated: {esign["message"]}')
            item.status = (Contract.objects.filter(pk=item.pk).values_list('status', flat=True).first()
                           if item.pk else 'draft') or 'draft'
    elif item.status == 'active':
        esign = item.esign_status(for_billing=True)
        if not esign['satisfied']:
            messages.warning(request, f'Recurring billing of this contract is held: {esign["message"]}')


def _contract_apply_commercial(request, item, f, is_staff):
    from decimal import Decimal
    if is_staff:
        item.total_hours = f.decimal('total_hours', item.total_hours, minimum=Decimal('0'))
        item.hourly_rate = f.decimal('hourly_rate', item.hourly_rate, minimum=Decimal('0'))
        item.overage_rate = f.decimal('overage_rate', item.overage_rate, minimum=Decimal('0'))
        item.payment_terms_days = f.integer('payment_terms_days', item.payment_terms_days, blank=None,
                                            minimum=0)
        item.bill_bundle_items = f.flag('bill_bundle_items', item.bill_bundle_items, 'contract_flags')
    elif any((request.POST.get(k) or '').strip() for k in _CONTRACT_COMMERCIAL_KEYS):
        messages.warning(request, 'Hours, rates, payment terms and bundled services are set by your '
                                  'service provider; those fields were not changed.')


def _contract_apply_terms(item, f):
    from decimal import Decimal
    item.inclusions = f.text('inclusions', item.inclusions or '')
    item.exclusions = f.text('exclusions', item.exclusions or '')
    item.notes = f.text('notes', item.notes or '')

    # Phase 1 contract-engine fields (rollover, auto-renew, role gates).
    # rolled_over_minutes / rollover_expires_at / parent_contract are
    # intentionally NOT exposed here — they're set by the renewal cron.
    item.rollover_percent = f.decimal('rollover_percent', item.rollover_percent, minimum=Decimal('0'))
    item.rollover_expiry_days = f.integer('rollover_expiry_days', item.rollover_expiry_days, minimum=0)
    # Unticked checkboxes post nothing; `contract_flags` marks that the
    # form rendered them, so their absence means "off" only then.
    item.auto_renew = f.flag('auto_renew', item.auto_renew, 'contract_flags')
    item.proration_enabled = f.flag('proration_enabled', item.proration_enabled, 'contract_flags')
    item.bill_in_arrears = f.flag('bill_in_arrears', item.bill_in_arrears, 'contract_flags')
    item.auto_renew_period_months = f.integer('auto_renew_period_months', item.auto_renew_period_months,
                                              blank=12, minimum=1) or 12
    # Phase 101: agreement precedence and prepaid-balance policy.
    item.billing_priority = f.integer('billing_priority', item.billing_priority, blank=0, minimum=0)
    item.allow_negative_balance = f.flag('allow_negative_balance', item.allow_negative_balance,
                                         'contract_flags')
    item.low_balance_threshold_hours = f.decimal('low_balance_threshold_hours',
                                                 item.low_balance_threshold_hours, blank=None,
                                                 minimum=Decimal('0'))
    item.billable_role_codes = f.csv_list('billable_role_codes', item.billable_role_codes or [])
    item.excluded_role_codes = f.csv_list('excluded_role_codes', item.excluded_role_codes or [])


def _contract_sla_matrix(item, f):
    # SLA matrix — POST keys are sla_<code>_response and sla_<code>_resolution.
    # Blank = "use priority default" (drop the override); a key the POST
    # does not carry, or a value that is not a number, keeps the saved one.
    matrix = {code: dict(entry) for code, entry in (item.sla_matrix or {}).items()
              if isinstance(entry, dict)}
    for p in TicketPriority.objects.all():
        entry = matrix.get(p.code, {})
        for kind in ('response', 'resolution'):
            key = f'{kind}_minutes'
            value = f.integer(f'sla_{p.code}_{kind}', entry.get(key), blank=None, minimum=0)
            if value is None:
                entry.pop(key, None)
            else:
                entry[key] = value
        if entry:
            matrix[p.code] = entry
        else:
            matrix.pop(p.code, None)
    return matrix


def _contract_posted_coverage(request, item):
    """93.1: the contract's working-hours calendar (MSP staff only; the
    calendars are the MSP's set-up). A key the POST does not carry keeps
    the saved value; blank clears it. Returns {priority pk: calendar pk|None}."""
    coverage_posted = {}
    from ..models import SLACalendar
    cal_ids = set(SLACalendar.objects.values_list('pk', flat=True))

    def _cal(raw):
        raw = (raw or '').strip()
        return int(raw) if raw.isdigit() and int(raw) in cal_ids else None
    if 'sla_calendar' in request.POST:
        item.sla_calendar_id = _cal(request.POST.get('sla_calendar'))
    for p in TicketPriority.objects.all():
        key = f'sla_{p.code}_calendar'
        if key in request.POST:
            coverage_posted[p.pk] = _cal(request.POST.get(key))
    return coverage_posted


def _contract_save_coverage(item, coverage_posted):
    if coverage_posted:
        # 93.5: priority-specific coverage schedules.
        from ..models import ContractSLACoverage
        for prio_id, cal_id in coverage_posted.items():
            if cal_id is None:
                ContractSLACoverage.objects.filter(contract=item, priority_id=prio_id).delete()
            else:
                ContractSLACoverage.objects.update_or_create(
                    contract=item, priority_id=prio_id, defaults={'calendar_id': cal_id})


def _bundle_row_decimal(row, key, current, f):
    from decimal import Decimal, InvalidOperation
    raw = row.get(key)
    if raw is None or str(raw).strip() == '':
        return current
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        f.malformed.append(f'bundled service {key.replace("_", " ")}')
        return current
    if not value.is_finite() or value < 0:
        f.malformed.append(f'bundled service {key.replace("_", " ")}')
        return current
    return value


_BUNDLE_PERIODS = ('one_time', 'monthly', 'quarterly', 'yearly')


def _contract_bundle_row(item, i, row, f, client_org):
    """Save one submitted bundle row; returns the pk to keep, or None."""
    from psa.models import ContractBundleItem
    from decimal import Decimal
    existing = _bundle_row_existing(item, row)
    row_name = str(row.get('name') or '').strip()
    if not row_name:
        # A row that still names an existing line but carries no
        # name is malformed, not a removal — removing a line drops
        # it from the list. Keep it as saved.
        return existing.pk if existing else None
    qty = _bundle_row_decimal(row, 'quantity', existing.quantity if existing else Decimal('1'), f)
    price = _bundle_row_decimal(row, 'unit_price', existing.unit_price if existing else Decimal('0'), f)
    period, unit_label = _bundle_row_period_and_label(row, existing)

    target = existing or ContractBundleItem(contract=item)
    target.name = row_name[:200]
    target.quantity = qty
    target.unit_label = str(unit_label)[:40]
    target.unit_price = price
    target.recurring_period = period
    target.sort_order = i
    # 68.3: the price book item picked for the row ('price_book_item'
    # in the row; absent = unchanged). An unchanged link keeps its
    # snapshot; nothing re-prices a line.
    if 'price_book_item' in row:
        _bundle_row_link(item, target, row, f, client_org)
    target.save()
    return target.pk


def _bundle_row_period_and_label(row, existing):
    period = row.get('recurring_period')
    if period not in _BUNDLE_PERIODS:
        period = existing.recurring_period if existing else 'monthly'
    unit_label = row.get('unit_label')
    if unit_label is None:
        unit_label = existing.unit_label if existing else ''
    return period, unit_label


def _bundle_row_existing(item, row):
    """The saved bundle line the row names (its 'pk', on this contract), or None."""
    from psa.models import ContractBundleItem
    row_pk = row.get('pk') or ''
    existing = None
    if row_pk:
        try:
            existing = ContractBundleItem.objects.filter(
                pk=int(row_pk), contract=item
            ).first()
        except (ValueError, TypeError):
            existing = None
    return existing


def _bundle_row_link(item, target, row, f, client_org):
    from pricing import catalog as _catalog
    ref = str(row.get('price_book_item') or '').strip()
    if not ref:
        if target.price_book_item_id:
            _catalog.clear_link(target)
    elif str(target.price_book_item_id or '') != ref:
        pbi = _catalog.item_for_client(ref, client_org)
        if pbi is None:
            f.malformed.append('bundled service price book item')
        else:
            _catalog.link_line(target, pbi, client_org, contract=item)


def _contract_reconcile_bundle(item, bundle_rows, f, client_org):
    """Reconcile by pk: update existing rows, create new ones, delete those
    no longer in the submitted list."""
    seen_pks = set()
    for i, row in enumerate(bundle_rows):
        if not isinstance(row, dict):
            continue
        kept = _contract_bundle_row(item, i, row, f, client_org)
        if kept is not None:
            seen_pks.add(kept)

    # Delete rows the user removed (pks in DB but not in submitted JSON)
    item.bundle_items.exclude(pk__in=seen_pks).delete()


@login_required
@require_form_write(*_CONTRACT_FORM_PERMS)  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def contract_form(request, pk=None):
    from core.models import Organization
    from ..contract_terms import TERM_TYPES
    if pk:
        item = get_object_or_404(_for_customer(request, Contract.objects.all()), pk=pk)
        _require_contract_writer(request, item.organization_id, item.client_org_id)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # SLA overrides are rendered into the inputs server-side: filling them
        # from a script meant a save with that script not run cleared them.
        matrix = (item.sla_matrix if item else None) or {}
        priorities = list(TicketPriority.objects.all().order_by('sort_order'))
        # 93.1 / 93.5: the contract's calendar and per-priority coverage.
        from ..models import ContractSLACoverage, SLACalendar
        coverage = ({c.priority_id: c.calendar_id for c in ContractSLACoverage.objects.filter(contract=item)}
                    if item and item.pk else {})
        for p in priorities:
            entry = matrix.get(p.code) if isinstance(matrix.get(p.code), dict) else {}
            p.override_response = entry.get('response_minutes')
            p.override_resolution = entry.get('resolution_minutes')
            p.coverage_calendar_id = coverage.get(p.pk)
        return render(request, 'psa/contract_form.html', {
            'sla_calendars': list(SLACalendar.objects.order_by('name')),
            'item': item,
            'is_msp_staff': _is_msp_staff(request),
            'client_orgs': client_orgs,
            'contract_types': Contract.CONTRACT_TYPES,
            'status_choices': Contract.STATUS_CHOICES,
            'term_types': TERM_TYPES,
            'esign': item.esign_status() if item and item.pk else None,
            'priorities': priorities,
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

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
            messages.error(request, 'Please choose a client for this contract.')
            return _render()

        # On an edit, a POST that does not carry the name or client keeps
        # the saved ones; posting either blank is still refused.
        name = (request.POST.get('name', item.name if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not name or not client_org_id:
            messages.error(request, 'Name and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)
        _require_contract_writer(request, item_org.pk, client_org.pk)

        if item is None:
            item = Contract(organization=item_org, client_org=client_org, name=name,
                            created_by=request.user, start_date=timezone.localdate())
        else:
            item.organization = item_org
            item.client_org = client_org
            item.name = name
        # A field the POST does not carry keeps the saved value; only a
        # field posted blank is a clear (see psa/form_fields.py).
        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        item.contract_type = f.choice('contract_type', item.contract_type or 'block_hours',
                                      dict(Contract.CONTRACT_TYPES))
        item.status = f.choice('status', item.status or 'draft', dict(Contract.STATUS_CHOICES))
        item.start_date = f.date('start_date', item.start_date, blank=item.start_date)
        item.end_date = f.date('end_date', item.end_date, blank=None)
        # Term (psa.contract_terms). Anything but month-to-month is activated
        # and billed only after the customer's e-signature.
        from ..contract_terms import normalize as _norm_term, term_errors as _term_errors
        term = f.choice('term_type', item.term_type or 'month_to_month', dict(TERM_TYPES))
        months = f.integer('term_months', item.term_months, blank=None, minimum=1)
        bad_term = _term_errors(term, months)
        if bad_term:
            for e in bad_term:
                messages.error(request, e)
            return _render(selected_org_id=item_org.pk)
        item.term_type, item.term_months = _norm_term(term, months)
        item.notice_period_days = f.integer('notice_period_days', item.notice_period_days, blank=None, minimum=0)
        _contract_check_activation(request, item)
        # 75.5: hours, rates, payment terms and bundle billing are the MSP's
        # commercial terms; a customer user's edit keeps the saved values.
        is_staff = _is_msp_staff(request)
        _contract_apply_commercial(request, item, f, is_staff)
        _contract_apply_terms(item, f)

        item.sla_matrix = _contract_sla_matrix(item, f)
        coverage_posted = _contract_posted_coverage(request, item) if is_staff else {}
        item.save()
        _contract_save_coverage(item, coverage_posted)
        # Window, client and role gates all decide which time entries count
        # against the allowance, and any of them may have just changed.
        item.recompute_hours_used()

        # Bundle items — JSON payload from the dynamic editor on the form.
        # Reconcile by pk: update existing rows, create new ones, delete
        # those no longer in the submitted list.
        import json

        # A submission that carries no `bundle_items_json` at all is not the
        # same as one carrying an empty list. The empty list means the user
        # cleared every row and the reconciliation below should delete them;
        # a missing field means the editor never ran — which is exactly what
        # issue #147 was, and it made saving a contract for any other reason
        # silently delete a bundle the form had never even shown as removed.
        # Auto-renewal copies bundle items onto the renewal contract, so rows
        # can exist without this form ever having created them.
        #
        # An empty string is the editor's untouched state too: the hidden
        # field renders blank and is only filled once the editor serializes,
        # so a blank value means "no bundle submitted", never "clear it". The
        # editor posts `[]` when the user removes every row.
        bundle_json = (request.POST.get('bundle_items_json') or '').strip()
        bundle_rows = None
        if bundle_json:
            try:
                bundle_rows = json.loads(bundle_json)
            except (ValueError, TypeError):
                f.malformed.append('bundled services')

        if isinstance(bundle_rows, list) and is_staff:
            _contract_reconcile_bundle(item, bundle_rows, f, client_org)

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Contract', object_id=item.pk,
            object_repr=str(item),
            description=f'{"Updated" if pk else "Created"} contract "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        f.warn(request, f'Saved "{item.name}"')
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:contract_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
def contract_detail(request, pk):
    """Read-only contract detail with bundle items + profitability snapshot.

    v3.17.130 — Phase 1.2 of the contract engine.
    """
    org = get_request_organization(request)
    qs = Contract.objects.select_related('client_org', 'organization', 'parent_contract')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)

    bundle_items = item.bundle_items.all()
    # Revenue / cost / margin are the MSP's numbers (see _may_see_margin).
    snapshot = item.profitability_snapshot() if _may_see_margin(request, item.organization_id) else None

    # Pull priority list so we can render the SLA-matrix preview with
    # human labels alongside any per-priority overrides.
    priorities = list(TicketPriority.objects.all().order_by('sort_order'))

    from core import workflow_links
    return render(request, 'psa/contract_detail.html', {
        'item': item,
        'client_url': workflow_links.client_url(request, item.client_org_id),
        'contract_doc_links': workflow_links.contract_doc_links(request, item),
        'bundle_items': bundle_items,
        'snapshot': snapshot,
        'priorities': priorities,
        'effective_hours_remaining': item.effective_hours_remaining(),
        'renewal_history': item.renewals.all().order_by('-start_date') if hasattr(item, 'renewals') else [],
        'esign': item.esign_status(for_billing=item.status == 'active'),
        # 68.2: plans this contract may reference (MSP staff only).
        'apply_plans': (_plans_for(item.client_org) if _is_msp_staff(request) else []),
        # 92.2: usage meters are MSP staff's (prices, counting rules).
        'meter_staff': _is_msp_staff(request),
        'meters': list(item.meters.all()) if _is_msp_staff(request) else [],
    })


def _plans_for(client):
    from pricing.catalog import plans_for_client
    return list(plans_for_client(client).order_by('name'))
