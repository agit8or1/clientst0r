"""One-action technician offboarding (roadmap 111.3).

One confirmed action by a superuser (with a fresh password confirmation)
that, for a departing MSP staff member:

1. deactivates the account (which also moves the session epoch through the
   existing User post_save receiver) and signs out every web session and
   mobile app session;
2. revokes API keys, browser extension tokens and mobile tokens;
3. deactivates every customer membership, removes the person from every
   access group and revokes their live technician access assignments;
4. reassigns their open tickets and open project tasks to a chosen
   technician - per ticket, only when that technician passes the same
   assignment check as any other assignment (psa.routing.engine); otherwise
   the ticket goes to the unassigned queue and is listed;
5. queues the shared vault entries the person revealed, created or last
   changed for rotation (CredentialRotationTask), at most one open task per
   entry;
6. stores what was done in an OffboardingRecord and the audit log.

Nothing is deleted: tickets, time, documents, keys and memberships stay as
records. Refused: offboarding yourself, a superuser (remove superuser status
first through the protected change), a break-glass account, a customer
(portal) user, an inactive account, and the last active owner of a customer.
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

REVEAL_ACTIONS = ('reveal', 'vault_break_glass', 'vault_reveal_approved')


def refusal(actor, target) -> str:
    from psa.visibility import is_msp_staff
    if actor is None or not actor.is_authenticated or not actor.is_superuser:
        return 'Only a superuser can offboard a technician.'
    if target.pk == actor.pk:
        return 'You can not offboard yourself.'
    if target.is_superuser:
        return 'Superusers are not offboarded here; remove superuser status first.'
    if not target.is_active:
        return f'{target.get_username()} is already inactive.'
    if not is_msp_staff(target):
        return f'{target.get_username()} is a customer user; offboarding is for MSP staff.'
    from .break_glass import is_break_glass
    if is_break_glass(target):
        return 'This is a break-glass account; clear the break-glass flag first.'
    from .delegation import last_owner_orgs
    stranded = last_owner_orgs(target)
    if stranded:
        return (f'{target.get_username()} is the last active owner of '
                + ', '.join(o.name for o in stranded[:5]) + '. Transfer ownership first.')
    return ''


def reassign_refusal(target, new_owner) -> str:
    from psa.visibility import is_msp_staff
    if new_owner is None:
        return ''
    if new_owner.pk == target.pk:
        return 'Choose someone other than the person being offboarded.'
    if not new_owner.is_active or not is_msp_staff(new_owner):
        return 'Tickets can only be reassigned to an active MSP technician.'
    return ''


def _open_tickets(target):
    from psa.models import Ticket
    return Ticket.objects.filter(assigned_to=target).exclude(status__is_terminal=True)


def _open_tasks(target):
    try:
        from psa.models import ProjectTask
    except ImportError:  # pragma: no cover
        return None
    return ProjectTask.objects.filter(assigned_to=target).exclude(status='done')


def _shared_entries(target):
    """Shared (non-personal) vault entries the person revealed, created or
    last changed."""
    from audit.models import AuditLog
    from django.db.models import Q
    from vault.models import Password
    revealed = (AuditLog.objects.filter(user=target, object_type='password', action__in=REVEAL_ACTIONS)
                .values_list('object_id', flat=True).distinct())
    return (Password.objects.filter(is_personal=False)
            .filter(Q(pk__in=list(revealed)) | Q(created_by=target) | Q(last_modified_by=target))
            .select_related('organization'))


def preview(target) -> dict:
    from api.models import APIKey
    from tech_access.models import AccessAssignment
    tasks = _open_tasks(target)
    return {
        'memberships': target.memberships.filter(is_active=True).select_related('organization'),
        'groups': list(target.technician_groups.order_by('name')),
        'assignments': AccessAssignment.objects.filter(user=target).live().select_related('organization',
                                                                                          'preset'),
        'api_keys': APIKey.objects.filter(user=target, is_active=True).count(),
        'tickets': _open_tickets(target).count(),
        'tasks': tasks.count() if tasks is not None else 0,
        'vault_entries': _shared_entries(target).count(),
    }


def offboard(actor, target, *, new_owner=None, reason='', request=None):
    """Run the offboarding. Caller checked refusal() and reassign_refusal()."""
    from api.models import APIKey
    from api_mobile.models import MobileAuthToken
    from psa.routing.engine import assignment_problem
    from tech_access import services as ta
    from tech_access.models import AccessAssignment
    from vault.models import WebExtensionAuthToken
    from . import session_epoch
    from .models import CredentialRotationTask, OffboardingRecord
    from .role_audit import record

    now = timezone.now()
    summary = {}
    with transaction.atomic():
        rec = OffboardingRecord.objects.create(user=target, username=target.get_username(), performed_by=actor,
                                               reason=(reason or '')[:500], reassigned_to=new_owner)
        # 1. account + sessions
        target.is_active = False
        target.save(update_fields=['is_active'])
        mobile = session_epoch.sign_out(target, session_epoch.SCOPE_ALL, actor=actor, request=None,
                                        reason='offboarded', revoke_mobile=True)
        # 2. keys and tokens
        summary['api_keys_revoked'] = APIKey.objects.filter(user=target, is_active=True).update(is_active=False)
        summary['extension_tokens_revoked'] = WebExtensionAuthToken.objects.filter(
            user=target, revoked_at__isnull=True).update(revoked_at=now)
        summary['mobile_sessions_revoked'] = mobile + MobileAuthToken.objects.filter(
            user=target, revoked_at__isnull=True).update(revoked_at=now)
        # 151.12: vault approvals, access grants and checkouts end with the account.
        from vault.approvals import revoke_for_user
        vault_summary = revoke_for_user(target, actor=actor, request=request, reason='offboarded')
        summary['vault_approvals_cancelled'] = vault_summary['approvals_cancelled']
        summary['vault_grants_revoked'] = vault_summary['grants_revoked']
        summary['vault_checkouts_closed'] = vault_summary['checkouts_closed']
        # 3. access
        orgs = []
        for m in target.memberships.filter(is_active=True).select_related('organization'):
            m.is_active = False
            m.save(update_fields=['is_active'])
            orgs.append(m.organization.name)
        summary['memberships_deactivated'] = orgs
        groups = []
        for g in list(target.technician_groups.all()):
            ta.set_group_members(g, [u for u in g.members.all() if u.pk != target.pk], actor)
            groups.append(g.name)
        summary['groups_left'] = groups
        assignments = []
        for a in AccessAssignment.objects.filter(user=target).live().select_related('organization', 'preset'):
            ta.revoke(a, actor)
            assignments.append(f'{a.preset.name} at {a.organization.name}')
        summary['assignments_revoked'] = assignments
        # 4. work
        moved, unassigned = [], []
        for t in _open_tickets(target).select_related('organization'):
            if new_owner is not None and assignment_problem(new_owner, t) is None:
                t.assigned_to = new_owner
                moved.append(t.pk)
            else:
                t.assigned_to = None
                unassigned.append(t.pk)
            t.save(update_fields=['assigned_to'])
        summary['tickets_reassigned'] = moved
        summary['tickets_unassigned'] = unassigned
        tasks = _open_tasks(target)
        summary['tasks_reassigned'] = tasks.update(assigned_to=new_owner) if tasks is not None else 0
        # 5. vault rotation queue
        queued = []
        for p in _shared_entries(target):
            if CredentialRotationTask.objects.filter(password=p, status='open').exists():
                continue
            CredentialRotationTask.objects.create(
                password=p, organization=p.organization, former_user=target, offboarding=rec,
                reason=f'{target.get_username()} was offboarded and could use this entry')
            queued.append(p.pk)
        summary['vault_entries_queued'] = len(queued)
        rec.summary = summary
        rec.save(update_fields=['summary'])
        record('user.offboarded', target_type='user', target_id=target.pk, target_repr=target.get_username(),
               after=summary, request=request, actor=actor,
               description=f'Offboarded {target.get_username()}'
                           + (f'; tickets to {new_owner.get_username()}' if new_owner else ''))
    return rec


# --- rotation queue ----------------------------------------------------------------

def rotation_queue_for(user):
    """Rotation tasks `user` may see: MSP staff, at customers where they hold
    vault_edit."""
    from psa.visibility import is_msp_staff
    from .models import CredentialRotationTask
    from .permission_utils import filter_by_org_perm
    qs = CredentialRotationTask.objects.select_related('password', 'organization', 'former_user')
    if not is_msp_staff(user):
        return qs.none()
    return filter_by_org_perm(qs, user, 'vault_edit')


def resolve_rotation(actor, task, status, note='', request=None) -> str:
    from .permission_utils import user_has_org_perm
    from .role_audit import record
    from psa.visibility import is_msp_staff
    if not (is_msp_staff(actor) and user_has_org_perm(actor, task.organization_id, 'vault_edit')):
        return 'You need vault_edit at this customer.'
    if task.status != 'open':
        return 'This task is already resolved.'
    if status not in ('rotated', 'dismissed'):
        return 'Unknown status.'
    if status == 'dismissed' and not (note or '').strip():
        return 'Say why the entry does not need rotating.'
    task.status, task.resolved_at, task.resolved_by = status, timezone.now(), actor
    task.note = (note or '')[:500]
    task.save(update_fields=['status', 'resolved_at', 'resolved_by', 'note'])
    record('vault.rotation_task', target_type='password', target_id=task.password_id,
           target_repr=task.password.title, organization=task.organization, after={'status': status,
                                                                                    'note': task.note},
           request=request, actor=actor, description=f'Rotation task {task.pk} marked {status}')
    return ''
