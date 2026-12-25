"""
Mobile API vault endpoints (v3.17.449).

Backs the `mobile/app/vault/` screens. Mirrors the security guarantees
of the web vault:

  * Org-scoped via `accessible_org_ids` — users can only list / read
    passwords for organizations they belong to — and narrowed to the
    customers where their role grants `vault_view`. Other users'
    personal-vault rows are never returned.
  * Per-user reveal rate limit (30/hour) via `MobileVaultRevealRateThrottle`.
  * Every path asks vault.policy.decide() on the `mobile` channel (151.5):
    lockdown, suspension, classification, approval, access rules, MFA,
    step-up. An entry that needs an approval answers 403 with
    `code: approval_required` and `request_url` (202 before 151.5) so the
    mobile UI can deep-link to the web approval flow.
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
from vault.channel_access import audit_metadata, check, filter_listable, refusal_body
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
    `accessible_org_ids`. Search matches title / username / url (notes are not searched, 151.17).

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
        _, decision = check(request, 'mobile', 'create', organization_id=org_id)
        if not decision.allowed:
            return no_store(Response(refusal_body(decision, message_key='detail'), status=decision.status))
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
        return no_store(Response(_serialize_entry(entry), status=status.HTTP_201_CREATED))

    # Lockdown, suspension and identity per customer (decide(action='list')).
    qs = filter_listable(request, 'mobile', _visible_passwords(request.user)).select_related('organization')

    search = (request.query_params.get('search') or '').strip()
    if search:
        # 151.17: notes are no longer searched on mobile; an encrypted username
        # matches by exact blind index only (vault.metadata).
        from vault.metadata import search_q
        qs = qs.filter(search_q(search, ('title', 'username', 'url'), organization_ids=list(org_ids)))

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

    audit_metadata(request, 'mobile', count=total, query=search)
    return no_store(Response({
        'count': total,
        # Mobile PageResult expects next/previous as nullable URLs. We don't
        # build absolute URLs here (mobile uses ?page=N); pass null so the
        # client falls back to its own pagination logic.
        'next': None if (start + page_size) >= total else f'?page={page + 1}',
        'previous': None if page <= 1 else f'?page={page - 1}',
        'page': page,
        'page_size': page_size,
        'results': [_serialize_entry(p) for p in rows],
    }))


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
        _, decision = check(request, 'mobile', 'view_metadata', password)
        if not decision.allowed:
            return no_store(Response(refusal_body(decision, password, message_key='detail'),
                                     status=decision.status))
        audit_metadata(request, 'mobile', password=password)
        return no_store(Response(_serialize_entry(password)))

    # PATCH
    if not can_access_password(request.user, password, 'vault_edit'):
        return Response(
            {'detail': "You don't have permission to edit vault items."},
            status=status.HTTP_403_FORBIDDEN,
        )
    _, decision = check(request, 'mobile', 'edit', password)
    if not decision.allowed:
        return no_store(Response(refusal_body(decision, password, message_key='detail'), status=decision.status))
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

    secret_policy = None
    if 'password' in data:
        secret = data.get('password')
        if not isinstance(secret, str) or not secret:
            return Response({'detail': 'password cannot be blank'},
                            status=status.HTTP_400_BAD_REQUEST)
        # Overwriting the secret of an entry is its own action (151.5, G-13):
        # an approval-gated entry needs the requester's approval, spent below
        # in the same transaction as the change.
        _, decision = check(request, 'mobile', 'edit_secret', password)
        if not decision.allowed:
            return no_store(Response(refusal_body(decision, password, message_key='detail'),
                                     status=decision.status))
        secret_policy = decision.policy
        if secret_policy is not None and secret_policy.approval_required:
            from vault.permissions import _usable_approval
            if _usable_approval(password, request.user, channel='mobile', action='edit_secret',
                                policy=secret_policy) is None:
                return _approval_refusal(request, password, 'edit_secret')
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
            if rotated and secret_policy is not None and secret_policy.approval_required:
                from vault.permissions import claim_approval
                if not claim_approval(password, request.user, force=True, channel='mobile', action='edit_secret',
                                      policy=secret_policy):
                    transaction.set_rollback(True)
                    return _approval_refusal(request, password, 'edit_secret')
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

    return no_store(Response(_serialize_entry(password)))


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

    ip = get_client_ip(request)
    ua = (request.META.get('HTTP_USER_AGENT') or '')[:255]

    # === vault.policy.decide() on the mobile channel (151.5, G-11) ===
    # The same gate as every other channel (gate_reveal): permission,
    # lockdown, suspension, classification, approval, VaultAccessRule (fails
    # closed), MFA and step-up, with the stable refusal codes.
    from vault.permissions import RevealDenied, denial_body, gate_reveal
    try:
        decision = gate_reveal(request, password, channel='mobile')
    except RevealDenied as denial:
        return _reveal_refusal(request, password, denial, ip, ua)

    # The policy decision. A denial discloses nothing and an allowed reveal is
    # recorded durably below (disclose), so a failed write here is reported
    # (117.10) rather than refusing; it is never silently dropped.
    context = getattr(decision, 'context', {}) or {}
    audit_or_report(
        'credential_reveal_policy', request=request,
        user=request.user,
        action='read',
        organization=password.organization,
        object_type='password', object_id=password.pk,
        object_repr=password.title,
        description='ALLOWED mobile_password_reveal - ' + str(context.get('rule_reason', '')),
        ip_address=ip, user_agent=ua,
        extra_data={
            'matched_rule_id': context.get('matched_rule_id'),
            'access_ip': context.get('ip'),
            'access_country': context.get('country'),
            'channel': 'mobile',
        },
        success=True,
    )

    # === Audit + mark approval used, then decrypt (117.50) ===
    # disclose() re-decides inside its transaction (151.1), claims the
    # single-use approval with one conditional UPDATE (117.72) and writes the
    # durable audit row before the secret is decrypted.
    from vault.disclosure import (ApprovalAlreadyUsedError, DisclosureAuditError, DisclosureDenied,
                                  DisclosureReadError, disclose)
    from vault.policy import AccessRequest
    access = AccessRequest(user=request.user, request=request, channel='mobile', action='reveal_password',
                           credential=password)
    try:
        plaintext = disclose(request, password, channel='mobile', field='password',
                             description=f"Password '{password.title}' revealed via mobile",
                             reveal=password.get_password, access=access)
    except RevealDenied as denial:
        return _reveal_refusal(request, password, denial, ip, ua)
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
        from vault.refusal import guidance
        return no_store(Response({'detail': 'This credential requires approval before reveal.',
                                  'code': 'approval_required', 'requires_approval': True,
                                  'request_url': _request_url(password),
                                  'refusal': guidance('approval_already_used', password, request.user)},
                                 status=status.HTTP_403_FORBIDDEN))
    except DisclosureDenied as denial:  # 151.7: refused by the entry's classification policy
        return no_store(Response(denial_body(denial, password, message_key='detail', user=request.user),
                                 status=denial.status))
    except DisclosureAuditError:
        logger.error('Mobile reveal: audit entry for %s could not be written; not revealing', password.pk)
        return Response({'detail': 'This reveal could not be recorded, so it was not shown. Try again shortly.'},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)

    return no_store(Response({'secret': plaintext}, status=status.HTTP_200_OK))


def _request_url(password):
    """Where the user asks for an approval in the web app."""
    from django.urls import reverse
    try:
        return reverse('vault:password_request_reveal', args=[password.pk])
    except Exception:  # noqa: BLE001
        return f'/vault/passwords/{password.pk}/request-reveal/'


def _reveal_refusal(request, password, denial, ip='', ua=''):
    """A refused mobile reveal: nothing is disclosed, so the refusal stands
    even when its audit entry cannot be written; that failure is reported
    (117.10). The body carries the stable `code` (denial_body, `detail`);
    an approval refusal also names the web approval page (`request_url`)."""
    from vault.permissions import denial_body
    audit_or_report(
        'credential_reveal_refused', request=request,
        organization=password.organization, user=request.user,
        action='reveal_blocked_no_approval' if denial.requires_approval else 'reveal_blocked',
        object_type='password', object_id=password.pk,
        object_repr=password.title,
        description=f'Mobile password reveal blocked ({denial.code})',
        ip_address=ip, user_agent=ua,
        extra_data={'channel': 'mobile', 'code': denial.code},
        success=False,
    )
    body = denial_body(denial, password, message_key='detail', user=request.user)
    if denial.requires_approval:
        body['request_url'] = _request_url(password)
    return no_store(Response(body, status=denial.status))


def _approval_refusal(request, password, action):
    """403 approval_required for a secret overwrite of an approval-gated
    entry without a usable approval (151.5, G-13)."""
    from vault.permissions import RevealDenied
    denial = RevealDenied(403, 'This credential requires approval before its secret can be changed.',
                          requires_approval=True)
    audit_or_report(
        'credential_edit_refused', request=request, organization=password.organization, user=request.user,
        action='update', object_type='password', object_id=password.pk,
        object_repr=(password.title or '')[:255],
        description='Mobile secret change blocked (approval_required)',
        extra_data={'channel': 'mobile', 'code': denial.code, 'action': action}, success=False)
    from vault.refusal import guidance
    body = {'detail': denial.detail, 'code': denial.code, 'requires_approval': True,
            'request_url': _request_url(password), 'refusal': guidance(denial.code, password, request.user)}
    return no_store(Response(body, status=status.HTTP_403_FORBIDDEN))
