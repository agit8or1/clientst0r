"""117.4: customer-name pickers that listed every customer to MSP staff, the
posted-form guards behind them, and the service catalog change queue follow
the user's reach; navigation decisions end when a time-limited grant expires.

Each test shows a technician whose client scope does not reach customer B no
longer sees or picks B, and that a technician with every-customer reach still
does.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.tests_authz_117_4_rows import _global, _Orgs
from accounts.tests_authz_117_49 import _client
from accounts.tests_authz_explicit_grants import role, staff
from accounts.tests_roles_access import TEST_MIDDLEWARE
from core.models import Organization

User = get_user_model()


class UnifiSiteTargetTests(_Orgs):
    """The UniFi site -> customer picker and the save use one rule
    (integrations.views.network._site_org_targets)."""

    def setUp(self):
        from integrations.models import UnifiConnection
        self.parent = Organization.objects.create(name='F1 Parent', slug='f1-parent')
        self.a.parent = self.parent
        self.a.save()
        self.b.parent = self.parent
        self.b.save()
        self.conn = UnifiConnection.objects.create(organization=self.parent, name='f1-unifi', mode='cloud')
        self.rt = role('F1 integrations', 'integrations_view', 'integrations_sync', 'integrations_configure')

    def _targets(self, user):
        from integrations.views.network import _site_org_targets
        req = RequestFactory().post('/')
        req.user, req.is_staff_user = user, True
        return _site_org_targets(req, self.conn)

    def test_scoped_technician_assigns_only_reached_sub_customers(self):
        scoped = self._scoped('f1_unifi_scoped', self.rt)
        self.assertEqual(self._targets(scoped), {self.a.pk})

    def test_technician_without_the_permission_assigns_nothing(self):
        viewer = staff('f1_unifi_viewer', global_role=role('F1 int view', 'integrations_view'))
        self.assertEqual(self._targets(viewer), set())

    def test_every_customer_reach_and_superuser_keep_the_whole_tree(self):
        everyone = staff('f1_unifi_all', global_role=self.rt)
        tree = {self.parent.pk, self.a.pk, self.b.pk}
        self.assertEqual(self._targets(everyone), tree)
        self.assertEqual(self._targets(self.root), tree)

    def test_posted_mapping_to_unreached_customer_is_rejected(self):
        from integrations.views.network import _clean_site_org_map
        scoped = self._scoped('f1_unifi_post', self.rt)
        req = RequestFactory().post('/')
        req.user, req.is_staff_user = scoped, True
        cleaned, rejected = _clean_site_org_map(req, self.conn, {'s1': self.a.pk, 's2': self.b.pk})
        self.assertEqual(cleaned, {'s1': self.a.pk})
        self.assertEqual(rejected, ['s2'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ProcessCreatePickerTests(_Orgs):
    """The picker shown when no customer is selected (the middleware selects
    a technician's only customer, so the view's lookup is pinned to None)."""

    def setUp(self):
        from unittest.mock import patch
        patcher = patch('processes.views.get_request_organization', return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.rt = role('F1 docs', 'docs_view', 'docs_create', 'docs_edit')
        self.scoped = self._scoped('f1_proc_scoped', self.rt)
        self.everyone = staff('f1_proc_all', global_role=self.rt)

    def test_picker_lists_customers_where_create_is_allowed(self):
        r = _global(self.scoped).get(reverse('processes:process_create'))
        self.assertEqual(r.status_code, 200, (r.status_code, r.get('Location')))
        self.assertEqual(set(r.context['org_choices']), {self.a})
        r = _global(self.everyone).get(reverse('processes:process_create'))
        self.assertTrue({self.a, self.b} <= set(r.context['org_choices']))

    def test_posted_unreached_customer_is_not_accepted(self):
        from processes.models import Process
        r = _global(self.scoped).post(reverse('processes:process_create'),
                                      {'selected_org_id': self.b.pk, 'title': 'f1-proc'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['needs_org_pick'])
        self.assertFalse(Process.objects.filter(organization=self.b).exists())

    def test_no_create_right_anywhere_is_told_so(self):
        viewer = self._scoped('f1_proc_viewer', role('F1 docs view', 'docs_view'))
        r = _global(viewer).get(reverse('processes:process_create'))
        self.assertEqual(r.status_code, 302)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CatalogChangeQueueReachTests(_Orgs):
    def setUp(self):
        from psa.models import ServiceCatalogChange, ServiceCatalogItem
        from psa.tests._base import _enable_psa_for, _enable_psa_global, _setup_seed
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        _enable_psa_for(self.b)
        # docs_create: a write permission, so @require_write passes and the reach check decides.
        self.rt = role('F1 catalog', 'tickets_view', 'tickets_create', 'docs_create', 'catalog_propose_change',
                       'catalog_approve_change')
        self.scoped = self._scoped('f1_cat_scoped', self.rt)
        self.everyone = staff('f1_cat_all', global_role=self.rt)
        self.msp_item = ServiceCatalogItem.objects.create(name='f1-cq-global', slug='f1-cq-global')
        self.b_item = ServiceCatalogItem.objects.create(name='f1-cq-bravo', slug='f1-cq-bravo', organization=self.b)
        self.msp_change = ServiceCatalogChange.objects.create(
            catalog_item=self.msp_item, proposed_by=self.root, after_snapshot={'name': 'f1-cq-global-new'})
        self.b_change = ServiceCatalogChange.objects.create(
            catalog_item=self.b_item, proposed_by=self.root, after_snapshot={'name': 'f1-cq-bravo-new'})

    def test_queue_lists_only_reached_customer_copies(self):
        r = _client(self.scoped, self.a).get(reverse('psa:catalog_change_list'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.context['changes']), {self.msp_change})
        r = _client(self.everyone, self.a).get(reverse('psa:catalog_change_list'))
        self.assertEqual(set(r.context['changes']), {self.msp_change, self.b_change})

    def test_decide_refuses_unreached_customer_copy(self):
        c = _client(self.scoped, self.a)
        self.assertEqual(c.get(reverse('psa:catalog_change_decide', args=[self.b_change.pk])).status_code, 404)
        c.post(reverse('psa:catalog_change_decide', args=[self.b_change.pk]), {'action': 'reject'})
        self.b_change.refresh_from_db()
        self.assertEqual(self.b_change.status, 'pending')
        self.assertEqual(c.get(reverse('psa:catalog_change_decide', args=[self.msp_change.pk])).status_code, 200)

    def test_editor_customer_picker_and_kept_customers(self):
        from django.http import QueryDict
        from psa import catalog_editor
        self.msp_item.include_organizations.set([self.b])
        reach = {self.a.pk}
        ctx = catalog_editor.editor_context(self.msp_item, reach)
        self.assertEqual(set(ctx['guided_organizations']), {self.a})
        self.assertEqual(ctx['guided_hidden_org_count'], 1)
        post = QueryDict(mutable=True)
        post['_guided'] = '1'
        post.setlist('include_organizations', [str(self.a.pk), str(self.b.pk)])
        values, err = catalog_editor.parse_guided_post(post, self.msp_item, reach)
        self.assertIsNone(err)
        # B could not be picked by this user, but stays because it was there.
        self.assertEqual(values['include_organization_ids'], sorted([self.a.pk, self.b.pk]))
        post.setlist('include_organizations', [])
        values, _ = catalog_editor.parse_guided_post(post, self.msp_item, reach)
        self.assertEqual(values['include_organization_ids'], [self.b.pk])
        # A new item: an unreached customer cannot be added.
        post.setlist('include_organizations', [str(self.b.pk)])
        values, _ = catalog_editor.parse_guided_post(post, None, reach)
        self.assertEqual(values['include_organization_ids'], [])


class NavigationExpiryTests(_Orgs):
    """Navigation decisions end with the first time-limited grant (117.4: the
    known limit was up to 30 s after an expiry)."""

    def test_entry_lifetime_follows_next_assignment_expiry(self):
        from core import nav_cache
        from tech_access import services
        from tech_access.models import AccessAssignment
        services.seed_presets()
        tech = staff('f1_nav_tech')
        self.assertIsNone(nav_cache.next_grant_expiry(tech))
        self.assertEqual(nav_cache._lifetime(lambda: nav_cache.next_grant_expiry(tech)), nav_cache.TTL)
        soon = timezone.now() + timedelta(seconds=5)
        AccessAssignment.objects.create(preset=services.builtin('l1'), organization=self.a, user=tech,
                                        expires_at=soon)
        AccessAssignment.objects.create(preset=services.builtin('l1'), organization=self.b, user=tech,
                                        expires_at=timezone.now() + timedelta(hours=1))
        self.assertEqual(nav_cache.next_grant_expiry(tech), soon)
        self.assertLessEqual(nav_cache._lifetime(lambda: nav_cache.next_grant_expiry(tech)), 5)
        self.assertIsNone(nav_cache.next_grant_expiry(self.root))

    def test_expired_entry_is_not_reused(self):
        from core import nav_cache
        nav_cache.clear()
        first = nav_cache._entry(('f1-key',), lambda: timezone.now() - timedelta(seconds=1))
        first['x'] = True
        self.assertNotIn('x', nav_cache._entry(('f1-key',)))
        nav_cache.clear()


class EvidencePackRecordScopeTests(_Orgs):
    """INV B-4 (117.49, implemented default): a compliance evidence pack needs
    compliance_evidence for the whole customer; a grant limited to own or
    assigned records does not open it."""

    def setUp(self):
        self.rt = role('F1 compliance', 'tickets_view', 'compliance_evidence')

    def _can(self, user, org):
        from compliance.views import _user_can_access_pack
        return _user_can_access_pack(user, org)

    def test_customer_admin_needs_an_organisation_wide_grant(self):
        from accounts.models import Membership, Role
        whole = User.objects.create_user('f1_cep_whole', 'w@example.com', 'x')
        Membership.objects.create(user=whole, organization=self.a, role=Role.ADMIN, role_template=self.rt,
                                  is_active=True)
        own = User.objects.create_user('f1_cep_own', 'o@example.com', 'x')
        Membership.objects.create(user=own, organization=self.a, role=Role.ADMIN, role_template=self.rt,
                                  is_active=True, record_scope='own')
        self.assertTrue(self._can(whole, self.a))
        self.assertFalse(self._can(own, self.a))
        self.assertFalse(self._can(whole, self.b))

    def test_technician_with_limited_record_scope_is_refused(self):
        whole = staff('f1_cep_tech', global_role=self.rt)
        limited = staff('f1_cep_tech_own', global_role=self.rt, record_scope='assigned')
        scoped = self._scoped('f1_cep_tech_scoped', self.rt)
        self.assertTrue(self._can(whole, self.b))
        self.assertFalse(self._can(limited, self.a))
        self.assertTrue(self._can(scoped, self.a))
        self.assertFalse(self._can(scoped, self.b))
        self.assertTrue(self._can(self.root, self.b))
