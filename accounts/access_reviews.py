"""Periodic access reviews with attestation per customer (roadmap 111.2).

A review lists everyone who can reach one customer and how:

* `membership` - an active membership there (customer portal users and
  staff memberships); revoke deactivates the membership (same delegation and
  last-owner checks as suspending a member);
* `group` - membership of an access group covering the customer; revoke
  removes the person from the group (shown: the group covers its other
  customers too), refused when the reviewer may not change that group;
* `assignment` - a live technician access assignment there; revoke ends it;
* `scope` - a staff member whose global role reaches "selected customers"
  including this one; revoke removes the customer from that selection
  (superusers only, like the rest of the user page);
* `global` / `superuser` - a global role reaching every customer, or a
  superuser: listed for attestation, not revocable per customer (the blocker
  says where to change it).

The reviewer decides keep or revoke on every entry; a revoke is applied at
once and recorded. The review completes only when every entry is decided and
the reviewer types an attestation; then the next review date is set from the
customer's schedule. The scheduler (`identity_tick`) opens due reviews and
sends one overdue reminder per review.

Who: MSP staff holding roles_manage MSP-wide (accounts.access_groups.can_manage)
and roles_manage at that customer. Customer users never reach these pages.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

MIN_INTERVAL, MAX_INTERVAL = 7, 730


def can_review(user, organization=None) -> bool:
    from . import access_groups
    if not access_groups.can_manage(user):
        return False
    if organization is None:
        return True
    from .permission_utils import user_has_org_perm
    return user_has_org_perm(user, organization, 'roles_manage')


def _groups_covering(org):
    from core.utils import descendant_org_ids
    from tech_access.models import TechnicianGroup
    out = []
    for g in TechnicianGroup.objects.prefetch_related('customers', 'members').select_related('role_template'):
        if g.role_template_id is None and not g.feature_permissions:
            continue
        if g.all_customers or any(org.pk in descendant_org_ids(c) for c in g.customers.all() if c.is_active):
            out.append(g)
    return out


def collect(org) -> list:
    """Entries (dicts for AccessReviewItem) for everyone who reaches `org`."""
    from django.contrib.auth.models import User
    from psa.visibility import is_msp_staff
    from tech_access.models import AccessAssignment
    from .models import Membership, UserProfile
    rows = []

    def add(user, kind, label, blocker='', **fks):
        rows.append(dict(kind=kind, user=user, username=user.get_username(),
                         is_customer_user=not is_msp_staff(user), access_label=label[:255],
                         revoke_blocker=blocker[:255], **fks))

    for m in (Membership.objects.filter(organization=org, is_active=True, user__is_active=True)
              .select_related('user', 'role_template')):
        role = m.role_template.name if m.role_template_id else m.get_role_display()
        add(m.user, 'membership', f'Membership: {role}', membership=m)
    for g in _groups_covering(org):
        scope = 'all customers' if g.all_customers else f'{g.customers.count()} customer(s)'
        role = g.role_template.name if g.role_template_id else 'per-feature permissions'
        for u in g.members.all():
            if u.is_active:
                add(u, 'group', f'Access group {g.name} ({role}; covers {scope})', group=g)
    for a in (AccessAssignment.objects.filter(organization=org, user__isnull=False, user__is_active=True).live()
              .select_related('user', 'preset')):
        add(a.user, 'assignment', f'Technician access: {a.preset.name}', assignment=a)
    profiles = (UserProfile.objects.filter(user__is_active=True, user__is_superuser=False,
                                           global_role_template__isnull=False)
                .select_related('user', 'global_role_template'))
    for p in profiles:
        if not p.is_staff_user():
            continue
        role = p.global_role_template.name
        if p.client_scope == UserProfile.CLIENT_SCOPE_SELECTED:
            if p.scope_organizations.filter(pk=org.pk).exists():
                add(p.user, 'scope', f'Global role {role} (selected customers)')
        elif p.client_scope == UserProfile.CLIENT_SCOPE_ALL:
            add(p.user, 'global', f'Global role {role} (every customer)',
                blocker='Reaches every customer: change the global role or client scope on the user page.')
    for u in User.objects.filter(is_superuser=True, is_active=True):
        add(u, 'superuser', 'Superuser (every customer)',
            blocker='Superuser status is changed through a protected change on the user page.')
    return rows


def _schedule(org):
    from .models import AccessReviewSchedule
    s, _ = AccessReviewSchedule.objects.get_or_create(organization=org)
    return s


def open_review(org, by=None, now=None):
    """Open a review for `org` (or return the open one)."""
    from .models import AccessReview, AccessReviewItem
    from .role_audit import record
    now = now or timezone.now()
    existing = AccessReview.objects.filter(organization=org, status='open').first()
    if existing is not None:
        return existing, False
    sched = _schedule(org)
    with transaction.atomic():
        review = AccessReview.objects.create(organization=org, opened_by=by,
                                             due_at=now + timedelta(days=max(1, sched.due_days)))
        AccessReviewItem.objects.bulk_create([AccessReviewItem(review=review, **row) for row in collect(org)])
    record('access_review.opened', target_type='access_review', target_id=review.pk,
           target_repr=org.name, organization=org, actor=by,
           after={'entries': review.items.count(), 'due_at': review.due_at.isoformat()},
           description=f'Access review opened for {org.name}')
    return review, True


def _apply_revoke(actor, item, request=None) -> str:
    """Apply one revoke. Returns '' or why it could not be applied."""
    from tech_access import services as ta
    from . import access_groups
    from .delegation import can_manage_member, check_owner_change
    from .models import UserProfile
    org = item.review.organization
    if item.revoke_blocker:
        return item.revoke_blocker
    if item.user_id == actor.pk:
        return 'You can not revoke your own access in a review.'
    if item.kind == 'membership':
        m = item.membership
        if m is None or not m.is_active:
            return ''  # already gone
        verdict = can_manage_member(actor, org, m)
        if verdict:
            verdict = check_owner_change(m, deactivate=True)
        if not verdict:
            return verdict.reason
        m.is_active = False
        m.save(update_fields=['is_active'])
        return ''
    if item.kind == 'group':
        g = item.group
        if g is None:
            return ''
        reason = access_groups.group_refusal(actor, g)
        if reason:
            return reason
        ta.set_group_members(g, [u for u in g.members.all() if u.pk != item.user_id], actor, request=request)
        return ''
    if item.kind == 'assignment':
        a = item.assignment
        if a is None or a.revoked_at:
            return ''
        if not actor.is_superuser and not access_groups.can_manage(actor):
            return 'Ending technician access needs roles_manage.'
        ta.revoke(a, actor)
        return ''
    if item.kind == 'scope':
        if not actor.is_superuser:
            return "Only a superuser changes a staff member's client scope."
        p = UserProfile.objects.filter(user_id=item.user_id).first()
        if p is not None:
            p.scope_organizations.remove(org)  # audited + cache dropped by accounts.signals
        return ''
    return 'This entry can not be revoked from a review.'


def decide(actor, item, decision, note='', request=None) -> str:
    """Record keep/revoke on one entry; a revoke is applied at once."""
    from .role_audit import record
    review = item.review
    if review.status != 'open':
        return 'This review is closed.'
    if decision not in ('keep', 'revoke'):
        return 'Choose keep or revoke.'
    if item.decision == 'revoke' and item.revoke_applied:
        return 'This access was already revoked.'
    if decision == 'revoke':
        problem = _apply_revoke(actor, item, request)
        if problem:
            return problem
        item.revoke_applied = True
        item.revoke_detail = f'Revoked by {actor.get_username()}'
    item.decision, item.decided_by, item.decided_at = decision, actor, timezone.now()
    item.note = (note or '')[:500]
    item.save()
    record(f'access_review.{decision}', target_type='access_review_item', target_id=item.pk,
           target_repr=f'{item.username}: {item.access_label}'[:255], organization=review.organization,
           after={'decision': decision, 'kind': item.kind, 'note': item.note}, request=request, actor=actor,
           description=f'Access review {review.pk}: {decision} {item.username} ({item.access_label})')
    return ''


def complete(actor, review, attestation, request=None, now=None) -> str:
    from .role_audit import record
    now = now or timezone.now()
    if review.status != 'open':
        return 'This review is closed.'
    if review.items.filter(decision='pending').exists():
        return 'Decide every entry before completing the review.'
    attestation = (attestation or '').strip()
    if len(attestation) < 10:
        return 'Type an attestation (at least 10 characters).'
    review.status, review.completed_at, review.completed_by = 'completed', now, actor
    review.attestation = attestation[:4000]
    review.kept_count = review.items.filter(decision='keep').count()
    review.revoked_count = review.items.filter(decision='revoke').count()
    review.save()
    sched = _schedule(review.organization)
    sched.next_review_at = now + timedelta(days=sched.interval_days)
    sched.save(update_fields=['next_review_at', 'updated_at'])
    record('access_review.completed', target_type='access_review', target_id=review.pk,
           target_repr=review.organization.name, organization=review.organization, request=request,
           actor=actor, after={'kept': review.kept_count, 'revoked': review.revoked_count,
                               'attestation': review.attestation},
           description=f'Access review completed for {review.organization.name}')
    return ''


def save_schedule(actor, org, *, enabled, interval_days, due_days, reviewer=None) -> str:
    from psa.visibility import is_msp_staff
    try:
        interval_days, due_days = int(interval_days), int(due_days)
    except (TypeError, ValueError):
        return 'Enter whole numbers of days.'
    if not MIN_INTERVAL <= interval_days <= MAX_INTERVAL:
        return f'The interval must be {MIN_INTERVAL}-{MAX_INTERVAL} days.'
    if not 1 <= due_days <= interval_days:
        return 'The review period must be at least 1 day and no longer than the interval.'
    if reviewer is not None and not (reviewer.is_active and is_msp_staff(reviewer)):
        return 'The reviewer must be an active MSP staff member.'
    s = _schedule(org)
    s.enabled, s.interval_days, s.due_days, s.reviewer, s.updated_by = (bool(enabled), interval_days,
                                                                          due_days, reviewer, actor)
    if s.next_review_at is None:
        s.next_review_at = timezone.now() + timedelta(days=interval_days)
    s.save()
    return ''


# --- scheduler ---------------------------------------------------------------

def _remind(review):
    from django.urls import reverse
    from core.mailer import default_from_email, get_smtp_connection
    from core.models import SystemSetting
    from core.superuser_alerts import email_superusers
    sched = _schedule(review.organization)
    subject = f'Access review overdue: {review.organization.name}'
    body = (f'The access review for {review.organization.name} was due '
            f'{timezone.localtime(review.due_at):%Y-%m-%d}. Open it under Users & Access -> Access reviews '
            f'({reverse("accounts:access_review_detail", args=[review.pk])}).')
    if sched.reviewer_id and sched.reviewer.email:
        settings = SystemSetting.get_settings()
        conn = get_smtp_connection(settings)
        if conn is None:
            return 0
        from django.core.mail import send_mail
        try:
            send_mail(subject, body, default_from_email(settings),
                      [sched.reviewer.email], connection=conn)
            return 1
        except Exception:
            return 0
    return email_superusers(subject, body, log_prefix='access_reviews')


def tick(now=None) -> dict:
    """Open reviews whose schedule is due; remind once when overdue."""
    from core.models import Organization
    from .models import AccessReview, AccessReviewSchedule
    now = now or timezone.now()
    opened = reminded = 0
    for s in (AccessReviewSchedule.objects.filter(enabled=True, next_review_at__lte=now,
                                                  organization__is_active=True).select_related('organization')):
        review, created = open_review(s.organization, by=None, now=now)
        if created:
            opened += 1
        s.next_review_at = now + timedelta(days=s.interval_days)
        s.save(update_fields=['next_review_at', 'updated_at'])
    for review in AccessReview.objects.filter(status='open', due_at__lt=now, reminder_sent_at__isnull=True,
                                              organization__in=Organization.objects.filter(is_active=True)):
        _remind(review)
        review.reminder_sent_at = now
        review.save(update_fields=['reminder_sent_at'])
        reminded += 1
    return {'opened': opened, 'reminded': reminded}


def overdue_count():
    from .models import AccessReview
    return AccessReview.objects.filter(status='open', due_at__lt=timezone.now()).count()


def bell_count(user, ctx=None):
    if not can_review(user):
        return None
    return overdue_count()
