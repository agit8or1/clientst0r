"""Cache keys and tenant / permission boundaries (153.80, 117.146).

Two kinds of check:

* Static (CacheInventoryTests): every shared-cache call site, every
  module-level cache store and every lru_cache in production code is listed
  below with what it holds. A site that holds customer- or user-scoped data
  must build its key from the customer and/or user (checked from the AST of
  the key expression, followed through local names, module constants and
  key-builder functions); a site listed as install-wide may not read the
  viewer's customer context in the same function. A new cache, or one that
  moved, fails until it is classified here; a stale entry fails too. The
  register with owners, TTLs and invalidation is docs/optimization/CACHING.md.
* Runtime (the other classes): two customers / two viewers never see each
  other's cached value, for each customer- or user-scoped cache that has no
  isolation test elsewhere (the others are named in CACHING.md).
"""
import re
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from core.tests import cache_scan

User = get_user_model()

CUSTOMER = re.compile(r'org|organization|customer|client|scope|tenant', re.I)
USER = re.compile(r'user', re.I)
# Names that mean "this function reads the viewer's customer context".
CUSTOMER_CONTEXT = {'current_organization', 'viewer_client_scope', 'org_ids', 'scope_organizations',
                    'get_request_organization', '_request_org'}

C, U, UC, G = 'customer', 'user', 'user+customer', 'global'
# Install-wide or per-row key in a function that also reads the customer
# context; the reason says why the key is still complete.
GR = 'global-reviewed'

# path::function -> (kind, what the entry holds / why the key is complete)
SHARED_SITES = {
    'accounts/authz_cache.py::generation': (G, 'access generation counter, install-wide'),
    'accounts/authz_cache.py::invalidate': (G, 'access generation counter, install-wide'),
    'api_access/enforce.py::_maybe_note_repeat_source': (G, 'refusal counter per source IP; no data'),
    'api_access/enforce.py::check_limits': (G, 'rate counter per API surface and source IP; no data'),
    'api_access/enforce.py::record_refusal': (G, 'audit-row folding per key id / IP; holds a row id only'),
    'assets/templatetags/asset_tags.py::_icon_for': (G, 'icons of install-wide asset types '
                                                       '(AssetType.organization is null)'),
    'assets/views_custom.py::asset_type_delete': (G, 'invalidation of the install-wide icon map'),
    'assets/views_custom.py::asset_type_form': (G, 'invalidation of the install-wide icon map'),
    'connect/denials.py::note': (G, 'denial-row folding per source IP and reason; holds a row id'),
    'connect/quick_connect.py::note_refused_source': (G, 'once-a-minute flag per connection'),
    'connect/ratelimit.py::hit': (G, 'rate counter per bucket and source; no data'),
    'connect/source_policy.py::_binding_mismatch': (G, 'once-a-minute flag per connection'),
    'core/ai_abuse_control.py::AIAbuseControlMiddleware.limit_refusal': (UC, 'per-user and per-customer AI caps'),
    'core/ai_abuse_control.py::burst_exceeded': (U, 'AI requests per user in one minute'),
    'core/ai_abuse_control.py::count_ai_request': (UC, 'per-user and per-customer AI counters'),
    'core/ai_abuse_control.py::get_ai_usage_stats': (UC, 'per-user and per-customer AI counters'),
    'core/ai_abuse_control.py::record_ai_spend': (UC, 'per-user and per-customer AI spend'),
    'core/app_switcher.py::facts': (G, 'install-wide connection facts; filtered per viewer after the read'),
    'core/app_switcher.py::invalidate': (G, 'invalidation of the install-wide facts'),
    'core/csp_views.py::_over_limit': (G, 'CSP report rate counter; no data'),
    'core/geoip_db.py::_remote_lookup': (G, 'public GeoIP answer per IP address'),
    'core/management/commands/check_updates.py::Command.handle': (G, 'release check result, install-wide'),
    'core/notifications.py::_counts': (UC, 'bell counts for one user in one selected customer'),
    'core/readiness.py::default_password_in_use': (U, 'whether one superuser still uses a published password'),
    'core/securenotes_views.py::_note_password_ok': (G, 'failure counter per note and client IP; no data'),
    'core/security_policy.py::_saved_values': (G, 'install-wide password and lockout policy'),
    'core/security_policy.py::invalidate': (G, 'invalidation of the install-wide policy'),
    'core/views/pages.py::about': (G, 'install-wide equipment catalogue counts'),
    'core/views/operations.py::force_restart_services': (G, 'drops the install-wide release check'),
    'customer360/domain_discovery.py::rdap_bootstrap': (G, 'public IANA RDAP bootstrap table'),
    'customer360/domain_views.py::domain_check_now': (G, 'cool-down flag per domain row (row already '
                                                         'authorized by domain_or_404)'),
    'customer360/hosting_views.py::hostname_check': (G, 'cool-down flag per hostname row (row authorized '
                                                        'by _record_or_404)'),
    'executive/metrics.py::_collect': (C, 'metric result per permission, customer scope of every permission '
                                          'collect() reads, and filters'),
    'hardware/matching.py::_index': (G, 'install-wide hardware catalogue index'),
    'integrations/health_overview.py::request_retry': (G, 'retry lock per connection; holds a user id'),
    'integrations/health_overview.py::request_retry.run': (G, 'releases the retry lock'),
    'integrations/providers/autotask.py::AutotaskProvider._status_labels': (G, 'picklist labels per '
                                                                              'connection (vendor metadata)'),
    'integrations/dashboard_more.py::items': (UC, 'install-wide service tiles one user may see in one view '
                                                  '(152.80; key as status_strip._cache_key)'),
    'integrations/status_strip.py::all_items': (UC, 'connections one user may see in one customer view'),
    'integrations/status_strip.py::invalidate': (UC, 'invalidation of one user and view'),
    'locations/services/geocoding.py::GeocodingService.geocode_address': (G, 'public geocoder answer per address'),
    'locations/services/geocoding.py::GeocodingService.reverse_geocode': (G, 'public geocoder answer per point'),
    'locations/services/municipal_data.py::MunicipalDataService.get_property_data': (
        G, 'public property record per address'),
    'locations/services/property_data.py::PropertyDataService._collect': (
        G, 'public property record per address'),
    'office/providers/collabora/discovery.py::forget': (G, 'discovery document per office server'),
    'office/providers/collabora/discovery.py::get_discovery': (G, 'discovery document per office server'),
    'office/providers/onlyoffice/callback.py::rate_limited': (G, 'callback rate counter per session'),
    'oidc_sso/discovery.py::cached_metadata': (G, 'identity provider metadata per provider'),
    'oidc_sso/discovery.py::forget': (G, 'identity provider metadata per provider'),
    'oidc_sso/discovery.py::get_jwks': (G, 'identity provider public keys per provider'),
    'oidc_sso/discovery.py::get_metadata': (G, 'identity provider metadata per provider'),
    'oidc_sso/discovery.py::refetch_jwks_once': (G, 'refetch cool-down per provider'),
    'psa/billing/queue.py::dashboard_figure': (UC, 'a count and a total per viewer and the customers they may bill'),
    'psa/ticket_filters.py::_cached': (G, 'filter option names (technicians, teams, access groups) shown to '
                                          'every MSP staff user; rows matched stay per viewer'),
    'psa/ticket_filters.py::clear_choice_cache': (G, 'invalidation of the option lists'),
    'psa/workflow_runs.py::prune_if_due': (G, 'once-an-hour prune flag'),
    'security_alerts/adapters/base.py::_note_cap_reached': (G, 'once-an-hour audit flag per alert source '
                                                               '(connection or SIEM endpoint)'),
    'telephony/models.py::TelephonySettings.enabled_for_pages': (G, 'install-wide telephony on/off flag; no data'),
    'telephony/models.py::TelephonySettings.save': (G, 'invalidation of the install-wide telephony flag'),
    'threat_exposure/ti_cache.py::cached': (C, 'dashboard aggregates per exact customer set of the viewer'),
    'vault/breach_checker.py::PasswordBreachChecker.check_password': (G, 'public HIBP range for a 5-character '
                                                                         'hash prefix; never a password'),
    'vault/extension_views.py::verify_master': (GR, 'one-time random nonce per extension token (a token '
                                                   'belongs to one user; its pk is unique); the customer '
                                                   'is read for the unlock check, not cached'),
    'vault/extension_views.py::verify_master_nonce': (G, 'one-time nonce per extension token'),
    'vault/policy.py::audit_denial': (U, 'denial-audit folding per user, entry and code'),
}

# Module-level in-process stores: path::NAME -> reason.
STORES = {
    'accounts/access_groups.py::_grants_store': 'access-group grants per user id and access generation',
    'accounts/azure_auth.py::_domain_tenant_cache': 'public Microsoft tenant id per e-mail domain',
    'api_access/policy.py::_cache': 'install-wide API access policy',
    'connect/client.py::_cache': 'outbound bearer token per connection and key id (process memory only)',
    'core/dashboard_views.py::_STATIC_SEEN': 'whether a static file exists',
    'core/guides.py::_cache': 'rendered guide per slug and file time',
    'core/maintenance.py::_cache': 'install-wide maintenance flag',
    'core/menu_links.py::_cache': 'every enabled custom menu link; filtered per viewer after the read',
    'core/nav_cache.py::_html_store': 'sidebar HTML keyed on every value the template reads',
    'core/nav_cache.py::_store': 'navigation gate decisions per user, customer, flags and access generation',
    'integrations/presence.py::_store': 'whether an RMM serves a customer, per customer and access generation',
    'psa/sla_forecast.py::_memo': 'median handling time per priority over every customer (install-wide '
                                  'estimate, single MSP per install; no customer record exposed)',
    'threat_exposure/catalog/resolver.py::_cached': 'install-wide technology catalogue index',
    'vault/classification.py::_snapshots': 'install-wide classification settings',
    'vault/crypto/keys.py::_KEK_CACHE': 'unwrapped customer key bytes for 60 s, process memory only, never '
                                        'the shared cache; keyed by key row, root kid and wrapped value',
    'vault/keystore.py::_CACHE': 'vault root key file per path and stat signature, process memory only',
    'vault/policy_state.py::_snapshots': 'install-wide vault policy state',
}

# functools.lru_cache functions: path::function -> reason. None takes a
# request, user or customer.
LRU = {
    'core/authz_inventory/background.py::_parse': 'AST of a source file',
    'crypto_security/peers.py::types': 'message schemas shipped with the application (no request, user or customer)',
    'crypto_security/policies.py::_bundled': 'policy file shipped with the application (no request, user or customer)',
    'crypto_security/policies.py::_loaded': 'parsed policy document, keyed by its own text (policies are install-wide)',
    'core/authz_inventory/detector.py::_customer_owned': 'whether a model is customer-owned (schema)',
    'core/authz_inventory/detector.py::_module_ast': 'AST of a source file',
    'core/authz_inventory/detector.py::_project_packages': 'package list',
    'connect/msp_contracts.py::draft_schema': 'bundled draft contract schema per record kind (no request, user or customer)',
    'integrations/rem0te/revision4.py::load': 'bundled proposed revision 4 protocol schema file',
    'connect/profiles.py::profile_catalog': 'the pinned, digest-verified profile catalog (no request, user or customer)',
    'core/offline_pages.py::_sw_source': 'service worker source',
    'core/roadmap_stats.py::dashboard_module': 'the roadmap generator module',
    'core/safe_http.py::_pool_classes': 'HTTP pool classes per outbound policy',
    'core/upgrade/catalog.py::_compat': 'migration compatibility per release digest',
    'core/upgrade/catalog.py::_local_apps_at': 'local apps of a checkout',
    'integrations/rem0te/pairing.py::pin': 'pinned protocol constants',
    'integrations/rem0te/schema.py::load': 'protocol schema file',
    'psa_ai/services/prompt_versions.py::_version': 'prompt file hash per name and file time',
    'vault/templatetags/vault_hostproof.py::_integrity': 'subresource integrity of a static file',
}

SCOPED_PARAMS = re.compile(r'^(request|user|org|organization|customer|client)', re.I)


class CacheInventoryTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sites, cls.stores, cls.lrus = cache_scan.scan()

    def test_every_shared_cache_site_is_classified(self):
        missing = sorted(set(self.sites) - set(SHARED_SITES))
        stale = sorted(set(SHARED_SITES) - set(self.sites))
        self.assertEqual(missing, [], 'classify these cache call sites in SHARED_SITES and CACHING.md')
        self.assertEqual(stale, [], 'these cache call sites no longer exist; remove them')

    def test_scoped_keys_carry_the_customer_and_user(self):
        bad = []
        for site, (kind, _why) in SHARED_SITES.items():
            tokens = self.sites.get(site, {}).get('tokens', set())
            if kind in (C, UC) and not any(CUSTOMER.search(t) for t in tokens):
                bad.append(f'{site}: key omits the customer ({sorted(tokens)[:10]})')
            if kind in (U, UC) and not any(USER.search(t) for t in tokens):
                bad.append(f'{site}: key omits the user ({sorted(tokens)[:10]})')
        self.assertEqual(bad, [])

    def test_install_wide_sites_do_not_read_the_viewers_customer(self):
        bad = [site for site, (kind, _why) in SHARED_SITES.items()
               if kind == G and CUSTOMER_CONTEXT & self.sites.get(site, {}).get('body', set())]
        self.assertEqual(bad, [], 'a key listed as install-wide is built where the customer context is read')

    def test_every_reason_is_written(self):
        for table in (SHARED_SITES, STORES, LRU):
            for k, v in table.items():
                text = v[1] if isinstance(v, tuple) else v
                self.assertTrue(text.strip(), k)

    def test_every_module_store_is_classified(self):
        self.assertEqual(sorted(self.stores - set(STORES)), [])
        self.assertEqual(sorted(set(STORES) - self.stores), [])

    def test_every_lru_cache_is_classified_and_unscoped(self):
        self.assertEqual(sorted(set(self.lrus) - set(LRU)), [])
        self.assertEqual(sorted(set(LRU) - set(self.lrus)), [])
        scoped = {k: p for k, p in self.lrus.items() if any(SCOPED_PARAMS.match(x) for x in p)}
        self.assertEqual(scoped, {}, 'an lru_cache keyed on a request, user or customer lives for the process')

    def test_the_check_catches_a_key_without_the_customer(self):
        """The detector itself: a key built only from a constant is caught,
        one built from the organization passes."""
        import ast
        src = ("from django.core.cache import cache\n"
               "def bad(request):\n    org = request.current_organization\n    return cache.get('x')\n"
               "def good(request):\n    org = request.current_organization\n"
               "    return cache.get(f'x:{org.pk}')\n")
        module = cache_scan._Module('m.py', ast.parse(src))
        funcs = {f.name: f for f in module.tree.body if isinstance(f, ast.FunctionDef)}
        for name, expect in (('bad', False), ('good', True)):
            call = [c for c in ast.walk(funcs[name]) if isinstance(c, ast.Call)
                    and getattr(c.func, 'attr', '') == 'get'][-1]
            tokens = cache_scan._tokens(call.args[0], module, funcs[name])
            self.assertEqual(any(CUSTOMER.search(t) for t in tokens), expect, name)


def _orgs():
    from core.models import Organization
    return (Organization.objects.create(name='Cache A', slug='cache-a'),
            Organization.objects.create(name='Cache B', slug='cache-b'))


class NotificationCountIsolationTests(TestCase):
    """core.notifications._counts: per user and selected customer, and a
    change made in another worker (shared generation row) is seen at once."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.a, self.b = _orgs()
        self.u1 = User.objects.create_user('nc1', 'nc1@x.com', 'pw')
        self.u2 = User.objects.create_user('nc2', 'nc2@x.com', 'pw')

    def _ctx(self, user, org):
        r = RequestFactory().get('/')
        r.user, r.current_organization, r.session = user, org, {}
        return {'request': r, 'user': user, 'psa_enabled': True, 'secure_notes_enabled': True}

    def _calls(self, *ctxs):
        from core import notifications
        seen = []

        def fake(user, ctx):
            seen.append((user.pk, getattr(notifications._org(ctx), 'pk', None)))
            return 7
        sources = tuple((n, l, i, u, fake) for n, l, i, u, _f in notifications.SOURCES[:1])
        with mock.patch.object(notifications, 'SOURCES', sources):
            out = [notifications._counts(c['user'], c) for c in ctxs]
        return seen, out

    def test_two_customers_and_two_users_are_computed_apart(self):
        seen, _ = self._calls(self._ctx(self.u1, self.a), self._ctx(self.u1, self.a),
                              self._ctx(self.u1, self.b), self._ctx(self.u2, self.a))
        self.assertEqual(seen, [(self.u1.pk, self.a.pk), (self.u1.pk, self.b.pk), (self.u2.pk, self.a.pk)])

    def test_a_change_in_another_worker_drops_the_counts(self):
        from django.db.models import F

        from accounts.models import AuthzGeneration
        AuthzGeneration.objects.update_or_create(pk=1, defaults={'value': 1})
        seen, _ = self._calls(self._ctx(self.u1, self.a))
        self.assertEqual(len(seen), 1)
        # Another process bumps only the database row; this process's own
        # generation and cache are untouched.
        AuthzGeneration.objects.filter(pk=1).update(value=F('value') + 1)
        seen, _ = self._calls(self._ctx(self.u1, self.a))
        self.assertEqual(len(seen), 1, 'counts computed under the old access were served')


class StatusStripCrossWorkerTests(TestCase):

    def test_key_follows_the_shared_generation(self):
        from django.db.models import F

        from accounts.models import AuthzGeneration
        from integrations import status_strip
        a, _b = _orgs()
        u = User.objects.create_user('ss1', 'ss1@x.com', 'pw')
        AuthzGeneration.objects.update_or_create(pk=1, defaults={'value': 1})

        def req():
            r = RequestFactory().get('/')
            r.user, r.current_organization, r.session = u, a, {}
            return r
        before = status_strip._cache_key(req())
        AuthzGeneration.objects.filter(pk=1).update(value=F('value') + 1)
        self.assertNotEqual(status_strip._cache_key(req()), before)


class PresenceIsolationTests(TestCase):
    """integrations.presence: one customer's answer is never another's."""

    def test_per_customer(self):
        from accounts.models import AuthzGeneration
        from integrations import presence
        from integrations.models import RMMConnection
        presence.clear()
        self.addCleanup(presence.clear)
        a, b = _orgs()
        AuthzGeneration.objects.update_or_create(pk=1, defaults={'value': 1})
        RMMConnection.objects.create(organization=a, name='rmm a', provider_type='tactical_rmm',
                                     base_url='https://rmm.example.com', is_active=True)
        with mock.patch('accounts.authz_cache.current_request', return_value=None):
            r = RequestFactory().get('/')
            self.assertTrue(presence.rmm_configured(a, request=r))
            self.assertFalse(presence.rmm_configured(b, request=RequestFactory().get('/')))
            self.assertFalse(presence.rmm_configured(b, request=RequestFactory().get('/')))
            self.assertTrue(presence.rmm_configured(a, request=RequestFactory().get('/')))


SPLIT_CACHES = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'split-default'},
    'ratelimit': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'split-ratelimit'},
}


@override_settings(CACHES=SPLIT_CACHES)
class AICountersSharedTests(TestCase):
    """The AI request and spend caps count in the shared counter cache, not in
    each worker's own default cache (where a cap was multiplied by the worker
    count), and per customer."""

    def test_spend_and_requests_land_in_the_shared_counter_cache(self):
        from core.ai_abuse_control import record_ai_spend
        a, b = _orgs()
        u = User.objects.create_user('ai1', 'ai1@x.com', 'pw')
        caches['default'].clear()
        caches['ratelimit'].clear()
        record_ai_spend(u, a, '2.50')
        shared = caches['ratelimit']
        self.assertEqual(shared.get(f'ai_spend_org_{a.id}_today'), Decimal('2.50'))
        self.assertEqual(shared.get(f'ai_spend_user_{u.id}_today'), Decimal('2.50'))
        self.assertIsNone(shared.get(f'ai_spend_org_{b.id}_today'))
        self.assertIsNone(caches['default'].get(f'ai_spend_org_{a.id}_today'))
