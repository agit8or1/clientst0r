"""Roadmap 113.11 ("Later"): search ranking in the palette and on the search
page, saved searches, and training paths.

Ranking never widens a result set (it orders rows already scoped by
SearchScope); saved searches are per user, never open by default and carry no
access; training paths follow the user's dashboard role and progress is the
user's own."""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from assets.models import Asset
from core import guides, training_paths
from core.models import Organization, SavedView, TrainingStepProgress
from core.search_ranking import rank_key
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def _client(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    else:
        s['global_view_mode'] = True
    s.save()
    return c


class RankKeyTests(SimpleTestCase):
    def test_tiers(self):
        self.assertEqual(rank_key('Apex', 'apex'), 0)
        self.assertEqual(rank_key('Apex Holdings', 'apex'), 1)
        self.assertEqual(rank_key('North-Apex', 'apex'), 2)
        self.assertEqual(rank_key('Capex', 'apex'), 3)
        self.assertEqual(rank_key('Other', 'apex'), 4)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SearchRankingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Rank Alpha', slug='rank-a')
        cls.b = Organization.objects.create(name='Rank Bravo', slug='rank-b')
        cls.su = User.objects.create_superuser('rank_root', 'r@msp.test', 'pw-rank-1')
        cls.cust = User.objects.create_user('rank_cust', 'c@a.test', 'pw-rank-1')
        Membership.objects.create(user=cls.cust, organization=cls.a, role=Role.OWNER, is_active=True)
        # Alphabetically "capex..." < "north-apex" < "quasar"; by match quality
        # the exact name, then starts-with, then word start, then inside.
        for name in ('capex-router', 'north-apex', 'apex', 'apex-firewall'):
            Asset.objects.create(organization=cls.a, name=name)
        Asset.objects.create(organization=cls.b, name='apex-bravo')

    def setUp(self):
        cache.clear()

    def test_search_page_orders_best_match_first(self):
        r = _client(self.su, self.a).get(reverse('core:search'), {'q': 'apex'})
        names = [a.name for a in r.context['assets']]
        self.assertEqual(names[:4], ['apex', 'apex-firewall', 'north-apex', 'capex-router'])
        self.assertNotIn('apex-bravo', names)

    def test_palette_orders_best_match_first(self):
        r = _client(self.su, self.a).get(reverse('core:palette_search'), HTTP_X_PALETTE_QUERY='apex')
        group = next(g for g in r.json()['groups'] if g['key'] == 'devices')
        labels = [i['label'] for i in group['items']]
        self.assertEqual(labels[:4], ['apex', 'apex-firewall', 'north-apex', 'capex-router'])
        self.assertNotIn('apex-bravo', labels)

    def test_customer_ranking_stays_in_their_customer(self):
        r = _client(self.cust, self.a).get(reverse('core:search'), {'q': 'apex'})
        names = [a.name for a in r.context['assets']]
        self.assertNotIn('apex-bravo', names)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SavedSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Saved Alpha', slug='saved-a')
        cls.tech = _make_msp_tech(User.objects.create_user('ss_tech', 't@msp.test', 'pw-ss-1'))
        cls.tech2 = _make_msp_tech(User.objects.create_user('ss_tech2', 't2@msp.test', 'pw-ss-1'))
        cls.cust = User.objects.create_user('ss_cust', 'c@a.test', 'pw-ss-1')
        Membership.objects.create(user=cls.cust, organization=cls.a, role=Role.OWNER, is_active=True)

    def setUp(self):
        cache.clear()

    def test_save_list_apply_and_delete(self):
        c = _client(self.tech, self.a)
        r = c.get(reverse('core:search'), {'q': 'printer'})
        self.assertContains(r, 'Save search')
        self.assertNotContains(r, 'savedViewDefault')
        c.post(reverse('core:saved_view_save'), {'list_key': 'search', 'name': 'Printers',
                                                 'query': 'q=printer&evil=1', 'is_default': '1'})
        v = SavedView.objects.get(user=self.tech, list_key='search')
        self.assertEqual(v.query, 'q=printer')
        self.assertFalse(v.is_default)  # a saved search never opens by default
        r = c.get(reverse('core:search'))
        self.assertEqual(r.status_code, 200)  # no redirect to a default
        self.assertContains(r, 'Printers')
        self.assertContains(r, 'New search')
        self.assertEqual(c.post(reverse('core:saved_view_default', args=[v.pk])).status_code, 404)
        c.post(reverse('core:saved_view_delete', args=[v.pk]))
        self.assertFalse(SavedView.objects.filter(pk=v.pk).exists())

    def test_saved_searches_are_per_user(self):
        v = SavedView.objects.create(user=self.tech, list_key='search', name='Mine only', query='q=mine')
        c2 = _client(self.tech2, self.a)
        self.assertNotContains(c2.get(reverse('core:search'), {'q': 'zz'}), 'Mine only')
        self.assertEqual(c2.post(reverse('core:saved_view_delete', args=[v.pk])).status_code, 404)
        self.assertTrue(SavedView.objects.filter(pk=v.pk).exists())

    def test_customer_user_can_save_their_own_search(self):
        c = _client(self.cust, self.a)
        c.post(reverse('core:saved_view_save'), {'list_key': 'search', 'name': 'My q', 'query': 'q=abc'})
        self.assertTrue(SavedView.objects.filter(user=self.cust, list_key='search').exists())


class TrainingPathDefinitionTests(SimpleTestCase):
    def test_every_step_points_at_an_existing_guide_section(self):
        for p in training_paths.PATHS:
            self.assertTrue(p.steps, p.key)
            keys = [s.key for s in p.steps]
            self.assertEqual(len(keys), len(set(keys)), p.key)
            for s in p.steps:
                g = guides.GUIDES_BY_SLUG.get(s.guide)
                self.assertIsNotNone(g, f'{p.key}/{s.key}: no guide {s.guide}')
                if s.anchor:
                    toc = guides.load(g)['toc']
                    ids = {t['id'] for t in toc} | {c['id'] for t in toc for c in t['children']}
                    self.assertIn(s.anchor, ids, f'{p.key}/{s.key}: no heading {s.anchor} in {s.guide}')

    def test_exactly_one_customer_path(self):
        self.assertEqual(len([p for p in training_paths.PATHS if p.customer]), 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TrainingPathViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Train Alpha', slug='train-a')
        cls.su = User.objects.create_superuser('tr_root', 'r@msp.test', 'pw-tr-1')
        cls.tech = _make_msp_tech(User.objects.create_user('tr_tech', 't@msp.test', 'pw-tr-1'))
        cls.cust = User.objects.create_user('tr_cust', 'c@a.test', 'pw-tr-1')
        Membership.objects.create(user=cls.cust, organization=cls.a, role=Role.OWNER, is_active=True)

    def test_login_required(self):
        r = Client().get(reverse('core:training_index'))
        self.assertEqual(r.status_code, 302)

    def test_admin_sees_staff_paths_with_role_ones_first(self):
        r = _client(self.su, self.a).get(reverse('core:training_index'))
        self.assertEqual(r.status_code, 200)
        keys = [row['path'].key for row in r.context['rows']]
        self.assertIn('administrator', keys)
        self.assertNotIn('customer', keys)
        self.assertTrue(r.context['rows'][0]['recommended'])

    def test_technician_role_marks(self):
        r = _client(self.tech, self.a).get(reverse('core:training_index'))
        rec = {row['path'].key: row['recommended'] for row in r.context['rows']}
        self.assertTrue(rec['technician'])
        self.assertFalse(rec['administrator'])

    def test_customer_sees_only_the_customer_path(self):
        c = _client(self.cust, self.a)
        r = c.get(reverse('core:training_index'))
        self.assertEqual([row['path'].key for row in r.context['rows']], ['customer'])
        self.assertEqual(c.get(reverse('core:training_path', args=['administrator'])).status_code, 404)
        r = c.post(reverse('core:training_step_toggle', args=['technician', 'queue']), {'done': '1'})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(TrainingStepProgress.objects.filter(user=self.cust).exists())

    def test_tick_untick_progress_and_reset(self):
        c = _client(self.tech, self.a)
        url = reverse('core:training_step_toggle', args=['technician', 'queue'])
        self.assertEqual(c.get(url).status_code, 405)
        c.post(url, {'done': '1'})
        c.post(url, {'done': '1'})  # idempotent
        self.assertEqual(TrainingStepProgress.objects.filter(user=self.tech).count(), 1)
        r = c.get(reverse('core:training_path', args=['technician']))
        self.assertEqual(r.context['done'], 1)
        self.assertContains(r, 'id="tpNext"')
        self.assertContains(r, reverse('core:guide', args=['tickets']) + '#the-ticket-list')
        # Another user's page shows none of it.
        r2 = _client(self.su, self.a).get(reverse('core:training_path', args=['technician']))
        self.assertEqual(r2.context['done'], 0)
        c.post(url, {'done': '0'})
        self.assertFalse(TrainingStepProgress.objects.filter(user=self.tech).exists())
        c.post(url, {'done': '1'})
        c.post(reverse('core:training_reset', args=['technician']))
        self.assertFalse(TrainingStepProgress.objects.filter(user=self.tech).exists())

    def test_unknown_step_or_path_is_404(self):
        c = _client(self.tech, self.a)
        self.assertEqual(c.post(reverse('core:training_step_toggle', args=['technician', 'nope']),
                                {'done': '1'}).status_code, 404)
        self.assertEqual(c.get(reverse('core:training_path', args=['nope'])).status_code, 404)

    def test_finishing_a_path(self):
        c = _client(self.tech, self.a)
        path = training_paths.PATHS_BY_KEY['first-day']
        for s in path.steps:
            c.post(reverse('core:training_step_toggle', args=[path.key, s.key]), {'done': '1'})
        r = c.get(reverse('core:training_path', args=[path.key]))
        self.assertContains(r, 'id="tpFinished"')
