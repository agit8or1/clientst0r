"""Accounting connections, OAuth, customer links, webhooks and the sync queue.

integrations.views.accounting: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.urls import reverse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST, require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.http import Http404, JsonResponse, HttpResponse
from django.core.exceptions import PermissionDenied
from ..models import AccountingConnection
from core.safe_redirect import redirect_to_current_path
from ..ownership import can_manage_platform
from audit.guard import audited_change
import secrets as _secrets
from .common import logger


@login_required
@user_passes_test(can_manage_platform)
def accounting_list(request):
    from ..provider_catalog import ACCOUNTING
    from ..models import AccountingAuditLog, InvoicePushAttempt
    rows = list(AccountingConnection.objects.select_related('organization').order_by('name'))
    return render(request, 'integrations/accounting_list.html', {
        'connections': rows,
        'has_removed_history': (AccountingAuditLog.objects.filter(connection__isnull=True).exists()
                                or InvoicePushAttempt.objects.filter(connection__isnull=True).exists()),
        'category': ACCOUNTING,
        'provider_tiles': ACCOUNTING.tiles(rows),
    })


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_create(request):
    """The old generic "Add" URL. GET opens the provider picker (or, with
    ?provider=, that provider's screen); a POST naming a provider_type is
    still accepted and handled as that provider's screen."""
    from ..provider_catalog import ACCOUNTING
    from ..provider_screens import redirect_to_picker
    if request.method != 'POST':
        return redirect_to_picker(request, ACCOUNTING)
    spec = ACCOUNTING.get(request.POST.get('provider_type') or '')
    if spec is None:
        messages.error(request, 'Unsupported accounting provider.')
        return redirect('integrations:accounting_list')
    return _accounting_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_provider_new(request, provider):
    """One accounting provider's own configuration screen (new connection)."""
    from ..provider_catalog import ACCOUNTING
    spec = ACCOUNTING.get(provider)
    if spec is None:
        raise Http404('Unknown accounting provider')
    return _accounting_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_edit(request, pk):
    return _accounting_form(request, pk=pk)


def _parse_item_mappings(text):
    """'GL code = provider item id' per line -> ([(code, item_id)], errors)."""
    rows, errors, seen = [], [], set()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if '=' not in line:
            errors.append(f'line {n}: expected "GL code = item id"')
            continue
        code, item_id = (p.strip() for p in line.split('=', 1))
        if not code or not item_id or len(code) > 40 or len(item_id) > 120:
            errors.append(f'line {n}: GL code and item id are both required')
            continue
        if code in seen:
            errors.append(f'line {n}: GL code {code} listed twice')
            continue
        seen.add(code)
        rows.append((code, item_id))
    return rows, errors


def _save_item_mappings(connection, rows):
    from ..models import AccountingItemMapping
    wanted = dict(rows)
    AccountingItemMapping.objects.filter(connection=connection).exclude(
        gl_account_code__in=list(wanted)).delete()
    for code, item_id in wanted.items():
        AccountingItemMapping.objects.update_or_create(
            connection=connection, gl_account_code=code,
            defaults={'provider_item_id': item_id})


def _accounting_form(request, pk, spec=None):
    """The configuration screen of one accounting provider.

    The provider comes from the URL (new) or the stored connection (edit),
    never from the posted form, and only the fields that provider uses are
    read and saved: a field that is not on its screen keeps its value.
    """
    from core.models import Organization
    from ..provider_catalog import ACCOUNTING

    item = get_object_or_404(AccountingConnection, pk=pk) if pk else None
    if item is not None:
        spec = ACCOUNTING.for_connection(item)
    provider_type = spec.key

    if request.method == 'POST':
        post = request.POST
        org_id = post.get('organization') or ''
        name = (post.get('name') or '').strip()
        client_id = (post.get('client_id') or '').strip()
        client_secret = (post.get('client_secret') or '').strip()
        is_active = post.get('is_active') == 'on'
        sync_enabled = post.get('sync_enabled') == 'on'

        stored = (item.get_credentials() or {}) if item is not None else {}
        missing = ACCOUNTING.missing_required(spec, post, creating=item is None,
                                              stored={k: bool(stored.get(k)) for k in spec.secrets})
        if missing:
            messages.error(request, f'{spec.label}: required: ' + ', '.join(missing) + '.')
            return redirect_to_current_path(request)

        # Blank owner = platform-owned (data is assigned by mapping). Moving
        # an existing connection between a customer and the platform goes
        # through "Make platform-owned", which keeps assigned data in place.
        org = None
        if org_id:
            try:
                org = Organization.objects.get(pk=org_id, is_active=True)
            except (Organization.DoesNotExist, ValueError):
                messages.error(request, 'Pick a valid owner.')
                return redirect_to_current_path(request)
        if item is not None and (item.organization_id is None) != (org is None):
            messages.error(request, 'To move this connection to or from the platform, use "Make platform-owned" '
                                    'on the Integrations page in global view.')
            return redirect_to_current_path(request)

        if item is None:
            item = AccountingConnection(organization=org, provider_type=provider_type, name=name)
        else:
            item.organization = org
            item.name = name
        item.is_active = is_active
        item.sync_enabled = sync_enabled
        if spec.uses('default_tax_rate'):
            try:
                item.default_tax_rate = post.get('default_tax_rate') or 0
            except (TypeError, ValueError):
                item.default_tax_rate = 0
        # Posting targets (71.2 / 71.3 / 71.6). These were posted by the form
        # but, through a merge slip, read by the distributor form instead.
        if spec.uses('default_item_id'):
            item.default_item_id = (post.get('default_item_id') or '').strip()[:120]
        if spec.uses('payment_account_code'):
            item.payment_account_code = (post.get('payment_account_code') or '').strip()[:40]
        if spec.uses('bill_expense_account_code'):
            item.bill_expense_account_code = (post.get('bill_expense_account_code') or '').strip()[:40]
        mapping_lines = None
        if spec.uses('item_mappings'):
            mapping_lines, mapping_errors = _parse_item_mappings(post.get('item_mappings') or '')
            if mapping_errors:
                messages.error(request, 'Item mappings not saved: ' + '; '.join(mapping_errors))
                return redirect_to_current_path(request)

        creds = item.get_credentials() or {}
        if client_id:
            creds['client_id'] = client_id
        if client_secret:
            creds['client_secret'] = client_secret
        # 71.7: the provider's webhook verifier token / webhooks key. Kept
        # encrypted with the other credentials; blank keeps the stored one.
        if spec.uses('webhook_key'):
            webhook_key = (post.get('webhook_key') or '').strip()
            if webhook_key:
                creds['webhook_key'] = webhook_key[:200]
            if post.get('clear_webhook_key') == 'on':
                creds.pop('webhook_key', None)
        item.set_credentials(creds)
        item.save()
        if mapping_lines is not None:
            _save_item_mappings(item, mapping_lines)

        from audit.models import AuditLog
        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=org,
            object_type='integrations.AccountingConnection', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} accounting connection {item.name} ({spec.label})',
            path=request.path,
        )
        if spec.auth == 'oauth2':
            messages.success(request, f'Saved "{item.name}". Click Connect to start the OAuth flow.')
        else:
            messages.success(request, f'Saved "{item.name}".')
        return redirect('integrations:accounting_list')

    mappings_text = ''
    if item is not None and spec.uses('item_mappings'):
        mappings_text = '\n'.join(
            f'{m.gl_account_code} = {m.provider_item_id}'
            for m in item.item_mappings.all())
    webhook_url = ''
    has_webhook_key = False
    if item is not None and spec.uses('webhook_key') and item.provider_type in ('quickbooks_online', 'xero'):
        webhook_url = request.build_absolute_uri(
            reverse('integrations:accounting_webhook', args=[item.provider_type, item.pk]))
        has_webhook_key = bool((item.get_credentials() or {}).get('webhook_key'))
    stored = (item.get_credentials() or {}) if item is not None else {}
    return render(request, 'integrations/accounting_form.html', ACCOUNTING.screen_context(
        spec,
        item=item,
        webhook_url=webhook_url,
        has_webhook_key=has_webhook_key,
        has_secret={k: bool(stored.get(k)) for k in spec.secrets},
        item_mappings_text=mappings_text,
        organizations=Organization.objects.filter(is_active=True).order_by('name'),
        redirect_uri=(request.build_absolute_uri(reverse('integrations:accounting_oauth_callback'))
                      if spec.auth == 'oauth2' else ''),
    ))


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def accounting_delete(request, pk):
    item = get_object_or_404(AccountingConnection, pk=pk)
    if request.method == 'POST':
        name = item.name
        item.delete()
        messages.success(request, f'Deleted "{name}".')
        return redirect('integrations:accounting_list')
    return render(request, 'integrations/accounting_confirm_delete.html', {'item': item})


@login_required
@user_passes_test(can_manage_platform)
@require_POST
def accounting_sync_now(request, pk):
    """Phase 44.3 (v3.17.531): run the sync on demand.

    The RMM and PSA connection pages have had a sync action for releases; the
    accounting page never did, so the only way to pull anything was a shell.
    """
    from django.core.management import call_command
    from io import StringIO

    item = get_object_or_404(AccountingConnection, pk=pk)
    if not (item.is_active and item.sync_enabled):
        messages.error(
            request,
            f'"{item.name}" is inactive or has sync disabled — enable it first.')
        return redirect('integrations:accounting_list')

    out, err = StringIO(), StringIO()
    try:
        call_command('accounting_sync', connection=item.pk,
                     stdout=out, stderr=err, verbosity=1)
    except Exception as exc:
        messages.error(request, f'Sync failed: {exc}')
        return redirect('integrations:accounting_list')

    item.refresh_from_db()
    if item.last_sync_status == 'ok':
        messages.success(request, f'Sync finished. {out.getvalue().strip()[:400]}')
    elif item.last_sync_status == 'attention':
        messages.warning(
            request, f'Sync finished; needs attention: {item.last_error[:600]}')
    else:
        messages.warning(
            request,
            f'Sync finished with errors: {item.last_error[:400] or err.getvalue()[:400]}')
    return redirect('integrations:accounting_list')


@login_required
@user_passes_test(can_manage_platform)
def accounting_customers(request, pk):
    """Phase 44.1 (v3.17.531): the customer mapping, now that it is queryable.

    Before this the organization -> provider-customer map was a dict inside the
    connection's encrypted credentials, so there was nothing to show. It is now
    a table, and an operator can see which clients are linked, which are not,
    and pull in customers that already exist provider-side.
    """
    from ..models import AccountingCustomerLink
    from core.models import Organization

    item = get_object_or_404(AccountingConnection, pk=pk)
    links = AccountingCustomerLink.objects.filter(
        connection=item).select_related('client_org').order_by('display_name')
    linked_ids = set(links.values_list('client_org_id', flat=True))

    return render(request, 'integrations/accounting_customers.html', {
        'item': item,
        'links': links,
        # Clients with no mapping yet — the gap an operator actually wants to see.
        'unlinked': Organization.objects.filter(
            is_active=True).exclude(pk__in=linked_ids).order_by('name')[:200],
    })


@login_required
@user_passes_test(can_manage_platform)
@require_POST
def accounting_pull_customers(request, pk):
    """Import provider customers and link them to organizations by name."""
    from integrations.providers.accounting import get_accounting_provider

    item = get_object_or_404(AccountingConnection, pk=pk)
    provider = get_accounting_provider(item)
    if provider is None:
        messages.error(request, 'Provider class not registered.')
        return redirect('integrations:accounting_customers', pk=pk)

    try:
        result = provider.pull_customers()
    except Exception as exc:
        messages.error(request, f'Pull failed: {exc}')
        return redirect('integrations:accounting_customers', pk=pk)

    if not result.get('success'):
        messages.error(request, f"Pull failed: {result.get('error', 'unknown')}")
        return redirect('integrations:accounting_customers', pk=pk)

    unmatched = result.get('unmatched') or []
    messages.success(
        request,
        f"Linked {result.get('linked', 0)} customer(s); "
        f"{result.get('already_linked', 0)} already linked.")
    if unmatched:
        # Named rather than counted: the operator has to decide what each one is,
        # and a bare number gives them nothing to act on.
        shown = ', '.join(unmatched[:10])
        more = f' (+{len(unmatched) - 10} more)' if len(unmatched) > 10 else ''
        messages.warning(
            request,
            f'No matching client for: {shown}{more}. '
            f'Rename the client here to match, or ignore.')
    return redirect('integrations:accounting_customers', pk=pk)


@login_required
@user_passes_test(can_manage_platform)
@require_POST
def accounting_push_customer(request, pk, org_pk):
    """Create or update one client in the accounting system."""
    from integrations.providers.accounting import get_accounting_provider
    from core.models import Organization

    item = get_object_or_404(AccountingConnection, pk=pk)
    client_org = get_object_or_404(Organization, pk=org_pk)
    provider = get_accounting_provider(item)
    if provider is None:
        messages.error(request, 'Provider class not registered.')
        return redirect('integrations:accounting_customers', pk=pk)

    try:
        result = provider.push_customer(client_org)
    except Exception as exc:
        messages.error(request, f'Push failed: {exc}')
        return redirect('integrations:accounting_customers', pk=pk)

    if result.get('success'):
        verb = 'Created' if result.get('created') else 'Updated'
        messages.success(request, f'{verb} {client_org.name} '
                                  f"(id {result.get('customer_id')}).")
    else:
        messages.error(request, f"Push failed: {result.get('error', 'unknown')}")
    return redirect('integrations:accounting_customers', pk=pk)


@login_required
@user_passes_test(can_manage_platform)
def accounting_audit_log(request, pk):
    """Phase 27 v2 (v3.17.260): show every recorded interaction with a
    given accounting connection. Supports a simple `?ok=fail|ok` filter
    plus pagination via Django Paginator (50/page)."""
    from ..models import AccountingAuditLog
    from django.core.paginator import Paginator

    item = get_object_or_404(AccountingConnection, pk=pk)
    qs = AccountingAuditLog.objects.filter(connection=item).order_by('-created_at')
    ok_filter = request.GET.get('ok') or ''
    if ok_filter == 'ok':
        qs = qs.filter(success=True)
    elif ok_filter == 'fail':
        qs = qs.filter(success=False)

    paginator = Paginator(qs, 50)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'integrations/accounting_audit_log.html', {
        'item': item,
        'page_obj': page_obj,
        'ok_filter': ok_filter,
        'total': qs.count(),
    })


@login_required
@user_passes_test(can_manage_platform)
def accounting_removed_history(request):
    """Roadmap 117.78: the audit log and invoice push attempts of accounting
    connections that were deleted. They are billing and audit history and are
    kept, with the connection's name and provider; read-only."""
    from django.core.paginator import Paginator

    from ..models import AccountingAuditLog, InvoicePushAttempt
    logs = AccountingAuditLog.objects.filter(connection__isnull=True).order_by('-created_at')
    attempts = (InvoicePushAttempt.objects.filter(connection__isnull=True)
                .select_related('invoice').order_by('-requested_at'))
    return render(request, 'integrations/accounting_removed_history.html', {
        'page_obj': Paginator(logs, 50).get_page(request.GET.get('page')),
        'log_total': logs.count(),
        'attempts': attempts[:200],
        'attempt_total': attempts.count(),
    })


@login_required
@user_passes_test(can_manage_platform)
def accounting_test(request, pk):
    from ..providers.accounting import get_accounting_provider
    item = get_object_or_404(AccountingConnection, pk=pk)
    provider = get_accounting_provider(item)
    if provider is None:
        return JsonResponse({'ok': False, 'error': 'No provider for this type'})
    try:
        ok = provider.test_connection()
    except Exception as e:
        return JsonResponse({'ok': False, 'error': public_error(e, 'Connection test failed')})
    return JsonResponse({'ok': bool(ok)})


@login_required
@user_passes_test(can_manage_platform)
def accounting_connect(request, pk):
    """Initiate OAuth — redirect the user to the provider's authorize URL."""
    from ..providers.accounting import get_accounting_provider
    item = get_object_or_404(AccountingConnection, pk=pk)
    provider = get_accounting_provider(item)
    if provider is None:
        messages.error(request, 'Unknown provider.')
        return redirect('integrations:accounting_list')

    # Generate + persist a CSRF state token.
    state = _secrets.token_urlsafe(32)
    request.session[f'oauth_state_{item.pk}'] = state
    redirect_uri = request.build_absolute_uri(
        '/integrations/accounting/oauth/callback/'
    )
    request.session['oauth_pending_pk'] = item.pk
    try:
        url = provider.build_authorize_url(state=state, redirect_uri=redirect_uri)
    except Exception as exc:
        messages.error(request, f'OAuth setup failed: {exc}')
        return redirect('integrations:accounting_edit', pk=item.pk)
    from django.shortcuts import redirect as _redirect
    return _redirect(url)


@login_required
@audited_change('integration_settings_change', methods=('GET',))
def accounting_oauth_callback(request):
    """Receive the OAuth callback from QuickBooks Online / Xero / etc."""
    from ..providers.accounting import get_accounting_provider
    if not can_manage_platform(request.user):
        raise PermissionDenied()
    pk = request.session.get('oauth_pending_pk')
    if not pk:
        messages.error(request, 'No pending OAuth flow.')
        return redirect('integrations:accounting_list')
    item = get_object_or_404(AccountingConnection, pk=pk)
    expected_state = request.session.get(f'oauth_state_{pk}', '')
    state = request.GET.get('state', '')
    if not expected_state or expected_state != state:
        messages.error(request, 'OAuth state mismatch — abort.')
        return redirect('integrations:accounting_list')

    code = request.GET.get('code') or ''
    realm_id = request.GET.get('realmId') or ''  # QBO-specific param
    if not code:
        messages.error(request, f'OAuth callback missing code: {request.GET.get("error", "")}')
        return redirect('integrations:accounting_edit', pk=item.pk)

    provider = get_accounting_provider(item)
    redirect_uri = request.build_absolute_uri('/integrations/accounting/oauth/callback/')
    try:
        provider.handle_callback(code=code, redirect_uri=redirect_uri, realm_id=realm_id or None)
    except Exception as exc:
        messages.error(request, f'OAuth completion failed: {exc}')
        return redirect('integrations:accounting_edit', pk=item.pk)

    # Clean up session keys
    for k in [f'oauth_state_{pk}', 'oauth_pending_pk']:
        request.session.pop(k, None)

    messages.success(request, f'Connected to {item.get_provider_type_display()}.')
    return redirect('integrations:accounting_list')


# Phase 71.7 / 71.8 / 71.10 — accounting webhooks, sync queue, integrity
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(['POST'])
def accounting_webhook(request, provider_type, pk):
    """QuickBooks Online / Xero webhook receiver (no sign-in).

    The provider's HMAC-SHA256 signature over the whole body is the only
    credential; an unknown connection, a connection with no webhook key and a
    bad signature all answer 401 with an empty body (Xero's intent-to-receive
    check requires exactly that), and nothing is stored. A verified delivery
    answers 200 at once; the refresh it asks for runs in the queue worker.
    """
    from api_access import webhook_guard as _wg
    from ..services import accounting_webhooks as hooks
    try:
        raw_body = _wg.read_body(request, 1024 * 1024)
    except _wg.Refused as exc:
        return HttpResponse(status=exc.status)
    conn = AccountingConnection.objects.filter(
        pk=pk, provider_type=provider_type, is_active=True).first()
    if conn is None or not hooks.verify(conn, request.headers, raw_body):
        logger.warning('Accounting webhook refused for %s connection %s: unknown connection '
                       'or invalid signature', provider_type, pk)
        return HttpResponse(status=401)
    receiver = f'accounting:{conn.pk}'
    if not _wg.claim(receiver, raw_body, False):
        return HttpResponse(status=200)       # redelivery: acknowledged, not reprocessed
    try:
        hooks.handle(conn, raw_body)
    except ValueError:
        _wg.release(receiver, raw_body)
        return HttpResponse(status=400)
    except Exception:
        _wg.release(receiver, raw_body)
        logger.exception('Accounting webhook processing failed for connection %s', conn.pk)
        return HttpResponse(status=500)
    return HttpResponse(status=200)


def _require_accounting_staff(request):
    """Platform administrators (can_manage_platform) — the same people the
    accounting connection pages are for (117.44). Customer users never."""
    if not can_manage_platform(request.user):
        raise PermissionDenied('Accounting sync is available to MSP staff only.')


_QUEUE_FILTERS = {
    'open': ('queued', 'running', 'retry'),
    'review': ('dead',),
    'done': ('succeeded', 'cancelled', 'resolved'),
}


@login_required
def accounting_queue(request):
    """71.8 / 71.10: the accounting outbox — what is waiting, retrying or needs
    review — plus the duplicate-detection report. Reads only local tables."""
    _require_accounting_staff(request)
    from django.core.paginator import Paginator
    from ..models import AccountingSyncJob, AccountingWebhookEvent
    from ..services.accounting_queue import integrity_report

    jobs = AccountingSyncJob.objects.select_related('connection', 'invoice', 'payment')
    state = request.GET.get('state') or 'open'
    if state in _QUEUE_FILTERS:
        jobs = jobs.filter(state__in=_QUEUE_FILTERS[state])
    else:
        state = 'all'
    connection = None
    conn_id = request.GET.get('connection') or ''
    if conn_id.isdigit():
        connection = AccountingConnection.objects.filter(pk=int(conn_id)).first()
        if connection is not None:
            jobs = jobs.filter(connection=connection)
    kind = request.GET.get('kind') or ''
    if kind in dict(AccountingSyncJob.KINDS):
        jobs = jobs.filter(kind=kind)
    else:
        kind = ''
    page = Paginator(jobs.order_by('-created_at', '-pk'), 50).get_page(request.GET.get('page'))
    counts = {k: AccountingSyncJob.objects.filter(state__in=v).count()
              for k, v in _QUEUE_FILTERS.items()}
    return render(request, 'integrations/accounting_queue.html', {
        'page_obj': page,
        'state': state,
        'kind': kind,
        'kinds': AccountingSyncJob.KINDS,
        'connection': connection,
        'connections': AccountingConnection.objects.order_by('name'),
        'counts': counts,
        'report': integrity_report(connection),
        'webhook_events': AccountingWebhookEvent.objects.select_related('connection')[:10],
    })


def _queue_redirect(request):
    from core.safe_redirect import safe_next
    return redirect(safe_next(request, request.POST.get('next') or '',
                              reverse('integrations:accounting_queue')))


@login_required
@require_POST
def accounting_queue_process(request):
    """Run due jobs now (the scheduler does this every five minutes)."""
    _require_accounting_staff(request)
    from ..services.accounting_queue import enqueue_pending_payment_posts, process_due
    queued = enqueue_pending_payment_posts()
    counts = process_due(limit=25)
    messages.info(request, f'Queued {queued} payment post(s); ran {counts["run"]} job(s): '
                           f'{counts.get("succeeded", 0)} succeeded, {counts.get("retry", 0)} '
                           f'waiting to retry, {counts.get("dead", 0)} need review.')
    return _queue_redirect(request)


@login_required
@require_POST
def accounting_job_action(request, pk, action):
    """Retry now / cancel / mark resolved on one job (audited)."""
    _require_accounting_staff(request)
    from audit.models import AuditLog
    from ..models import AccountingSyncJob
    from ..services.accounting_queue import close_job, retry_job, run_job

    job = get_object_or_404(AccountingSyncJob, pk=pk)
    note = (request.POST.get('note') or '').strip()[:500]
    if action == 'retry':
        ok = retry_job(job, user=request.user)
        if ok:
            ran = run_job(job, force=True)
            job = ran or job
            job.refresh_from_db()
            messages.info(request, f'Job #{job.pk}: {job.get_state_display()}'
                                   + (f' — {job.last_error[:300]}' if job.last_error else ''))
        else:
            messages.error(request, f'Job #{job.pk} is {job.get_state_display().lower()}; '
                                    f'it cannot be retried.')
    elif action in ('cancel', 'resolve'):
        if action == 'resolve' and not note:
            messages.error(request, 'Say what was done by hand before marking it resolved.')
            return _queue_redirect(request)
        target = AccountingSyncJob.STATE_CANCELLED if action == 'cancel' else AccountingSyncJob.STATE_RESOLVED
        ok = close_job(job, target, user=request.user, note=note)
        if ok:
            messages.success(request, f'Job #{job.pk} {job.get_state_display().lower()}.')
        else:
            messages.error(request, f'Job #{job.pk} is {job.get_state_display().lower()}; '
                                    f'nothing changed.')
    else:
        raise Http404()
    if ok:
        AuditLog.log(
            user=request.user, action='update', organization=job.organization,
            object_type='integrations.AccountingSyncJob', object_id=job.pk,
            object_repr=f'{job.get_kind_display()} #{job.pk}',
            description=f'Accounting sync job #{job.pk} ({job.kind}): {action}'
                        + (f' — {note}' if note else ''),
            path=request.path,
        )
    return _queue_redirect(request)
