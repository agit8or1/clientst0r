"""Step runners for an executing provisioning proposal (109.3).

Each runner looks the tenant state up before writing (so a repeated run never
creates a second user, licence or membership), writes only what is missing,
and reads the result back: a step is DONE only when the read-back confirms
it. A runner returns (status, message, confirmation); the confirmation holds
the provider's read-back facts, never a secret.
"""
from __future__ import annotations

import secrets
import string

from django.utils import timezone

from integrations.providers.m365_admin import AdminGraphError


def _skus(user):
    return {str(lic.get('skuId', '')).lower() for lic in (user or {}).get('assignedLicenses') or []
            if isinstance(lic, dict)}


def _confirm(user):
    return {'id': user.get('id'), 'userPrincipalName': user.get('userPrincipalName'),
            'accountEnabled': user.get('accountEnabled'), 'skuIds': sorted(_skus(user))}


class Context:
    def __init__(self, prop, client, actor):
        self.prop, self.client, self.actor, self.spec = prop, client, actor, prop.spec

    def user(self):
        """The tenant user this proposal acts on (by immutable id when known)."""
        ref = self.prop.target_object_id or self.spec.get('user_object_id') or self.spec['upn']
        u = self.client.find_user(ref)
        if u is None:
            raise AdminGraphError('The user was not found in the tenant.', 404)
        return u


# -- onboarding ------------------------------------------------------------------------

SYMBOLS = '!@#$%^&*-_'
PASSWORD_CLASSES = (string.ascii_lowercase, string.ascii_uppercase, string.digits, SYMBOLS)


def _temp_password(length=20):
    """A random password with every character class (Entra complexity)."""
    chars = [secrets.choice(cls) for cls in PASSWORD_CLASSES]
    alphabet = ''.join(PASSWORD_CLASSES)
    chars += [secrets.choice(alphabet) for _ in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


def _store_password(ctx, password):
    """The temporary password goes to the customer's vault, nowhere else."""
    from vault.models import Password
    entry = Password(organization=ctx.prop.organization, title=f'Microsoft 365: {ctx.spec["upn"]}'[:255],
                     username=ctx.spec['upn'], password_type='email', created_by=ctx.actor,
                     notes=(f'Temporary password set by provisioning proposal #{ctx.prop.pk} '
                            f'(ticket {ctx.prop.ticket.ticket_number}); Microsoft asks for a new one at first '
                            'sign-in.'))
    entry.set_password(password)
    entry.save()
    return entry.pk


def _adoptable(ctx, existing, step):
    """An existing user with the planned sign-in name is ours only when this
    or an earlier proposal of this customer created it."""
    from integrations.models import M365AdminProposal
    if step.params.get('create_sent_at'):
        return True
    return M365AdminProposal.objects.filter(organization=ctx.prop.organization, connection=ctx.prop.connection,
                                            kind='onboard', target_object_id=existing.get('id')).exists()


def _existing(ctx, step):
    """(result, handled) for a user that already exists; handled False when
    there is none and it must be created."""
    if ctx.prop.target_object_id:
        u = ctx.client.find_user(ctx.prop.target_object_id)
        if u is not None:
            return ('done', 'User exists (created earlier by this proposal); not created again.', _confirm(u)), True
    existing = ctx.client.find_user(ctx.spec['upn'])
    if existing is None:
        return None, False
    if not _adoptable(ctx, existing, step):
        msg = ('A user with this sign-in name already exists and was not created by a Clientst0r proposal; '
               'nothing was created.')
        return ('failed', msg, {'id': existing.get('id')}), True
    ctx.prop.target_object_id = existing['id']
    ctx.prop.save(update_fields=['target_object_id'])
    return ('done', 'User already created by a Clientst0r proposal; not created again.', _confirm(existing)), True


OPTIONAL_USER_FIELDS = (('given_name', 'givenName'), ('surname', 'surname'), ('job_title', 'jobTitle'),
                        ('department', 'department'), ('usage_location', 'usageLocation'))


def create_user(ctx, step):
    result, handled = _existing(ctx, step)
    if handled:
        return result
    password = _temp_password()
    vault_pk = _store_password(ctx, password)
    step.params = dict(step.params, create_sent_at=timezone.now().isoformat(), vault_entry=vault_pk)
    step.save(update_fields=['params'])
    s = ctx.spec
    body = {'accountEnabled': True, 'displayName': s['display_name'], 'userPrincipalName': s['upn'],
            'mailNickname': s['upn'].split('@', 1)[0][:64],
            'passwordProfile': {'forceChangePasswordNextSignIn': True, 'password': password}}
    body.update({graph: s[key] for key, graph in OPTIONAL_USER_FIELDS if s.get(key)})
    created = ctx.client.create_user(body)
    del password, body
    ctx.prop.target_object_id = str(created.get('id') or '')
    ctx.prop.save(update_fields=['target_object_id'])
    back = ctx.client.find_user(ctx.prop.target_object_id) if ctx.prop.target_object_id else None
    if back is None or (back.get('userPrincipalName') or '').lower() != s['upn']:
        return 'waiting', 'Created; Microsoft has not returned the user on read-back yet.', {}
    return 'done', f'User created; temporary password stored in the vault (entry #{vault_pk}).', _confirm(back)


def assign_licences(ctx, step):
    u = ctx.user()
    wanted = set(ctx.spec['sku_ids'])
    missing = sorted(wanted - _skus(u))
    if missing:
        ctx.client.assign_licenses(u['id'], add=missing)
        u = ctx.user()
    still = sorted(wanted - _skus(u))
    if still:
        return 'failed', f'{len(still)} licence(s) not assigned on read-back.', _confirm(u)
    return 'done', (f'{len(missing)} licence(s) assigned' if missing else 'Licences already assigned') + \
        '; confirmed on read-back.', _confirm(u)


def add_groups(ctx, step):
    u = ctx.user()
    current = {g.lower() for g in ctx.client.member_of(u['id'])}
    added = 0
    for gid in ctx.spec['group_ids']:
        if gid in current:
            continue
        try:
            ctx.client.add_group_member(gid, u['id'])
            added += 1
        except AdminGraphError as exc:
            if exc.status != 400 or 'already exist' not in str(exc).lower():
                raise
    after = {g.lower() for g in ctx.client.member_of(u['id'])}
    missing = sorted(set(ctx.spec['group_ids']) - after)
    if missing:
        return 'failed', f'{len(missing)} group(s) not confirmed on read-back.', {'missing': missing}
    return 'done', f'{added} membership(s) added; confirmed on read-back.', {'groups': sorted(ctx.spec['group_ids'])}


def mailbox_status(ctx, step):
    u = ctx.user()
    if ctx.client.mailbox_status(u['id']):
        return 'done', 'Exchange Online answers for the mailbox.', {'mailbox': 'provisioned'}
    msg = ('The mailbox is not provisioned yet (Exchange creates it after a licence with a mailbox is assigned); '
           'execute again later to check.')
    return 'waiting', msg, {'mailbox': 'not provisioned'}


def device_note(ctx, step):
    msg = (f'Assign and enroll a device for {ctx.spec["upn"]} in Intune; the ticket\'s Device steps (106.5) '
           'track enrollment and confirm it from the next MDM sync.')
    return 'manual', msg, {}


# -- offboarding -----------------------------------------------------------------------

def block_sign_in(ctx, step):
    u = ctx.user()
    if u.get('accountEnabled') is not False:
        ctx.client.set_account_enabled(u['id'], False)
        u = ctx.user()
    if u.get('accountEnabled') is not False:
        return 'failed', 'Sign-in still enabled on read-back.', _confirm(u)
    return 'done', 'Sign-in blocked; confirmed on read-back.', _confirm(u)


def revoke_sessions(ctx, step):
    u = ctx.user()
    before = u.get('signInSessionsValidFromDateTime')
    ctx.client.revoke_sessions(u['id'])
    after = ctx.user().get('signInSessionsValidFromDateTime')
    confirmation = {'signInSessionsValidFromDateTime': after}
    if after and after != before:
        return 'done', 'Sessions revoked; confirmed on read-back.', confirmation
    return 'waiting', 'Revocation sent; Microsoft has not shown the new session cut-off yet.', confirmation


def remove_licences(ctx, step):
    u = ctx.user()
    remove = sorted(set(ctx.spec['remove_sku_ids']) & _skus(u))
    if remove:
        ctx.client.assign_licenses(u['id'], remove=remove)
        u = ctx.user()
    left = sorted(set(ctx.spec['remove_sku_ids']) & _skus(u))
    if left:
        return 'failed', f'{len(left)} licence(s) still assigned on read-back.', _confirm(u)
    return 'done', f'{len(remove)} licence(s) removed; confirmed on read-back.', _confirm(u)


def remove_groups(ctx, step):
    u = ctx.user()
    current = {g.lower() for g in ctx.client.member_of(u['id'])}
    removed = 0
    for gid in ctx.spec['remove_group_ids']:
        if gid not in current:
            continue
        try:
            ctx.client.remove_group_member(gid, u['id'])
            removed += 1
        except AdminGraphError as exc:
            if exc.status != 404:
                raise
    left = sorted(set(ctx.spec['remove_group_ids']) & {g.lower() for g in ctx.client.member_of(u['id'])})
    if left:
        return 'failed', f'{len(left)} membership(s) still present on read-back.', {'left': left}
    return 'done', f'{removed} membership(s) removed; confirmed on read-back.', {'removed': removed}


def mailbox_note(ctx, step):
    msg = (f'Mailbox: {ctx.spec["mailbox"]}. Microsoft Graph cannot convert or delegate a mailbox; do it in the '
           'Exchange admin center and note the result on the ticket.')
    return 'manual', msg, {}


def device_requests(ctx, step):
    from mdm import device_actions
    ids = device_actions.requests_for_proposal(ctx.prop, ctx.actor)
    refs = ', '.join(f'#{i}' for i in ids)
    msg = (f'Device {ctx.spec["device_action"]} requested for {len(ids)} device(s) (requests {refs}); each needs '
           'its own approval and is sent from its page.')
    return 'manual', msg, {'requests': ids}


RUNNERS = {f.__name__: f for f in (create_user, assign_licences, add_groups, mailbox_status, device_note,
                                   block_sign_in, revoke_sessions, remove_licences, remove_groups, mailbox_note,
                                   device_requests)}


def _run_one(ctx, step):
    step.attempts += 1
    step.attempted_at = timezone.now()
    runner = RUNNERS.get(step.key)
    try:
        if runner is None:
            raise AdminGraphError('Unknown step.')
        status, message, confirmation = runner(ctx, step)
    except AdminGraphError as exc:
        status, message, confirmation = 'failed', str(exc), {}
    step.status, step.result_message = status, message[:500]
    step.provider_confirmation = confirmation or step.provider_confirmation
    if status == 'done':
        step.confirmed_at = timezone.now()
    step.save()
    return step


def run(prop, client, actor):
    """Run every unfinished step in order; stop at the first failure.
    Returns one line per step run."""
    from integrations.models import M365AdminStep as S
    ctx = Context(prop, client, actor)
    lines = []
    for step in prop.steps.order_by('order'):
        if step.status in S.FINAL:
            continue
        _run_one(ctx, step)
        lines.append(f'{step.label}: {step.get_status_display()} — {step.result_message}')
        if step.status == S.FAILED:
            break
    return lines
