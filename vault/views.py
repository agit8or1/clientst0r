"""
Vault views - Password management and security features
"""
import logging
import requests

from django.db import transaction
from functools import wraps

from django.utils.html import escape
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from core.middleware import get_request_organization
from core.decorators import require_write, require_organization_context
from core.org_handoff import org_handoff
from core.tenancy import get_org_object_or_404
from audit.guard import (AuditUnavailable, audit_or_report, audited_change, require_audit,
                         unavailable_response)
from audit.models import AuditLog
from .models import Password, PasswordBreachCheck, VaultAccessRule
from .forms import PasswordForm
from .breach_checker import PasswordBreachChecker
from .encryption import EncryptionError
from accounts.permission_utils import can_view_row, user_has_org_perm
from .permissions import (RevealDenied, can_access_password, denial_body,
                          gate_reveal, personal_scope, visible_passwords)
from .disclosure import (DisclosureAuditError, DisclosureReadError, disclose, disclosure_rate_limited,
                         no_store_view, rate_limited_page)
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from .access_rules import evaluate as _evaluate_vault_access
from django.conf import settings
from core.client_ip import get_client_ip
from .policy import (CODE_APPROVAL_REQUIRED, CODE_REVEAL_DENIED, CODE_SELF_APPROVAL, AccessRequest,
                     audit_denial, decide)

# Initialize logger for this module
logger = logging.getLogger('vault')


# --- 151.4: one access decision for every web vault path -------------------------
# Every view below resolves the entry the same way (Global View or the selected
# customer) and asks vault.policy.decide() — with channel 'web' and the entry's
# own customer — whether the action is allowed. Refusals are audited through
# vault.policy.audit_denial (rate-limited, never with a secret or typed reason).

def _lookup_password(request, pk):
    """(entry, in_global_view). In Global View (superusers and MSP staff with no
    customer selected) the entry is looked up among those the user may see in any
    customer; otherwise in the selected customer. Other users' personal entries are
    never found (51.147). Which customer's permissions apply is decide()'s rule:
    always the entry's own, never the selected one."""
    org = get_request_organization(request)
    is_staff = getattr(request, 'is_staff_user', False)
    if not org and (request.user.is_superuser or is_staff):
        return get_object_or_404(visible_passwords(request.user), pk=pk), True
    return get_org_object_or_404(personal_scope(request.user), org, pk=pk), False


def _web_access(request, action, credential=None, **kwargs):
    return AccessRequest(user=request.user, request=request, channel='web', action=action,
                         credential=credential, **kwargs)


def _decide_web(request, action, credential=None, **kwargs):
    """(AccessRequest, Decision) for `action` on `credential` through the web
    channel; a refusal is audited."""
    access = _web_access(request, action, credential, **kwargs)
    decision = decide(access)
    if not decision.allowed:
        audit_denial(access, decision)
    return access, decision


def _denial_json(denial, password=None, **extra):
    """JSON answer for a refused vault action (a Decision or a RevealDenied):
    the shared body (`error`, stable `code`, legacy flags) and the decision's
    status (403, 423 lockdown, 429 suspended, 503 policy unavailable)."""
    if not isinstance(denial, RevealDenied):
        denial = RevealDenied.from_decision(denial)
    body = denial_body(denial, password)
    body.update(extra)
    return JsonResponse(body, status=denial.status)


def _denial_page(request, decision, password=None, status=None):
    """HTML answer for a refused vault page."""
    return render(request, 'vault/access_denied.html', {
        'password': password,
        'reason': decision.reason,
        'refusal_code': decision.code,
        'access_ip': decision.context.get('ip'),
        'access_country': decision.context.get('country'),
        'matched_rule_id': decision.context.get('matched_rule_id'),
    }, status=status or decision.status)


@login_required
@ratelimit(key='user', rate='100/h', method='GET', block=False)
def password_list(request):
    """
    List all passwords in current organization, or all passwords if in global view mode.
    Rate limited to 100 requests per hour per user.
    Uses server-side DataTables processing for performance with large datasets.
    """
    org = get_request_organization(request)

    # Check if user is in global view mode (no org but is superuser/staff)
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    in_global_view = not org and (request.user.is_superuser or is_staff)

    # Don't load passwords here - DataTables will fetch via AJAX
    return render(request, 'vault/password_list.html', {
        'in_global_view': in_global_view,
    })


@login_required
@ratelimit(key='user', rate='500/h', method='GET', block=False)
def password_list_datatables(request):
    """
    DataTables server-side processing endpoint for password list.
    Returns paginated JSON data for efficient handling of large datasets.
    Rate limited to 500 requests per hour per user.
    """
    org = get_request_organization(request)

    # Check if user is in global view mode
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    in_global_view = not org and (request.user.is_superuser or is_staff)

    # Get DataTables parameters
    draw = int(request.GET.get('draw', 1))
    start = int(request.GET.get('start', 0))
    length = int(request.GET.get('length', 25))
    search_value = request.GET.get('search[value]', '').strip()
    order_column_index = int(request.GET.get('order[0][column]', 0))
    order_direction = request.GET.get('order[0][dir]', 'asc')

    # Column mapping (must match template column order)
    columns = ['title', 'username', 'url', 'password_type', 'password_status', 'tags', 'id']
    order_column = columns[order_column_index] if order_column_index < len(columns) else 'title'

    # Base queryset
    if in_global_view:
        passwords = visible_passwords(request.user).select_related('organization').prefetch_related('tags')
    else:
        passwords = visible_passwords(request.user, Password.objects.for_organization(org)).prefetch_related('tags')

    # Apply search filter
    if search_value:
        # 151.17: encrypted metadata matches by exact blind index only (vault.metadata).
        from .metadata import search_q
        passwords = passwords.filter(search_q(search_value, ('title', 'username', 'url', 'notes'),
                                              organization_ids=None if in_global_view else [org.pk]))

    # Get total count (before pagination)
    filtered_count = passwords.count()

    # Apply ordering
    if order_direction == 'desc':
        order_column = f'-{order_column}'
    passwords = passwords.order_by(order_column)

    # Apply pagination
    passwords = passwords[start:start + length]

    # Build data array. 151.4: every row on the page is decided by
    # vault.policy.decide(action='list') against the entry's own customer
    # (identity, lockdown — install, customer, credential, classification or
    # channel scope — reach and suspension). A refused row keeps its place
    # (the counts stay the filtered ones) but shows nothing of the entry.
    # Bounded: permissions are memoized per request and lockdowns are a
    # per-generation snapshot, so this costs no query per row.
    data = []
    for password in passwords:
        list_decision = decide(_web_access(request, 'list', password))
        if not list_decision.allowed:
            data.append([f'<span class="text-muted">Withheld: {escape(list_decision.reason)}</span>',
                         '—', '—', '—', '—', '—', ''])
            continue
        # Get tags HTML. Every value written into this HTML is escaped:
        # titles, usernames, URLs and tag names are typed by anyone with
        # vault_create, and DataTables inserts the cells as HTML.
        tags_html = ''.join([
            f'<span class="badge" data-ui-bg="{escape(tag.color)}">{escape(tag.name)}</span> '
            for tag in password.tags.all()
        ])

        # Security badge
        if password.password_status == 'breached':
            security_badge = '<span class="badge bg-danger"><i class="fas fa-exclamation-triangle"></i> Breached</span>'
        elif password.password_status == 'weak':
            security_badge = '<span class="badge bg-warning"><i class="fas fa-exclamation-circle"></i> Weak</span>'
        else:
            security_badge = '<span class="badge bg-success"><i class="fas fa-check-circle"></i> Safe</span>'

        # Expiry badge
        if password.expires_at:
            if password.is_expired:
                security_badge += ' <span class="badge bg-danger"><i class="fas fa-clock"></i> Expired</span>'
            elif password.days_until_expiration is not None and password.days_until_expiration <= 14:
                security_badge += f' <span class="badge bg-warning text-dark"><i class="fas fa-clock"></i> Expires in {password.days_until_expiration}d</span>'

        # URL icon
        url_html = f'<a href="{escape(password.url)}" target="_blank" rel="noopener"><i class="fas fa-external-link-alt"></i></a>' if password.url else '—'

        # Actions
        from django.urls import reverse
        detail_url = reverse('vault:password_detail', args=[password.pk])
        edit_url = reverse('vault:password_edit', args=[password.pk])
        actions_html = f'''
        <div class="btn-group btn-group-sm">
            <a href="{detail_url}" class="btn btn-outline-primary" title="View"><i class="fas fa-eye"></i></a>
            <a href="{edit_url}" class="btn btn-outline-secondary" title="Edit"><i class="fas fa-edit"></i></a>
        </div>
        '''

        # 151.16: high-security entries carry a lock; their encrypted metadata is blank here.
        hp_badge = (' <span class="badge bg-dark" title="High-security: client-side encrypted">'
                    '<i class="fas fa-user-shield" aria-hidden="true"></i><span class="visually-hidden">'
                    'High-security</span></span>' if password.protection == 'host_proof' else '')
        data.append([
            f'<a href="{detail_url}">{escape(password.title)}</a>{hp_badge}',
            escape(password.username) if password.username else '—',
            url_html,
            # Plain text, not a badge: every row carries a type, so a coloured
            # pill on all of them added weight without adding information.
            escape(password.get_password_type_display()),
            security_badge,
            tags_html or '—',
            actions_html
        ])

    # Get total records count (without filters)
    if in_global_view:
        total_count = visible_passwords(request.user).count()
    else:
        total_count = visible_passwords(request.user, Password.objects.for_organization(org)).count()

    # Return DataTables JSON response
    return JsonResponse({
        'draw': draw,
        'recordsTotal': total_count,
        'recordsFiltered': filtered_count,
        'data': data
    })


@login_required
@ratelimit(key='user', rate='200/h', method='GET', block=False)
def password_detail(request, pk):
    """
    View password details. Returns decrypted password via separate AJAX endpoint for security.
    Supports global view mode for superusers/staff users.
    Rate limited to 200 requests per hour per user.
    """
    password, in_global_view = _lookup_password(request, pk)
    if not password.is_personal and not can_view_row(request.user, password, 'vault_view'):
        # A personal entry reaches here only for its owner (personal_scope, 51.147).
        raise Http404   # same rule as the list (117.4)
    # 151.4: the central decision (identity, lockdown, reach in the entry's own
    # customer, suspension). A reach refusal stays a 404, like the list.
    _access, view_decision = _decide_web(request, 'view_metadata', password)
    if not view_decision.allowed:
        if view_decision.status == 403:
            raise Http404
        return _denial_page(request, view_decision, password)

    # v3.17.163: VaultAccessRule gate -- GeoIP / IP / time-of-day check.
    decision = _evaluate_vault_access(password, request.user, request)
    AuditLog.log(
        user=request.user,
        action='read',
        organization=password.organization,
        object_type='password',
        object_id=password.pk,
        object_repr=password.title,
        description=(
            ('ALLOWED' if decision['allowed'] else 'DENIED')
            + ' password_detail - ' + decision['reason']
        ),
        ip_address=get_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
        extra_data={
            'matched_rule_id': decision.get('matched_rule_id'),
            'access_ip': decision.get('ip'),
            'access_country': decision.get('country'),
        },
        success=decision['allowed'],
    )
    if not decision['allowed']:
        messages.error(request, decision['reason'])
        return render(request, 'vault/access_denied.html', {
            'password': password,
            'reason': decision['reason'],
            'access_ip': decision.get('ip'),
            'access_country': decision.get('country'),
            'matched_rule_id': decision.get('matched_rule_id'),
        }, status=403)

    # Count active rules that apply to this password (for the "X access
    # rules apply" badge on the detail page).
    active_rules = VaultAccessRule.objects.filter(
        is_active=True,
        organization=password.organization,
    ).order_by('priority', 'pk')
    applicable_rule_count = sum(
        1 for r in active_rules if r.matches_target(password, request.user)
    )

    # Same rule as @require_write on password_edit, for the "Add notes" /
    # "Add 2FA" links on the empty Notes and Two-factor cards.
    from core.decorators import passes_require_write
    can_edit_password = passes_require_write(request)

    return render(request, 'vault/password_detail.html', {
        'password': password,
        'in_global_view': in_global_view,
        'applicable_rule_count': applicable_rule_count,
        'can_edit_password': can_edit_password,
    })


# What `password_reveal` can return (`?field=`), with its audit description.
REVEAL_FIELDS = {
    'password': "Password '{title}' revealed",
    'license_key': "License key of '{title}' revealed",
    'secure_notes': "Secure notes of '{title}' revealed",
    # 151.16: the TOTP seed as text, so the browser can carry it into a
    # high-security entry; the same gate and audit as the QR code (totp_seed).
    'totp_seed': "TOTP seed of '{title}' revealed",
}
# The vault.policy action each `?field=` is (151.4).
REVEAL_ACTIONS = {
    'password': 'reveal_password',
    'license_key': 'reveal_license_key',
    'secure_notes': 'reveal_secure_notes',
    'totp_seed': 'totp_seed',
}


@login_required
# One counter for the web vault and the browser extension (same group).
@ratelimit(group='vault.reveal', key='user', rate='30/h', method='POST', block=True)
@sensitive_variables('plaintext')
@no_store_view
def password_reveal(request, pk):
    """
    AJAX endpoint to reveal decrypted password.
    Logs the reveal action for security audit.
    Rate limited to 30 reveals per hour per user to prevent abuse.

    `?field=license_key` reveals a software-license entry's license key
    instead, through exactly the same gates, approval use and audit trail;
    `?field=secure_notes` does the same for the encrypted secure notes.

    117.20: the audit row and the approval use are written atomically
    before the secret leaves (vault.disclosure.disclose) — when the audit
    cannot be written nothing is revealed and the approval is kept; an
    access rule may require a fresh re-authentication (step_up_required);
    every response is Cache-Control: no-store.
    """
    reveal_field = request.GET.get('field') or 'password'
    if reveal_field not in REVEAL_FIELDS:
        return JsonResponse({'error': 'Unknown field'}, status=400)
    # Check if rate limited
    if getattr(request, 'limited', False):
        # Log rate limit attempt
        AuditLog.objects.create(
            organization=get_request_organization(request),
            user=request.user,
            username=request.user.username,
            action='password_reveal_rate_limited',
            description=f'Password reveal rate limit exceeded (30/hour)',
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255]
        )
        return JsonResponse({
            'error': 'Rate limit exceeded. You can only reveal 30 passwords per hour.'
        }, status=429)

    password, _in_global_view = _lookup_password(request, pk)

    if request.method != 'POST':
        if not can_access_password(request.user, password):
            return JsonResponse({'error': 'Password reveal permission required'}, status=403)
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    # 151.4: vault.policy.decide() replaces the inline copy of the gates
    # (Phase 37 approval, v3.17.163 VaultAccessRule, 117.20 step-up) and adds
    # lockdown, suspension and classification policy. The answers clients
    # branch on are unchanged.
    # 151.7: the access reason / ticket typed for this reveal (classification policy).
    from .reveal_context import prompt_kwargs
    access, decision = _decide_web(request, REVEAL_ACTIONS[reveal_field], password,
                                   **prompt_kwargs(request, password))
    rule_evaluated = 'rule_reason' in decision.context
    rule_denied = (not decision.allowed and decision.code == CODE_REVEAL_DENIED and rule_evaluated)
    if rule_evaluated:
        # Not the disclosure row: a failed write is reported, and the reveal
        # itself is then refused with 503 by disclose().
        audit_or_report(
            'credential_reveal_policy', request=request,
            user=request.user,
            action='read',
            organization=password.organization,
            object_type='password',
            object_id=password.pk,
            object_repr=password.title,
            description=(
                ('DENIED' if rule_denied else 'ALLOWED')
                + ' password_reveal - ' + decision.context.get('rule_reason', '')
            ),
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
            extra_data={
                'matched_rule_id': decision.context.get('matched_rule_id'),
                'access_ip': decision.context.get('ip'),
                'access_country': decision.context.get('country'),
            },
            success=not rule_denied,
        )
    if not decision.allowed:
        if decision.code == CODE_APPROVAL_REQUIRED:
            audit_or_report(
                'credential_reveal_refused', request=request,
                organization=password.organization,
                user=request.user,
                action='reveal_blocked_no_approval',
                object_type='password', object_id=password.pk,
                object_repr=password.title,
                description='Password reveal blocked — no valid approval on file',
                ip_address=get_client_ip(request),
                success=False,
            )
            return JsonResponse({
                'error': 'This credential requires approval before reveal. Request approval or use break-glass.',
                'code': 'approval_required',
                'requires_approval': True,
            }, status=403)
        if rule_denied:
            return JsonResponse({
                'error': decision.reason,
                'code': 'reveal_denied',
                'access_denied': True,
                'matched_rule_id': decision.context.get('matched_rule_id'),
            }, status=403)
        return _denial_json(decision, password)

    if reveal_field == 'license_key' and not password.license_key:  # presence only; decrypted in _read
        return JsonResponse({'error': 'This entry has no license key'}, status=404)
    if reveal_field == 'secure_notes' and not password.has_secure_notes:
        return JsonResponse({'error': 'This entry has no secure notes'}, status=404)
    if reveal_field == 'totp_seed' and not password.otp_secret:
        return JsonResponse({'error': 'This entry has no TOTP seed'}, status=404)

    def _read():
        if reveal_field == 'license_key':
            return password.get_license_key()  # envelope-v3 aware (151.6)
        if reveal_field == 'secure_notes':
            return password.get_secure_notes()
        if reveal_field == 'totp_seed':
            return password.get_otp_secret() or ''
        return password.get_password()

    # Audit row filed under the entry's customer (not the selected one,
    # which is None in global view) and the single-use approval spent,
    # in one transaction, BEFORE the secret is decrypted (117.50); decide()
    # runs again inside that transaction (151.1). No audit row, nothing
    # decrypted and no secret; a decrypt failure rolls the row and the
    # approval use back.
    try:
        plaintext = disclose(request, password, channel='web', field=reveal_field,
                             description=REVEAL_FIELDS[reveal_field].format(title=password.title),
                             reveal=_read, access=access)
    except DisclosureReadError as e:
        logger.error("Error revealing password %s: %s", pk, e.cause)
        return JsonResponse({'error': 'Failed to decrypt password'}, status=500)
    except DisclosureAuditError as e:
        return JsonResponse({'error': str(e)}, status=e.status)
    except RevealDenied as denial:  # decide() refused inside the transaction
        if denial.decision is not None:
            audit_denial(access, denial.decision)
        return _denial_json(denial, password)
    return JsonResponse({reveal_field: plaintext})



@login_required
@require_http_methods(['POST'])
@ratelimit(key='user', rate='20/h', method='POST', block=False)
@sensitive_post_parameters('password', 'otp')
@no_store_view
def confirm_identity(request):
    """Step-up for vault reveals (117.20): the password (plus the authenticator
    code when the user has one) re-confirms the signed-in user for the next
    few minutes. Failures count towards the re-authentication lockout."""
    from tech_access.protected import PASSKEY_REQUIRED, reauthenticate
    if getattr(request, 'limited', False):
        return JsonResponse({'ok': False, 'error': 'Too many attempts. Try again later.'}, status=429)
    err = reauthenticate(request, request.POST.get('password', ''), request.POST.get('otp', ''))
    if err:
        body = {'ok': False, 'error': err}
        if err == PASSKEY_REQUIRED:
            body['passkey_url'] = reverse('accounts:passkey_step_up')
        return JsonResponse(body, status=403)
    AuditLog.log(
        user=request.user, action='login', organization=None,
        object_type='user', object_id=request.user.pk, object_repr=request.user.username,
        description='Confirmed identity to reveal vault credentials',
        ip_address=get_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
        extra_data={'event': 'vault_step_up'},
    )
    return JsonResponse({'ok': True})


# ---------------------------------------------------------------------------
# Phase 37 (v3.17.241) — Vault Approval & Break-Glass Workflow
# ---------------------------------------------------------------------------

def _approval_answer(request, password, payload, status=200):
    """JSON for scripts and the mobile deep link; a message and a redirect to
    the entry for the forms on its page (`next=detail`)."""
    if request.POST.get('next') != 'detail':
        return JsonResponse(payload, status=status)
    if status == 200:
        messages.success(request, payload.get('message') or 'Done.')
    else:
        messages.error(request, payload.get('error') or 'Refused.')
    return redirect('vault:password_detail', pk=password.pk)


@login_required
@ratelimit(group='vault.request_reveal', key='user', rate='20/h', method='POST', block=False)
def password_request_reveal(request, pk):
    """
    Submit a `VaultRevealRequest` for a password that needs approval (the
    legacy `requires_reveal_approval` flag or its classification policy).
    POST: justification (required); 151.12 binding: `channel` (web, mobile,
    extension, api, portal or any), `action` (reveal_password, ...,
    edit_secret or any), `grant_type` (single_use, window, checkout),
    `ticket_id`. Notifies superusers via email so they can approve.

    151.4: decided by vault.policy.decide(action='request_approval') — reach,
    the approval-required and justification preconditions, lockdown and
    suspension — and rate limited (20/h per user). 151.12: the request is
    bound and its approver count comes from the policy (vault.approvals).
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    password, _in_global_view = _lookup_password(request, pk)
    if getattr(request, 'limited', False):
        return _approval_answer(request, password, {'error': 'Too many reveal requests. Try again later.'}, 429)

    justification = (request.POST.get('justification') or '').strip()
    _access, decision = _decide_web(request, 'request_approval', password, reason=justification)
    if not decision.allowed:
        if request.POST.get('next') == 'detail':
            return _approval_answer(request, password, {'error': decision.reason}, decision.status)
        return _denial_json(decision, password)
    from . import approvals
    try:
        ticket_id = int(request.POST.get('ticket_id') or 0) or None
    except ValueError:
        ticket_id = None
    # The audit entry is written first, in the same transaction as the
    # request (117.50): when it cannot be written nothing is requested.
    try:
        req, created = approvals.create_request(
            request, password, justification=justification,
            channel=(request.POST.get('channel') or 'web').strip(),
            action=(request.POST.get('action') or 'reveal_password').strip(),
            grant_type=(request.POST.get('grant_type') or 'single_use').strip(),
            ticket_id=ticket_id, policy=decision.policy)
    except approvals.ApprovalError as e:
        return _approval_answer(request, password, {'error': e.message, 'code': e.code}, e.status)
    except AuditUnavailable:
        return unavailable_response(request)
    if created:
        _notify_admins_of_reveal_request(req)
    return _approval_answer(request, password, {
        'ok': True, 'request_id': req.pk, 'status': req.status, 'approvals_required': req.approvals_required,
        'channel': req.channel, 'action': req.action, 'grant_type': req.grant_type,
        'message': ('Approval requested.' if created else 'You already have a pending request for this.')})


@login_required
@ratelimit(group='vault.break_glass', key='user', rate='10/h', method='POST', block=False)
def password_break_glass(request, pk):
    """
    Emergency reveal — bypasses the approval queue. Creates a
    `VaultRevealRequest` flagged `is_break_glass=True` and immediately
    approves it (with the requester themselves as the approver). Logs
    HARD + emails admins. The justification is mandatory and ≥30 chars
    so the requester has to actually explain themselves.

    151.4: decided by vault.policy.decide(action='break_glass') — reach, the
    preconditions above, lockdown, suspension and the classification's
    `break_glass_allowed` — and rate limited (10/h per user). 151.12: the
    approval is single use, bound to the web channel and one action
    (`action`, default reveal_password), and opens a critical incident.
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    password, _in_global_view = _lookup_password(request, pk)
    if getattr(request, 'limited', False):
        return _approval_answer(request, password, {'error': 'Too many break-glass attempts. Try again later.'},
                                429)

    justification = (request.POST.get('justification') or '').strip()
    _access, decision = _decide_web(request, 'break_glass', password, reason=justification)
    if not decision.allowed:
        if request.POST.get('next') == 'detail':
            return _approval_answer(request, password, {'error': decision.reason}, decision.status)
        return _denial_json(decision, password)

    from . import approvals
    # Audit first, in one transaction with the self-approved request (117.50):
    # no audit entry, no break-glass approval.
    try:
        req = approvals.break_glass(request, password, justification=justification,
                                    action=(request.POST.get('action') or 'reveal_password').strip(),
                                    policy=decision.policy)
    except approvals.ApprovalError as e:
        return _approval_answer(request, password, {'error': e.message, 'code': e.code}, e.status)
    except AuditUnavailable:
        return unavailable_response(request)
    _notify_admins_of_break_glass(req)
    # 151.13: emergency access is always a security incident with an immediate notification.
    from .detection import emergency_access
    emergency_access(user=request.user, kind='break_glass', password=password, reference=f'reveal:{req.pk}')
    return _approval_answer(request, password, {
        'ok': True, 'request_id': req.pk, 'status': req.status, 'is_break_glass': True,
        'message': 'Break-glass approval recorded; administrators were notified. Reveal within the hour.'})


def _can_decide_vault_reveal(user, request_obj, request_meta):
    """
    Phase 37 v2 (v3.17.247): policy for who can approve/deny a vault
    reveal request.

      - Superuser / MSP staff_user: always allowed (existing behavior).
      - Client-org admin (Membership.is_org_admin=True for the password's
        organization): allowed for reveals OF passwords in their own org.
        Closes the "client-level vault approval rules" sub-bullet so MSPs
        can route a client org's vault approvals to that client's own
        admin instead of an MSP staff member.
      - Self-approval is forbidden (the requester can't approve their
        own request) regardless of role — defense in depth.
    """
    if user.is_superuser:
        return user.id != request_obj.requester_id, 'self_approval_blocked'
    is_staff = getattr(request_meta, 'is_staff_user', False)
    if is_staff:
        if user.id == request_obj.requester_id:
            return False, 'self_approval_blocked'
        # An approver must hold reveal rights in the entry's customer. Until
        # this release any MSP technician could approve any customer's
        # requests, including staff with no vault access there at all.
        if not user_has_org_perm(user, request_obj.password.organization_id,
                                 'vault_view_password'):
            return False, 'not_allowed'
        # 64.8: and the approval permission itself (derived from
        # vault_view_password for existing roles).
        if not user_has_org_perm(user, request_obj.password.organization_id,
                                 'vault_approve_reveal'):
            return False, 'not_allowed'
        return True, 'allowed_as_staff'
    # Client-org admin path.
    from accounts.models import Membership
    if user.id == request_obj.requester_id:
        return False, 'self_approval_blocked'
    is_client_admin = Membership.objects.filter(
        user=user, organization_id=request_obj.password.organization_id,
        is_active=True, is_org_admin=True,
    ).exists()
    return is_client_admin, 'allowed_as_client_admin' if is_client_admin else 'not_allowed'


@login_required
def vault_reveal_request_decide(request, pk):
    """Approve or deny a pending VaultRevealRequest.
    Staff/superuser OR client-org admin (Phase 37 v2).

    Answers JSON, except for the Approve / Deny form on the Reveal Requests
    page (`next=list`), which is a plain form post: that one gets a message
    and a redirect back to the list instead of a raw JSON page."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    from .models import VaultRevealRequest
    from_list = request.POST.get('next') == 'list'

    def answer(payload, status=200):
        if not from_list:
            return JsonResponse(payload, status=status)
        if status == 200:
            if payload['status'] == 'pending' and payload.get('approvals_required', 1) > 1:
                messages.success(request, f"Approval recorded ({payload.get('approvals_received', 0)} of "
                                          f"{payload['approvals_required']}); the request needs another approver.")
            else:
                messages.success(request, f"Reveal request {payload['status']}.")
        else:
            messages.error(request, payload['error'])
        return redirect('vault:reveal_request_list')

    req = get_object_or_404(VaultRevealRequest.objects.select_related('password'), pk=pk)
    from . import approvals
    policy = approvals.request_policy(req, request)
    allowed, reason = _can_decide_vault_reveal(request.user, req, request)
    if not allowed and reason == 'self_approval_blocked' and policy.single_admin_fallback:
        # 151.12: the documented single-administrator fallback; the approver
        # rules still apply through decide() below, the delay and the
        # justification in vault.approvals.decide_request.
        allowed = True
    if not allowed:
        if reason == 'self_approval_blocked':
            return answer({'error': 'You cannot approve your own reveal request.'}, 403)
        return answer(
            {'error': 'Only staff, superuser, or a client-org admin can decide reveal requests.'},
            403,
        )
    # 151.4: the same approver rules again through vault.policy.decide(), which
    # adds identity, lockdown and suspension (a suspended or locked-down
    # approver cannot release a credential).
    _access, policy_decision = _decide_web(request, 'approve', req.password, requester_id=req.requester_id)
    if not policy_decision.allowed:
        if policy_decision.code == CODE_SELF_APPROVAL:
            return answer({'error': 'You cannot approve your own reveal request.'}, 403)
        if policy_decision.status == 403:
            return answer(
                {'error': 'Only staff, superuser, or a client-org admin can decide reveal requests.'},
                403,
            )
        return answer({'error': policy_decision.reason, 'code': policy_decision.code}, policy_decision.status)
    if req.status != 'pending':
        return answer({'error': f'Request already {req.status}'}, 400)
    decision = request.POST.get('decision') or ''
    notes = (request.POST.get('notes') or '').strip()[:5000]
    if decision not in ('approve', 'deny'):
        return answer({'error': 'decision must be approve or deny'}, 400)
    if decision == 'deny' and req.requester_id == request.user.pk:
        return answer({'error': 'Withdraw your own request instead of denying it.'}, 400)
    try:
        minutes = int(request.POST.get('minutes') or 0) or None
    except ValueError:
        minutes = None
    # 151.12: vault.approvals records this approver's decision (two-person
    # counting, no self-approval, the audit entry in the same transaction:
    # no entry, no decision).
    try:
        req = approvals.decide_request(request, req, approve=(decision == 'approve'), notes=notes,
                                       minutes=minutes)
    except approvals.ApprovalError as e:
        return answer({'error': e.message, 'code': e.code}, e.status)
    except AuditUnavailable:
        return unavailable_response(request)
    return answer({'ok': True, 'status': req.status, 'approvals_received': req.approvals_received,
                   'approvals_required': req.approvals_required})


@login_required
def vault_reveal_request_list(request):
    """Staff list of pending VaultRevealRequest rows + recent decisions."""
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    if not (request.user.is_superuser or is_staff):
        return redirect('core:dashboard')
    from .models import VaultRevealRequest
    # Entry titles are sensitive (v3.17.653): list only customers where the
    # viewer holds vault_view.
    from accounts.permission_utils import filter_by_org_perm
    scoped = filter_by_org_perm(VaultRevealRequest.objects.all(), request.user,
                                'vault_view', field='password__organization')
    pending = list(scoped.filter(status='pending')
                   .select_related('password', 'requester')
                   .prefetch_related('decisions'))
    # 151.12: approver progress and expiry choices per request.
    from . import approvals as _approvals
    for r in pending:
        r.decided_by_me = any(d.approver_id == request.user.pk for d in r.decisions.all())
        r.is_own = r.requester_id == request.user.pk
        r.minute_choices = _approvals.minute_choices(_approvals.request_policy(r, request))
        r.channel_label = _approvals.CHANNEL_LABELS.get(r.channel, r.channel)
        r.action_label = _approvals.ACTION_LABELS.get(r.action, r.action)
    decided = (scoped.exclude(status='pending')
               .select_related('password', 'requester', 'decided_by')
               .order_by('-decided_at')[:50])
    return render(request, 'vault/reveal_request_list.html', {
        'pending': pending,
        'decided': decided,
    })


def _notify_admins_of_reveal_request(req):
    try:
        from django.core.mail import send_mail
        admin_emails = list(
            User.objects.filter(is_superuser=True, is_active=True)
                         .exclude(email='').values_list('email', flat=True)
        )
        if not admin_emails:
            return
        send_mail(
            subject=f'[Vault] Reveal approval requested: {req.password.title}',
            message=(
                f'{req.requester.username} has requested approval to reveal '
                f'"{req.password.title}".\n\n'
                f'Justification:\n{req.justification}\n\n'
                f'Review at /vault/reveal-requests/'
            ),
            from_email=None,
            recipient_list=admin_emails,
            fail_silently=True,
        )
    except Exception:
        logger.warning('Failed to notify admins of reveal request', exc_info=True)


def _notify_admins_of_break_glass(req):
    try:
        from django.core.mail import send_mail
        admin_emails = list(
            User.objects.filter(is_superuser=True, is_active=True)
                         .exclude(email='').values_list('email', flat=True)
        )
        if not admin_emails:
            return
        send_mail(
            subject=f'[Vault BREAK-GLASS] {req.requester.username} revealed {req.password.title}',
            message=(
                f'BREAK-GLASS emergency access used.\n\n'
                f'Requester: {req.requester.username}\n'
                f'Credential: {req.password.title}\n\n'
                f'Justification:\n{req.justification}\n\n'
                f'Review at /vault/reveal-requests/'
            ),
            from_email=None,
            recipient_list=admin_emails,
            fail_silently=True,
        )
    except Exception:
        logger.warning('Failed to notify admins of break-glass event', exc_info=True)


@login_required
@ratelimit(group='vault.breach_check', key='user', rate='30/h', method='POST', block=False)
@audited_change('vault_breach_check')
@sensitive_variables('plaintext')
def password_test_breach(request, pk):
    """
    AJAX endpoint to test password against breach database.
    Creates a breach check record and returns the results.

    151.4 (INVENTORY G-24): the server decrypts the password to send a
    5-character SHA-1 prefix to the breach database, so the check is a
    server-side use of the secret: vault.policy.decide(action='server_use',
    purpose='automated') decides it (reach, lockdown, suspension, the
    classification's server-use allowance, access rules and their step-up),
    the entry's approval requirement applies (an approval-gated entry is not
    checked without a usable approval; the approval is not spent, nothing is
    shown), the use is audited durably before the decrypt (vault.disclosure)
    and not counted as a human disclosure, and it is rate limited (30/h).
    """
    password, _in_global_view = _lookup_password(request, pk)

    if request.method != 'POST':
        if not can_access_password(request.user, password):
            return JsonResponse({'error': 'Password reveal permission required'}, status=403)
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    if getattr(request, 'limited', False):
        return JsonResponse({'error': 'Too many breach checks. Try again later.'}, status=429)

    access, decision = _decide_web(request, 'server_use', password, purpose='automated')
    if not decision.allowed:
        return _denial_json(decision, password)
    if decision.policy is not None and decision.policy.approval_required:
        from .policy import _approval_satisfied
        approval_access = _web_access(request, 'reveal_password', password)
        if not _approval_satisfied(approval_access, decision.policy):
            from .policy import APPROVAL_MESSAGE, OUTCOME_APPROVAL, Decision
            refusal = Decision(outcome=OUTCOME_APPROVAL, code=CODE_APPROVAL_REQUIRED, reason=APPROVAL_MESSAGE,
                               requirements=('approval',), policy=decision.policy, status=403)
            audit_denial(access, refusal)
            return _denial_json(refusal, password)

    try:
        # Check if this is an OTP type (no password to check)
        if password.password_type == 'otp':
            return JsonResponse({'error': 'Cannot check OTP entries for breaches'}, status=400)

        # Check if password is set
        if not password.encrypted_password:
            return JsonResponse({'error': 'No password set for this entry'}, status=400)

        # The server-side use is recorded durably first and the password
        # decrypted after it (117.50 / 151.4); decide() runs again in the
        # same transaction. No audit row, no decryption.
        try:
            plaintext = disclose(
                request, password, action='check', consume=False, channel='web', field='password',
                description=f"Password '{password.title}' decrypted on the server for a breach check",
                extra={'purpose': 'breach_check', 'server_use': True, 'counted': False},
                reveal=password.get_password, access=access)
        except DisclosureReadError as decrypt_error:
            logger.error("Decryption failed for password %s: %s", password.id, decrypt_error.cause)
            return JsonResponse({'error': 'Failed to decrypt password. The encryption key may have changed.'}, status=500)
        except DisclosureAuditError as audit_error:
            return JsonResponse({'error': str(audit_error)}, status=audit_error.status)
        except RevealDenied as denial:
            if denial.decision is not None:
                audit_denial(access, denial.decision)
            return _denial_json(denial, password)

        # Validate password is not empty
        if not plaintext or not plaintext.strip():
            return JsonResponse({'error': 'Password is empty'}, status=400)

        # Check against breach database
        checker = PasswordBreachChecker()
        is_breached, count = checker.check_password(plaintext)

        # Create breach check record
        breach_check = PasswordBreachCheck.objects.create(
            password=password,
            is_breached=is_breached,
            breach_count=count
        )

        # Durable, with the check record (51.93).
        require_audit(
            'vault_breach_check', request=request,
            organization=password.organization,
            user=request.user,
            action='check',
            object_type='password',
            object_id=password.id,
            object_repr=password.title,
            description=f"Password '{password.title}' checked for breaches - {'BREACHED' if is_breached else 'Safe'}",
            extra_data={'channel': 'web'},
        )

        return JsonResponse({
            'is_breached': is_breached,
            'breach_count': count,
            'checked_at': breach_check.checked_at.strftime('%b %d, %Y %I:%M %p')
        })
    except AuditUnavailable:
        raise  # 51.93: answered with the 117.10 503 by audited_change; check rolled back
    except (requests.RequestException, requests.Timeout) as e:
        # Network/API errors
        logger.error("Network error testing password %s for breaches (%s)", password.id, type(e).__name__)
        return JsonResponse({'error': 'Failed to connect to breach database'}, status=503)
    except (ValueError, KeyError) as e:
        # Data parsing errors
        logger.error("Data error testing password %s for breaches (%s)", password.id, type(e).__name__)
        return JsonResponse({'error': 'Failed to parse breach data'}, status=500)
    except Exception as e:
        logger.error("Unexpected error testing password %s for breaches (%s)", password.id, type(e).__name__)
        return JsonResponse({'error': 'An unexpected error occurred'}, status=500)


@login_required
@audited_change('vault_create')
@org_handoff
@require_write
@require_organization_context
def password_create(request):
    """
    Create new password entry. `?title=&tags=` (readiness "Add the vault
    entry") fill in initial values; tags resolve within this customer only.
    """
    org = get_request_organization(request)
    # vault_create in this customer, as REST and mobile already require.
    # @require_write alone passed any *_create flag (docs, assets, files...).
    if org is not None and not _vault_full_reach(request.user) and not user_has_org_perm(
            request.user, org, 'vault_create'):
        raise PermissionDenied("Your role does not include 'vault_create' for this customer.")
    if org is not None:
        # 151.4: vault.policy.decide(action='create') — the same permission plus
        # identity, lockdown and suspension.
        _access, create_decision = _decide_web(request, 'create', organization_id=org.pk)
        if not create_decision.allowed:
            if create_decision.status == 403:
                raise PermissionDenied("Your role does not include 'vault_create' for this customer.")
            return _denial_page(request, create_decision)

    if request.method == 'POST':
        form = PasswordForm(request.POST, organization=org)
        if form.is_valid():
            try:
                password = form.save(commit=False)
                password.organization = org
                password.created_by = request.user
                password.last_modified_by = request.user
                password.save()
                form.save_m2m()  # Save tags
                # The entry and its audit row commit together (51.93): no
                # audit row, no entry (audited_change answers 503).
                require_audit('vault_create', request=request, user=request.user, action='create',
                              organization=org, object_type='password', object_id=password.pk,
                              object_repr=(password.title or '')[:255],
                              description=f"Password '{password.title}' created",
                              extra_data={'channel': 'web', 'fields': sorted(form.changed_data)})
                messages.success(request, f"Password '{password.title}' created successfully.")
                return redirect('vault:password_detail', pk=password.pk)
            except EncryptionError as e:
                # Handle malformed APP_MASTER_KEY error
                error_msg = str(e)
                if 'Invalid APP_MASTER_KEY format' in error_msg or 'base64' in error_msg.lower():
                    messages.error(
                        request,
                        "🔐 Encryption Key Error: Your APP_MASTER_KEY is malformed. "
                        "Please regenerate it using the following commands:<br><br>"
                        f"<code>cd {settings.BASE_DIR}<br>"
                        "source venv/bin/activate<br>"
                        "NEW_KEY=$(python3 -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\")<br>"
                        "sed -i \"s|^APP_MASTER_KEY=.*|APP_MASTER_KEY=${NEW_KEY}|\" .env<br>"
                        "sudo systemctl restart clientst0r-gunicorn.service</code><br><br>"
                        "The key must be exactly 44 characters (base64-encoded 32 bytes).",
                        extra_tags='safe'
                    )
                else:
                    messages.error(request, f"Encryption error: {error_msg}")
    else:
        from core.prefill import org_tags, text_param
        initial = {}
        title = text_param(request, 'title', Password._meta.get_field('title').max_length)
        if title:
            initial['title'] = title
        tags = org_tags(request, org)
        if tags:
            initial['tags'] = tags
        form = PasswordForm(organization=org, initial=initial or None)

    return render(request, 'vault/password_form.html', {
        'form': form,
        'action': 'Create',
    })


def _password_for_change(request, pk, permission):
    """The entry to edit or delete, and the organization it belongs to.

    In global view (superusers and staff, no organization selected) the entry
    is found the way password_detail finds it. MSP staff have no membership
    for @require_write to check, so for them `permission` is checked in the
    entry's own customer (their global role decides, as for reveals)."""
    org = get_request_organization(request)
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    if not org and (request.user.is_superuser or is_staff):
        password = get_object_or_404(visible_passwords(request.user), pk=pk)
        org = password.organization
    else:
        password = get_org_object_or_404(personal_scope(request.user), org, pk=pk)
    if not password.is_personal and not can_view_row(request.user, password, 'vault_view'):
        # A personal entry reaches here only for its owner (personal_scope, 51.147).
        raise Http404   # same rule as the list (117.4)
    # Everyone is checked on the entry itself. Until this release only MSP
    # staff were: a customer member passed on @require_write alone, i.e. any
    # one of vault/assets/docs/files/monitoring *_create, so a role without
    # vault_edit / vault_delete could still overwrite or delete entries (and
    # change their client-access mode). Django `is_staff` accounts without a
    # staff profile keep the full reach they always had.
    if not _vault_full_reach(request.user) and not can_access_password(
            request.user, password, permission):
        raise PermissionDenied
    # 151.4: vault.policy.decide() for the change (identity, lockdown, reach in
    # the entry's own customer, suspension). Superusers hold every customer
    # permission there too (user_has_org_perm), so nothing changes for them.
    _access, decision = _decide_web(request, CHANGE_ACTIONS[permission], password)
    if not decision.allowed:
        raise VaultChangeRefused(decision, password)
    return password, org


# The vault.policy action of each change permission (151.4).
# 'vault_view': the classification page (151.7) loads an entry through this
# helper to show and change its classification; seeing it is view_metadata
# (changing it is checked again with vault_edit / vault_admin in that view).
CHANGE_ACTIONS = {'vault_edit': 'edit', 'vault_delete': 'delete', 'vault_view': 'view_metadata'}
# Form fields that set or clear a stored secret: a change to any of them is an
# `edit_secret` (classification MFA applies), not a metadata `edit`.
SECRET_FORM_FIELDS = frozenset({'plaintext_password', 'plaintext_otp_secret', 'generate_new_secret',
                                'plaintext_secure_notes', 'clear_secure_notes', 'license_key',
                                'clear_license_key'})


class VaultChangeRefused(Exception):
    """vault.policy.decide() refused an edit or delete (151.4)."""

    def __init__(self, decision, password=None):
        super().__init__(decision.reason)
        self.decision = decision
        self.password = password


def _change_refused(request, refused):
    """Answer a VaultChangeRefused: 403 PermissionDenied for a reach refusal
    (as before), the vault refusal page otherwise (lockdown 423, suspension
    429, policy unavailable 503, MFA required 403)."""
    if refused.decision.code in ('permission_denied', CODE_REVEAL_DENIED):
        raise PermissionDenied
    return _denial_page(request, refused.decision, refused.password)


def _vault_full_reach(user):
    """Superusers only. A Django `is_staff` account that is not User Type
    Staff is checked like everyone else, by its explicit grants (117.3)."""
    return bool(user.is_superuser)


def _write_or_msp_staff(view_func):
    """@require_write for everyone except MSP staff, whose permission is
    checked on the entry itself by _password_for_change."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if getattr(request, 'is_staff_user', False):
            return view_func(request, *args, **kwargs)
        return require_write(view_func)(request, *args, **kwargs)
    return wrapper


@login_required
@audited_change('vault_update')
@_write_or_msp_staff
def password_edit(request, pk):
    """
    Edit password entry.
    """
    try:
        password, org = _password_for_change(request, pk, 'vault_edit')
    except VaultChangeRefused as refused:
        return _change_refused(request, refused)

    if request.method == 'POST':
        form = PasswordForm(request.POST, instance=password, organization=org)
        if SECRET_FORM_FIELDS.intersection(form.changed_data):
            # 151.4: changing a stored secret is `edit_secret`, decided on the
            # entry as stored (before validation copies the posted values in).
            _access, secret_decision = _decide_web(request, 'edit_secret', password)
            if not secret_decision.allowed:
                return _change_refused(request, VaultChangeRefused(secret_decision, password))
        if form.is_valid():
            try:
                password = form.save(commit=False)
                password.last_modified_by = request.user
                # If the expiry date changed, reset the notification flag so it fires again
                if 'expires_at' in form.changed_data:
                    password.expiry_notification_sent = False
                password.save()
                form.save_m2m()
                # Durable, in the change's transaction (51.93): no audit
                # row, no change (audited_change answers 503).
                require_audit(
                    'vault_update', request=request,
                    user=request.user, action='update',
                    organization=org, object_type='password',
                    object_id=password.pk, object_repr=password.title,
                    description=(
                        f"Password '{password.title}' updated"
                        + (f' (changed: {", ".join(form.changed_data)})'
                           if form.changed_data else '')
                    ),
                    extra_data={'channel': 'web', 'fields': sorted(form.changed_data)},
                    success=True,
                )
                messages.success(request, f"Password '{password.title}' updated successfully.")
                return redirect('vault:password_detail', pk=password.pk)
            except EncryptionError as e:
                # Handle malformed APP_MASTER_KEY error
                error_msg = str(e)
                # Nothing changed: record it, or report that it could not be.
                audit_or_report(
                    'vault_update_failed', request=request,
                    user=request.user, action='update',
                    organization=org, object_type='password',
                    object_id=password.pk, object_repr=password.title,
                    description=f"Password update FAILED — encryption error: {error_msg[:200]}",
                    success=False,
                )
                if 'Invalid APP_MASTER_KEY format' in error_msg or 'base64' in error_msg.lower():
                    messages.error(
                        request,
                        "🔐 Encryption Key Error: Your APP_MASTER_KEY is malformed. "
                        "Please regenerate it using the following commands:<br><br>"
                        f"<code>cd {settings.BASE_DIR}<br>"
                        "source venv/bin/activate<br>"
                        "NEW_KEY=$(python3 -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\")<br>"
                        "sed -i \"s|^APP_MASTER_KEY=.*|APP_MASTER_KEY=${NEW_KEY}|\" .env<br>"
                        "sudo systemctl restart clientst0r-gunicorn.service</code><br><br>"
                        "The key must be exactly 44 characters (base64-encoded 32 bytes).",
                        extra_tags='safe'
                    )
                else:
                    messages.error(request, f"Encryption error: {error_msg}")
        else:
            audit_or_report(
                'vault_update_failed', request=request,
                user=request.user, action='update',
                organization=org, object_type='password',
                object_id=password.pk, object_repr=password.title,
                description=(
                    f"Password update FAILED — form validation: "
                    f"{', '.join(form.errors.keys())}"
                ),
                success=False,
            )
    else:
        form = PasswordForm(instance=password, organization=org)

    return render(request, 'vault/password_form.html', {
        'form': form,
        'password': password,
        'action': 'Edit',
    })


@login_required
@audited_change('vault_delete')
@_write_or_msp_staff
def password_delete(request, pk):
    """
    Delete password entry.
    """
    try:
        password, org = _password_for_change(request, pk, 'vault_delete')
    except VaultChangeRefused as refused:
        return _change_refused(request, refused)

    if request.method == 'POST':
        title = password.title
        deleted_pk = password.pk
        password.delete()
        # Durable, in the deletion's transaction (51.93).
        require_audit(
            'vault_delete', request=request,
            user=request.user, action='delete',
            organization=org, object_type='password',
            object_id=deleted_pk, object_repr=title,
            description=f"Password '{title}' deleted",
            extra_data={'channel': 'web'},
            success=True,
        )
        messages.success(request, f"Password '{title}' deleted successfully.")
        return redirect('vault:password_list')

    return render(request, 'vault/password_confirm_delete.html', {
        'password': password,
    })


@login_required
def generate_password_api(request):
    """
    API endpoint to generate secure passwords.
    """
    from .utils import generate_password

    # Security: Validate and bound password length to prevent DoS
    try:
        length = int(request.GET.get('length', 16))
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Invalid length parameter'}, status=400)

    # Enforce minimum and maximum length constraints
    MIN_LENGTH = 8
    MAX_LENGTH = 128

    if length < MIN_LENGTH:
        return JsonResponse({'error': f'Password length must be at least {MIN_LENGTH} characters'}, status=400)

    if length > MAX_LENGTH:
        return JsonResponse({'error': f'Password length cannot exceed {MAX_LENGTH} characters'}, status=400)

    use_uppercase = request.GET.get('uppercase', 'true').lower() == 'true'
    use_lowercase = request.GET.get('lowercase', 'true').lower() == 'true'
    use_digits = request.GET.get('digits', 'true').lower() == 'true'
    use_symbols = request.GET.get('symbols', 'true').lower() == 'true'

    # Ensure at least one character type is selected
    if not any([use_uppercase, use_lowercase, use_digits, use_symbols]):
        return JsonResponse({'error': 'At least one character type must be selected'}, status=400)

    password = generate_password(
        length=length,
        use_uppercase=use_uppercase,
        use_lowercase=use_lowercase,
        use_digits=use_digits,
        use_symbols=use_symbols
    )

    return JsonResponse({'password': password})


@login_required
def check_password_strength_api(request):
    """
    API endpoint to check password strength.
    """
    from .utils import calculate_password_strength

    password = request.POST.get('password', '')

    # FIX: Validate and sanitize input
    if not isinstance(password, str):
        return JsonResponse({'error': 'Invalid password format'}, status=400)

    # Limit password length to prevent DOS
    MAX_PASSWORD_LENGTH = 1000
    if len(password) > MAX_PASSWORD_LENGTH:
        return JsonResponse({'error': f'Password too long (max {MAX_PASSWORD_LENGTH} characters)'}, status=400)

    strength_data = calculate_password_strength(password)

    return JsonResponse(strength_data)


class OtpUnavailable(Exception):
    """No TOTP code could be generated (the message carries no secret)."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


def _otp_or_raise(password):
    data = password.generate_otp()
    if not data:
        raise OtpUnavailable('TOTP secret not configured for this password')
    if data.get('error'):
        raise OtpUnavailable(data.get('message', 'Failed to generate OTP code'))
    return data


@login_required
@ratelimit(key='user', rate='100/h', method='GET', block=True)
@no_store_view
def generate_otp_api(request, pk):
    """
    API endpoint to generate TOTP code.
    Works with any password that has a TOTP secret configured.
    Rate limited to 100 requests per hour per user.
    """
    password, _in_global_view = _lookup_password(request, pk)

    # The same gate as every other plaintext channel (REST /otp/, the
    # extension's /totp/): per-entry permission, the reveal-approval
    # requirement, and VaultAccessRule. Before this the web TOTP code and QR
    # (the seed itself) skipped the approval requirement. 151.4: decided by
    # vault.policy.decide(action='totp_code'), re-checked inside disclose().
    from .reveal_context import prompt_kwargs
    prompt = prompt_kwargs(request, password)  # 151.7: access reason / ticket
    access = _web_access(request, 'totp_code', password, **prompt)
    try:
        gate_reveal(request, password, channel='web', action='totp_code', **prompt)
    except RevealDenied as denial:
        if denial.decision is not None:
            audit_denial(access, denial.decision)
        body = denial_body(denial, password)
        body['requires_approval'] = denial.requires_approval
        return JsonResponse(body, status=denial.status)

    if not password.otp_secret:
        return JsonResponse({'error': 'TOTP secret not configured for this password'}, status=400)
    try:
        # The audit row is written first and the code generated after it, in
        # one transaction (117.50): no audit row, no code and no decryption;
        # a failed generation rolls the row back. A code is short-lived, so
        # the approval is not spent by it.
        try:
            otp_data = disclose(request, password, action='read', consume=False, channel='web',
                                field='totp_code', description=f"TOTP code generated for '{password.title}'",
                                reveal=lambda: _otp_or_raise(password), access=access)
        except DisclosureReadError as e:
            if isinstance(e.original, OtpUnavailable):
                return JsonResponse({'error': e.original.message}, status=400)
            logger.error("Error generating OTP for password %s: %s", pk, e.cause)
            return JsonResponse({'error': 'Failed to generate OTP code'}, status=500)
        except DisclosureAuditError as e:
            return JsonResponse({'error': str(e)}, status=503)
        except RevealDenied as denial:  # decide() refused inside the transaction
            if denial.decision is not None:
                audit_denial(access, denial.decision)
            body = denial_body(denial, password)
            body['requires_approval'] = denial.requires_approval
            return JsonResponse(body, status=denial.status)
        return JsonResponse({
            'otp': otp_data['code'],
            'time_remaining': otp_data['time_remaining'],
            'issuer': otp_data['issuer']
        })
    except (ValueError, AttributeError, KeyError) as e:
        # FIX: Catch specific exceptions for better error handling
        logger.error("Error generating OTP for password %s (%s)", pk, type(e).__name__)
        return JsonResponse({'error': 'Failed to generate OTP code'}, status=500)
    except Exception as e:
        # Catch-all for unexpected errors
        logger.error("Unexpected error generating OTP for password %s (%s)", pk, type(e).__name__)
        return JsonResponse({'error': 'An unexpected error occurred'}, status=500)


@login_required
@ratelimit(key='user', rate='30/h', method='GET', block=True)
@no_store_view
def password_qrcode(request, pk):
    """
    Generate QR code for TOTP setup.
    """
    from django.http import HttpResponse
    import qrcode
    from io import BytesIO
    import pyotp

    password, _in_global_view = _lookup_password(request, pk)

    # The same gate as every other plaintext channel (REST /otp/, the
    # extension's /totp/): per-entry permission, the reveal-approval
    # requirement, and VaultAccessRule. Before this the web TOTP code and QR
    # (the seed itself) skipped the approval requirement. 151.4: decided by
    # vault.policy.decide(action='totp_seed'), re-checked inside disclose().
    from .reveal_context import prompt_kwargs
    prompt = prompt_kwargs(request, password)  # 151.7: access reason / ticket
    access = _web_access(request, 'totp_seed', password, **prompt)
    try:
        gate_reveal(request, password, channel='web', action='totp_seed', **prompt)
    except RevealDenied as denial:
        if denial.decision is not None:
            audit_denial(access, denial.decision)
        body = denial_body(denial, password)
        body['requires_approval'] = denial.requires_approval
        return JsonResponse(body, status=denial.status)

    if password.password_type != 'otp' or not password.otp_secret:
        return HttpResponse("Not an OTP entry or secret not configured", status=400)

    def _qr_png():
        secret = password.get_otp_secret()
        issuer = password.otp_issuer or (password.organization.name if password.organization_id else "")
        account_name = password.username or password.title

        # Generate provisioning URI
        totp = pyotp.TOTP(secret)
        uri = totp.provisioning_uri(name=account_name, issuer_name=issuer)

        # Generate QR code
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        qr.add_data(uri)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")

        buffer = BytesIO()
        img.save(buffer, format='PNG')
        return buffer.getvalue()

    try:
        # The QR code carries the TOTP seed itself: audit it like a reveal
        # and spend the single-use approval with it, atomically, before the
        # seed is decrypted (117.20, 117.50).
        try:
            png = disclose(request, password, action='reveal', channel='web', field='totp_seed',
                           description=f"TOTP QR code viewed for '{password.title}'", reveal=_qr_png,
                           access=access)
        except DisclosureReadError as e:
            logger.error("Error generating QR code for password %s: %s", pk, e.cause)
            return HttpResponse("Failed to generate QR code - invalid TOTP secret", status=500)
        except DisclosureAuditError as e:
            return HttpResponse(str(e), status=e.status, content_type='text/plain')
        except RevealDenied as denial:  # decide() refused inside the transaction
            if denial.decision is not None:
                audit_denial(access, denial.decision)
            return _denial_json(denial, password, requires_approval=denial.requires_approval)

        return HttpResponse(png, content_type='image/png')
    except (ValueError, AttributeError) as e:
        # Decryption or data errors
        logger.error("Error generating QR code for password %s (%s)", pk, type(e).__name__)
        return HttpResponse("Failed to generate QR code - invalid TOTP secret", status=500)
    except Exception as e:
        # Unexpected errors
        logger.error("Unexpected error generating QR code for password %s (%s)", pk, type(e).__name__)
        return HttpResponse("An unexpected error occurred", status=500)


# ============================================================================
# Personal Vault Views (User-specific encrypted notes)
# ============================================================================

@login_required
def personal_vault_list(request):
    """List user's personal vault items."""
    from .models import PersonalVault
    
    qs = PersonalVault.objects.filter(user=request.user).order_by('-is_favorite', '-updated_at')
    # 151.4: each item decided (action='list': owner, lockdown, suspension); a
    # lockdown or suspension hides the list and says why. No query per row.
    items, refusal = [], None
    for item in qs:
        decision = decide(_web_access(request, 'list', item))
        if decision.allowed:
            items.append(item)
        elif refusal is None:
            refusal = decision
    if refusal is not None and refusal.status != 403:
        items = []
        messages.warning(request, refusal.reason)

    return render(request, 'vault/personal_vault_list.html', {
        'items': items,
    })


# 151.4 (INVENTORY G-30): every personal vault view goes through
# vault.policy.decide() with the item itself (owner only on every channel,
# lockdown, suspension), reads of the decrypted content are audited durably
# before the decrypt, and changes are audited with the change. Audit rows
# never carry the note's title or content (object_repr is the item number).

# Opening items is counted per user, on its own counter (the shared vault has 30 reveals per hour).
PERSONAL_RATE = '60/h'


def _personal_item(request, pk):
    from .models import PersonalVault
    return get_object_or_404(PersonalVault, pk=pk, user=request.user)


def _personal_repr(item):
    return f'Personal vault item #{item.pk}' if item.pk else 'Personal vault item'


def _personal_refused(request, decision):
    if decision.status == 403 and decision.code in ('permission_denied', CODE_REVEAL_DENIED):
        raise Http404
    return _denial_page(request, decision)


def _personal_audit(request, item, action, description, **extra):
    require_audit(f'personal_vault_{action}', request=request, organization=None, user=request.user,
                  action=action, object_type='personal_vault', object_id=item.pk,
                  object_repr=_personal_repr(item), description=description,
                  extra_data={'channel': 'web', **extra})


@sensitive_variables('content')
def _personal_disclose(request, item, access):
    """Decide again, write the durable audit row, then decrypt — in one
    transaction (the vault.disclosure order). Raises VaultChangeRefused,
    AuditUnavailable or DisclosureReadError; nothing is decrypted unless the
    row was written."""
    from .disclosure import _claim_single_use_stamp, _decide_in_transaction, _needs_single_use
    with transaction.atomic():
        decision = _decide_in_transaction(access)
        if not decision.allowed:
            raise VaultChangeRefused(decision)
        if _needs_single_use(access, decision) and not _claim_single_use_stamp(request):
            from .disclosure import step_up_denial_message
            from .policy import CODE_STEP_UP_REQUIRED, OUTCOME_STEP_UP, Decision
            raise VaultChangeRefused(Decision(outcome=OUTCOME_STEP_UP, code=CODE_STEP_UP_REQUIRED,
                                              reason=step_up_denial_message(request),
                                              requirements=('fresh_auth',), policy=decision.policy,
                                              status=403))
        _personal_audit(request, item, 'reveal', 'Personal vault item content shown', field='personal_content')
        try:
            return item.get_content()
        except Exception as exc:
            logger.error('Personal vault item %s could not be read (%s); rolled back', item.pk,
                         type(exc).__name__)
            raise DisclosureReadError(type(exc).__name__, exc) from None


def _personal_content_or_answer(request, item):
    """(content, None) or (None, response)."""
    access, decision = _decide_web(request, 'reveal_secure_notes', item)
    if not decision.allowed:
        return None, _personal_refused(request, decision)
    if disclosure_rate_limited(request, 'vault.personal', PERSONAL_RATE):
        audit_or_report('personal_vault_rate_limited', request=request, organization=None, user=request.user,
                        action='reveal_rate_limited', object_type='personal_vault', object_id=item.pk,
                        object_repr=_personal_repr(item), success=False,
                        description='Personal vault item not opened: rate limit exceeded',
                        extra_data={'channel': 'web', 'rate': PERSONAL_RATE})
        return None, rate_limited_page(
            f'You can open at most {PERSONAL_RATE.split("/")[0]} My Vault items per hour. '
            'Nothing was opened. Try again later.')
    try:
        return _personal_disclose(request, item, access), None
    except VaultChangeRefused as refused:
        audit_denial(access, refused.decision)
        return None, _personal_refused(request, refused.decision)
    except AuditUnavailable:
        return None, unavailable_response(request)
    except DisclosureReadError:
        from django.http import HttpResponse
        return None, HttpResponse('This note could not be decrypted.', status=500, content_type='text/plain')


@login_required
@no_store_view
def personal_vault_detail(request, pk):
    """View personal vault item."""
    item = _personal_item(request, pk)
    if item.protection == 'host_proof':  # 151.16: opened in the browser only
        return redirect('vault:hp_personal', pk=item.pk)
    content, answer = _personal_content_or_answer(request, item)
    if answer is not None:
        return answer
    return render(request, 'vault/personal_vault_detail.html', {
        'item': item,
        'content': content,
    })


@login_required
@audited_change('personal_vault_create')
def personal_vault_create(request):
    """Create new personal vault item."""
    from .models import PersonalVault

    if request.method == 'POST':
        title = request.POST.get('title')
        content = request.POST.get('content')
        category = request.POST.get('category', '')
        is_favorite = request.POST.get('is_favorite') == 'on'

        if title and content:
            item = PersonalVault(user=request.user, title=title, category=category, is_favorite=is_favorite)
            _access, decision = _decide_web(request, 'create', item)
            if not decision.allowed:
                return _personal_refused(request, decision)
            item.set_content(content)
            with transaction.atomic():
                item.save()
                _personal_audit(request, item, 'create', 'Personal vault item created')
            messages.success(request, f"Note '{title}' created successfully.")
            return redirect('vault:personal_vault_detail', pk=item.pk)
        else:
            messages.error(request, "Title and content are required.")

    return render(request, 'vault/personal_vault_form.html', {
        'action': 'Create',
    })


@login_required
@audited_change('personal_vault_update')
@no_store_view
def personal_vault_edit(request, pk):
    """Edit personal vault item."""
    item = _personal_item(request, pk)
    if item.protection == 'host_proof':  # 151.16: edited in the browser only
        return redirect('vault:hp_personal', pk=item.pk)

    if request.method == 'POST':
        content = request.POST.get('content')
        _access, decision = _decide_web(request, 'edit_secret' if content else 'edit', item)
        if not decision.allowed:
            return _personal_refused(request, decision)
        item.title = request.POST.get('title')
        item.category = request.POST.get('category', '')
        item.is_favorite = request.POST.get('is_favorite') == 'on'
        if content:
            item.set_content(content)
        with transaction.atomic():
            item.save()
            _personal_audit(request, item, 'update', 'Personal vault item updated',
                            content_changed=bool(content))
        messages.success(request, f"Note '{item.title}' updated successfully.")
        return redirect('vault:personal_vault_detail', pk=item.pk)

    # The form shows the decrypted content: the same decision and audit as the detail page.
    content, answer = _personal_content_or_answer(request, item)
    if answer is not None:
        return answer
    return render(request, 'vault/personal_vault_form.html', {
        'action': 'Edit',
        'item': item,
        'content': content,
    })


@login_required
@audited_change('personal_vault_delete')
def personal_vault_delete(request, pk):
    """Delete personal vault item."""
    item = _personal_item(request, pk)
    _access, decision = _decide_web(request, 'delete', item)
    if not decision.allowed:
        return _personal_refused(request, decision)

    if request.method == 'POST':
        title = item.title
        with transaction.atomic():
            _personal_audit(request, item, 'delete', 'Personal vault item deleted')
            item.delete()
        messages.success(request, f"Note '{title}' deleted.")
        return redirect('vault:personal_vault_list')

    return render(request, 'vault/personal_vault_confirm_delete.html', {
        'item': item,
    })


@login_required
@audited_change('vault_import')
@require_http_methods(["GET", "POST"])
def bitwarden_import(request):
    """Import passwords from Bitwarden/Vaultwarden JSON export."""
    from .bitwarden_import import import_bitwarden_json
    from .forms import BitwardenImportForm
    
    # Only reachable through the superuser-only Settings -> Vault import page
    # (core.settings_views.vault_import); checked here too so a future route
    # cannot open it to anyone else (117.20).
    if not request.user.is_superuser:
        raise PermissionDenied('Only a superuser can import into the vault.')
    org = get_request_organization(request)
    if not org:
        messages.error(request, 'Organization context required.')
        return redirect('accounts:organization_list')
    
    if request.method == 'POST':
        form = BitwardenImportForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                json_file = form.cleaned_data['json_file']
                folder_prefix = form.cleaned_data.get('folder_prefix', '')
                update_existing = form.cleaned_data.get('update_existing', False)
                
                # Read file content
                file_content = json_file.read()
                
                # Perform import
                stats = import_bitwarden_json(
                    file_content,
                    org,
                    request.user,
                    folder_prefix,
                    update_existing
                )
                require_audit(
                    'vault_import', request=request,
                    user=request.user, action='import', organization=org,
                    object_type='password', object_repr='Bitwarden import',
                    description=(f"Vault import: {stats['passwords_created']} created, "
                                 f"{stats['passwords_updated']} updated, "
                                 f"{stats['passwords_skipped']} skipped"),
                    ip_address=get_client_ip(request),
                    user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
                    extra_data={'event': 'vault_import', 'update_existing': bool(update_existing),
                                'errors': len(stats['errors'])},
                )
                
                # Display results
                if stats['errors']:
                    messages.warning(
                        request,
                        f"Import completed with errors. "
                        f"Created: {stats['passwords_created']}, "
                        f"Updated: {stats['passwords_updated']}, "
                        f"Skipped: {stats['passwords_skipped']}, "
                        f"Folders: {stats['folders_created']}"
                    )
                    for error in stats['errors'][:5]:  # Show first 5 errors
                        messages.error(request, error)
                    if len(stats['errors']) > 5:
                        messages.error(request, f"...and {len(stats['errors']) - 5} more errors")
                else:
                    messages.success(
                        request,
                        f"Successfully imported {stats['passwords_created']} passwords "
                        f"and {stats['folders_created']} folders. "
                        f"Updated: {stats['passwords_updated']}, Skipped: {stats['passwords_skipped']}"
                    )
                
                return redirect('vault:password_list')

            except AuditUnavailable:
                raise  # 51.93: the import is rolled back and answered with the 117.10 503
            except Exception as e:
                import logging
                logger = logging.getLogger('vault')
                logger.error("Bitwarden import failed: %s", type(e).__name__)
                messages.error(request, 'Import failed: the file could not be read as a Bitwarden JSON export.')
    else:
        form = BitwardenImportForm()
    
    return render(request, 'vault/bitwarden_import.html', {
        'form': form,
        'current_organization': org,
    })


# ---------------------------------------------------------------------------
# VaultAccessRule management views (v3.17.163)
# ---------------------------------------------------------------------------

from accounts.permission_utils import user_has_perm as _user_has_perm
from django.core.exceptions import PermissionDenied
from django.urls import reverse


WEEKDAYS = [
    (0, 'Mon'), (1, 'Tue'), (2, 'Wed'), (3, 'Thu'),
    (4, 'Fri'), (5, 'Sat'), (6, 'Sun'),
]
COMMON_TIMEZONES = [
    'UTC', 'America/New_York', 'America/Chicago', 'America/Denver',
    'America/Los_Angeles', 'America/Toronto', 'America/Vancouver',
    'Europe/London', 'Europe/Paris', 'Europe/Berlin',
    'Asia/Tokyo', 'Asia/Singapore', 'Australia/Sydney',
]


def _require_access_rules_perm(request):
    if not _user_has_perm(request.user, 'vault_manage_access_rules'):
        raise PermissionDenied(
            "You don't have permission to manage vault access rules."
        )
    # The flag must be held in the selected customer, not just anywhere:
    # holding it in customer A must not let a user edit or delete customer
    # B's DENY rules while B is selected.
    org = get_request_organization(request)
    if org is not None and not user_has_org_perm(
            request.user, org, 'vault_manage_access_rules'):
        raise PermissionDenied(
            "You don't have permission to manage vault access rules for this customer."
        )


def _access_rules_qs(request):
    """Rules of the customers where the user holds vault_manage_access_rules
    (Global View lists and edits only those)."""
    from accounts.permission_utils import filter_by_org_perm
    return filter_by_org_perm(VaultAccessRule.objects.all(), request.user,
                              'vault_manage_access_rules')


def _parse_csv_codes(raw):
    """Turn 'US, CA , gb' -> ['US', 'CA', 'GB']. Empty -> []."""
    if not raw:
        return []
    out = []
    for tok in raw.replace('\n', ',').split(','):
        tok = tok.strip().upper()
        if tok:
            out.append(tok)
    # Dedup preserving order
    seen = set()
    return [t for t in out if not (t in seen or seen.add(t))]


def _parse_lines(raw):
    if not raw:
        return []
    out = []
    for line in raw.replace(',', '\n').splitlines():
        line = line.strip()
        if line:
            out.append(line)
    seen = set()
    return [t for t in out if not (t in seen or seen.add(t))]


@login_required
def access_rule_list(request):
    """Table of every VaultAccessRule for the current org (or all orgs
    for superuser)."""
    _require_access_rules_perm(request)
    org = get_request_organization(request)
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    in_global_view = not org and (request.user.is_superuser or is_staff)

    if in_global_view:
        rules = _access_rules_qs(request).select_related(
            'organization', 'target_password', 'target_user',
        )
    else:
        rules = VaultAccessRule.objects.filter(organization=org).select_related(
            'organization', 'target_password', 'target_user',
        )

    # Filter chips
    status_filter = request.GET.get('status', '').lower()
    if status_filter == 'active':
        rules = rules.filter(is_active=True)
    elif status_filter == 'inactive':
        rules = rules.filter(is_active=False)
    scope_filter = request.GET.get('scope', '').lower()
    if scope_filter in {'item', 'user', 'organization'}:
        rules = rules.filter(scope=scope_filter)
    password_filter = request.GET.get('password')
    if password_filter:
        try:
            rules = rules.filter(target_password_id=int(password_filter))
        except (TypeError, ValueError):
            pass

    rules = rules.order_by('priority', '-updated_at')

    return render(request, 'vault/access_rule_list.html', {
        'rules': rules,
        'in_global_view': in_global_view,
        'status_filter': status_filter,
        'scope_filter': scope_filter,
        'password_filter': password_filter,
    })


@login_required
@audited_change('vault_access_rule_change')
def access_rule_form(request, pk=None):
    """Create or edit a VaultAccessRule."""
    _require_access_rules_perm(request)
    org = get_request_organization(request)
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    in_global_view = not org and (request.user.is_superuser or is_staff)

    if pk:
        if in_global_view:
            rule = get_object_or_404(_access_rules_qs(request), pk=pk)
        else:
            rule = get_object_or_404(VaultAccessRule, pk=pk, organization=org)
    else:
        rule = None

    # Pickers
    if in_global_view:
        # 117.49: Global View offers only entries and people of the customers
        # where the user manages access rules (not every customer's users).
        from accounts.permission_utils import filter_by_org_perm, orgs_with_perm
        passwords_qs = filter_by_org_perm(visible_passwords(request.user), request.user,
                                          'vault_manage_access_rules').order_by('organization__name', 'title')
    else:
        passwords_qs = visible_passwords(request.user, Password.objects.filter(organization=org)).order_by('title')

    from django.contrib.auth.models import User as _User
    if in_global_view:
        managed = orgs_with_perm(request.user, 'vault_manage_access_rules')
        users_qs = _User.objects.filter(is_active=True)
        if managed is not None:
            from django.db.models import Q
            from accounts.models import Membership
            from psa.visibility import msp_staff_q
            members = Membership.objects.filter(organization_id__in=managed, is_active=True) \
                .values_list('user_id', flat=True)
            users_qs = users_qs.filter(Q(pk__in=members) | msp_staff_q())
        users_qs = users_qs.distinct().order_by('username')
    else:
        # Users that are members of this org
        from accounts.models import Membership
        members = Membership.objects.filter(
            organization=org, is_active=True,
        ).values_list('user_id', flat=True)
        users_qs = _User.objects.filter(pk__in=members).order_by('username')

    error = None

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        description = (request.POST.get('description') or '').strip()
        is_active = bool(request.POST.get('is_active'))
        try:
            priority = int(request.POST.get('priority') or '100')
        except (TypeError, ValueError):
            priority = 100
        effect = request.POST.get('effect') or 'allow'
        if effect not in {'allow', 'deny'}:
            effect = 'allow'
        require_reauth = bool(request.POST.get('require_reauth'))
        scope = request.POST.get('scope') or 'organization'
        if scope not in {'item', 'user', 'organization'}:
            scope = 'organization'

        target_password_id = request.POST.get('target_password') or None
        target_user_id = request.POST.get('target_user') or None
        if target_password_id is not None and not str(target_password_id).isdigit():
            target_password_id = None
        if target_user_id is not None and not str(target_user_id).isdigit():
            target_user_id = None

        allowed_countries = _parse_csv_codes(request.POST.get('allowed_countries'))
        blocked_countries = _parse_csv_codes(request.POST.get('blocked_countries'))
        allowed_cidrs = _parse_lines(request.POST.get('allowed_cidrs'))
        blocked_cidrs = _parse_lines(request.POST.get('blocked_cidrs'))

        weekdays = []
        for day, _ in WEEKDAYS:
            if request.POST.get(f'weekday_{day}'):
                weekdays.append(day)

        def _parse_time(val):
            val = (val or '').strip()
            if not val:
                return None
            try:
                # Accept HH:MM or HH:MM:SS
                parts = val.split(':')
                hour = int(parts[0])
                minute = int(parts[1]) if len(parts) > 1 else 0
                from datetime import time as _time
                return _time(hour=hour, minute=minute)
            except (ValueError, IndexError):
                return None

        allowed_hour_start = _parse_time(request.POST.get('allowed_hour_start'))
        allowed_hour_end = _parse_time(request.POST.get('allowed_hour_end'))
        timezone_name = (request.POST.get('timezone') or 'UTC').strip()

        if not name:
            error = 'Name is required.'
        elif scope == 'item' and not target_password_id:
            error = 'Target password is required when scope is item.'
        elif scope == 'user' and not target_user_id:
            error = 'Target user is required when scope is user.'
        elif (allowed_hour_start and allowed_hour_end
              and allowed_hour_end <= allowed_hour_start):
            error = 'End time must be after start time.'

        if error is None:
            target_org = (rule.organization if rule else None) or org
            if target_org is None and in_global_view:
                # Pick the password's org if scope=item, else first available
                if scope == 'item' and target_password_id:
                    try:
                        tp = visible_passwords(request.user).get(pk=target_password_id)
                        target_org = tp.organization
                    except Password.DoesNotExist:
                        error = 'Target password not found.'
            if target_org is None and error is None:
                error = 'No organization context. Pick an org first.'
        if error is None and not user_has_org_perm(
                request.user, target_org, 'vault_manage_access_rules'):
            error = 'You do not manage vault access rules for that customer.'
        # Targets must belong to the rule's customer: a forged id must not
        # attach a rule to another customer's entry or user.
        if error is None and target_password_id:
            if not personal_scope(request.user).filter(pk=target_password_id,
                                                        organization=target_org).exists():
                error = 'Target password not found.'
        if error is None and target_user_id:
            from accounts.models import Membership as _M
            if not _M.objects.filter(user_id=target_user_id, organization=target_org,
                                     is_active=True).exists() and not (
                    _User.objects.filter(pk=target_user_id, profile__user_type='staff').exists()):
                error = 'Target user not found.'

        if error is None:
            if rule is None:
                rule = VaultAccessRule(
                    organization=target_org,
                    created_by=request.user,
                )
            rule.name = name
            rule.description = description
            rule.is_active = is_active
            rule.priority = priority
            rule.effect = effect
            rule.require_reauth = require_reauth and effect == 'allow'
            rule.scope = scope
            rule.target_password_id = (
                int(target_password_id) if target_password_id else None
            )
            rule.target_user_id = (
                int(target_user_id) if target_user_id else None
            )
            rule.allowed_countries = allowed_countries
            rule.blocked_countries = blocked_countries
            rule.allowed_cidrs = allowed_cidrs
            rule.blocked_cidrs = blocked_cidrs
            rule.allowed_weekdays = weekdays
            rule.allowed_hour_start = allowed_hour_start
            rule.allowed_hour_end = allowed_hour_end
            rule.timezone = timezone_name or 'UTC'
            try:
                rule.full_clean()
                rule.save()
                require_audit(
                    'vault_access_rule_change', request=request,
                    user=request.user,
                    action='update' if pk else 'create',
                    organization=rule.organization,
                    object_type='vault.VaultAccessRule',
                    object_id=rule.pk,
                    object_repr=rule.name,
                    description=(
                        f'{"Updated" if pk else "Created"} access rule '
                        f'(scope={rule.scope}, effect={rule.effect})'
                    ),
                    ip_address=get_client_ip(request),
                    user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
                )
                messages.success(
                    request,
                    f'Access rule "{rule.name}" '
                    f'{"updated" if pk else "created"}.',
                )
                return redirect('vault:access_rule_list')
            except AuditUnavailable:
                raise  # 51.93: the rule change is rolled back (117.10 503)
            except Exception as exc:
                error = str(exc)

    # v3.17.522 — click-to-select world map over the country fields. The map
    # writes back into the same inputs, so the POST handling above is unchanged.
    from core.geoip_map import (
        COLOR_ALLOW, COLOR_BLOCK, build_lists, map_background_context,
    )
    from core.models import SystemSetting

    geoip_ctx = map_background_context(SystemSetting.get_settings())
    lists_json = build_lists(
        ('allowed', 'Allowed', COLOR_ALLOW, 'id_allowed_countries',
         rule.allowed_countries if rule else []),
        ('blocked', 'Blocked', COLOR_BLOCK, 'id_blocked_countries',
         rule.blocked_countries if rule else []),
    )

    return render(request, 'vault/access_rule_form.html', {
        'rule': rule,
        'passwords': passwords_qs,
        'users': users_qs,
        'weekdays': WEEKDAYS,
        'common_timezones': COMMON_TIMEZONES,
        'error': error,
        'in_global_view': in_global_view,
        'lists_json': lists_json,
        **geoip_ctx,
    })


@login_required
@audited_change('vault_access_rule_delete')
def access_rule_delete(request, pk):
    """Delete an access rule (with confirmation page)."""
    _require_access_rules_perm(request)
    org = get_request_organization(request)
    is_staff = request.is_staff_user if hasattr(request, 'is_staff_user') else False
    in_global_view = not org and (request.user.is_superuser or is_staff)

    if in_global_view:
        rule = get_object_or_404(_access_rules_qs(request), pk=pk)
    else:
        rule = get_object_or_404(VaultAccessRule, pk=pk, organization=org)

    if request.method == 'POST':
        name = rule.name
        rule_org = rule.organization
        rule.delete()
        require_audit(
            'vault_access_rule_delete', request=request,
            user=request.user,
            action='delete',
            organization=rule_org,
            object_type='vault.VaultAccessRule',
            object_id=pk,
            object_repr=name,
            description=f'Deleted access rule "{name}"',
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
        )
        messages.success(request, f'Access rule "{name}" deleted.')
        return redirect('vault:access_rule_list')

    return render(request, 'vault/access_rule_confirm_delete.html', {
        'rule': rule,
    })
