"""Distributor connections, pricing, stock checks and webhooks.

integrations.views.distributors: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.http import Http404, JsonResponse
from core.safe_redirect import redirect_to_current_path
from ..ownership import can_manage_platform
from core.credential_destination import (audit_destination_change, destination_changes,
                                     secrets_to_reenter, REENTER_MESSAGE)
from audit.guard import audited_change


# ---------------------------------------------------------------------------
# Distributors (Workstream 8)
# ---------------------------------------------------------------------------

@login_required
@user_passes_test(can_manage_platform)
def distributor_list(request):
    from ..models import DistributorConnection
    from ..provider_catalog import DISTRIBUTORS
    rows = list(DistributorConnection.objects.select_related('organization').order_by('name'))
    return render(request, 'integrations/distributor_list.html', {
        'connections': rows,
        'category': DISTRIBUTORS,
        'provider_tiles': DISTRIBUTORS.tiles(rows),
    })


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_create(request):
    """The old generic "Add" URL: GET opens the provider picker (or the
    ?provider= screen); a POST naming a provider_type is still handled as that
    provider's screen."""
    from ..provider_catalog import DISTRIBUTORS
    from ..provider_screens import redirect_to_picker
    if request.method != 'POST':
        return redirect_to_picker(request, DISTRIBUTORS)
    spec = DISTRIBUTORS.get(request.POST.get('provider_type') or '')
    if spec is None:
        messages.error(request, 'Unsupported distributor provider.')
        return redirect('integrations:distributor_list')
    return _distributor_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_provider_new(request, provider):
    """One distributor's own configuration screen (new connection)."""
    from ..provider_catalog import DISTRIBUTORS
    spec = DISTRIBUTORS.get(provider)
    if spec is None:
        raise Http404('Unknown distributor')
    return _distributor_form(request, pk=None, spec=spec)


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_edit(request, pk):
    return _distributor_form(request, pk=pk)


def _distributor_form(request, pk, spec=None):
    """The configuration screen of one distributor. The provider comes from
    the URL (new) or the stored connection (edit); only the fields that
    provider uses are read and saved."""
    from ..models import DistributorConnection
    from core.models import Organization
    from ..provider_catalog import DISTRIBUTORS

    item = get_object_or_404(DistributorConnection, pk=pk) if pk else None
    if item is not None:
        spec = DISTRIBUTORS.for_connection(item)
    provider_type = spec.key

    def _stored():
        if item is None:
            return {}
        creds = item.get_credentials() or {}
        out = {k: bool(creds.get(k)) for k in ('client_id', 'client_secret', 'customer_number')}
        out['webhook_secret'] = bool(item.encrypted_webhook_secret)
        return out

    def _render(**extra):
        creds = (item.get_credentials() or {}) if item is not None and item.pk else {}
        return render(request, 'integrations/distributor_form.html', DISTRIBUTORS.screen_context(
            spec, item=item, has_secret=_stored() if item is not None and item.pk else {},
            country=creds.get('country', ''),
            organizations=Organization.objects.filter(is_active=True).order_by('name'), **extra))

    if request.method == 'POST':
        post = request.POST
        org_id = post.get('organization') or ''
        name = (post.get('name') or '').strip()
        base_url = (post.get('base_url') or '').strip()
        client_id = (post.get('client_id') or '').strip()
        client_secret = (post.get('client_secret') or '').strip()
        customer_number = (post.get('customer_number') or '').strip()
        country = (post.get('country') or '').strip().upper()
        webhook_secret = (post.get('webhook_secret') or '').strip()
        is_active = post.get('is_active') == 'on'
        sync_enabled = post.get('sync_enabled') == 'on'

        missing = DISTRIBUTORS.missing_required(spec, post, creating=item is None, stored=_stored())
        if missing:
            messages.error(request, f'{spec.label}: required: ' + ', '.join(missing) + '.')
            return redirect_to_current_path(request)
        if spec.uses('country') and country and not (len(country) == 2 and country.isalpha()):
            messages.error(request, 'Country code: use the two-letter code (for example US).')
            return redirect_to_current_path(request)
        # 51.149: stored credentials are only sent to the address they were
        # saved for; a new address needs the client secret entered again.
        moved = {}
        if item is not None and spec.uses('base_url'):
            moved = destination_changes({'base_url': item.base_url}, {'base_url': base_url})
            stored_creds = item.get_credentials() or {}
            if secrets_to_reenter(moved, {'client_secret': client_secret},
                                  {'client_secret': bool(stored_creds.get('client_secret'))}):
                messages.error(request, f'Client secret: {REENTER_MESSAGE}')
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
            item = DistributorConnection(organization=org, provider_type=provider_type, name=name)
        else:
            item.organization = org
            item.name = name
        if spec.uses('base_url'):
            item.base_url = base_url
        if spec.uses('api_environment'):
            env = (post.get('api_environment') or '').strip()
            if env and env not in dict(DistributorConnection.ENVIRONMENT_CHOICES):
                messages.error(request, 'API environment: choose Production or Sandbox.')
                return redirect_to_current_path(request)
            if env:  # not posted: the stored choice (new: production) stays
                item.api_environment = env
        item.is_active = is_active
        item.sync_enabled = sync_enabled

        # Only update credentials if provided. Empty strings keep existing.
        creds = item.get_credentials() or {}
        if client_id:
            creds['client_id'] = client_id
        if client_secret:
            creds['client_secret'] = client_secret
        if customer_number and spec.uses('customer_number'):
            creds['customer_number'] = customer_number
        if spec.uses('country'):
            if country:
                creds['country'] = country
            else:
                creds.pop('country', None)
        if creds:
            item.set_credentials(creds)

        if webhook_secret and spec.uses('webhook_secret'):
            item.set_webhook_secret(webhook_secret)

        # The URL token is stored hashed, so it can only be shown when it is
        # minted: on create, or when the admin asks for a new one.
        if post.get('regenerate_webhook_token') == 'on':
            item.issue_webhook_token()

        item.save()
        from audit.models import AuditLog
        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=org,
            object_type='integrations.DistributorConnection', object_id=item.pk,
            object_repr=item.name,
            description=(f'{"Updated" if pk else "Created"} distributor connection {item.name} ({provider_type})'
                         + (f', environment {item.api_environment}' if spec.uses('api_environment') else '')),
            path=request.path,
        )
        audit_destination_change(request, item, moved, 'integrations.DistributorConnection', organization=org)
        issued = getattr(item, 'issued_webhook_token', None)
        if issued:
            # Render instead of redirecting so the new URL is shown exactly
            # once and never round-trips through the session store.
            messages.success(request, f'Saved "{item.name}". Copy the webhook URL now — it is not shown again.')
            return _render(issued_webhook_token=issued)
        messages.success(request, f'Saved "{item.name}".')
        return redirect('integrations:distributor_list')

    return _render()


@login_required
@user_passes_test(can_manage_platform)
@audited_change('integration_settings_change')
def distributor_delete(request, pk):
    from ..models import DistributorConnection
    item = get_object_or_404(DistributorConnection, pk=pk)
    if request.method == 'POST':
        name = item.name
        item.delete()
        messages.success(request, f'Deleted "{name}".')
        return redirect('integrations:distributor_list')
    return render(request, 'integrations/distributor_confirm_delete.html', {'item': item})


@login_required
@user_passes_test(can_manage_platform)
def distributor_test(request, pk):
    from ..models import DistributorConnection
    from ..providers.distributors import get_distributor_provider
    item = get_object_or_404(DistributorConnection, pk=pk)
    provider = get_distributor_provider(item)
    if provider is None:
        return JsonResponse({'ok': False, 'error': 'No provider for this type'})
    try:
        ok = provider.test_connection()
    except Exception as e:
        return JsonResponse({'ok': False, 'error': public_error(e, 'Connection test failed')})
    return JsonResponse({'ok': bool(ok)})


@login_required
@user_passes_test(can_manage_platform)
def distributor_pricing(request, pk):
    """Ad-hoc price lookup form. POST: sku, qty → JSON."""
    from ..models import DistributorConnection
    from ..providers.distributors import get_distributor_provider
    item = get_object_or_404(DistributorConnection, pk=pk)
    provider = get_distributor_provider(item)
    if request.method == 'POST':
        sku = (request.POST.get('sku') or '').strip()
        try:
            qty = int(request.POST.get('qty') or '1')
        except ValueError:
            qty = 1
        if not provider or not sku:
            return JsonResponse({'error': 'Missing sku or unsupported provider'})
        try:
            return JsonResponse(provider.get_pricing(sku, qty=qty))
        except Exception as e:
            return JsonResponse({'error': public_error(e, 'Price lookup failed')})
    return render(request, 'integrations/distributor_pricing.html', {'item': item})


@login_required
@user_passes_test(can_manage_platform)
def distributor_stock_check(request):
    """
    Phase 13 v10 (v3.17.272): query live stock for a SKU across ALL
    active DistributorConnection rows in one shot. Each adapter
    already implements `check_stock(sku)`; this view fans out, captures
    timing, and renders a comparison table so a buyer can pick the
    cheapest in-stock distributor for the same part.
    """
    from ..models import DistributorConnection
    from ..providers.distributors import get_distributor_provider
    import time as _time

    sku = (request.GET.get('sku') or '').strip()
    results = []

    if sku:
        connections = (DistributorConnection.objects
                       .filter(is_active=True)
                       .order_by('name'))
        for conn in connections:
            provider = get_distributor_provider(conn)
            if provider is None:
                results.append({
                    'connection': conn,
                    'ok': False,
                    'error': 'no provider for this type',
                    'qty': None, 'unit_price': None, 'elapsed_ms': 0,
                })
                continue
            t0 = _time.monotonic()
            try:
                stock = provider.check_stock(sku)
                pricing = {}
                try:
                    pricing = provider.get_pricing(sku, qty=1) or {}
                except Exception:
                    pricing = {}
                elapsed_ms = int((_time.monotonic() - t0) * 1000)
                if 'error' in stock:
                    results.append({
                        'connection': conn,
                        'ok': False,
                        'error': stock.get('error'),
                        'qty': None, 'unit_price': None,
                        'elapsed_ms': elapsed_ms,
                    })
                else:
                    results.append({
                        'connection': conn,
                        'ok': True,
                        'qty': stock.get('total_qty'),
                        'unit_price': pricing.get('unit_price'),
                        'currency': pricing.get('currency') or 'USD',
                        'elapsed_ms': elapsed_ms,
                        'error': '',
                    })
            except Exception as exc:
                results.append({
                    'connection': conn,
                    'ok': False,
                    'error': str(exc)[:300],
                    'qty': None, 'unit_price': None,
                    'elapsed_ms': int((_time.monotonic() - t0) * 1000),
                })

    return render(request, 'integrations/distributor_stock_check.html', {
        'sku': sku,
        'results': results,
        'has_query': bool(sku),
    })


@csrf_exempt
@require_http_methods(['POST'])
def distributor_webhook(request, token):
    """
    Public webhook receiver. Path token + per-connection HMAC signature
    are verified inside the provider's `handle_webhook`.

    v3.17.715 (roadmap 81.5): a missing or invalid signature is refused (401)
    and not stored; the signature is checked over the whole body (up to
    1 MB, 413 above); a repeated delivery is acknowledged but not stored
    again. Accepted events land in DistributorWebhookEvent.
    """
    from ..models import DistributorConnection, DistributorWebhookEvent
    from ..providers.distributors import get_distributor_provider
    # Only the token's HMAC is stored.
    conn = DistributorConnection.lookup_by_webhook_token(token, is_active=True)
    if conn is None:
        return JsonResponse({'ok': False, 'error': 'unknown token'}, status=404)
    from api_access import webhook_guard as _wg
    try:
        raw_body = _wg.read_body(request, 1024 * 1024)
    except _wg.Refused as exc:
        return exc.response()
    headers = {k: v for k, v in request.headers.items()}
    headers_summary = {k: v[:200] for k, v in headers.items()
                       if k.lower() in ('content-type', 'x-ingram-signature',
                                         'x-event-type', 'user-agent')}

    provider = get_distributor_provider(conn)
    parsed = {'event_type': '', 'signature_valid': False, 'parsed': {}}
    error = ''
    if provider is None:
        error = 'no provider for connection'
    else:
        try:
            parsed = provider.handle_webhook(headers=headers, raw_body=raw_body)
        except Exception as e:
            error = str(e)[:500]

    if not parsed.get('signature_valid'):
        import logging
        logging.getLogger('integrations.views').warning(
            'Distributor webhook refused for connection %s: missing or invalid signature', conn.pk)
        return JsonResponse({'ok': False, 'error': 'invalid signature'}, status=401)
    receiver = f'distributor:{conn.pk}'
    if not _wg.claim(receiver, raw_body, False):
        return _wg.duplicate_response()

    DistributorWebhookEvent.objects.create(
        connection=conn,
        event_type=parsed.get('event_type') or '',
        signature_valid=bool(parsed.get('signature_valid')),
        body_truncated=raw_body.decode('utf-8', errors='replace')[:64 * 1024],
        headers_summary=headers_summary,
        processed=not error,
        process_error=error,
    )
    return JsonResponse({'ok': True})
