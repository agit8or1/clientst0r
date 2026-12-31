"""Per-customer PSA settings and portal user invitations."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled, is_psa_enabled_for_client
from core.middleware import get_request_organization
from django.shortcuts import render, redirect, get_object_or_404
from django.http import Http404
from django.contrib import messages
from ..models import ClientPSASettings
from audit.models import AuditLog
from django.urls import reverse
from core.decorators import require_admin
from django.views.decorators.http import require_http_methods
from core.address_match import same_address
from core.safe_redirect import redirect_to_current_path
from ..visibility import is_msp_staff
from ._common import _client_ip, _customer_orgs


@login_required
@require_psa_enabled
def client_settings_view(request):
    """Per-customer PSA settings for the selected customer: the native PSA
    opt-out and the customer portal switch.

    Those are the only two per-customer switches anything reads
    (`is_psa_enabled_for_client` and the portal's membership query). The
    five other per-customer switches this page used to show (anonymous
    form, email-to-ticket, SMS, desktop alerts, external ingest) were never
    read and were removed in psa 0083, as the global ones were in core 0087.
    Superuser-only, like the global PSA settings page. Audited.
    """
    if not request.user.is_superuser:
        raise Http404()
    from psa.feature_flags import client_has_external_psa, get_external_psa_summary
    org = get_request_organization(request)
    if org is None:
        messages.info(request, 'Select a customer to change its PSA settings.')
        return redirect('psa:settings')
    has_external = client_has_external_psa(org)
    cps = ClientPSASettings.objects.filter(organization=org).first()

    from psa.models import CustomerTechnicianPreference as _Pref
    from psa.visibility import msp_technicians
    technician_choices = list(msp_technicians().order_by('username'))
    if request.method == 'POST' and request.POST.get('section') == 'technicians':
        # 114.9: preferred / avoided technicians for the dispatch suggestions.
        allowed = {u.pk for u in technician_choices}

        def _ids(key):
            return {int(v) for v in request.POST.getlist(key) if str(v).isdigit() and int(v) in allowed}
        preferred, avoid = _ids('preferred'), _ids('avoid')
        if preferred & avoid:
            messages.error(request, 'A technician can be preferred or avoided, not both.')
            return redirect(reverse('psa:client_settings') + '#technician-preferences')
        current = dict(_Pref.objects.filter(organization=org).values_list('technician_id', 'kind'))
        wanted = {**{uid: _Pref.KIND_PREFERRED for uid in preferred}, **{uid: _Pref.KIND_AVOID for uid in avoid}}
        if current != wanted:
            from django.db import transaction
            with transaction.atomic():
                _Pref.objects.filter(organization=org).exclude(technician_id__in=list(wanted)).delete()
                for uid, kind in wanted.items():
                    _Pref.objects.update_or_create(organization=org, technician_id=uid,
                                                   defaults={'kind': kind, 'created_by': request.user})
            names = {u.pk: u.username for u in technician_choices}
            fmt = lambda ids: ', '.join(sorted(names.get(i, f'#{i}') for i in ids)) or 'none'  # noqa: E731
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='psa.CustomerTechnicianPreference', object_id=org.pk,
                object_repr=f'Technician preferences for {org.name}'[:255],
                description=f'Technician preferences for {org.name}: preferred {fmt(preferred)}; avoid {fmt(avoid)}',
                ip_address=_client_ip(request), path=request.path,
                extra_data={'from': {str(k): v for k, v in current.items()},
                            'to': {str(k): v for k, v in wanted.items()}},
            )
        messages.success(request, f'Technician preferences for {org.name} saved.')
        return redirect(reverse('psa:client_settings') + '#technician-preferences')

    if request.method == 'POST':
        row = cps or ClientPSASettings(organization=org)
        before = ({'enabled': row.enabled, 'portal_enabled': row.portal_enabled,
                   'followup_override': row.followup_override} if cps else {})
        choices = dict(ClientPSASettings.FOLLOWUP_CHOICES)
        posted = request.POST.get('followup_override')
        if posted in choices:
            row.followup_override = posted
        if request.POST.get('reset_to_auto'):
            row.enabled = True  # a row with enabled=True is the auto-detect default
        else:
            row.enabled = (request.POST.get('enabled') == 'on') if not has_external else row.enabled
            row.portal_enabled = request.POST.get('portal_enabled') == 'on'
        row.save()
        after = {'enabled': row.enabled, 'portal_enabled': row.portal_enabled,
                 'followup_override': row.followup_override}
        changed = {k: {'from': before.get(k), 'to': v} for k, v in after.items() if before.get(k) != v}
        if changed:
            AuditLog.log(
                user=request.user, action='update' if cps else 'create', organization=org,
                object_type='psa.ClientPSASettings', object_id=row.pk,
                object_repr=f'PSA settings for {org.name}'[:255],
                description=f'Updated PSA settings for {org.name}: ' + ', '.join(
                    f'{k} {v["from"]} -> {v["to"]}' for k, v in changed.items()),
                ip_address=_client_ip(request), path=request.path,
                extra_data={'changed_fields': changed},
            )
        messages.success(request, f'PSA settings for {org.name} saved.')
        return redirect('psa:client_settings')

    saved_prefs = list(_Pref.objects.filter(organization=org).values_list('technician_id', 'kind'))
    return render(request, 'psa/client_settings.html', {
        'cps': cps or ClientPSASettings(organization=org),
        'current_organization': org,
        'effective_enabled': is_psa_enabled_for_client(org),
        'using_auto_detect': cps is None or cps.enabled,
        'has_external_psa': has_external,
        'external_psa_summary': get_external_psa_summary(org) if has_external else '',
        'technician_choices': technician_choices,
        'preferred_ids': {uid for uid, k in saved_prefs if k == _Pref.KIND_PREFERRED},
        'avoid_ids': {uid for uid, k in saved_prefs if k == _Pref.KIND_AVOID},
    })


# ---------------------------------------------------------------------------
# Invite a client portal user — creates User + Membership + emails a set-password link
# ---------------------------------------------------------------------------


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def portal_invite(request, org_id):
    """
    Send a portal invite to a client user. Creates a Django User (with
    an unusable password), a Membership in the client org, and emails
    a one-time tokenized set-password link.
    """
    from django.contrib.auth.models import User
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode
    from django.urls import reverse
    from django.core.mail import EmailMultiAlternatives
    from accounts.models import Membership, Role
    from psa.models import ClientPSASettings

    org = get_object_or_404(_customer_orgs(request), pk=org_id)

    if request.method == 'POST':
        email = (request.POST.get('email') or '').strip().lower()
        full_name = (request.POST.get('full_name') or '').strip()
        if not email or '@' not in email:
            messages.error(request, 'A valid email is required.')
            return redirect_to_current_path(request)

        # Ensure the org has portal_enabled — invite is meaningless otherwise.
        settings_row, _ = ClientPSASettings.objects.get_or_create(organization=org)
        if not settings_row.portal_enabled:
            settings_row.portal_enabled = True
            settings_row.save(update_fields=['portal_enabled', 'updated_at'])
            messages.info(request, f'Enabled the customer portal for {org.name}.')

        first, _, last = full_name.partition(' ')
        existing = User.objects.filter(same_address('email', email)).order_by('pk').first()
        if existing is not None and (
                existing.is_superuser or existing.is_staff or is_msp_staff(existing)):
            # A portal invite would mint a set-password link for this account
            # (shown on screen when mail fails) and attach it to a customer:
            # never for an MSP account.
            messages.error(request, f'{email} belongs to an MSP staff account and cannot be '
                                    f'invited to a customer portal.')
            return redirect_to_current_path(request)
        if existing is None:
            user = User.objects.create(
                username=email[:150], email=email, first_name=first[:30],
                last_name=last[:150], is_active=True)
            user.set_unusable_password()
            user.save()
        else:
            user = existing
        # An account that already has a password, or belongs to another
        # customer, is added without a set-password link: the link resets the
        # password, and handing it to whoever sent the invite would let them
        # take over somebody else's account.
        fresh_account = (not user.has_usable_password() and not Membership.objects.filter(
            user=user).exclude(organization=org).exists())

        is_org_admin = request.POST.get('is_org_admin') == 'on'
        # Delegation (accounts.delegation): a new member needs invite rights
        # here and gets Read-Only; re-inviting an existing member (which
        # reactivates a suspended one) is managing that member, so the
        # inviter may not exceed or undo what they could not change
        # directly; nobody re-invites themselves.
        from accounts.delegation import can_assign_role, can_manage_member
        existing_m = Membership.objects.filter(user=user, organization=org).first()
        # A new portal user sees only their own tickets and may file and
        # reply to them: Read-Only plus the Ticket Contributor add-on
        # (accounts.portal_access). Organization-wide tickets, approvals and
        # agreement evidence are separate, explicit grants.
        from accounts.portal_access import CONTRIBUTOR, addon_templates
        from accounts.models import RoleTemplate
        contributor = addon_templates(RoleTemplate).get(CONTRIBUTOR)
        contributor_denied = ''
        if existing_m is None:
            verdict = can_assign_role(request.user, org, None, simple_role=Role.READONLY, target_user=user)
            if verdict and contributor is not None:
                with_addon = can_assign_role(request.user, org, None, simple_role=Role.READONLY,
                                             target_user=user, additional_roles=[contributor])
                if not with_addon:
                    contributor_denied = with_addon.reason
                    contributor = None
        else:
            verdict = can_manage_member(request.user, org, existing_m)
        if verdict and is_org_admin and not request.user.is_superuser:
            from accounts.permission_utils import user_has_org_perm
            if not user_has_org_perm(request.user, org, 'org_manage_members'):
                from accounts.delegation import Verdict
                verdict = Verdict(False, "Making someone a portal administrator needs 'org_manage_members'.")
        if not verdict:
            from accounts.role_audit import record_delegation_denied
            record_delegation_denied(request, 'portal invite', verdict.reason, organization=org, target=user)
            if existing is None:
                user.delete()
            messages.error(request, verdict.reason)
            return redirect_to_current_path(request)
        membership, m_created = Membership.objects.get_or_create(
            user=user, organization=org,
            defaults={'role': Role.READONLY, 'is_active': True,
                      'is_org_admin': is_org_admin,
                      'invited_by': request.user},
        )
        if m_created:
            if contributor is not None:
                membership.additional_roles.add(contributor)
            else:
                messages.warning(request, f'{email} can sign in but cannot file or reply to tickets until '
                                          'someone adds the Ticket Contributor role'
                                          + (f' ({contributor_denied})' if contributor_denied else '') + '.')
        if not m_created:
            # Re-inviting someone reactivates them; it never changes the
            # role they already hold (it used to reset it to Read-Only).
            membership.is_active = True
            membership.is_org_admin = membership.is_org_admin or is_org_admin
            membership.save(update_fields=['is_active', 'is_org_admin', 'updated_at'])

        if not fresh_account:
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='auth.User', object_id=user.pk,
                object_repr=f'portal user {email}',
                description=f'Added existing account {email} to {org.name} portal (no password link)',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'{email} already has an account; they can sign in at '
                                      f'{request.build_absolute_uri("/portal/")} to reach {org.name}.')
            return redirect('psa:client_account', org_id=org.pk)

        # Build one-time password-set link
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        # Both links are on the customer portal (its own host name when one
        # is configured), never on the staff sign-in.
        from core.portal_surface import portal_absolute_url, portal_login_path
        path = reverse('portal_auth:set_password',
                       kwargs={'uidb64': uid, 'token': token})
        link = portal_absolute_url(path, request)

        portal_url = portal_absolute_url(portal_login_path(), request)
        subject = f'Your support portal account for {org.name}'
        text = (
            f'Hello{(" " + first) if first else ""},\n\n'
            f'You have been invited to access the support portal for {org.name}.\n\n'
            f'1. Click the link below to set your password:\n   {link}\n\n'
            f'2. After setting your password, sign in at:\n   {portal_url}\n\n'
            f'From there you can submit tickets, see updates from our support '
            f'team, and read knowledge-base articles we make available.\n\n'
            f'If you did not expect this invitation, you can safely ignore this email.\n'
        )
        try:
            msg = EmailMultiAlternatives(subject, text, to=[email])
            msg.send(fail_silently=False)
        except Exception as exc:
            messages.warning(request, f'User created but email send failed: {exc}. Invite link: {link}')
        else:
            messages.success(request, f'Invited {email} to the {org.name} portal.')

        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='auth.User', object_id=user.pk,
            object_repr=f'portal user {email}',
            description=f'Invited {email} to {org.name} portal (membership=readonly)',
            ip_address=_client_ip(request), path=request.path,
        )
        return redirect('psa:client_account', org_id=org.pk)

    # GET — show the invite form
    return render(request, 'psa/portal_invite.html', {
        'org': org,
    })
