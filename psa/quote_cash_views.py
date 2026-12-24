"""Staff pages for quote options, revisions, templates, signing, the
quote-to-cash status page (roadmap 103.2-103.7), payment schedules and
deposits (104.2) and change orders (104.3).

Every view is MSP staff only. Quotes are scoped with the quote rules of
psa.views._common (customer reach, selected customer) and need
`quotes_edit` for the quote's organization; schedules, deposits and change
orders need `billing_manage_charges` for the customer. Every POST is CSRF
protected (Django middleware) and every state change is audited by the
service it calls.
"""
from __future__ import annotations

from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from core.decorators import require_write
from core.middleware import get_request_organization
from core.tenancy import is_cross_tenant_user

from .feature_flags import require_psa_enabled
from .views._common import (
    _for_customer,
    _is_msp_staff,
    _may_see_margin,
    _quote_scope,
    _quotes_viewable,
    _require_org_perm,
)

BILLING_PERM = 'billing_manage_charges'


def _staff(request):
    if not _is_msp_staff(request):
        raise PermissionDenied('MSP staff only.')


def _quote(request, pk, perm='quotes_edit'):
    from .models import Quote
    _staff(request)
    q = get_object_or_404(_quote_scope(request, Quote.objects.select_related('client_org', 'organization')), pk=pk)
    _require_org_perm(request, q.organization_id, perm)
    return q


def _project(request, pk):
    from .models import Project
    _staff(request)
    qs = Project.objects.select_related('client_org', 'organization')
    org = get_request_organization(request)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):
        qs = qs.none()
    p = get_object_or_404(_for_customer(request, qs), pk=pk)
    _require_org_perm(request, p.client_org_id or p.organization_id, BILLING_PERM)
    return p


def _date(raw):
    try:
        return date.fromisoformat((raw or '').strip())
    except ValueError:
        return None


def _back(request, fallback):
    return redirect(fallback[0], pk=fallback[1])


# --- quote options (103.4) ---------------------------------------------------------

def _option_rows(request, rows):
    by_pk = {str(li.pk): li for li in rows}
    for li in rows:
        kind = request.POST.get(f'kind_{li.pk}', '')
        li.group_kind = kind if kind in ('package', 'exclusive', 'bundle') else ''
        li.group_name = (request.POST.get(f'group_{li.pk}') or '').strip()[:80] if li.group_kind else ''
        li.is_optional = request.POST.get(f'optional_{li.pk}') == 'on'
        req = by_pk.get(request.POST.get(f'requires_{li.pk}') or '')
        li.requires = req if req is not None and req.pk != li.pk else None


@login_required
@require_psa_enabled
@require_write
@require_POST
def quote_options(request, pk):
    """Set up packages, optional lines, bundles and dependencies on a draft."""
    from . import quote_options as qo
    from .models import QuoteLineItem
    q = _quote(request, pk)
    if q.status != 'draft' or q.is_signature_locked or q.frozen_content_hash:
        messages.error(request, 'Options can be changed on a draft quote only.')
        return redirect('psa:quote_detail', pk=q.pk)
    rows = qo.lines(q)
    _option_rows(request, rows)
    problems = qo.config_problems(rows)
    if problems:
        messages.error(request, ' '.join(problems))
        return redirect('psa:quote_detail', pk=q.pk)
    for li in rows:
        QuoteLineItem.objects.filter(pk=li.pk).update(group_name=li.group_name, group_kind=li.group_kind,
                                                      is_optional=li.is_optional, requires=li.requires)
    qo.apply_defaults(q)
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=q.organization, object_type='psa.Quote',
                 object_id=q.pk, object_repr=q.quote_number, description=f'Options of quote {q.quote_number} set')
    messages.success(request, 'Options saved; the default choice is selected.')
    return redirect('psa:quote_detail', pk=q.pk)


@login_required
@require_psa_enabled
@require_write
@require_POST
def quote_selection(request, pk):
    """Record the choice the customer gave staff (phone, meeting)."""
    from . import quote_options as qo
    q = _quote(request, pk)
    note = (request.POST.get('note') or '').strip()
    if not note:
        messages.error(request, 'Say how the customer gave this choice.')
        return redirect('psa:quote_detail', pk=q.pk)
    who = request.user.get_full_name() or request.user.username
    try:
        qo.apply_selection(q, request.POST.getlist('line'), recorded_by=f'{who} (staff): {note}'[:255],
                           user=request.user, via='staff')
    except qo.SelectionError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'The customer\'s choice is recorded.')
    return redirect('psa:quote_detail', pk=q.pk)


@login_required
@require_psa_enabled
@require_write
@require_POST
def quote_request_send_approval(request, pk):
    from . import quote_options as qo
    q = _quote(request, pk)
    first = qo.request_send_approval(q, request.user)
    if first is None:
        messages.info(request, 'This quote needs no internal approval to be sent.')
    else:
        messages.success(request, 'Internal approval requested. The quote can be sent once it is approved.')
    return redirect('psa:quote_detail', pk=q.pk)


# --- revisions, templates, signing (103.3, 103.5) -----------------------------------

@login_required
@require_psa_enabled
@require_write
@require_POST
def quote_revise(request, pk):
    from .quote_revisions import RevisionError, revise
    q = _quote(request, pk)
    try:
        new = revise(q, request.user)
    except RevisionError as exc:
        messages.error(request, str(exc))
        return redirect('psa:quote_detail', pk=q.pk)
    messages.success(request, f'Revision {new.quote_number} created. {q.quote_number} is kept unchanged.')
    return redirect('psa:quote_detail', pk=new.pk)


@login_required
@require_psa_enabled
@require_write
@require_POST
def quote_save_template(request, pk):
    from .models import QuoteTemplate
    from .quote_revisions import RevisionError, save_as_template
    q = _quote(request, pk)
    tpl_id = request.POST.get('template') or ''
    tpl = QuoteTemplate.objects.filter(pk=tpl_id).first() if tpl_id.isdigit() else None
    if tpl is not None and tpl.organization_id not in (None, q.client_org_id):
        raise PermissionDenied
    scope = q.client_org if request.POST.get('scope') == 'customer' else None
    try:
        v = save_as_template(q, request.user, template=tpl, name=request.POST.get('name', ''),
                             note=request.POST.get('note', ''), organization=scope)
    except RevisionError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'Saved as template "{v.template.name}" version {v.version_number}.')
    return redirect('psa:quote_detail', pk=q.pk)


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_templates(request):
    from .models import QuoteTemplate, QuoteTemplateVersion
    from .views._common import _customer_orgs
    _staff(request)
    if request.method == 'POST':
        return _quote_from_template(request, QuoteTemplateVersion)
    reach = set(_customer_orgs(request).values_list('pk', flat=True))
    templates = [t for t in QuoteTemplate.objects.filter(is_active=True).prefetch_related('versions')
                 if t.organization_id is None or t.organization_id in reach]
    return render(request, 'psa/quote_templates.html', {
        'templates': templates, 'client_orgs': _customer_orgs(request).filter(is_active=True).order_by('name'),
        'page_title': 'Quote templates'})


def _quote_from_template(request, version_model):
    from core.models import Organization

    from .quote_revisions import RevisionError, create_from_template
    from .views._common import _customer_orgs
    if not request.user.is_authenticated or request.method != 'POST':
        raise PermissionDenied
    version = get_object_or_404(version_model, pk=request.POST.get('version') or 0)
    try:
        client = _customer_orgs(request).get(pk=request.POST.get('client_org') or 0, is_active=True)
    except (Organization.DoesNotExist, ValueError):
        messages.error(request, 'Choose a customer.')
        return redirect('psa:quote_templates')
    _require_org_perm(request, client, 'quotes_edit')
    try:
        q = create_from_template(version, organization=client, client_org=client, user=request.user)
    except RevisionError as exc:
        messages.error(request, str(exc))
        return redirect('psa:quote_templates')
    messages.success(request, f'Quote {q.quote_number} created from {version}.')
    return redirect('psa:quote_detail', pk=q.pk)


@login_required
@require_psa_enabled
@require_write
@require_POST
def quote_signing_document(request, pk):
    from .quote_revisions import RevisionError, prepare_signing_document
    q = _quote(request, pk)
    _require_org_perm(request, q.organization_id, 'quotes_send')
    signers = [{'name': n, 'email': e, 'title': t} for n, e, t in zip(
        request.POST.getlist('signer_name'), request.POST.getlist('signer_email'),
        request.POST.getlist('signer_title') or [''] * len(request.POST.getlist('signer_name')))]
    counter = request.user if request.POST.get('countersign') == 'on' else None
    try:
        doc = prepare_signing_document(q, request.user, signers=signers, countersigner=counter,
                                       sequential=request.POST.get('order') != 'parallel')
    except RevisionError as exc:
        messages.error(request, str(exc))
        return redirect('psa:quote_detail', pk=q.pk)
    messages.success(request, f'Contract document {doc.reference} prepared. Review and send it from Contracts.')
    return redirect('contracts:detail', pk=doc.pk)


# --- quote-to-cash (103.7) -----------------------------------------------------------

def _q2c_row(q):
    invoices = list(q.invoices.exclude(status='void'))
    project_invoices = list(q.converted_project.invoices.exclude(status='void')) if q.converted_project_id else []
    every = {i.pk: i for i in invoices + project_invoices if not i.is_credit_memo}.values()
    billed = sum((i.total for i in every), 0)
    paid = sum((i.amount_paid for i in every), 0)
    stage, blocker = _q2c_stage(q, list(every), billed, paid)
    return {'quote': q, 'contracts': [c for c in q.contracts_from_quote], 'pos': list(q.purchase_orders.all()),
            'invoices': list(every), 'billed': billed, 'paid': paid, 'stage': stage, 'blocker': blocker}


def _q2c_stage(q, invoices, billed, paid):
    from .quote_options import send_refusal
    if q.status == 'draft':
        why = send_refusal(q)
        return ('Approval' if why else 'Draft'), why
    if q.status == 'sent':
        return 'Awaiting signature', ''
    if q.status != 'accepted':
        return q.get_status_display(), ''
    if not invoices:
        return 'Accepted: awaiting billing', 'No invoice yet'
    if paid >= billed:
        return 'Paid', ''
    return 'Invoiced', 'Unpaid balance'


@login_required
@require_psa_enabled
def quote_to_cash(request):
    """Every quote of the customers in reach, from draft to paid."""
    from django.db.models import Prefetch

    from .models import Contract, Quote
    _staff(request)
    qs = _quotes_viewable(request, _quote_scope(request, Quote.objects.select_related(
        'client_org', 'converted_project', 'signature')))
    client = request.GET.get('client') or ''
    if client.isdigit():
        qs = qs.filter(client_org_id=int(client))
    qs = qs.exclude(status='superseded').prefetch_related(
        Prefetch('billing_contracts', queryset=Contract.objects.exclude(status='cancelled'),
                 to_attr='contracts_from_quote'), 'purchase_orders', 'invoices')
    rows = [_q2c_row(q) for q in qs.order_by('client_org__name', '-created_at')[:300]]
    return render(request, 'psa/quote_to_cash.html', {'rows': rows, 'page_title': 'Quote to cash'})


# --- payment schedules and deposits (104.2) --------------------------------------------

def _schedule_owner(request, kind, pk):
    if kind == 'quote':
        q = _quote(request, pk)
        _require_org_perm(request, q.client_org_id, BILLING_PERM)
        return q, None, ('psa:quote_detail', q.pk)
    p = _project(request, pk)
    return None, p, ('psa:project_billing', p.pk)


@login_required
@require_psa_enabled
@require_write
@require_POST
def schedule_add(request, kind, pk):
    from .billing import deposits as dep
    quote, project, back = _schedule_owner(request, kind, pk)
    milestone = None
    if project is not None and (request.POST.get('milestone') or '').isdigit():
        milestone = project.tasks.filter(pk=int(request.POST['milestone']), is_milestone=True).first()
    try:
        percent = dep.parse_amount(request.POST.get('percent'), 'percentage')
        amount = dep.parse_amount(request.POST.get('amount'))
        dep.add_item(kind=request.POST.get('kind', ''), label=request.POST.get('label', ''), user=request.user,
                     quote=quote, project=project, amount=amount, percent=percent,
                     due_date=_date(request.POST.get('due_date')), milestone=milestone)
    except dep.DepositError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Added to the payment schedule.')
    return _back(request, back)


def _schedule_item(request, pk):
    from .models import BillingScheduleItem
    _staff(request)
    item = get_object_or_404(BillingScheduleItem.objects.select_related('client_org', 'quote', 'project'), pk=pk)
    if not _is_reachable(request, item.client_org_id):
        raise PermissionDenied
    _require_org_perm(request, item.client_org_id, BILLING_PERM)
    back = ('psa:project_billing', item.project_id) if item.project_id else ('psa:quote_detail', item.quote_id)
    return item, back


def _is_reachable(request, org_id):
    from .views._common import _customer_orgs
    return _customer_orgs(request).filter(pk=org_id).exists()


@login_required
@require_psa_enabled
@require_write
@require_POST
def schedule_action(request, pk, action):
    """invoice / apply / refund / cancel one schedule entry."""
    from .billing import deposits as dep
    from .models import Invoice
    item, back = _schedule_item(request, pk)
    try:
        if action == 'invoice':
            inv, _created = dep.invoice_item(item, request.user)
            messages.success(request, f'Invoice {inv.invoice_number} is the draft for "{item.label}".')
        elif action == 'apply':
            inv = get_object_or_404(Invoice, pk=request.POST.get('invoice') or 0, client_org_id=item.client_org_id)
            dep.apply_deposit(item, inv, request.user)
            messages.success(request, f'Deposit applied to {inv.invoice_number}.')
        elif action == 'refund':
            memo = dep.refund_deposit(item, request.user, request.POST.get('reason', ''))
            messages.success(request, f'Credit memo {memo.invoice_number} refunds the deposit.')
        elif action == 'cancel':
            dep.cancel_item(item, request.user)
            messages.success(request, 'Schedule entry cancelled.')
        else:
            raise PermissionDenied
    except dep.DepositError as exc:
        messages.error(request, str(exc))
    return _back(request, back)


@login_required
@require_psa_enabled
def project_billing(request, pk):
    """Contract value, change orders, schedule, deposits and balance."""
    from .billing import deposits as dep
    p = _project(request, pk)
    draft_invoices = p.invoices.filter(status='draft', is_credit_memo=False) if p.client_org_id else []
    return render(request, 'psa/project_billing.html', {
        'project': p, 'balance': dep.project_balance(p), 'change_orders': p.change_orders.order_by('-created_at'),
        'milestones': p.tasks.filter(is_milestone=True).order_by('sort_order'), 'draft_invoices': draft_invoices,
        'kinds': [('deposit', 'Deposit'), ('installment', 'Installment')],
        'page_title': f'Billing: {p.name}'})


# --- change orders (104.3) -----------------------------------------------------------------

@login_required
@require_psa_enabled
@require_write
@require_POST
def change_order_create(request, kind, pk):
    from .billing import change_orders as co_svc
    from .models import Contract
    if kind == 'project':
        owner = _project(request, pk)
        target = {'project': owner}
        back = ('psa:project_billing', owner.pk)
    else:
        _staff(request)
        owner = get_object_or_404(_for_customer(request, Contract.objects.all()), pk=pk)
        _require_org_perm(request, owner.client_org_id, BILLING_PERM)
        target = {'contract': owner}
        back = ('psa:contract_detail', owner.pk)
    try:
        co_svc.create(user=request.user, title=request.POST.get('title', ''), amount=request.POST.get('amount'),
                      effective_date=_date(request.POST.get('effective_date')),
                      description=request.POST.get('description', ''), **target)
    except co_svc.ChangeOrderError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Change order drafted. Send it to the customer for approval.')
    return _back(request, back)


def _change_order(request, pk):
    from .models import ChangeOrder
    _staff(request)
    co = get_object_or_404(ChangeOrder.objects.select_related('client_org', 'project', 'contract'), pk=pk)
    if not _is_reachable(request, co.client_org_id):
        raise PermissionDenied
    _require_org_perm(request, co.client_org_id, BILLING_PERM)
    back = ('psa:project_billing', co.project_id) if co.project_id else ('psa:contract_detail', co.contract_id)
    return co, back


def _co_dispatch(request, co, action):
    from .billing import change_orders as svc
    note = request.POST.get('note', '')
    if action == 'submit':
        return svc.submit(co, request.user), 'Sent to the customer for approval.'
    if action == 'record':
        svc.record_decision(co, request.user, approved=request.POST.get('decision') == 'approve', note=note)
        return co, 'Customer decision recorded.'
    if action == 'revise':
        new = svc.revise(co, request.user, title=request.POST.get('title') or None,
                         amount=request.POST.get('amount') or None,
                         effective_date=_date(request.POST.get('effective_date')),
                         description=request.POST.get('description') if 'description' in request.POST else None)
        return new, f'Revision {new.number} created.'
    if action == 'withdraw':
        return svc.withdraw(co, request.user, note), 'Change order withdrawn.'
    if action == 'resolve':
        svc.resolve_dispute(co, request.user, reinstate=request.POST.get('outcome') == 'reinstate', note=note)
        return co, 'Dispute resolved.'
    if action == 'amendment':
        doc = svc.create_amendment(co, request.user)
        return co, f'Amendment {doc.reference} drafted in Contracts.'
    raise PermissionDenied


@login_required
@require_psa_enabled
@require_write
@require_POST
def change_order_action(request, pk, action):
    from .billing.change_orders import ChangeOrderError
    co, back = _change_order(request, pk)
    try:
        _co, msg = _co_dispatch(request, co, action)
    except ChangeOrderError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, msg)
    return _back(request, back)


def quote_detail_context(request, item, line_items):
    """Extra context for psa/quote_detail.html (options, totals, margin,
    revisions, schedule). Margin only for staff who may see it."""
    from accounts.permission_utils import has_perm_for_org

    from . import quote_options as qo
    from .quote_revisions import revision_chain
    rows = qo.lines(item)
    staff = _is_msp_staff(request)
    margin = qo.quote_margin(item, rows) if staff and _may_see_margin(request, item.client_org_id) else None
    if margin is not None:
        below = {li.pk for li in margin['below_lines']}
        for li in rows:
            li.margin_info = margin['per_line'].get(li.pk)
            li.below_minimum = li.pk in below
    return {
        'q_totals': qo.totals(item, rows),
        'q_has_options': qo.has_options(item, rows),
        'q_option_rows': rows,
        'q_group_kinds': item.line_items.model.GROUP_KINDS,
        'q_margin': margin,
        'q_send_state': qo.send_state(item) if staff else None,
        'q_revisions': revision_chain(item) if staff else [],
        'q_schedule': list(item.billing_schedule.select_related('invoice')) if staff else [],
        'q_can_schedule': staff and has_perm_for_org(request.user, item.client_org_id, BILLING_PERM),
        'q_is_staff': staff,
    }
