"""Email ingestion configuration and Microsoft Graph checks."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from ..models import EmailIngestionConfig, Queue, TicketPriority, TicketType
from core.tenancy import is_cross_tenant_user
from core.decorators import require_write
from integrations.settings_audit import audited_settings_view
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from core.error_responses import public_error
from ._common import _customer_orgs, _for_customer, _require_org_perm, _usable_m365_connections


@login_required
@require_psa_enabled
def email_config_list(request):
    from accounts.permission_utils import filter_by_org_perm
    org = get_request_organization(request)
    qs = EmailIngestionConfig.objects.select_related('default_queue', 'default_priority', 'default_type')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    # Mailbox connections are integration settings.
    qs = filter_by_org_perm(qs, request.user, 'integrations_view')
    return render(request, 'psa/email_config_list.html', {
        'configs': qs.order_by('name')[:100],
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
@audited_settings_view
def email_config_form(request, pk=None):
    from core.models import Organization
    from integrations.models import M365Connection
    if pk:
        item = get_object_or_404(_for_customer(request, EmailIngestionConfig.objects.all()), pk=pk)
        org = item.organization
        _require_org_perm(request, item.organization_id, 'integrations_configure')
    else:
        item = None
        org = get_request_organization(request)

    queues = Queue.objects.filter(is_active=True)
    priorities = TicketPriority.objects.all()
    types = TicketType.objects.all()
    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')
    # Issue #142 — M365 Graph mailbox source reuses an existing M365 connection's
    # app-registration credentials. Only connections the user may configure:
    # a connection's app registration can read and send as any mailbox in
    # its tenant, so offering another customer's (or the MSP's own) would let
    # a mailbox config read that tenant's mail into tickets here.
    m365_connections = _usable_m365_connections(request).select_related(
        'organization').order_by('organization__name', 'name')

    def _render(selected_org_id=None):
        return render(request, 'psa/email_config_form.html', {
            'item': item,
            'queues': queues, 'priorities': priorities, 'types': types,
            'client_orgs': client_orgs,
            'm365_connections': m365_connections,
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
            messages.error(request, 'Please choose a client for this email config.')
            return _render()
        _require_org_perm(request, item_org, 'integrations_configure')

        source = (request.POST.get('source') or 'imap').strip()
        if source not in ('imap', 'graph'):
            source = 'imap'
        outbound_method = (request.POST.get('outbound_method') or 'smtp').strip()
        if outbound_method not in ('smtp', 'graph'):
            outbound_method = 'smtp'
        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Name is required.')
            return _render(selected_org_id=item_org.pk)

        # Source-specific required fields (issue #142).
        host = (request.POST.get('imap_host') or '').strip()
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''
        m365_conn = None
        graph_mailbox = (request.POST.get('graph_mailbox') or '').strip()
        # An M365 connection + mailbox are needed when Graph is used for EITHER
        # inbound (source) or outbound.
        needs_graph = (source == 'graph') or (outbound_method == 'graph')
        if needs_graph:
            try:
                m365_conn = _usable_m365_connections(request, item_org).get(
                    pk=request.POST.get('m365_connection'))
            except (M365Connection.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Select an active Microsoft 365 connection for Graph.')
                return _render(selected_org_id=item_org.pk)
            if not graph_mailbox:
                messages.error(request, 'Enter the Microsoft 365 mailbox address (e.g. support@contoso.com).')
                return _render(selected_org_id=item_org.pk)
        if source == 'imap':
            if not host or not username:
                messages.error(request, 'Host and username are required for IMAP.')
                return _render(selected_org_id=item_org.pk)

        try:
            port = int(request.POST.get('imap_port') or 993)
        except ValueError:
            port = 993

        from psa.subject_pattern import DEFAULT_PATTERN, PatternError, check_pattern
        subject_pattern = (request.POST.get('subject_ticket_pattern') or '').strip() or DEFAULT_PATTERN
        try:
            check_pattern(subject_pattern)
        except PatternError as exc:
            messages.error(request, str(exc))
            return _render(selected_org_id=item_org.pk)

        try:
            queue = queues.get(pk=request.POST.get('default_queue'))
            priority = priorities.get(pk=request.POST.get('default_priority'))
            ticket_type = types.get(pk=request.POST.get('default_type'))
        except (Queue.DoesNotExist, TicketPriority.DoesNotExist, TicketType.DoesNotExist, ValueError):
            messages.error(request, 'Pick valid defaults.')
            return _render(selected_org_id=item_org.pk)

        if item is None:
            item = EmailIngestionConfig(organization=item_org, default_queue=queue,
                                        default_priority=priority, default_type=ticket_type)
        else:
            item.organization = item_org
            item.default_queue = queue
            item.default_priority = priority
            item.default_type = ticket_type
        item.name = name
        item.source = source
        item.outbound_method = outbound_method
        item.smtp_fallback_enabled = request.POST.get('smtp_fallback_enabled') == 'on'
        if needs_graph:
            item.m365_connection = m365_conn
            item.graph_mailbox = graph_mailbox
        else:
            item.m365_connection = None
            item.graph_mailbox = ''
        if source == 'imap':
            item.imap_host = host
            item.imap_port = port
            item.use_ssl = request.POST.get('use_ssl') == 'on'
            item.username = username
            if password:
                item.set_password(password)
        item.folder = (request.POST.get('folder') or 'INBOX').strip()
        item.subject_ticket_pattern = subject_pattern
        item.enforce_dmarc = request.POST.get('enforce_dmarc') == 'on'
        try:
            item.spam_keyword_threshold = min(100, max(0, int(request.POST.get('spam_keyword_threshold') or 0)))
        except ValueError:
            item.spam_keyword_threshold = 0
        item.is_active = request.POST.get('is_active') == 'on'
        try:
            item.poll_interval_minutes = max(1, int(request.POST.get('poll_interval_minutes') or 5))
        except ValueError:
            item.poll_interval_minutes = 5
        item.save()

        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:email_config_list')

    return _render()


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET'])
def email_graph_readiness(request, pk):
    """Issue #142 outbound — JSON readiness for the Graph transport. Reports
    separate inbound (Mail.Read) and outbound (Mail.Send) status. Never returns
    tokens, secrets, or raw auth headers — only Graph error messages."""
    from django.http import JsonResponse
    config = get_object_or_404(_for_customer(request, EmailIngestionConfig.objects.all()), pk=pk)
    _require_org_perm(request, config.organization_id, 'integrations_configure')
    conn = config.m365_connection
    result = {
        'connection_active': bool(conn and conn.is_active),
        'mailbox_configured': bool(config.graph_mailbox),
        'token_ok': False,
        'inbound_ok': False,
        'inbound_message': '',
        'outbound_verified': bool(config.graph_send_verified_at),
        'outbound_message': '',
    }
    if config.graph_send_verified_at:
        result['outbound_message'] = f'Verified {config.graph_send_verified_at:%Y-%m-%d %H:%M} UTC'
    elif config.graph_send_last_error:
        result['outbound_message'] = config.graph_send_last_error
    else:
        result['outbound_message'] = 'Not yet tested — use Test outbound.'

    if not result['connection_active']:
        result['inbound_message'] = 'No active Microsoft 365 connection.'
        return JsonResponse(result)
    if not result['mailbox_configured']:
        result['inbound_message'] = 'No mailbox address configured.'
        return JsonResponse(result)

    try:
        from integrations.providers.m365 import M365Provider
        creds = conn.get_credentials()
        provider = M365Provider(conn.tenant_id, creds.get('client_id', ''),
                                creds.get('client_secret', ''))
        folder = config.folder or 'inbox'
        if folder.upper() == 'INBOX':
            folder = 'inbox'
        probe = provider.probe_mailbox(config.graph_mailbox, folder)
        if probe.get('success'):
            result['token_ok'] = True
            result['inbound_ok'] = True
            result['inbound_message'] = 'Mail.Read OK'
        else:
            err = probe.get('error', '')
            # If we got an HTTP status back, the token was acquired.
            result['token_ok'] = 'HTTP' in err
            result['inbound_ok'] = False
            result['inbound_message'] = err
    except Exception as e:  # noqa: BLE001
        result['token_ok'] = False
        result['inbound_message'] = public_error(e, 'Token/connection error')
    return JsonResponse(result)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def email_graph_test_send(request, pk):
    """Issue #142 outbound — send a single, clearly-labeled test message to an
    admin-specified recipient to verify Mail.Send + Exchange RBAC scope."""
    from django.http import JsonResponse
    from django.utils import timezone
    import json
    config = get_object_or_404(_for_customer(request, EmailIngestionConfig.objects.all()), pk=pk)
    _require_org_perm(request, config.organization_id, 'integrations_configure')

    try:
        data = json.loads(request.body or '{}')
    except ValueError:
        data = {}
    from psa.graph_outbound import validate_recipients, _extract_error, classify_error
    valid, _invalid = validate_recipients([(data.get('test_recipient') or '').strip()])
    if not valid:
        return JsonResponse({'success': False, 'error': 'Enter a valid test recipient address.'}, status=400)

    conn = config.m365_connection
    if not (conn and conn.is_active and config.graph_mailbox):
        return JsonResponse({'success': False,
                             'error': 'Graph outbound is not fully configured (connection/mailbox).'},
                            status=400)

    from integrations.providers.m365 import M365Provider
    from psa.email_parsing import sanitize_html
    creds = conn.get_credentials()
    provider = M365Provider(conn.tenant_id, creds.get('client_id', ''),
                            creds.get('client_secret', ''))
    message = {
        'subject': '[TEST] Clientst0r Microsoft Graph outbound test',
        'body': {'contentType': 'HTML', 'content': sanitize_html(
            '<p>This is a <strong>test message</strong> sent by Clientst0r to verify '
            'Microsoft Graph outbound (Mail.Send) for this mailbox. No action is required.</p>')},
        'toRecipients': [{'emailAddress': {'address': valid[0]}}],
    }
    try:
        resp = provider.send_mail(config.graph_mailbox, message, save_to_sent_items=True)
    except Exception as e:  # noqa: BLE001
        msg = public_error(e, 'Send failed')
        config.graph_send_last_error = msg[:300]
        config.save(update_fields=['graph_send_last_error'])
        return JsonResponse({'success': False, 'error': msg}, status=502)

    if resp.status_code in (200, 202):
        config.graph_send_verified_at = timezone.now()
        config.graph_send_last_error = ''
        config.save(update_fields=['graph_send_verified_at', 'graph_send_last_error'])
        return JsonResponse({
            'success': True,
            'request_id': resp.headers.get('request-id', ''),
            'message': (f'Accepted (HTTP {resp.status_code}). Note: 202 means Microsoft accepted '
                        'the message for processing — not a final delivery confirmation.'),
        })

    msg, _req = _extract_error(resp)
    detail = msg
    if resp.status_code == 403:
        detail = (f'{msg} — Mail.Send may not be granted, or the mailbox is outside the app\'s '
                  'Exchange RBAC scope.')
    config.graph_send_last_error = f'HTTP {resp.status_code}: {detail}'[:300]
    config.save(update_fields=['graph_send_last_error'])
    return JsonResponse({'success': False, 'error': config.graph_send_last_error,
                         'category': classify_error(resp.status_code, msg)}, status=502)
