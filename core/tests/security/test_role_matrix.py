"""Authorization role matrix (117.7).

Every principal type against representative endpoints of each surface (web
list, detail, search, count, export and write; REST API; GraphQL; mobile API;
portal; administration), across two customers (Alpha with its subsidiary,
and Bravo). Real roles only (accounts.role_seeds via core.tests._r681_fixture).

Principals: anonymous, customer read-only, customer standard user, customer
administrator, subsidiary-only customer administrator, revoked membership,
MSP technician (every customer), restricted technician (client scope Alpha),
technician whose only assignment has expired, technician reaching Bravo only
through an access group, superuser, API key (single customer and expired),
and a user suspended between two requests.

Tests that need the central authorization rework (117.1 / 117.3) are marked
expectedFailure with that reason; they turn into passes when it lands.
"""
import json
import unittest
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, builtin, member, staff

REFUSED = (302, 403, 404)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, RATELIMIT_ENABLE=False)
class _Matrix(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from api.models import APIKey, APIKeyScope
        from core.models import Webhook, WebhookDelivery
        from tech_access.models import AccessAssignment, AccessPreset, TechnicianGroup

        cls.readonly = member('rm_readonly', cls.a, 'customer_readonly')

        cls.restricted = staff('rm_restricted', 'tech_l2')
        cls.restricted.profile.client_scope = 'selected'
        cls.restricted.profile.save()
        cls.restricted.profile.scope_organizations.set([cls.a])

        # Client scope "assigned" with one assignment that has expired: the
        # technician reaches no customer at all.
        cls.expired = staff('rm_expired', 'tech_l2')
        cls.expired.profile.client_scope = 'assigned'
        cls.expired.profile.save()
        preset = AccessPreset.objects.create(name='RM preset', key='rm-preset', capabilities={})
        AccessAssignment.objects.create(preset=preset, user=cls.expired, organization=cls.a,
                                        expires_at=timezone.now() - timedelta(hours=1))

        # Selected client scope with no customers, plus an access group at Bravo.
        cls.grouped = staff('rm_grouped', None)
        cls.grouped.profile.client_scope = 'selected'
        cls.grouped.profile.save()
        group = TechnicianGroup.objects.create(name='RM Bravo team', role_template=builtin('tech_l2'))
        group.customers.set([cls.b])
        group.members.add(cls.grouped)

        cls.key_a, cls.key_a_plain = APIKey.create_key(cls.a, cls.msp_admin, 'rm-key', scope=APIKeyScope.SINGLE)
        cls.key_old, cls.key_old_plain = APIKey.create_key(cls.a, cls.msp_admin, 'rm-old', scope=APIKeyScope.SINGLE)
        cls.key_old.expires_at = timezone.now() - timedelta(days=1)
        cls.key_old.save(update_fields=['expires_at'])

        hook = Webhook.objects.create(organization=cls.a, name='rm hook', url='https://hooks.rm.test/x',
                                      events=['asset.created'])
        cls.delivery = WebhookDelivery.objects.create(webhook=hook, event_type='asset.created',
                                                      payload={'marker': 'qzxdeliverypayload'})

    # helpers ---------------------------------------------------------------

    def names_on(self, client, url, **params):
        r = client.get(url, params)
        return r.status_code, r.content.decode(errors='replace')

    def assert_refused(self, resp, msg=''):
        self.assertIn(resp.status_code, REFUSED, msg)


class WebListAndDetailTests(_Matrix):
    """Asset list and detail pages."""

    def test_list_matrix(self):
        url = reverse('assets:asset_list')
        cases = [
            # user, selected customer, sees Alpha asset, sees Bravo asset
            (self.su, self.a, True, False),
            (self.l2, self.a, True, False),
            (self.restricted, self.a, True, False),
            (self.cust_admin, self.a, True, False),
            (self.readonly, self.a, False, False),  # no assets_view in the read-only customer role
            (self.l2, None, True, True),       # Global View, every customer
            (self.su, None, True, True),
            (self.restricted, None, None, False),   # only its own customer, whichever is selected
            (self.expired, None, False, False),     # no customer in reach
        ]
        for user, org, sees_a, sees_b in cases:
            with self.subTest(user=user.username, org=getattr(org, 'name', None)):
                status, body = self.names_on(self.login(user, org), url)
                if status == 200:
                    if sees_a is not None:
                        self.assertEqual('qzx-alpha-fw' in body, sees_a)
                    self.assertEqual('qzx-bravo-fw' in body, sees_b)
                else:
                    self.assertFalse(sees_a or sees_b, status)

    def test_detail_of_other_customer_refused(self):
        url = reverse('assets:asset_detail', args=[self.asset_b.pk])
        for user, org in ((self.restricted, self.a), (self.restricted, None), (self.cust_admin, self.a),
                          (self.readonly, self.a), (self.limited, self.a1), (self.expired, None)):
            with self.subTest(user=user.username):
                r = self.login(user, org).get(url)
                self.assertNotIn(b'qzx-bravo-fw', r.content if r.status_code == 200 else b'')
                self.assertIn(r.status_code, REFUSED + (200,))

    def test_anonymous_and_revoked_refused(self):
        url = reverse('assets:asset_detail', args=[self.asset_a.pk])
        self.assert_refused(Client().get(url))
        r = self.login(self.revoked, self.a).get(url)
        self.assertNotIn(b'qzx-alpha-fw', r.content if r.status_code == 200 else b'')

    def test_group_technician_reaches_group_customer_only(self):
        ok = self.login(self.grouped, self.b).get(reverse('assets:asset_detail', args=[self.asset_b.pk]))
        self.assertEqual(ok.status_code, 200)
        r = self.login(self.grouped, None).get(reverse('assets:asset_list'))
        if r.status_code == 200:
            self.assertNotIn(b'qzx-alpha-fw', r.content)

    def test_expired_assignment_gets_no_global_view(self):
        """R-1: a technician whose client scope resolves to no customer was
        treated as Global View and shown every customer's rows."""
        for name in ('assets:asset_list', 'docs:document_list', 'locations:location_list'):
            with self.subTest(page=name):
                r = self.login(self.expired, None).get(reverse(name))
                body = r.content.decode(errors='replace') if r.status_code == 200 else ''
                self.assertNotIn('qzx-bravo', body)
                self.assertNotIn('qzx-alpha-fw', body)


class SearchCountExportWriteTests(_Matrix):

    def test_search_stays_in_reach(self):
        for user, org in ((self.restricted, self.a), (self.restricted, None), (self.cust_admin, self.a),
                          (self.readonly, self.a), (self.expired, None)):
            with self.subTest(user=user.username):
                body = self.search_html(self.login(user, org))
                self.assertNotIn('qzx-bravo-fw', body)
                self.assertNotIn('qzx bravo runbook', body)

    def test_document_export_of_other_customer_refused(self):
        url = reverse('docs:document_export', args=[self.doc_b.slug, 'md'])
        for user, org in ((self.restricted, self.a), (self.cust_admin, self.a), (self.readonly, self.a)):
            with self.subTest(user=user.username):
                r = self.login(user, org).get(url)
                body = b''.join(r.streaming_content) if getattr(r, 'streaming', False) else r.content
                self.assertNotIn(b'qzx bravo runbook', body if r.status_code == 200 else b'')

    def test_write_to_other_customer_refused(self):
        from assets.models import Asset
        url = reverse('assets:asset_edit', args=[self.asset_b.pk])
        for user, org in ((self.restricted, self.a), (self.cust_admin, self.a), (self.readonly, self.a),
                          (self.expired, None)):
            with self.subTest(user=user.username):
                self.login(user, org).post(url, {'name': 'rm-renamed', 'asset_type': 'server'})
                self.assertEqual(Asset.objects.get(pk=self.asset_b.pk).name, 'qzx-bravo-fw')

    def test_readonly_cannot_write_own_customer(self):
        from assets.models import Asset
        self.login(self.readonly, self.a).post(reverse('assets:asset_edit', args=[self.asset_a.pk]),
                                               {'name': 'rm-renamed', 'asset_type': 'server'})
        self.assertEqual(Asset.objects.get(pk=self.asset_a.pk).name, 'qzx-alpha-fw')

    def test_webhook_delivery_needs_admin(self):
        """INV-1: delivery payloads were readable by every member."""
        url = reverse('core:webhook_delivery_detail', args=[self.delivery.pk])
        for user in (self.cust_user, self.readonly):
            with self.subTest(user=user.username):
                r = self.login(user, self.a).get(url)
                self.assertNotIn(b'qzxdeliverypayload', r.content if r.status_code == 200 else b'')
        r = self.login(self.su, self.a).get(url)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'qzxdeliverypayload', r.content)


class ApiAndGraphQLTests(_Matrix):

    def api(self, path, key):
        return Client().get(path, HTTP_AUTHORIZATION=f'Bearer {key}')

    @staticmethod
    def rows(resp):
        data = resp.json()
        return data['results'] if isinstance(data, dict) and 'results' in data else data

    def test_single_customer_key(self):
        r = self.api('/api/assets/', self.key_a_plain)
        self.assertEqual(r.status_code, 200)
        names = {row['name'] for row in self.rows(r)}
        self.assertIn('qzx-alpha-fw', names)
        self.assertNotIn('qzx-bravo-fw', names)
        self.assertEqual(self.api(f'/api/assets/{self.asset_b.pk}/', self.key_a_plain).status_code, 404)

    def test_expired_key_and_no_credentials_refused(self):
        self.assertIn(self.api('/api/assets/', self.key_old_plain).status_code, (401, 403))
        self.assertIn(Client().get('/api/assets/').status_code, (401, 403))

    def test_restricted_technician_session_api(self):
        """A-1: API reach of a scoped technician was every customer."""
        c = self.login(self.restricted, self.a)
        r = c.get('/api/assets/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('qzx-bravo-fw', {row['name'] for row in self.rows(r)})
        self.assertEqual(c.get(f'/api/assets/{self.asset_b.pk}/').status_code, 404)

    def test_count_via_api(self):
        r = self.login(self.restricted, self.a).get('/api/assets/')
        data = r.json()
        if isinstance(data, dict) and 'count' in data:
            from assets.models import Asset
            self.assertLessEqual(data['count'], Asset.objects.filter(organization__in=[self.a, self.a1]).count())

    def test_graphql_assets(self):
        try:
            import graphene_django  # noqa: F401
        except ImportError:
            self.skipTest('graphene-django not installed')
        for user, org in ((self.restricted, self.a), (self.cust_admin, self.a), (self.expired, None)):
            with self.subTest(user=user.username):
                r = self.login(user, org).post('/api/v2/graphql/', data=json.dumps({'query': '{ assets { name } }'}),
                                               content_type='application/json')
                self.assertNotIn(b'qzx-bravo-fw', r.content)
        r = Client().post('/api/v2/graphql/', data=json.dumps({'query': '{ assets { name } }'}),
                          content_type='application/json')
        self.assertNotIn(b'qzx-alpha-fw', r.content)

    def test_mobile_asset_detail_requires_token(self):
        r = Client().get(reverse('api_mobile:asset_detail', args=[self.asset_a.pk]))
        self.assertIn(r.status_code, (401, 403))


class PortalTests(_Matrix):

    def test_portal_ticket_list_own_customer_only(self):
        r = self.login(self.cust_user, self.a).get(reverse('portal:ticket_list'))
        body = r.content.decode(errors='replace') if r.status_code == 200 else ''
        self.assertNotIn('qzx bravo merger plan', body)
        self.assertNotIn('qzx alpha internal escalation', body)


class ConcurrentRevocationTests(_Matrix):
    """Permission removed between two requests of the same session."""

    def test_user_suspended_between_requests(self):
        u = staff('rm_suspend', 'tech_l2')
        c = self.login(u, self.a)
        url = reverse('assets:asset_detail', args=[self.asset_a.pk])
        self.assertEqual(c.get(url).status_code, 200)
        User.objects.filter(pk=u.pk).update(is_active=False)
        r = c.get(url)
        self.assertNotIn(b'qzx-alpha-fw', r.content if r.status_code == 200 else b'')

    def test_membership_revoked_between_requests(self):
        from accounts.models import Membership
        u = member('rm_revoke_live', self.a, 'customer_admin', role='admin')
        c = self.login(u, self.a)
        url = reverse('assets:asset_detail', args=[self.asset_a.pk])
        self.assertEqual(c.get(url).status_code, 200)
        Membership.objects.filter(user=u).update(is_active=False)
        r = c.get(url)
        self.assertNotIn(b'qzx-alpha-fw', r.content if r.status_code == 200 else b'')

    def test_scope_narrowed_between_requests(self):
        u = staff('rm_narrow', 'tech_l2')
        c = self.login(u, self.b)
        url = reverse('assets:asset_detail', args=[self.asset_b.pk])
        self.assertEqual(c.get(url).status_code, 200)
        u.profile.client_scope = 'selected'
        u.profile.save()
        u.profile.scope_organizations.set([self.a])
        from django.core.cache import cache
        cache.clear()  # navigation decision cache; the authz generation bump covers it in production
        r = c.get(url)
        self.assertNotIn(b'qzx-bravo-fw', r.content if r.status_code == 200 else b'')

    def test_access_assignment_expires_between_requests(self):
        from tech_access.models import AccessAssignment, AccessPreset
        u = staff('rm_assign_live', 'tech_l2')
        u.profile.client_scope = 'assigned'
        u.profile.save()
        grant = AccessAssignment.objects.create(preset=AccessPreset.objects.get(key='rm-preset'), user=u,
                                                organization=self.a)
        c = self.login(u, self.a)
        url = reverse('assets:asset_detail', args=[self.asset_a.pk])
        self.assertEqual(c.get(url).status_code, 200)
        AccessAssignment.objects.filter(pk=grant.pk).update(revoked_at=timezone.now())
        from django.core.cache import cache
        cache.clear()
        r = c.get(url)
        self.assertNotIn(b'qzx-alpha-fw', r.content if r.status_code == 200 else b'')


class PendingCentralAuthorizationTests(_Matrix):
    """Rules that the central authorization rework (117.1 / 117.3) settles."""

    @unittest.expectedFailure  # 117.1/117.3: legacy staff without a global role keep every-customer reach
    def test_legacy_staff_without_global_role_limited_to_memberships(self):
        from accounts.models import Membership
        u = staff('rm_legacy', None)
        Membership.objects.create(user=u, organization=self.a, role='admin', role_template=builtin('customer_admin'))
        r = self.login(u, None).get(reverse('assets:asset_list'))
        self.assertNotIn(b'qzx-bravo-fw', r.content if r.status_code == 200 else b'')

    @unittest.expectedFailure  # 117.1/117.3: bare staff (no role, no membership, no group) are not deny-by-default
    def test_bare_staff_without_grants_sees_nothing(self):
        u = staff('rm_bare', None)
        r = self.login(u, None).get(reverse('assets:asset_list'))
        self.assertNotIn(b'qzx-alpha-fw', r.content if r.status_code == 200 else b'')
