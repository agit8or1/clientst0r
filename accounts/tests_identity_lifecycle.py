"""Roadmap 111.2-111.4: access reviews, one-action offboarding, break-glass
accounts. Every refusal path has a test."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import access_reviews, break_glass, offboarding
from accounts.models import (
    AccessReview, AccessReviewItem, AccessReviewSchedule, BreakGlassUse, CredentialRotationTask, Membership,
    OffboardingRecord, Role, RoleTemplate, UserProfile,
)
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed


def _fresh(client):
    """Mark the client's session as freshly re-authenticated."""
    from tech_access.protected import SESSION_KEY
    s = client.session
    s[SESSION_KEY] = int(timezone.now().timestamp())
    s.save()


class _Base(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Acme', slug='acme')
        self.other = Organization.objects.create(name='Other', slug='other')
        self.admin = User.objects.create_superuser('root', 'root@example.com', 'pw-Root-12345')
        self.admin2 = User.objects.create_superuser('root2', 'root2@example.com', 'pw-Root-12345')
        self.tech = _make_msp_tech(User.objects.create_user('tech', 'tech@example.com', 'pw'))
        self.tech2 = _make_msp_tech(User.objects.create_user('tech2', 'tech2@example.com', 'pw'))
        self.portal = User.objects.create_user('portal', 'p@example.com', 'pw')
        Membership.objects.create(user=self.portal, organization=self.org, role=Role.READONLY)

    def login(self, user, fresh=True):
        self.client.force_login(user)
        if fresh:
            _fresh(self.client)


# --- 111.3 offboarding ---------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OffboardingTests(_Base):
    def setUp(self):
        super().setUp()
        _setup_seed()
        from api.models import APIKey
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        from tech_access.models import TechnicianGroup
        from vault.models import Password
        self.membership = Membership.objects.create(user=self.tech, organization=self.org, role=Role.EDITOR)
        # The colleague taking over the tickets holds an explicit grant at the
        # customer (117.3: no grant, no access).
        Membership.objects.create(user=self.tech2, organization=self.org, role=Role.EDITOR)
        self.group = TechnicianGroup.objects.create(name='L1', all_customers=True)
        self.group.members.add(self.tech)
        self.key, _ = APIKey.create_key(organization=self.org, user=self.tech, name='k')
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='T', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(is_terminal=False).first(), assigned_to=self.tech)
        self.closed = Ticket.objects.create(
            organization=self.org, subject='Done', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(is_terminal=True).first(), assigned_to=self.tech)
        self.shared = Password.objects.create(organization=self.org, title='Router', created_by=self.tech)
        self.personal = Password.objects.create(organization=self.org, title='Mine', is_personal=True,
                                                personal_owner=self.tech, created_by=self.tech)
        self.untouched = Password.objects.create(organization=self.org, title='Other')

    def post(self, user=None, **data):
        payload = {'confirm': self.tech.username, 'reassign_to': str(self.tech2.pk), 'reason': 'left'}
        payload.update(data)
        return self.client.post(reverse('accounts:offboard', args=[(user or self.tech).pk]), payload)

    def test_offboarding_revokes_everything_and_keeps_data(self):
        self.login(self.admin)
        r = self.post()
        self.assertEqual(r.status_code, 302)
        self.tech.refresh_from_db()
        self.assertFalse(self.tech.is_active)
        self.key.refresh_from_db()
        self.assertFalse(self.key.is_active)
        self.membership.refresh_from_db()
        self.assertFalse(self.membership.is_active)
        self.assertFalse(self.group.members.filter(pk=self.tech.pk).exists())
        self.ticket.refresh_from_db()
        self.closed.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to_id, self.tech2.pk)
        self.assertEqual(self.closed.assigned_to_id, self.tech.pk)  # history untouched
        queued = set(CredentialRotationTask.objects.values_list('password_id', flat=True))
        self.assertEqual(queued, {self.shared.pk})
        rec = OffboardingRecord.objects.get()
        self.assertEqual(rec.summary['api_keys_revoked'], 1)
        self.assertIsNotNone(UserProfile.objects.get(user=self.tech).sessions_valid_after)
        self.assertTrue(User.objects.filter(pk=self.tech.pk).exists())
        self.assertEqual(self.client.get(reverse('accounts:offboarding_record', args=[rec.pk])).status_code, 200)

    def test_revealed_entry_is_queued_once(self):
        from audit.models import AuditLog
        AuditLog.objects.create(user=self.tech, username='tech', action='reveal', object_type='password',
                                object_id=self.untouched.pk, organization=self.org)
        CredentialRotationTask.objects.create(password=self.shared, organization=self.org, reason='earlier')
        self.login(self.admin)
        self.post()
        self.assertEqual(CredentialRotationTask.objects.filter(password=self.shared, status='open').count(), 1)
        self.assertTrue(CredentialRotationTask.objects.filter(password=self.untouched).exists())

    def test_ticket_goes_unassigned_when_new_owner_may_not_take_it(self):
        with mock.patch('psa.routing.engine.assignment_problem', return_value='not allowed'):
            offboarding.offboard(self.admin, self.tech, new_owner=self.tech2)
        self.ticket.refresh_from_db()
        self.assertIsNone(self.ticket.assigned_to_id)

    def test_preview_page(self):
        self.login(self.admin)
        r = self.client.get(reverse('accounts:offboard', args=[self.tech.pk]))
        self.assertContains(r, 'Offboard now')

    def test_non_superuser_refused(self):
        self.login(self.tech2)
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.client.get(reverse('accounts:offboard', args=[self.tech.pk])).status_code, 403)
        self.tech.refresh_from_db()
        self.assertTrue(self.tech.is_active)

    def test_customer_user_refused(self):
        self.login(self.portal)
        self.assertEqual(self.post().status_code, 403)

    def test_requires_fresh_auth(self):
        self.login(self.admin, fresh=False)
        self.post()
        self.tech.refresh_from_db()
        self.assertTrue(self.tech.is_active)

    def test_requires_typed_confirmation(self):
        self.login(self.admin)
        self.post(confirm='wrong')
        self.tech.refresh_from_db()
        self.assertTrue(self.tech.is_active)

    def test_refusals(self):
        self.assertIn('yourself', offboarding.refusal(self.admin, self.admin))
        self.assertIn('Superusers', offboarding.refusal(self.admin, self.admin2))
        self.assertIn('customer user', offboarding.refusal(self.admin, self.portal))
        self.assertIn('Only a superuser', offboarding.refusal(self.tech2, self.tech))
        UserProfile.objects.filter(user=self.tech).update(is_break_glass=True)
        self.assertIn('break-glass', offboarding.refusal(self.admin, User.objects.get(pk=self.tech.pk)))

    def test_last_owner_refused(self):
        Membership.objects.create(user=self.tech2, organization=self.other, role=Role.OWNER)
        self.assertIn('last active owner', offboarding.refusal(self.admin, self.tech2))

    def test_reassign_to_customer_or_self_refused(self):
        self.assertTrue(offboarding.reassign_refusal(self.tech, self.portal))
        self.assertTrue(offboarding.reassign_refusal(self.tech, self.tech))
        self.login(self.admin)
        self.post(reassign_to=str(self.portal.pk))
        self.tech.refresh_from_db()
        self.assertTrue(self.tech.is_active)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RotationQueueTests(_Base):
    def setUp(self):
        super().setUp()
        from vault.models import Password
        self.pw = Password.objects.create(organization=self.org, title='Router')
        self.pw_other = Password.objects.create(organization=self.other, title='Firewall')
        self.task = CredentialRotationTask.objects.create(password=self.pw, organization=self.org, reason='r')
        self.task_other = CredentialRotationTask.objects.create(password=self.pw_other, organization=self.other,
                                                                reason='r')

    def test_superuser_resolves(self):
        self.login(self.admin)
        self.assertContains(self.client.get(reverse('accounts:rotation_queue')), 'Router')
        self.client.post(reverse('accounts:rotation_resolve', args=[self.task.pk]), {'status': 'rotated'})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'rotated')

    def test_dismiss_needs_reason(self):
        self.assertIn('why', offboarding.resolve_rotation(self.admin, self.task, 'dismissed'))

    def test_customer_user_refused(self):
        self.login(self.portal)
        self.assertEqual(self.client.get(reverse('accounts:rotation_queue')).status_code, 403)
        self.assertEqual(self.client.post(reverse('accounts:rotation_resolve', args=[self.task.pk]),
                                          {'status': 'rotated'}).status_code, 404)

    def test_out_of_reach_customer_is_404(self):
        Membership.objects.create(user=self.tech, organization=self.org, role=Role.ADMIN)
        UserProfile.objects.filter(user=self.tech).update(client_scope='selected')
        UserProfile.objects.get(user=self.tech).scope_organizations.add(self.org)
        self.login(self.tech)
        qs = offboarding.rotation_queue_for(User.objects.get(pk=self.tech.pk))
        self.assertNotIn(self.task_other.pk, set(qs.values_list('pk', flat=True)))
        r = self.client.post(reverse('accounts:rotation_resolve', args=[self.task_other.pk]), {'status': 'rotated'})
        self.assertEqual(r.status_code, 404)
        self.task_other.refresh_from_db()
        self.assertEqual(self.task_other.status, 'open')


# --- 111.4 break-glass ------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BreakGlassTests(_Base):
    def setUp(self):
        super().setUp()
        self.bg = User.objects.create_superuser('emergency', 'em@example.com', 'pw-Root-12345')
        UserProfile.objects.filter(user=self.bg).update(is_break_glass=True)

    def test_sign_in_records_use_audit_warning_and_bell(self):
        from audit.models import AuditLog
        self.client.force_login(User.objects.get(pk=self.bg.pk))
        use = BreakGlassUse.objects.get()
        self.assertEqual(use.channel, 'web')
        self.assertTrue(AuditLog.objects.filter(action='break_glass_used', object_id=self.bg.pk).exists())
        from core.system_warnings import collect_system_warnings
        self.assertTrue(any(w['category'] == 'break_glass' for w in collect_system_warnings('critical')))
        self.assertEqual(break_glass.bell_count(self.admin), 1)
        self.assertIsNone(break_glass.bell_count(self.tech))

    def test_ordinary_sign_in_records_nothing(self):
        self.client.force_login(self.admin)
        self.assertFalse(BreakGlassUse.objects.exists())

    def test_alert_email_sent_and_retried(self):
        use = break_glass.record_use(self.bg, 'web')
        with mock.patch('core.superuser_alerts.email_superusers', return_value=0) as m:
            self.assertEqual(break_glass.send_alert(use.pk), 0)
            m.assert_called_once()
        use.refresh_from_db()
        self.assertIsNone(use.emailed_at)
        BreakGlassUse.objects.filter(pk=use.pk).update(occurred_at=timezone.now() - timedelta(minutes=5))
        with mock.patch('core.superuser_alerts.email_superusers', return_value=2):
            self.assertEqual(break_glass.retry_unsent(), 1)
        use.refresh_from_db()
        self.assertIsNotNone(use.emailed_at)
        # Sent once: no further mail.
        with mock.patch('core.superuser_alerts.email_superusers', return_value=2) as m:
            break_glass.retry_unsent()
            m.assert_not_called()

    def test_retries_are_bounded(self):
        use = break_glass.record_use(self.bg, 'web')
        BreakGlassUse.objects.filter(pk=use.pk).update(occurred_at=timezone.now() - timedelta(minutes=5),
                                                       email_attempts=break_glass.MAX_EMAIL_ATTEMPTS)
        with mock.patch('core.superuser_alerts.email_superusers', return_value=1) as m:
            break_glass.retry_unsent()
            m.assert_not_called()

    def test_api_key_use_alerts_once_per_hour(self):
        from api.models import APIKey
        key, _ = APIKey.create_key(organization=self.org, user=self.bg, name='k')
        break_glass.note_api_use(key)
        break_glass.note_api_use(key)
        self.assertEqual(BreakGlassUse.objects.filter(channel='api').count(), 1)

    def test_mobile_and_extension_tokens_alert(self):
        from api_mobile.models import MobileAuthToken
        from vault.models import WebExtensionAuthToken
        MobileAuthToken.issue(self.bg, device_label='phone')
        WebExtensionAuthToken.issue(user=self.bg, label='ext')
        self.assertEqual(set(BreakGlassUse.objects.values_list('channel', flat=True)), {'mobile', 'extension'})

    def test_acknowledge_by_other_superuser(self):
        use = break_glass.record_use(self.bg, 'web')
        self.login(self.admin)
        self.assertEqual(self.client.get(reverse('accounts:break_glass')).status_code, 200)
        self.client.post(reverse('accounts:break_glass_acknowledge', args=[use.pk]), {'note': 'drill'})
        use.refresh_from_db()
        self.assertEqual(use.acknowledged_by_id, self.admin.pk)
        self.assertEqual(break_glass.bell_count(self.admin), 0)

    def test_account_can_not_acknowledge_own_use(self):
        use = break_glass.record_use(self.bg, 'web')
        self.login(self.bg)
        r = self.client.post(reverse('accounts:break_glass_acknowledge', args=[use.pk]))
        self.assertEqual(r.status_code, 403)
        use.refresh_from_db()
        self.assertIsNone(use.acknowledged_at)

    def test_non_superuser_refused(self):
        use = break_glass.record_use(self.bg, 'web')
        for user in (self.tech, self.portal):
            self.login(user)
            self.assertEqual(self.client.get(reverse('accounts:break_glass')).status_code, 403)
            self.assertEqual(self.client.post(reverse('accounts:break_glass_acknowledge',
                                                      args=[use.pk])).status_code, 403)
            self.assertEqual(self.client.post(reverse('accounts:break_glass_set', args=[self.tech2.pk]),
                                              {'value': '1'}).status_code, 403)
        self.assertFalse(UserProfile.objects.get(user=self.tech2).is_break_glass)

    def test_set_and_clear_flag(self):
        self.login(self.admin)
        self.client.post(reverse('accounts:break_glass_set', args=[self.tech2.pk]), {'value': '1'})
        self.assertTrue(UserProfile.objects.get(user=self.tech2).is_break_glass)
        self.client.post(reverse('accounts:break_glass_set', args=[self.tech2.pk]), {'value': '0'})
        self.assertFalse(UserProfile.objects.get(user=self.tech2).is_break_glass)

    def test_set_flag_requires_fresh_auth(self):
        self.login(self.admin, fresh=False)
        self.client.post(reverse('accounts:break_glass_set', args=[self.tech2.pk]), {'value': '1'})
        self.assertFalse(UserProfile.objects.get(user=self.tech2).is_break_glass)

    def test_account_can_not_clear_own_flag(self):
        self.login(self.bg)
        r = self.client.post(reverse('accounts:break_glass_set', args=[self.bg.pk]), {'value': '0'})
        self.assertEqual(r.status_code, 403)
        self.assertTrue(UserProfile.objects.get(user=self.bg).is_break_glass)

    def test_customer_user_can_not_be_break_glass(self):
        self.assertIn('customer user', break_glass.set_flag_refusal(self.admin, self.portal, True))


# --- 111.2 access reviews -----------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AccessReviewTests(_Base):
    def setUp(self):
        super().setUp()
        from tech_access.models import TechnicianGroup
        self.group = TechnicianGroup.objects.create(
            name='Acme techs', all_customers=False,
            role_template=RoleTemplate.objects.create(name='Review tech role', vault_view=True))
        self.group.customers.add(self.org)
        self.group.members.add(self.tech)
        p = UserProfile.objects.get(user=self.tech2)
        p.global_role_template = self.group.role_template
        p.client_scope = UserProfile.CLIENT_SCOPE_SELECTED
        p.save()
        p.scope_organizations.add(self.org)

    def test_collect_lists_every_kind(self):
        kinds = {(r['username'], r['kind']) for r in access_reviews.collect(self.org)}
        self.assertIn(('portal', 'membership'), kinds)
        self.assertIn(('tech', 'group'), kinds)
        self.assertIn(('tech2', 'scope'), kinds)
        self.assertIn(('root', 'superuser'), kinds)
        other = {(r['username'], r['kind']) for r in access_reviews.collect(self.other)}
        self.assertNotIn(('portal', 'membership'), other)
        self.assertNotIn(('tech', 'group'), other)

    def test_full_review_with_revokes_and_attestation(self):
        self.login(self.admin)
        self.client.post(reverse('accounts:access_review_open', args=[self.org.pk]))
        review = AccessReview.objects.get(organization=self.org, status='open')
        items = {(i.username, i.kind): i for i in review.items.all()}
        url = lambda i: reverse('accounts:access_review_decide', args=[review.pk, i.pk])  # noqa: E731
        self.client.post(url(items[('portal', 'membership')]), {'decision': 'revoke'})
        self.client.post(url(items[('tech', 'group')]), {'decision': 'revoke'})
        self.client.post(url(items[('tech2', 'scope')]), {'decision': 'revoke'})
        self.assertFalse(Membership.objects.get(user=self.portal, organization=self.org).is_active)
        self.assertFalse(self.group.members.filter(pk=self.tech.pk).exists())
        self.assertFalse(UserProfile.objects.get(user=self.tech2).scope_organizations.filter(pk=self.org.pk).exists())
        # Not completable while entries are pending, nor without attestation.
        self.client.post(reverse('accounts:access_review_complete', args=[review.pk]), {'attestation': 'All good here'})
        review.refresh_from_db()
        self.assertEqual(review.status, 'open')
        for i in review.items.filter(decision='pending'):
            self.client.post(url(i), {'decision': 'keep'})
        self.client.post(reverse('accounts:access_review_complete', args=[review.pk]), {'attestation': 'short'})
        review.refresh_from_db()
        self.assertEqual(review.status, 'open')
        self.client.post(reverse('accounts:access_review_complete', args=[review.pk]),
                         {'attestation': 'I reviewed every entry.'})
        review.refresh_from_db()
        self.assertEqual(review.status, 'completed')
        self.assertEqual(review.revoked_count, 3)
        self.assertIsNotNone(AccessReviewSchedule.objects.get(organization=self.org).next_review_at)
        # Closed reviews refuse further decisions.
        item = review.items.first()
        self.assertIn('closed', access_reviews.decide(self.admin, item, 'revoke'))

    def test_blocked_entries_can_not_be_revoked(self):
        review, _ = access_reviews.open_review(self.org, by=self.admin)
        su = review.items.get(kind='superuser', username='root2')
        self.assertTrue(access_reviews.decide(self.admin, su, 'revoke'))
        self.assertTrue(User.objects.get(pk=self.admin2.pk).is_superuser)

    def test_reviewer_can_not_revoke_own_access(self):
        review, _ = access_reviews.open_review(self.org, by=self.admin)
        own = review.items.get(kind='superuser', username='root')
        own.revoke_blocker = ''
        own.save()
        self.assertIn('own access', access_reviews.decide(self.admin, own, 'revoke'))

    def test_invalid_decision(self):
        review, _ = access_reviews.open_review(self.org, by=self.admin)
        self.assertTrue(access_reviews.decide(self.admin, review.items.first(), 'maybe'))

    def test_staff_without_roles_manage_refused(self):
        review, _ = access_reviews.open_review(self.org, by=self.admin)
        self.login(self.tech)
        self.assertEqual(self.client.get(reverse('accounts:access_review_list')).status_code, 403)
        self.assertEqual(self.client.get(reverse('accounts:access_review_detail', args=[review.pk])).status_code,
                         403)
        item = review.items.get(kind='membership')
        r = self.client.post(reverse('accounts:access_review_decide', args=[review.pk, item.pk]),
                             {'decision': 'revoke'})
        self.assertEqual(r.status_code, 403)
        self.assertTrue(Membership.objects.get(user=self.portal, organization=self.org).is_active)

    def test_customer_user_refused(self):
        review, _ = access_reviews.open_review(self.org, by=self.admin)
        self.login(self.portal)
        self.assertEqual(self.client.get(reverse('accounts:access_review_list')).status_code, 403)
        self.assertEqual(self.client.post(reverse('accounts:access_review_open', args=[self.org.pk])).status_code,
                         403)
        self.assertEqual(self.client.post(reverse('accounts:access_review_complete', args=[review.pk]),
                                          {'attestation': 'I reviewed every entry.'}).status_code, 403)

    def test_out_of_reach_customer_is_404(self):
        review, _ = access_reviews.open_review(self.other, by=self.admin)
        self.login(self.tech)
        with mock.patch('accounts.access_reviews.can_review',
                        side_effect=lambda user, org=None: org is None or getattr(org, 'pk', org) == self.org.pk):
            r = self.client.get(reverse('accounts:access_review_detail', args=[review.pk]))
            self.assertEqual(r.status_code, 404)
            r = self.client.post(reverse('accounts:access_review_open', args=[self.other.pk]))
            self.assertEqual(r.status_code, 404)

    def test_schedule_validation(self):
        self.assertTrue(access_reviews.save_schedule(self.admin, self.org, enabled=True, interval_days=3,
                                                     due_days=1))
        self.assertTrue(access_reviews.save_schedule(self.admin, self.org, enabled=True, interval_days=30,
                                                     due_days=60))
        self.assertTrue(access_reviews.save_schedule(self.admin, self.org, enabled=True, interval_days=30,
                                                     due_days=7, reviewer=self.portal))
        self.assertEqual(access_reviews.save_schedule(self.admin, self.org, enabled=True, interval_days=30,
                                                      due_days=7, reviewer=self.tech), '')

    def test_scheduler_opens_due_reviews_and_reminds_once(self):
        access_reviews.save_schedule(self.admin, self.org, enabled=True, interval_days=30, due_days=7)
        AccessReviewSchedule.objects.filter(organization=self.org).update(
            next_review_at=timezone.now() - timedelta(minutes=1))
        AccessReviewSchedule.objects.create(organization=self.other, enabled=False,
                                            next_review_at=timezone.now() - timedelta(days=1))
        self.assertEqual(access_reviews.tick()['opened'], 1)
        self.assertFalse(AccessReview.objects.filter(organization=self.other).exists())
        self.assertEqual(access_reviews.tick()['opened'], 0)  # not due again
        review = AccessReview.objects.get(organization=self.org)
        AccessReview.objects.filter(pk=review.pk).update(due_at=timezone.now() - timedelta(days=1))
        with mock.patch('accounts.access_reviews._remind', return_value=1) as m:
            self.assertEqual(access_reviews.tick()['reminded'], 1)
            self.assertEqual(access_reviews.tick()['reminded'], 0)
            m.assert_called_once()
        self.assertEqual(access_reviews.bell_count(self.admin), 1)
        self.assertIsNone(access_reviews.bell_count(self.portal))

    def test_one_open_review_per_customer(self):
        a, created = access_reviews.open_review(self.org, by=self.admin)
        b, created2 = access_reviews.open_review(self.org, by=self.admin)
        self.assertEqual(a.pk, b.pk)
        self.assertFalse(created2)

    def test_list_page(self):
        self.login(self.admin)
        r = self.client.get(reverse('accounts:access_review_list'))
        self.assertContains(r, 'Acme')
        self.assertEqual(AccessReviewItem.objects.count(), 0)


class SchedulerWiringTests(TestCase):
    def test_identity_tick_is_wired(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        self.assertEqual(COMMAND_TASKS['identity_tick'][0], 'identity_tick')
        self.assertIn('identity_tick', {k for k, _ in ScheduledTask.TASK_TYPES})
