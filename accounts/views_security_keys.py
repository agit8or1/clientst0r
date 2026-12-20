"""
Security keys (151.11, WP-07): a user's own security keys, and
Administration → Security → Security keys for vault security administrators.

User page (Profile → Passkeys → Security keys): register a security key
(attestation requested, user verification required) when the install mode is
not `disabled`; revoke one's own key. Both need a fresh identity confirmation.

Administration page: viewing needs `vault_security_view` (or
`vault_security_admin`) install-wide; every change needs
`vault_security_admin` install-wide plus a fresh identity confirmation, and
is written to the audit log first (refused when that fails). A rule or the
switch to `enforced_by_rules` is shown with the users it would lock out and
saved only after confirmation, never when it would lock out every
administrator. Administrators cannot register keys for other users, approve
their own keys, or approve exemptions they requested (except the
single-administrator waiting period).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit

from . import hardware_keys, passkeys
from .hardware_keys import HardwareKeyError
from .models import (ApprovedAuthenticator, HardwareKeyExemption, HardwareKeyRequirement, HardwareKeySettings,
                     PasskeyCredential)
from .passkeys import PasskeyError


def _staff_only(request):
    from core.portal_surface import is_portal_user
    if is_portal_user(request.user):
        raise Http404


def _fresh(request) -> bool:
    from tech_access.protected import has_fresh_auth
    return has_fresh_auth(request)


def _confirm_identity(request):
    from tech_access.protected import reauthenticate
    error = reauthenticate(request, request.POST.get('password', ''), request.POST.get('otp', ''))
    if error:
        messages.error(request, error)
    else:
        messages.success(request, 'Identity confirmed for five minutes.')


def _has_totp(user):
    from django_otp.plugins.otp_totp.models import TOTPDevice
    return TOTPDevice.objects.filter(user=user, confirmed=True).exists()


def _key_rows(creds):
    return [{'cred': c, 'hardware_class': hardware_keys.current_class(c),
             'approved': hardware_keys.is_approved_hardware(c)} for c in creds]


# --- the user's own keys ---------------------------------------------------------------

@login_required
@require_http_methods(['GET', 'POST'])
@sensitive_post_parameters('password', 'otp')
@ratelimit(key='user', rate='30/h', method='POST', block=False)
def security_keys_mine(request):
    _staff_only(request)
    if request.method == 'POST':
        if getattr(request, 'limited', False):
            messages.error(request, 'Too many requests. Try again later.')
        elif request.POST.get('action') == 'confirm':
            _confirm_identity(request)
        else:
            messages.error(request, 'Unknown action.')
        return redirect('accounts:security_keys_mine')
    creds = PasskeyCredential.objects.filter(user=request.user).order_by('-revoked_at', 'created_at')
    return render(request, 'accounts/security_keys/mine.html', {
        'rows': _key_rows(creds),
        'enrolment': hardware_keys.enrolment_available(),
        'enforcing': hardware_keys.enforcing(),
        'fresh_auth': _fresh(request),
        'has_totp': _has_totp(request.user),
        'room': passkeys.user_passkeys(request.user).count() < passkeys.MAX_PASSKEYS,
        'exemption': hardware_keys.active_exemption(request.user),
    })


def _enrol_refusal(request):
    if not hardware_keys.enrolment_available():
        return JsonResponse({'ok': False, 'error': 'Security keys are turned off for this installation.',
                             'code': 'disabled'}, status=403)
    if not _fresh(request):
        request.session.pop(passkeys.SESSION_CHALLENGE, None)
        return JsonResponse({'ok': False, 'error': 'Confirm your identity first.', 'code': 'not_fresh'},
                            status=403)
    return None


@login_required
@require_POST
def security_key_register_options(request):
    _staff_only(request)
    refusal = _enrol_refusal(request)
    if refusal:
        return refusal
    if passkeys.user_passkeys(request.user).count() >= passkeys.MAX_PASSKEYS:
        return JsonResponse({'ok': False, 'error': 'You have the maximum number of passkeys and keys.',
                             'code': 'too_many'}, status=400)
    try:
        return JsonResponse({'ok': True, 'publicKey': passkeys.security_key_registration_options(request)})
    except PasskeyError as exc:
        return JsonResponse({'ok': False, 'error': exc.message, 'code': exc.code}, status=400)


@login_required
@require_POST
def security_key_register(request):
    _staff_only(request)
    refusal = _enrol_refusal(request)
    if refusal:
        return refusal
    try:
        cred, attestation = passkeys.register_security_key(request, request.body)
    except PasskeyError as exc:
        passkeys.audit(request, 'update', f'Security key registration refused ({exc.code})', success=False,
                       extra={'code': exc.code, 'purpose': passkeys.PURPOSE_SECURITY_KEY})
        return JsonResponse({'ok': False, 'error': exc.message, 'code': exc.code}, status=400)
    import django_otp
    fn = getattr(request.user, 'is_verified', None)
    if not (callable(fn) and fn()):
        django_otp.login(request, cred)
    passkeys.audit(request, 'create', f'Security key "{cred.name}" registered', credential=cred,
                   extra={'alg': cred.alg, 'format': cred.attestation_format, 'aaguid': cred.aaguid,
                          'hardware_class': cred.hardware_class, 'attestation_verified': cred.attestation_verified,
                          'backup_eligible': cred.backup_eligible, 'reason': attestation.reason[:200]})
    if cred.hardware_class == PasskeyCredential.HARDWARE_ATTESTED:
        messages.success(request, f'Security key "{cred.name}" registered and approved: its attestation chains '
                                  'to an approved authenticator\'s root certificate.')
    else:
        why = 'it is a synchronised passkey' if (cred.backup_eligible or cred.backup_state) else attestation.reason
        messages.warning(request, f'Security key "{cred.name}" registered as a passkey, but it is not an approved '
                                  f'hardware key: {why}')
    return JsonResponse({'ok': True, 'redirect': reverse('accounts:security_keys_mine')})


@login_required
@require_POST
def security_key_revoke(request, pk):
    _staff_only(request)
    cred = get_object_or_404(PasskeyCredential, pk=pk, user=request.user)
    if not _fresh(request):
        messages.error(request, 'Confirm your identity before revoking a key.')
        return redirect('accounts:security_keys_mine')
    from core.security_policy import require_2fa
    from django_otp import devices_for_user
    others = [d for d in devices_for_user(request.user, confirmed=True)
              if not (d.__class__ is cred.__class__ and d.pk == cred.pk)
              and d.__class__.__name__ != 'StaticDevice']
    if require_2fa() and not others:
        messages.error(request, 'Two-factor sign-in is required: add an authenticator app or another key before '
                                'revoking your last one.')
        return redirect('accounts:security_keys_mine')
    try:
        hardware_keys.revoke(cred, by=request.user, reason=request.POST.get('reason') or 'Revoked by its owner',
                             request=request)
    except HardwareKeyError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f'Key "{cred.name}" revoked.')
    return redirect('accounts:security_keys_mine')


# --- administration --------------------------------------------------------------------

def _can_view(user):
    from vault.policy_state import can_view_vault_security
    return bool(user.is_active and can_view_vault_security(user, None))


def _can_admin(user):
    from vault.policy_state import can_admin_vault_security
    return bool(user.is_active and can_admin_vault_security(user, None))


def _admin_context(request):
    from core.models import Organization
    from vault.classification import CLASSIFICATIONS, LABELS
    from .models import RoleTemplate
    rules = list(HardwareKeyRequirement.objects.select_related('user', 'role_template', 'organization'))
    creds = (PasskeyCredential.objects.filter(backup_eligible=False).select_related('user', 'approved_by')
             .order_by('user__username', 'created_at')[:300])
    exemptions = HardwareKeyExemption.objects.select_related('user', 'requested_by', 'approved_by')[:50]
    return {
        'settings_row': HardwareKeySettings.get_solo(),
        'mode_choices': HardwareKeySettings.MODE_CHOICES,
        'authenticators': ApprovedAuthenticator.objects.all(),
        'rules': [{'rule': r, 'label': hardware_keys.describe_rule(r)} for r in rules],
        'scope_choices': HardwareKeyRequirement.SCOPE_CHOICES,
        'rows': _key_rows(creds),
        'exemptions': [{'ex': e, 'active': e.approved_at and not e.ended_at and e.until
                        and e.until > timezone.now()}
                       for e in exemptions],
        'users': get_user_model().objects.filter(is_active=True).order_by('username')[:500],
        'roles': RoleTemplate.objects.order_by('name')[:300],
        'organizations': Organization.objects.order_by('name')[:500],
        'classifications': [(c, LABELS[c]) for c in CLASSIFICATIONS],
        'can_admin': _can_admin(request.user),
        'fresh_auth': _fresh(request),
        'has_totp': _has_totp(request.user),
        'max_hours': hardware_keys.EXEMPTION_MAX_HOURS,
        **_mds_context(request),
    }


def _mds_context(request):
    """151.11: the imported FIDO metadata (newest BLOB), searchable by name or AAGUID."""
    from . import fido_mds
    from .models import FidoMetadataEntry
    blob = fido_mds.latest_blob()
    q = (request.GET.get('mds_q') or '').strip()[:100]
    entries = FidoMetadataEntry.objects.none()
    if blob is not None:
        entries = FidoMetadataEntry.objects.filter(blob=blob)
        if q:
            entries = entries.filter(Q(description__icontains=q) | Q(aaguid__icontains=q.lower()))
    approved = set(ApprovedAuthenticator.objects.values_list('aaguid', flat=True))
    rows = [{'e': e, 'approved': e.aaguid in approved} for e in entries.order_by('description')[:50]]
    return {'mds_blob': blob, 'mds_rows': rows, 'mds_q': q,
            'mds_compromised_approved': list(ApprovedAuthenticator.objects.filter(
                aaguid__in=FidoMetadataEntry.objects.filter(blob=blob, compromised=True).values('aaguid'))
                .values_list('name', flat=True)) if blob else []}


@login_required
@require_http_methods(['GET', 'POST'])
@sensitive_post_parameters('password', 'otp')
@ratelimit(key='user', rate='60/h', method='POST', block=False)
def security_keys_admin(request):
    _staff_only(request)
    if not _can_view(request.user):
        return HttpResponseForbidden('You need the Vault security permission for every customer to see security '
                                     'key settings.')
    if request.method == 'GET':
        return render(request, 'accounts/security_keys/admin.html', _admin_context(request))
    if not _can_admin(request.user):
        return HttpResponseForbidden('Only vault security administrators can change security key settings.')
    if getattr(request, 'limited', False):
        messages.error(request, 'Too many requests. Try again later.')
        return redirect('accounts:security_keys_admin')
    action = request.POST.get('action', '')
    if action == 'confirm':
        _confirm_identity(request)
        return redirect('accounts:security_keys_admin')
    if not _fresh(request):
        messages.error(request, 'Confirm your identity before changing security key settings.')
        return redirect('accounts:security_keys_admin')
    handler = _ACTIONS.get(action)
    if handler is None:
        messages.error(request, 'Unknown action.')
        return redirect('accounts:security_keys_admin')
    try:
        response = handler(request)
    except HardwareKeyError as exc:
        messages.error(request, exc.message)
        response = None
    except Exception as exc:  # noqa: BLE001
        from audit.guard import AuditUnavailable, UNAVAILABLE_MESSAGE
        if not isinstance(exc, AuditUnavailable):
            raise
        messages.error(request, UNAVAILABLE_MESSAGE)
        response = None
    return response or redirect('accounts:security_keys_admin')


def _preview(request, *, title, intro, locked, hidden, confirm_label, admins_locked):
    return render(request, 'accounts/security_keys/confirm.html', {
        'title': title, 'intro': intro, 'locked': locked, 'hidden': hidden, 'confirm_label': confirm_label,
        'admins_locked': admins_locked,
    })


def _act_mode(request):
    mode = request.POST.get('mode', '')
    if mode == HardwareKeySettings.MODE_ENFORCED and request.POST.get('confirmed') != '1' \
            and hardware_keys.get_mode() != mode:
        rules = list(HardwareKeyRequirement.objects.all())
        return _preview(request, title='Enforce security key rules',
                        intro=f'{len(rules)} rule(s) will apply. These users cannot see the vault secrets the rules '
                              'cover until they register an approved security key:',
                        locked=hardware_keys.locked_out(rules), hidden={'action': 'mode', 'mode': mode},
                        confirm_label='Enforce the rules',
                        admins_locked=hardware_keys.all_administrators_locked_out(rules))
    hardware_keys.set_mode(mode, by=request.user, request=request)
    messages.success(request, 'Security key mode saved.')


def _act_authenticator(request):
    instance = None
    if request.POST.get('pk'):
        instance = get_object_or_404(ApprovedAuthenticator, pk=request.POST.get('pk'))
    hardware_keys.save_authenticator(
        by=request.user, request=request, instance=instance, aaguid=request.POST.get('aaguid', ''),
        name=request.POST.get('name', ''), trust_roots_pem=request.POST.get('trust_roots_pem', ''),
        attestation_required=request.POST.get('attestation_required') == 'on',
        notes=request.POST.get('notes', ''), enabled=request.POST.get('enabled', 'on') == 'on')
    messages.success(request, 'Approved authenticator saved.')


def _act_authenticator_delete(request):
    entry = get_object_or_404(ApprovedAuthenticator, pk=request.POST.get('pk'))
    hardware_keys.delete_authenticator(entry, by=request.user, request=request)
    messages.success(request, 'Approved authenticator removed. Keys of that model are no longer approved.')


def _act_rule(request):
    rule = hardware_keys.clean_rule(request.POST, by=request.user)
    if request.POST.get('confirmed') != '1':
        hidden = {k: request.POST.get(k, '') for k in
                  ('scope', 'user', 'role_template', 'organization', 'classification', 'password_pk', 'note')}
        hidden['action'] = 'rule'
        enforced = hardware_keys.enforcing()
        return _preview(request, title='Add a security key rule',
                        intro=(f'Rule: {hardware_keys.describe_rule(rule)}. ' + (
                            'It applies as soon as it is saved. ' if enforced else
                            'It applies once the mode is "Enforced by rules". ') +
                            'These users cannot see the vault secrets it covers until they register an approved '
                            'security key:'),
                        locked=hardware_keys.locked_out([rule]), hidden=hidden, confirm_label='Add the rule',
                        admins_locked=hardware_keys.all_administrators_locked_out(
                            list(HardwareKeyRequirement.objects.all()) + [rule]))
    hardware_keys.add_rule(rule, by=request.user, request=request)
    messages.success(request, 'Rule added.')


def _act_rule_delete(request):
    rule = get_object_or_404(HardwareKeyRequirement, pk=request.POST.get('pk'))
    hardware_keys.delete_rule(rule, by=request.user, request=request)
    messages.success(request, 'Rule removed.')


def _act_approve_key(request):
    cred = get_object_or_404(PasskeyCredential, pk=request.POST.get('pk'))
    hardware_keys.manual_approve(cred, by=request.user, request=request)
    messages.success(request, f'Key "{cred.name}" approved.')


def _act_revoke_key(request):
    cred = get_object_or_404(PasskeyCredential, pk=request.POST.get('pk'))
    hardware_keys.revoke(cred, by=request.user, reason=request.POST.get('reason', ''), request=request)
    messages.success(request, f'Key "{cred.name}" revoked.')


def _act_exemption(request):
    user = get_object_or_404(get_user_model(), pk=request.POST.get('user'), is_active=True)
    hardware_keys.request_exemption(user, by=request.user, reason=request.POST.get('reason', ''),
                                    hours=request.POST.get('hours', ''), request=request)
    messages.success(request, 'Exemption requested. Another vault security administrator must approve it.')


def _act_exemption_approve(request):
    ex = get_object_or_404(HardwareKeyExemption, pk=request.POST.get('pk'))
    hardware_keys.approve_exemption(ex, by=request.user, request=request)
    messages.success(request, 'Exemption approved.')


def _act_exemption_end(request):
    ex = get_object_or_404(HardwareKeyExemption, pk=request.POST.get('pk'))
    hardware_keys.end_exemption(ex, by=request.user, request=request)
    messages.success(request, 'Exemption ended.')


def _act_mds_import(request):
    """151.11: verify and import a FIDO Metadata Service BLOB uploaded as a file."""
    from . import fido_mds
    upload = request.FILES.get('blob')
    if upload is None:
        raise HardwareKeyError('Choose the BLOB file to upload.')
    if upload.size > fido_mds.MAX_BLOB_BYTES:
        raise HardwareKeyError('The file is too large for a FIDO metadata BLOB.')
    blob, report = fido_mds.import_blob(upload.read(), request.POST.get('root_pem', ''), by=request.user,
                                        request=request)
    msg = f'FIDO metadata BLOB no. {blob.no} imported: {report["entries"]} authenticator models.'
    if report['disabled']:
        msg += ' Disabled (reported compromised or revoked): ' + ', '.join(
            f'{name} ({status})' for name, _a, status in report['disabled']) + '.'
    messages.success(request, msg)
    for w in report['warnings']:
        messages.warning(request, w)


def _act_mds_use(request):
    from . import fido_mds
    entry = fido_mds.use_entry(request.POST.get('aaguid', ''), by=request.user, request=request)
    messages.success(request, f'Approved authenticator "{entry.name}" now uses the metadata root certificates.')


_ACTIONS = {
    'mode': _act_mode,
    'mds_import': _act_mds_import,
    'mds_use': _act_mds_use,
    'authenticator': _act_authenticator,
    'authenticator_delete': _act_authenticator_delete,
    'rule': _act_rule,
    'rule_delete': _act_rule_delete,
    'approve_key': _act_approve_key,
    'revoke_key': _act_revoke_key,
    'exemption': _act_exemption,
    'exemption_approve': _act_exemption_approve,
    'exemption_end': _act_exemption_end,
}
