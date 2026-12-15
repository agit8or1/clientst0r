"""The Access card on a vault entry's page (roadmap 151.12): approval status
and request form, break-glass, checkout, and time-limited grants for
approvers. Every form posts to a view that decides it again server side; the
card only hides controls that would be refused. No secret is read here."""
from django import template
from django.utils import timezone

register = template.Library()

HOUR_CHOICES = (1, 4, 8, 24)
GRANT_HOUR_CHOICES = (1, 4, 8, 24, 72, 168)


def _grantees(password, actor):
    from django.contrib.auth import get_user_model
    from accounts.permission_utils import user_has_org_perm
    users = get_user_model().objects.filter(is_active=True).exclude(pk=actor.pk).order_by('username')[:300]
    return [u for u in users if user_has_org_perm(u, password.organization_id, 'vault_view_password')]


@register.inclusion_tag('vault/access/_credential_card.html', takes_context=True)
def credential_access_card(context, password):
    request = context.get('request')
    out = {'show': False, 'password': password, 'csrf_token': context.get('csrf_token')}
    if request is None or password is None or getattr(password, 'is_personal', False):
        return out
    from vault import approvals
    from vault.models import VaultCheckout, VaultRevealRequest
    from vault.permissions import can_access_password
    from vault.policy import AccessRequest, decide
    user = request.user
    if not can_access_password(user, password):
        return out
    policy = approvals.policy_for(password, request)
    needs = approvals.approval_needed(password, policy)
    now = timezone.now()
    holder = (VaultCheckout.objects.filter(password=password, checked_in_at__isnull=True, due_at__gt=now)
              .select_related('user').first())
    approver = decide(AccessRequest(user=user, request=request, channel='web', action='approve',
                                    credential=password, requester_id=0)).allowed
    single_only = approvals.single_use_only(policy)
    grant_problem = approvals.grant_refusal(policy, password)
    # 151.16: a high-security entry is opened in the browser (hp_fetch, web
    # only); the card offers only that binding and no break-glass.
    host_proof = approvals.is_host_proof(password)
    usable_action = 'hp_fetch' if host_proof else 'reveal_password'
    request_channels = approvals.request_channels_for(password)
    out.update({
        'show': True,
        'needs': needs,
        'policy': policy,
        'two_person': approvals.required_approvers(policy) >= 2,
        'single_only': single_only,
        'holder': holder,
        'holder_is_me': holder is not None and holder.user_id == user.pk,
        'can_manage_holder': holder is not None and approvals.can_manage_grant(user, holder),
        'host_proof': host_proof,
        'usable': (approvals.find_usable(password, user, channel='web', action=usable_action, policy=policy)
                   if needs else None),
        'pending': list(VaultRevealRequest.objects.filter(password=password, requester=user, status='pending')
                        .order_by('-requested_at')[:5]) if needs else [],
        'channels': [(c, approvals.CHANNEL_LABELS[c]) for c in request_channels if c != 'portal']
                    + ([] if single_only or host_proof else [('any', approvals.CHANNEL_LABELS['any'])]),
        'actions': [(a, approvals.ACTION_LABELS[a]) for a in approvals.request_actions_for(password)]
                   + ([] if single_only else [('any', approvals.ACTION_LABELS['any'])]),
        'break_glass_actions': [(a, approvals.ACTION_LABELS[a]) for a in approvals.request_actions_for(password)
                                if a != 'edit_secret'],
        'break_glass': needs and policy.break_glass_allowed and not host_proof,
        'can_checkout': holder is None and not approvals.checkout_refusal(policy),
        'checkout_hours': HOUR_CHOICES,
        'grant_hours': GRANT_HOUR_CHOICES,
        'can_grant': needs and approver and not grant_problem,
        'grantees': _grantees(password, user) if (needs and approver and not grant_problem) else [],
        'grants': list(password.access_grants.filter(revoked_at__isnull=True, ends__gt=now)
                       .select_related('user')) if approver else [],
        'grant_channels': [(c, approvals.CHANNEL_LABELS[c]) for c in approvals.GRANT_CHANNELS],
    })
    return out
