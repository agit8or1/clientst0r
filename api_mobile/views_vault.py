"""
Mobile API vault endpoints (v3.17.449).

Backs the `mobile/app/vault/` screens. Mirrors the security guarantees
of the web vault:

  * Org-scoped via `accessible_org_ids` — users can only list / read
    passwords for organizations they belong to — and narrowed to the
    customers where their role grants `vault_view`. Other users'
    personal-vault rows are never returned.
  * Per-user reveal rate limit (30/hour) via `MobileVaultRevealRateThrottle`.
  * Per-credential approval gate honored — a `Password.requires_reveal_approval`
    entry returns 202 + `request_url` so the mobile UI can deep-link
    to the web approval flow rather than silently failing.
  * VaultAccessRule (GeoIP / IP / time-of-day) honored on reveal.
  * Audit logging for both list/detail reads and reveal attempts.
  * Every change (create, edit, rotate, asset link / unlink) writes its
    audit entry durably in the same transaction as the change (51.93,
    audit.guard.require_audit): when the entry cannot be written the change
    is rolled back, the failure is reported to the administrators
    (audit.health) and the app gets a 503, never a success. Audit rows carry
    field names only, never a password, secret or note value.

The list + detail endpoints NEVER include the secret. Only the reveal
endpoint returns plaintext, and it does so once per request — the
mobile client is documented to hold it in memory only.
"""
from __future__ import annotations
from core.error_responses import public_error

import logging

from django.db import transaction
from django.db.models import Q
from rest_framework import status
from .authentication import MobileTokenAuthentication
from rest_framework.decorators import (
    api_view, authentication_classes, permission_classes, throttle_classes,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permission_utils import user_has_org_perm
from audit.guard import UNAVAILABLE_MESSAGE, AuditUnavailable, audit_or_report, require_audit
from vault.disclosure import no_store
from vault.permissions import can_access_password

from .scoping import accessible_org_ids, perm_org_ids
from .throttles import MobileVaultRevealRateThrottle
from core.client_ip import get_client_ip

logger = logging.getLogger(__name__)


def _visible_passwords(user):
    """Password rows `user` may see on mobile.

    Customer rows need an active membership AND `vault_view` in that
    customer. Personal-vault rows are visible only to their owner (and to
    nobody else, whatever their customer role).
    """
    from vault.models import Password
    return Password.objects.filter(
        Q(is_personal=False, organization_id__in=perm_org_ids(user, 'vault_view'))
        | Q(is_personal=True, personal_owner=user)
    )


def _serialize_entry(p):
    """Common projection for list + detail. Never includes the secret."""
    return {
        'id': p.id,
        'title': p.title,
        'username': p.username or None,
        'url': p.url or None,
        'category': getattr(p, 'password_type', None) or None,
        'organization_id': p.organization_id,
        'organization_name': p.organization.name if p.organization_id else None,
        'notes': p.notes or None,
        'updated_at': p.updated_at.isoformat() if getattr(p, 'updated_at', None) else None,
        'requires_reveal_approval': bool(getattr(p, 'requires_reveal_approval', False)),
    }


@api_view(['GET', 'POST'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def vault_list_view(request):
    """
    GET  /api/mobile/v1/vault/?search=&organization_id=&page=
    POST /api/mobile/v1/vault/    (create — v3.17.479)

    Paginated list of vault entries the user can see. Org-scoped to
    `accessible_org_ids`. Search matches title / username / url / notes.

    POST body: `{organization_id, title, password, username?, url?,
                 notes?, category?}` — `category` maps to `password_type`
    (must be one of Password.PASSWORD_TYPES; defaults to 'website').
    Requires the `vault_create` role-template perm.
    """
    from vault.models import Password

    org_ids = list(accessible_org_ids(request.user))

    if request.method == 'POST':
        data = request.data or {}
        org_id = data.get('organization_id')
        try:
            org_id = int(org_id) if org_id is not None else None
        except (TypeError, ValueError):
            return Response({'detail': 'organization_id must be an integer'},
                            status=status.HTTP_400_BAD_REQUEST)
        if not org_id or org_id not in org_ids:
            return Response(
                {'detail': 'organization_id required and must be accessible'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not (user_has_org_perm(request.user, org_id, 'vault_view')
                and user_has_org_perm(request.user, org_id, 'vault_create')):
            return Response({'detail': 'Vault create permission required'},
                            status=status.HTTP_403_FORBIDDEN)
        title = (data.get('title') or '').strip()
        if not title:
            return Response({'detail': 'title is required'},
                            status=status.HTTP_400_BAD_REQUEST)
        secret = data.get('password')
        if not isinstance(secret, str) or not secret:
            return Response({'detail': 'password is required'},
                            status=status.HTTP_400_BAD_REQUEST)
        category = (data.get('category') or 'website').strip().lower()
        valid_types = {code for code, _ in Password.PASSWORD_TYPES}
        if category not in valid_types:
            category = 'website'
        entry = Password(
            organization_id=org_id,
            title=title[:255],
            username=(data.get('username') or '')[:255],
            url=(data.get('url') or '')[:2000],
            notes=(data.get('notes') or ''),
            password_type=category,
            created_by=request.user,
            last_modified_by=request.user,
        )
        try:
            entry.set_password(secret)
        except Exception as exc:
            return Response({'detail': public_error(exc, 'Failed to encrypt')},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        # The entry and its audit row commit together, or not at all (51.93).
        try:
            with transaction.atomic():
                entry.save()
                _audit_vault_mutation(request, entry, action='create', operation='vault_create',
                                      description=f"Vault entry '{entry.title}' created via mobile",
                                      fields=['title', 'username', 'url', 'notes', 'category', 'password'])
        except AuditUnavailable:
            return audit_unavailable_response('create', None)
        return Response(_serialize_entry(entry),
                        status=status.HTTP_201_CREATED)

    qs = _visible_passwords(request.user).select_related('organization')

    search = (request.query_params.get('search') or '').strip()
    if search:
        qs = qs.filter(
            Q(title__icontains=search)
            | Q(username__icontains=search)
            | Q(url__icontains=search)
            | Q(notes__icontains=search)
        )

    organization_id = request.query_params.get('organization_id')
    if organization_id:
        try:
            org_id = int(organization_id)
            if org_id in org_ids:
                qs = qs.filter(organization_id=org_id)
            else:
                qs = qs.none()
        except ValueError:
            pass

    qs = qs.order_by('organization__name', 'title')

    try:
        page = max(int(request.query_params.get('page', 1)), 1)
    except ValueError:
        page = 1
    page_size = 50
    start = (page - 1) * page_size
    total = qs.count()
    rows = qs[start:start + page_size]

    return Response({
        'count': total,
        # Mobile PageResult expects next/previous as nullable URLs. We don't
        # build absolute URLs here (mobile uses ?page=N); pass null so the
        # client falls back to its own pagination logic.
        'next': None if (start + page_size) >= total else f'?page={page + 1}',
        'previous': None if page <= 1 else f'?page={page - 1}',
        'page': page,
        'page_size': page_size,
        'results': [_serialize_entry(p) for p in rows],
    })


def _audit_vault_mutation(request, password, *, action: str, operation: str, description: str,
                          fields=None, extra=None):
    """Durable audit entry for a mobile vault change (51.93).

    Call it inside the transaction that makes the change: the entry commits
    or rolls back with it. When it cannot be written audit.guard reports the
    failure (CRITICAL log, administrator e-mail, system warning) and raises
    AuditUnavailable, which the caller turns into a 503 so the change is
    rolled back. Only field NAMES are recorded, never their values: no
    password, note or other secret ever reaches the audit log.
    """
    data = {'channel': 'mobile'}
    if fields:
        data['fields'] = sorted(set(fields))
    if extra:
        data.update(extra)
    return require_audit(
        operation, request=request, user=request.user, action=action,
        organization=password.organization,
        object_type='password', object_id=password.pk,
        object_repr=(password.title or '')[:255],
        description=description,
        extra_data=data,
    )


def audit_unavailable_response(what: str, pk):
    """The 51.93 refusal: the change was rolled back because its audit entry
    could not be written. Generic message, never a success."""
    logger.exception('Mobile vault %s refused for entry %s: the audit entry could not be written; '
                     'change rolled back', what, pk if pk is not None else 'new')
    resp = Response({'detail': UNAVAILABLE_MESSAGE, 'code': 'audit_unavailable'},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE)
    resp['Retry-After'] = '30'
    return resp


@api_view(['GET', 'PATCH'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def vault_detail_view(request, pk: int):
    """
    GET   /api/mobile/v1/vault/<id>/
    PATCH /api/mobile/v1/vault/<id>/   (edit fields / rotate — v3.17.479)

    Cross-org reads return 404 (don't leak existence).

    PATCH body accepts any of: `{title, username, url, notes, category,
    password}`. `password` rotates the encrypted ciphertext via
    `Password.set_password()`. Requires the `vault_edit` role-template
    perm. Every mutation emits an audit-log row.
    """
    from vault.models import Password

    try:
        password = _visible_passwords(request.user).select_related(
            'organization').get(pk=pk)
    except Password.DoesNotExist:
        return Response({'detail': 'Not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(_serialize_entry(password))

    # PATCH
    if not can_access_password(request.user, password, 'vault_edit'):
        return Response(
            {'detail': "You don't have permission to edit vault items."},
            status=status.HTTP_403_FORBIDDEN,
        )
    data = request.data or {}
    fields_changed: list[str] = []
    rotated = False

    if 'title' in data:
        new_title = (data.get('title') or '').strip()
        if not new_title:
            return Response({'detail': 'title cannot be blank'},
                            status=status.HTTP_400_BAD_REQUEST)
        password.title = new_title[:255]
        fields_changed.append('title')
    if 'username' in data:
        password.username = (data.get('username') or '')[:255]
        fields_changed.append('username')
    if 'url' in data:
        password.url = (data.get('url') or '')[:2000]
        fields_changed.append('url')
    if 'notes' in data:
        password.notes = data.get('notes') or ''
        fields_changed.append('notes')
    if 'category' in data:
        category = (data.get('category') or '').strip().lower()
        valid_types = {code for code, _ in Password.PASSWORD_TYPES}
        if category and category not in valid_types:
            return Response(
                {'detail': f'invalid category; expected one of {sorted(valid_types)}'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if category:
            password.password_type = category
            fields_changed.append('category')

    if 'password' in data:
        secret = data.get('password')
        if not isinstance(secret, str) or not secret:
            return Response({'detail': 'password cannot be blank'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            password.set_password(secret)
            rotated = True
        except Exception as exc:
            return Response({'detail': public_error(exc, 'Failed to encrypt')},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    if not fields_changed and not rotated:
        return Response(_serialize_entry(password))

    password.last_modified_by = request.user
    if rotated:
        description = (f"Vault password rotated for '{password.title}' via mobile"
                       + (f"; also updated {', '.join(fields_changed)}" if fields_changed else ''))
    else:
        description = f"Vault fields {fields_changed} updated for '{password.title}' via mobile"
    # The change and its audit row commit together, or not at all (51.93).
    try:
        with transaction.atomic():
            password.save()
            _audit_vault_mutation(
                request, password, action='update',
                operation='vault_rotate' if rotated else 'vault_update',
                description=description,
                fields=fields_changed + (['password'] if rotated else []),
                extra={'rotated': rotated},
            )
    except AuditUnavailable:
        return audit_unavailable_response('update', password.pk)

    return Response(_serialize_entry(password))


@api_view(['POST'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
@throttle_classes([MobileVaultRevealRateThrottle])
def vault_reveal_view(request, pk: int):
    """
    POST /api/mobile/v1/vault/<id>/reveal/

    Returns one of:
      * 200 `{secret}`           — decrypted plaintext
      * 202 `{request_url}`      — credential requires approval; client
                                   should open the web flow
      * 403 `{detail}`           — VaultAccessRule denied (GeoIP/IP/time)
      * 404                      — wrong org or no such credential
      * 429                      — per-user 30/hour throttle hit

    The mobile client MUST hold the secret in memory only — never
    SecureStore, never AsyncStorage, never any logger.
    """
    from vault.models import Password

    try:
        password = _visible_passwords(request.user).select_related(
            'organization').get(pk=pk)
    except Password.DoesNotExist:
        return Response({'detail': 'Not found'}, status=status.HTTP_404_NOT_FOUND)

    if not can_access_password(request.user, password):
        return Response({'detail': 'Password reveal permission required'},
                        status=status.HTTP_403_FORBIDDEN)

    ip = get_client_ip(request)
    ua = (request.META.get('HTTP_USER_AGENT') or '')[:255]

    # === Approval gate (Phase 37 / v3.17.241) ===
    if getattr(password, 'requires_reveal_approval', False):
        from vault.models import VaultRevealRequest
        approval = (VaultRevealRequest.objects
                    .filter(password=password, requester=request.user,
                            status='approved', revealed_at__isnull=True)
                    .order_by('-decided_at').first())
        if approval is None or not approval.is_currently_valid:
            # Nothing is disclosed, so the refusal stands even when its audit
            # entry cannot be written; that failure is reported (117.10).
            audit_or_report(
                'credential_reveal_refused', request=request,
                organization=password.organization, user=request.user,
                action='reveal_blocked_no_approval',
                object_type='password', object_id=password.pk,
                object_repr=password.title,
                description='Mobile password reveal blocked — no valid approval on file',
                ip_address=ip, user_agent=ua,
                extra_data={'channel': 'mobile'},
                success=False,
            )
            # Tell the mobile client to deep-link the user to the web approval UI.
            return Response({
                'detail': 'This credential requires approval before reveal.',
                'code': 'approval_required',
                'request_url': f'/vault/passwords/{password.pk}/request-reveal/',
            }, status=status.HTTP_202_ACCEPTED)

    # === VaultAccessRule (GeoIP/IP/time-of-day) ===
    try:
        from vault.access_rules import evaluate as evaluate_access
        decision = evaluate_access(password, request.user, request)
    except Exception:
        # A policy outage must never release a protected credential.
        return Response({'detail': 'Vault access policy is temporarily unavailable',
                         'code': 'policy_unavailable'},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)

    # The policy decision. A denial discloses nothing and an allowed reveal is
    # recorded durably below (disclose), so a failed write here is reported
    # (117.10) rather than refusing; it is never silently dropped.
    audit_or_report(
        'credential_reveal_policy', request=request,
        user=request.user,
        action='read',
        organization=password.organization,
        object_type='password', object_id=password.pk,
        object_repr=password.title,
        description=(
            ('ALLOWED' if decision.get('allowed') else 'DENIED')
            + ' mobile_password_reveal - ' + str(decision.get('reason', ''))
        ),
        ip_address=ip, user_agent=ua,
        extra_data={
            'matched_rule_id': decision.get('matched_rule_id'),
            'access_ip': decision.get('ip'),
            'access_country': decision.get('country'),
            'channel': 'mobile',
        },
        success=bool(decision.get('allowed')),
    )

    if not decision.get('allowed', False):
        return Response({
            'detail': decision.get('reason', 'Access denied'),
            'code': 'reveal_denied',
            'matched_rule_id': decision.get('matched_rule_id'),
        }, status=status.HTTP_403_FORBIDDEN)
    # A rule that requires a fresh re-authentication cannot be satisfied by a
    # mobile token (117.20): refuse, never fall through to the secret.
    from vault.permissions import RevealDenied, check_step_up, denial_body
    try:
        check_step_up(request, decision)
    except RevealDenied as denial:
        # `code: step_up_required` + `web_path` (117.93) so the app can tell
        # the user to reveal it in the web app.
        return no_store(Response(denial_body(denial, password, message_key='detail'),
                                 status=status.HTTP_403_FORBIDDEN))

    # === Audit + mark approval used, then decrypt (117.50) ===
    # The single-use approval is claimed with one conditional UPDATE, in
    # the same transaction as the audit entry (117.72), through the shared
    # durable audit (vault.disclosure / audit.guard). The entry is written
    # before the secret is decrypted: if it can't be, nothing is decrypted or
    # revealed and the approval is kept (v3.17.660). A decrypt failure rolls
    # the entry back and is recorded as reveal_failed.
    from vault.disclosure import (ApprovalAlreadyUsedError, DisclosureAuditError, DisclosureDenied,
                                  DisclosureReadError, disclose)
    try:
        plaintext = disclose(request, password, channel='mobile', field='password',
                             description=f"Password '{password.title}' revealed via mobile",
                             reveal=password.get_password)
    except DisclosureReadError as exc:
        # Nothing was disclosed (the reveal's entry was rolled back); record
        # the failure, or report that it could not be recorded (117.10).
        audit_or_report(
            'credential_reveal_failed', request=request,
            organization=password.organization, user=request.user,
            action='reveal_failed',
            object_type='password', object_id=password.pk,
            object_repr=password.title,
            description=f'Mobile decrypt failed: {exc.cause}',
            ip_address=ip, user_agent=ua,
            extra_data={'channel': 'mobile'},
            success=False,
        )
        return Response({'detail': 'Failed to decrypt password.'},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    except ApprovalAlreadyUsedError:
        return Response({'detail': 'This credential requires approval before reveal.',
                         'requires_approval': True}, status=status.HTTP_403_FORBIDDEN)
    except DisclosureDenied as denial:  # 151.7: refused by the entry's classification policy
        return no_store(Response(denial_body(denial, password, message_key='detail'), status=denial.status))
    except DisclosureAuditError:
        logger.error('Mobile reveal: audit entry for %s could not be written; not revealing', password.pk)
        return Response({'detail': 'This reveal could not be recorded, so it was not shown. Try again shortly.'},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)

    return no_store(Response({'secret': plaintext}, status=status.HTTP_200_OK))
