"""Legacy unrestricted API keys: review, guided migration and retirement
(roadmap 51.92, finding CS-1212-01; api/legacy_keys.py, api/legacy_views.py).
"""
import inspect
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import URLResolver, get_resolver
from django.utils import timezone
from rest_framework.views import APIView

from accounts.models import Membership, Role
from api import legacy_keys as L
from api import resources as R
from api.authentication import APIKeyAuthentication
from api.models import APIKey, APIKeyPolicy, APIKeyUsage
from api.tests_view_permissions import TEST_MIDDLEWARE, _password
from api_access import policy as P
from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization


def _policy(**fields):
    pol = APIKeyPolicy.get()
    for k, v in fields.items():
        setattr(pol, k, v)
    pol.save()
    return pol


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        P.reset_cache()
        cache.clear()
        self.org = Organization.objects.create(name='LK-A', slug='lk-a')
        self.org_b = Organization.objects.create(name='LK-B', slug='lk-b')
        self.owner = User.objects.create_user('lk-owner', password='pw')
        Membership.objects.create(user=self.owner, organization=self.org, role=Role.OWNER, is_active=True)
        self.owner_b = User.objects.create_user('lk-owner-b', password='pw')
        Membership.objects.create(user=self.owner_b, organization=self.org_b, role=Role.OWNER, is_active=True)
        self.su = User.objects.create_superuser('lk-su', 'su@example.com', 'pw')
        self.asset = Asset.objects.create(organization=self.org, name='a1', asset_type='server')
        self.legacy, self.legacy_plain = APIKey.create_key(self.org, self.owner, 'old-sync', role=Role.EDITOR)
        self.legacy_b, self.legacy_b_plain = APIKey.create_key(self.org_b, self.owner_b, 'b-key',
                                                               role=Role.EDITOR)

    def api(self, plain, agent='sync-tool/1.2'):
        return Client(HTTP_AUTHORIZATION=f'Bearer {plain}', HTTP_USER_AGENT=agent)

    def web(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = (org or self.org).pk
        s.save()
        return c


class ListingTests(_Base):
    def test_listing_never_shows_secrets(self):
        self.api(self.legacy_plain).get('/api/assets/')
        for url in ('/api/keys/legacy/', f'/api/keys/legacy/{self.legacy.pk}/'):
            r = self.web(self.su).get(url)
            self.assertEqual(r.status_code, 200)
            body = r.content.decode()
            self.assertNotIn(self.legacy_plain, body)
            self.assertNotIn(self.legacy_plain[12:], body)
            self.assertNotIn(self.legacy.key_hash, body)
            self.assertIn(self.legacy.key_prefix, body)

    def test_listing_shows_owner_org_dates_and_clients(self):
        self.api(self.legacy_plain, agent='backup-agent/9').get('/api/assets/')
        r = self.web(self.su).get('/api/keys/legacy/')
        self.assertContains(r, 'lk-owner')
        self.assertContains(r, 'LK-A')
        self.assertContains(r, 'backup-agent/9')
        self.assertContains(r, 'Never reviewed')
        self.assertContains(r, 'Assets and hardware')

    def test_scoped_keys_not_listed(self):
        APIKey.create_key(self.org, self.owner, 'scoped-one', resource_scopes={'assets': 'read'})
        r = self.web(self.su).get('/api/keys/legacy/')
        self.assertNotContains(r, 'scoped-one')

    def test_api_key_page_links_review(self):
        r = self.web(self.owner).get('/api/keys/')
        self.assertContains(r, '/api/keys/legacy/')


class AccessTests(_Base):
    def test_anonymous_redirected(self):
        r = Client().get('/api/keys/legacy/')
        self.assertEqual(r.status_code, 302)

    def test_member_without_key_management_refused(self):
        u = User.objects.create_user('lk-editor', password='pw')
        Membership.objects.create(user=u, organization=self.org, role=Role.EDITOR, is_active=True)
        c = self.web(u)
        self.assertEqual(c.get('/api/keys/legacy/').status_code, 403)
        self.assertEqual(c.get(f'/api/keys/legacy/{self.legacy.pk}/').status_code, 403)
        self.assertEqual(c.post(f'/api/keys/legacy/{self.legacy.pk}/migrate/',
                                {'approve': '1', 'resource_assets': 'read'}).status_code, 403)

    def test_manager_sees_only_own_customers(self):
        c = self.web(self.owner)
        r = c.get('/api/keys/legacy/')
        self.assertContains(r, 'old-sync')
        self.assertNotContains(r, 'b-key')
        self.assertEqual(c.get(f'/api/keys/legacy/{self.legacy_b.pk}/').status_code, 404)
        r = c.post(f'/api/keys/legacy/{self.legacy_b.pk}/migrate/', {'approve': '1', 'resource_assets': 'read'})
        self.assertEqual(r.status_code, 404)
        r = c.post(f'/api/keys/legacy/{self.legacy_b.pk}/review/', {'note': 'needed by the sync job'})
        self.assertEqual(r.status_code, 404)
        r = c.post(f'/api/keys/legacy/{self.legacy_b.pk}/expiry/', {'expiry': '30'})
        self.assertEqual(r.status_code, 404)
        self.legacy_b.refresh_from_db()
        self.assertIsNone(self.legacy_b.resource_scopes)
        self.assertIsNone(self.legacy_b.expires_at)
        self.assertIsNone(self.legacy_b.scope_reviewed_at)

    def test_superuser_sees_every_customer(self):
        r = self.web(self.su).get('/api/keys/legacy/')
        self.assertContains(r, 'old-sync')
        self.assertContains(r, 'b-key')

    def test_policy_superuser_only(self):
        r = self.web(self.owner).post('/api/keys/legacy/policy/', {'review_days': '30',
                                                                   'retirement_mode': 'warn'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(APIKeyPolicy.get().retirement_mode, APIKeyPolicy.RETIRE_OFF)

    def test_rotation_owner_or_superuser_only(self):
        manager = User.objects.create_user('lk-mgr', password='pw')
        Membership.objects.create(user=manager, organization=self.org, role=Role.OWNER, is_active=True)
        self.web(manager).post(f'/api/keys/legacy/{self.legacy.pk}/rotate/', {'grace': '0'})
        self.legacy.refresh_from_db()
        self.assertIsNone(self.legacy.rotated_at)
        self.assertTrue(self.legacy.is_active)


class UsageTests(_Base):
    def test_usage_recorded_without_secrets(self):
        c = self.api(self.legacy_plain)
        c.get('/api/assets/?token=abc')
        c.get('/api/assets/')
        c.post('/api/assets/', {'name': 'n', 'asset_type': 'server'}, content_type='application/json')
        rows = {(u.resource, u.access): u for u in APIKeyUsage.objects.filter(api_key=self.legacy)}
        self.assertEqual(len(rows), 2, rows)
        read = rows[('assets', 'read')]
        self.assertEqual(read.count, 2)
        self.assertIn('assets', read.route)
        self.assertEqual(read.last_user_agent, 'sync-tool/1.2')
        self.assertEqual(rows[('assets', 'write')].route, read.route)
        for u in rows.values():
            self.assertNotIn('token', u.route)
            self.assertNotIn(self.legacy_plain, u.route + u.last_user_agent)

    def test_scoped_keys_not_recorded(self):
        _, plain = APIKey.create_key(self.org, self.owner, 's', resource_scopes={'assets': 'read'})
        self.api(plain).get('/api/assets/')
        self.assertFalse(APIKeyUsage.objects.exclude(api_key=self.legacy).exists())

    def test_usage_failure_does_not_refuse(self):
        from unittest import mock
        with mock.patch('api.models.APIKeyUsage.objects.filter', side_effect=RuntimeError('db')):
            self.assertEqual(self.api(self.legacy_plain).get('/api/assets/').status_code, 200)


class GuidedMigrationTests(_Base):
    def test_suggestion_from_usage(self):
        c = self.api(self.legacy_plain)
        c.get('/api/assets/')
        c.post('/api/assets/', {'name': 'n', 'asset_type': 'server'}, content_type='application/json')
        c.get('/api/documents/')
        suggested, undeclared = L.suggest_scopes(L.observed_usage(self.legacy))
        self.assertEqual(suggested, {'assets': 'write', 'documents': 'read'})
        self.assertEqual(undeclared, [])
        r = self.web(self.su).get(f'/api/keys/legacy/{self.legacy.pk}/')
        rows = {v: cur for v, _, _, cur in r.context['resource_rows']}
        self.assertEqual(rows['assets'], 'write')
        self.assertEqual(rows['documents'], 'read')
        self.assertEqual(rows['vault'], 'none')

    def test_suggestion_from_audit_history(self):
        AuditLog.log(user=self.owner, action='api_call', organization=self.org, object_type='APIKey',
                     object_id=self.legacy.pk, path='/api/contacts/', extra_data={'method': 'GET'},
                     user_agent='old-client/0.1')
        AuditLog.log(user=self.owner, action='api_call', organization=self.org, object_type='APIKey',
                     object_id=self.legacy.pk, path=f'/api/passwords/{_password(self.org, "x").pk}/reveal/',
                     extra_data={'method': 'POST'})
        usage = L.observed_usage(self.legacy)
        suggested, _ = L.suggest_scopes(usage)
        self.assertEqual(suggested, {'contacts': 'read', 'vault': 'write'})
        self.assertIn('old-client/0.1', [u['last_user_agent'] for u in usage])

    def test_undeclared_routes_listed(self):
        rows = [{'route': 'x/unmapped/', 'access': 'read', 'resource': '', 'count': 1}]
        self.assertEqual(L.suggest_scopes(rows), ({}, ['x/unmapped/']))

    def test_approval_required(self):
        self.web(self.su).post(f'/api/keys/legacy/{self.legacy.pk}/migrate/', {'resource_assets': 'read'})
        self.legacy.refresh_from_db()
        self.assertIsNone(self.legacy.resource_scopes)

    def test_approved_migration_limits_key_and_is_audited(self):
        self.api(self.legacy_plain).get('/api/assets/')
        r = self.web(self.owner).post(f'/api/keys/legacy/{self.legacy.pk}/migrate/',
                                      {'approve': '1', 'resource_assets': 'read'})
        self.assertEqual(r.status_code, 302)
        self.legacy.refresh_from_db()
        self.assertEqual(self.legacy.resource_scopes, {'assets': 'read'})
        entry = AuditLog.objects.get(object_type='APIKey', object_id=self.legacy.pk,
                                     extra_data__operation='api_key_scope_migrate')
        self.assertEqual(entry.user, self.owner)
        self.assertIsNone(entry.extra_data['before'])
        self.assertEqual(entry.extra_data['after'], {'assets': 'read'})
        self.assertEqual(entry.extra_data['suggested'], {'assets': 'read'})
        self.assertTrue(entry.extra_data['matched_suggestion'])
        # The key now follows its scopes.
        c = self.api(self.legacy_plain)
        self.assertEqual(c.get('/api/assets/').status_code, 200)
        self.assertEqual(c.get('/api/passwords/').status_code, 403)
        # And it is no longer on the legacy page.
        self.assertEqual(self.web(self.owner).get(f'/api/keys/legacy/{self.legacy.pk}/').status_code, 404)

    def test_migration_refused_when_audit_unavailable(self):
        from unittest import mock
        from audit.guard import AuditUnavailable
        with mock.patch('api.legacy_views.require_audit', side_effect=AuditUnavailable('down')):
            self.web(self.su).post(f'/api/keys/legacy/{self.legacy.pk}/migrate/',
                                   {'approve': '1', 'resource_assets': 'read'})
        self.legacy.refresh_from_db()
        self.assertIsNone(self.legacy.resource_scopes)

    def test_empty_choice_refused(self):
        self.web(self.su).post(f'/api/keys/legacy/{self.legacy.pk}/migrate/', {'approve': '1'})
        self.legacy.refresh_from_db()
        self.assertIsNone(self.legacy.resource_scopes)


class ReviewTests(_Base):
    def test_never_reviewed_is_overdue(self):
        self.assertTrue(L.review_overdue(self.legacy))
        self.assertEqual(L.review_status(self.legacy)[0], 'never')

    def test_review_records_and_audits(self):
        r = self.web(self.owner).post(f'/api/keys/legacy/{self.legacy.pk}/review/',
                                      {'note': 'Nightly backup job reads every module'})
        self.assertEqual(r.status_code, 302)
        self.legacy.refresh_from_db()
        self.assertEqual(self.legacy.scope_reviewed_by, self.owner)
        self.assertFalse(L.review_overdue(self.legacy))
        entry = AuditLog.objects.get(object_id=self.legacy.pk, extra_data__operation='api_key_scope_review')
        self.assertIsNone(entry.extra_data['before']['reviewed_at'])
        self.assertEqual(entry.extra_data['after']['reviewed_by'], 'lk-owner')

    def test_short_note_refused(self):
        self.web(self.owner).post(f'/api/keys/legacy/{self.legacy.pk}/review/', {'note': 'ok'})
        self.legacy.refresh_from_db()
        self.assertIsNone(self.legacy.scope_reviewed_at)

    def test_review_expires_after_interval(self):
        _policy(review_days=90)
        APIKey.objects.filter(pk=self.legacy.pk).update(
            scope_reviewed_at=timezone.now() - timedelta(days=91))
        self.legacy.refresh_from_db()
        self.assertTrue(L.review_overdue(self.legacy))
        self.assertEqual(L.review_status(self.legacy)[0], 'overdue')
        _policy(review_days=120)
        self.assertFalse(L.review_overdue(self.legacy))

    def test_overdue_flagged_on_page_and_in_system_warnings(self):
        r = self.web(self.su).get('/api/keys/legacy/?show=overdue')
        self.assertEqual(r.context['overdue_count'], 2)
        self.assertContains(r, 'old-sync')
        from core.system_warnings import collect_system_warnings
        titles = [w['title'] for w in collect_system_warnings() if w['category'] == 'api_keys']
        self.assertTrue(any('2 unrestricted key(s) due for review' in t for t in titles), titles)

    def test_no_warning_when_all_reviewed_or_scoped(self):
        now = timezone.now()
        APIKey.objects.filter(pk=self.legacy.pk).update(scope_reviewed_at=now)
        APIKey.objects.filter(pk=self.legacy_b.pk).update(resource_scopes={'assets': 'read'})
        self.assertEqual(L.system_warnings(), [])


class RotationExpiryTests(_Base):
    def test_rotate_shows_new_secret_once_and_keeps_review(self):
        APIKey.objects.filter(pk=self.legacy.pk).update(scope_reviewed_at=timezone.now(),
                                                        scope_review_note='kept for the sync')
        r = self.web(self.su).post(f'/api/keys/legacy/{self.legacy.pk}/rotate/', {'grace': '1'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Cache-Control'], 'no-store')
        new = APIKey.objects.get(rotated_from=self.legacy)
        self.assertContains(r, r.context['plaintext_key'])
        self.assertTrue(r.context['plaintext_key'].startswith(new.key_prefix))
        self.assertIsNone(new.resource_scopes)
        self.assertEqual(new.scope_review_note, 'kept for the sync')
        self.legacy.refresh_from_db()
        self.assertIsNotNone(self.legacy.rotated_at)
        self.assertLessEqual(self.legacy.expires_at, timezone.now() + timedelta(hours=1, minutes=1))
        # The secret is not shown again on the review pages.
        body = self.web(self.su).get('/api/keys/legacy/').content.decode()
        self.assertNotIn(r.context['plaintext_key'], body)
        self.assertTrue(AuditLog.objects.filter(object_id=self.legacy.pk,
                                                extra_data__operation='api_key_rotate').exists())

    def test_owner_may_rotate(self):
        r = self.web(self.owner).post(f'/api/keys/legacy/{self.legacy.pk}/rotate/', {'grace': '0'})
        self.assertEqual(r.status_code, 200)
        self.legacy.refresh_from_db()
        self.assertFalse(self.legacy.is_active)

    def test_set_expiry_audited(self):
        self.web(self.owner).post(f'/api/keys/legacy/{self.legacy.pk}/expiry/', {'expiry': '30'})
        self.legacy.refresh_from_db()
        self.assertIsNotNone(self.legacy.expires_at)
        entry = AuditLog.objects.get(object_id=self.legacy.pk, extra_data__operation='api_key_expiry')
        self.assertIsNone(entry.extra_data['before'])
        self.assertIsNotNone(entry.extra_data['after'])


class LeastPrivilegeTests(_Base):
    def test_new_key_form_requires_explicit_resources(self):
        c = self.web(self.owner)
        r = c.get('/api/keys/create/')
        self.assertEqual({cur for *_, cur in r.context['resource_rows']}, {R.NONE})
        c.post('/api/keys/create/', {'name': 'implicit', 'role': 'readonly', 'scope': 'single'})
        self.assertFalse(APIKey.objects.filter(name='implicit').exists())
        c.post('/api/keys/create/', {'name': 'explicit', 'role': 'readonly', 'scope': 'single',
                                     'resource_contacts': 'read'})
        self.assertEqual(APIKey.objects.get(name='explicit').resource_scopes, {'contacts': 'read'})


class RetirementTests(_Base):
    def setUp(self):
        super().setUp()
        self.scoped, self.scoped_plain = APIKey.create_key(self.org, self.owner, 'scoped',
                                                           resource_scopes={'assets': 'read'})

    def test_off_by_default(self):
        self.assertEqual(APIKeyPolicy.get().retirement_mode, APIKeyPolicy.RETIRE_OFF)
        self.assertEqual(L.retirement_state(), L.STATE_OFF)
        r = self.api(self.legacy_plain).get('/api/assets/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Warning', r)
        self.assertNotIn('Deprecation', r)

    def test_warn_mode_adds_headers_and_works(self):
        _policy(retirement_mode=APIKeyPolicy.RETIRE_WARN)
        r = self.api(self.legacy_plain).get('/api/assets/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('no resource limits', r['Warning'])
        self.assertEqual(r['Deprecation'], 'true')
        self.assertNotIn('Sunset', r)

    def test_scheduled_retirement_warns_before_date(self):
        _policy(retirement_mode=APIKeyPolicy.RETIRE_SCHEDULED,
                retire_on=timezone.localdate() + timedelta(days=10))
        self.assertEqual(L.retirement_state(), L.STATE_WARN)
        r = self.api(self.legacy_plain).get('/api/assets/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Sunset', r)
        titles = [w['title'] for w in L.system_warnings()]
        self.assertTrue(any('stop working on' in t for t in titles), titles)

    def test_enforce_refuses_with_403_and_audit(self):
        _policy(retirement_mode=APIKeyPolicy.RETIRE_SCHEDULED, retire_on=timezone.localdate())
        self.assertEqual(L.retirement_state(), L.STATE_ENFORCE)
        r = self.api(self.legacy_plain).get('/api/assets/')
        self.assertEqual(r.status_code, 403)
        self.assertIn('unrestricted keys are retired', r.json()['detail'])
        r = self.api(self.legacy_plain).post('/api/assets/', {'name': 'x', 'asset_type': 'server'},
                                             content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Asset.objects.filter(organization=self.org).count(), 1)
        entry = AuditLog.objects.filter(object_type='APIKey', object_id=self.legacy.pk,
                                        extra_data__refused='legacy_unrestricted_key').first()
        self.assertIsNotNone(entry)
        self.assertFalse(entry.success)
        titles = [w['title'] for w in L.system_warnings()]
        self.assertTrue(any('being refused' in t for t in titles), titles)

    def test_scoped_keys_unaffected_in_every_mode(self):
        for mode, day in ((APIKeyPolicy.RETIRE_OFF, None), (APIKeyPolicy.RETIRE_WARN, None),
                          (APIKeyPolicy.RETIRE_SCHEDULED, timezone.localdate() - timedelta(days=1))):
            _policy(retirement_mode=mode, retire_on=day)
            r = self.api(self.scoped_plain).get('/api/assets/')
            self.assertEqual(r.status_code, 200, mode)
            self.assertNotIn('Warning', r)
            self.assertEqual(self.api(self.scoped_plain).get('/api/passwords/').status_code, 403)

    def test_policy_form_validation_and_audit(self):
        c = self.web(self.su)
        # A past date is refused (callers need a warning period).
        c.post('/api/keys/legacy/policy/', {'review_days': '60', 'retirement_mode': 'retire',
                                            'retire_on': '2020-01-01', 'confirm': '1'})
        self.assertEqual(APIKeyPolicy.get().retirement_mode, APIKeyPolicy.RETIRE_OFF)
        future = (timezone.localdate() + timedelta(days=30)).isoformat()
        # Active unrestricted keys need the confirmation.
        c.post('/api/keys/legacy/policy/', {'review_days': '60', 'retirement_mode': 'retire',
                                            'retire_on': future})
        self.assertEqual(APIKeyPolicy.get().retirement_mode, APIKeyPolicy.RETIRE_OFF)
        c.post('/api/keys/legacy/policy/', {'review_days': '0', 'retirement_mode': 'off'})
        self.assertEqual(APIKeyPolicy.get().review_days, 90)
        c.post('/api/keys/legacy/policy/', {'review_days': '60', 'retirement_mode': 'retire',
                                            'retire_on': future, 'confirm': '1'})
        pol = APIKeyPolicy.get()
        self.assertEqual((pol.review_days, pol.retirement_mode, pol.retire_on.isoformat()),
                         (60, 'retire', future))
        entry = AuditLog.objects.get(object_type='APIKeyPolicy', extra_data__operation='api_key_policy')
        self.assertEqual(entry.user, self.su)
        self.assertEqual(entry.extra_data['before']['retirement_mode'], 'off')
        self.assertEqual(entry.extra_data['after']['retire_on'], future)


class UndeclaredEndpointTests(SimpleTestCase):
    """Every endpoint that accepts an API key either declares a resource or
    is refused to a scoped key (fail closed)."""

    class _Key:
        resource_scopes = {v: R.WRITE for v in R.RESOURCE_VALUES}

    def _patterns(self):
        out = []

        def walk(patterns, prefix=''):
            for p in patterns:
                if isinstance(p, URLResolver):
                    walk(p.url_patterns, prefix + str(p.pattern))
                else:
                    out.append((prefix + str(p.pattern), p.callback))
        walk(get_resolver().url_patterns)
        return out

    @staticmethod
    def _accepts_key(callback):
        cls = getattr(callback, 'cls', None)
        if isinstance(cls, type) and issubclass(cls, APIView):
            auth = getattr(cls, 'authentication_classes', None) or []
            return any(isinstance(a, type) and issubclass(a, APIKeyAuthentication) for a in auth)
        try:
            source = inspect.getsource(inspect.unwrap(callback))
        except (OSError, TypeError):
            return False
        return 'authenticate_plain_request' in source or 'establish(' in source

    def test_every_key_endpoint_declared_or_refused(self):
        from types import SimpleNamespace
        checked = 0
        problems = []
        for route, callback in self._patterns():
            if not self._accepts_key(callback):
                continue
            checked += 1
            declared = R.view_resource(callback)
            request = SimpleNamespace(method='GET', resolver_match=SimpleNamespace(func=callback))
            allowed, resource, _ = R.check(self._Key(), request)
            if declared is None and allowed:
                problems.append(route)
            if declared is not None and declared not in R.RESOURCE_VALUES and declared != R.INDEX:
                problems.append(f'{route} declares unknown resource {declared}')
        self.assertGreater(checked, 20)
        self.assertEqual(problems, [])

    def test_undeclared_callback_refused_even_with_every_resource(self):
        from types import SimpleNamespace

        def plain_view(request):
            return None
        request = SimpleNamespace(method='GET', resolver_match=SimpleNamespace(func=plain_view))
        self.assertFalse(R.check(self._Key(), request)[0])
        request = SimpleNamespace(method='GET', resolver_match=None)
        self.assertFalse(R.check(self._Key(), request)[0])
