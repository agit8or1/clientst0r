"""Quote and invoice PDFs, customer email and document view notices."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.shortcuts import get_object_or_404, redirect, render
from ..models import Quote, QuoteSignature
from core.middleware import get_request_organization
from core.tenancy import is_cross_tenant_user
from core.decorators import require_write
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from audit.models import AuditLog
from django.utils import timezone
from django.core.exceptions import PermissionDenied
from audit.guard import audited_export
from django.http import Http404
from ._common import _client_ip, _is_msp_staff, _quote_scope, _require_org_perm, _require_quote_writer, _staff_or_403
from .invoices import _invoices_for_customer, _require_invoice_view


# ---------------------------------------------------------------------------
# Phase 9 — PDF downloads + customer email for quotes and invoices
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def quote_pdf(request, pk):
    from django.http import HttpResponse
    from ..pdf import render_quote_pdf
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    from core.portal_surface import portal_absolute_url
    sign_url = portal_absolute_url(
        f'/portal/quote/{quote.customer_token}/sign/', request
    ) if quote.customer_token and quote.status not in ('accepted', 'rejected') else ''
    pdf_bytes = render_quote_pdf(quote, sign_url=sign_url)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{quote.quote_number}.pdf"'
    return resp


@login_required
@require_psa_enabled
def invoice_pdf(request, pk):
    from django.http import HttpResponse
    # `Invoice` is not in the module-level imports; without this the PDF
    # view raised NameError on every call.
    from ..models import Invoice
    from ..pdf import render_invoice_pdf
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs.select_related('client_org', 'organization')),
                                pk=pk)
    _require_invoice_view(request, invoice)
    pdf_bytes = render_invoice_pdf(invoice, detail=request.GET.get('detail') == '1')
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{invoice.invoice_number}.pdf"'
    return resp


def _quote_email_blocked(request, quote) -> bool:
    """103.5 / 103.6: no e-mail (with its sign link) before the internal
    approval a low margin or a revision of a signed quote needs, and none
    for a replaced or expired revision. Adds the message; True = stop."""
    from .quotes import _send_approval_missing
    if quote.status in ('superseded', 'expired'):
        messages.error(request, f'Quote {quote.quote_number} is {quote.get_status_display().lower()}; '
                                'e-mail its latest revision instead.')
        return True
    return quote.status in ('draft', 'sent') and _send_approval_missing(request, quote)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def quote_email(request, pk):
    from ..pdf import email_quote
    _require_quote_writer(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    _require_org_perm(request, quote.organization_id, 'crm_manage_pipeline')
    _require_org_perm(request, quote.organization_id, 'quotes_send')  # 64.8
    recipient = (request.POST.get('recipient') or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid recipient email.')
        return redirect('psa:quote_list')
    if _quote_email_blocked(request, quote):
        return redirect('psa:quote_detail', pk=quote.pk)
    if quote.status == 'draft':
        from customer360.standards import blocking_findings, blocking_message
        _blocking = blocking_findings('quote', quote)
        if _blocking:
            messages.error(request, blocking_message(_blocking))
            return redirect('psa:quote_detail', pk=quote.pk)
        from tax.document_hooks import gate_send
        if not gate_send(quote, request):
            return redirect('psa:quote_detail', pk=quote.pk)
        quote.refresh_from_db()
    try:
        ok = email_quote(quote, recipient=recipient, subject=subject, body=body, request=request)
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:quote_list')
    if ok:
        # Mark sent if it was draft
        if quote.status == 'draft':
            quote.status = 'sent'
            quote.sent_at = timezone.now()
            quote.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=quote.organization,
            object_type='psa.Quote', object_id=quote.pk,
            object_repr=quote.quote_number,
            description=f'Emailed quote {quote.quote_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent quote {quote.quote_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:quote_list')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_email(request, pk):
    # `Invoice` is not in the module-level import list; without this the view
    # raised NameError on every call.
    from ..models import Invoice
    from ..pdf import email_invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    # Bounded to a customer user's own customers even when no customer is
    # selected, and sending needs billing_send_invoices for the customer.
    invoice = get_object_or_404(_invoices_for_customer(request, qs.select_related('client_org', 'organization')),
                                pk=pk)
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, 'billing_send_invoices')
            or has_perm_for_org(request.user, invoice.organization_id, 'billing_send_invoices')):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    recipient = (request.POST.get('recipient') or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid recipient email.')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    # The approval gate covers sending, not only the accounting push: an
    # invoice held for approval must not reach the customer by email either.
    if invoice.requires_approval:
        messages.error(
            request,
            f'Invoice {invoice.invoice_number} requires approval before it can '
            f'be sent ({invoice.approval_reason or "no reason given"}).')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if invoice.status == 'draft':
        from tax.document_hooks import gate_send
        if not gate_send(invoice, request):
            return redirect('psa:invoice_detail', pk=invoice.pk)
        invoice.refresh_from_db()
    try:
        ok = email_invoice(invoice, recipient=recipient, subject=subject, body=body, request=request,
                           public_link=request.POST.get('public_link') == 'on')
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if ok:
        if invoice.status == 'draft':
            invoice.status = 'sent'
            invoice.sent_at = timezone.now()
            invoice.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=invoice.organization,
            object_type='psa.Invoice', object_id=invoice.pk,
            object_repr=invoice.invoice_number,
            description=f'Emailed invoice {invoice.invoice_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent invoice {invoice.invoice_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_psa_enabled
@audited_export('quote_signature_evidence', object_type='psa.Quote')
def quote_signature_evidence(request, pk):
    """ZIP of what the customer signed: content.json (the quote exactly as
    signed), quote.pdf, signature.png, evidence.json and SHA256SUMS. MSP
    staff only, same customer scoping as the quote page."""
    import base64
    import hashlib
    import io
    import zipfile
    from django.http import HttpResponse
    _staff_or_403(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    sig = get_object_or_404(QuoteSignature, quote=item)
    if not sig.is_bound:
        raise Http404('This signature was recorded before signatures were bound to a quote revision.')
    files = {'content.json': sig.content_json.encode('utf-8'), 'evidence.json': sig.evidence_json()}
    if sig.pdf:
        files['quote.pdf'] = bytes(sig.pdf)
    if sig.signature_data.startswith('data:image/png;base64,'):
        try:
            files['signature.png'] = base64.b64decode(sig.signature_data.split(',', 1)[1])
        except Exception:  # noqa: BLE001
            pass
    sums = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in sorted(files.items()))
    sums += f'# content.json sha256 = content_hash {sig.content_hash}\n'
    sums += f'# evidence.json sha256 = evidence_hash {sig.evidence_hash}\n'
    if sig.pdf_hash:
        sums += f'# quote.pdf sha256 = pdf_hash {sig.pdf_hash}\n'
    files['SHA256SUMS'] = sums.encode('utf-8')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    AuditLog.log(user=request.user, action='export', organization=item.organization,
                 object_type='psa.QuoteSignature', object_id=sig.pk, object_repr=item.quote_number,
                 description=f'Downloaded signature evidence for quote {item.quote_number}',
                 ip_address=_client_ip(request), path=request.path)
    response = HttpResponse(buf.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{item.quote_number}-signature-evidence.zip"'
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def doc_view_notices(request):
    """Quotes and invoices the signed-in user created that a customer has
    opened (psa.DocumentViewNotice, written by psa.doc_views.notify_owner).
    The bell counts the unread ones (cached for up to a minute); POST marks
    them all read. Each row links
    to the document's own page, which applies its usual access checks."""
    if not _is_msp_staff(request):
        raise PermissionDenied
    from ..models import DocumentViewNotice
    mine = DocumentViewNotice.objects.filter(user=request.user)
    if request.method == 'POST':
        mine.filter(read_at__isnull=True).update(read_at=timezone.now())
        return redirect('psa:doc_view_notices')
    rows = list(mine.order_by('-created_at')[:100])
    for n in rows:
        n.url_name = 'psa:quote_detail' if n.doc_type == 'quote' else 'psa:invoice_detail'
    return render(request, 'psa/doc_view_notices.html', {
        'rows': rows, 'unread': sum(1 for n in rows if n.read_at is None)})
