"""117.171: Microsoft links made by e-mail match before v3.17.688 are reviewed."""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts import azure_link_review as review
from accounts.azure_auth import resolve_sso_user
from accounts.models import AzureADLinkRequest, UserProfile
from accounts.tests_azure_sso import (
    TENANT,
    TEST_MIDDLEWARE,
    _configure,
    _identity,
    _link,
    _oid,
)
from audit.models import AuditLog


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AzureLinkReviewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.config = _configure()
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pw-admin')
        self.alice = User.objects.create_user('alice', 'alice@example.com', 'pw')
        self.bob = User.objects.create_user('bob', 'bob@example.com', 'pw')
        self.oid = _oid()
        _link(self.alice, self.oid, explicit=False)
        _link(self.bob, _oid(), explicit=True)
        self.client.force_login(self.admin)

    def _post(self, action, user=None, oid=None, password='pw-admin'):
        user = user or self.alice
        return self.client.post(reverse('accounts:azure_link_review_action'), {
            'action': action, 'link': f'{user.pk}:{oid or self.oid}', 'password': password}, follow=True)

    def _profile(self, user=None):
        return UserProfile.objects.get(user=user or self.alice)

    def test_review_locks_only_the_unchanged_older_profile(self):
        with transaction.atomic():
            with CaptureQueriesContext(connection) as queries:
                profile = review._locked(self.alice.pk, self.oid)
            self.assertEqual(profile.user_id, self.alice.pk)
            self.assertEqual(len(queries), 1)
            sql = queries[0]['sql'].upper()
            self.assertNotIn(' JOIN ', sql)
            if connection.features.has_select_for_update:
                self.assertIn('FOR UPDATE', sql)
                self.assertNotIn('FOR UPDATE OF', sql)
            self.assertIsNone(review._locked(self.bob.pk, self.oid))
            self.assertIsNone(review._locked(self.alice.pk, _oid()))
            self.assertIsNone(review._locked(self.bob.pk, self._profile(self.bob).azure_ad_oid))

    def test_page_lists_only_older_links(self):
        r = self.client.get(reverse('accounts:azure_link_review'))
        self.assertEqual([x['user'] for x in r.context['rows']], [self.alice])
        self.assertContains(r, self.oid)

    def test_a_refused_second_microsoft_account_is_pointed_out(self):
        other = _oid()
        self.assertEqual(resolve_sso_user(_identity(other), self.config)[1], 'link_required')
        r = self.client.get(reverse('accounts:azure_link_review'))
        self.assertContains(r, other)
        self.assertContains(r, 'A different Microsoft account')

    def test_confirm_needs_the_password_and_keeps_the_link(self):
        self._post('confirm', password='wrong')
        self.assertIsNone(self._profile().azure_ad_linked_at)
        self._post('confirm')
        self.assertIsNotNone(self._profile().azure_ad_linked_at)
        self.assertEqual(resolve_sso_user(_identity(self.oid), self.config), (self.alice, None))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='azure_sso_older_link_confirmed').exists())
        self.assertEqual(review.usable_count(), 0)

    def test_remove_ends_the_link_and_open_sessions(self):
        from django.test import Client
        c = Client()
        c.force_login(self.alice)
        self.assertEqual(c.get(reverse('accounts:profile')).status_code, 200)
        self._post('remove', password='')
        self.assertEqual(self._profile().azure_ad_oid, '')
        self.assertEqual(c.get(reverse('accounts:profile')).status_code, 302)
        self.assertEqual(resolve_sso_user(_identity(self.oid), self.config)[1], 'link_required')

    def test_link_that_changed_is_left_alone(self):
        for action in ('confirm', 'remove'):
            self._post(action, oid=_oid())
            self.assertEqual(self._profile().azure_ad_oid, self.oid)
            self.assertIsNone(self._profile().azure_ad_linked_at)

    def test_explicit_link_cannot_be_removed_here(self):
        self._post('remove', user=self.bob, oid=self._profile(self.bob).azure_ad_oid)
        self.assertNotEqual(self._profile(self.bob).azure_ad_oid, '')

    def test_superuser_links_cannot_be_confirmed_and_own_is_untouched(self):
        other = User.objects.create_superuser('root2', 'root2@example.com', 'pw')
        for user in (other, self.admin):
            oid = _oid()
            _link(user, oid, tid=TENANT, explicit=False)
            self._post('confirm', user=user, oid=oid)
            self.assertIsNone(self._profile(user).azure_ad_linked_at)
        self._post('remove', user=self.admin, oid=self._profile(self.admin).azure_ad_oid)
        self.assertNotEqual(self._profile(self.admin).azure_ad_oid, '')
        self._post('remove', user=other, oid=self._profile(other).azure_ad_oid)
        self.assertEqual(self._profile(other).azure_ad_oid, '')

    def test_superusers_only(self):
        self.client.force_login(User.objects.create_user('tech', 't@example.com', 'pw', is_staff=True))
        self.assertEqual(self.client.get(reverse('accounts:azure_link_review')).status_code, 403)
        self.assertEqual(self._post('remove').status_code, 403)
        self.assertEqual(self._profile().azure_ad_oid, self.oid)

    def test_warning_until_every_link_is_reviewed(self):
        self.assertEqual([w['id'] for w in review.system_warnings()], ['azure_older_links'])
        self._post('confirm')
        self.assertEqual(review.system_warnings(), [])

    def test_open_link_requests_are_kept_for_the_user_page(self):
        resolve_sso_user(_identity(_oid()), self.config)
        self._post('remove', password='')
        self.assertTrue(AzureADLinkRequest.objects.filter(user=self.alice, status='pending').exists())
