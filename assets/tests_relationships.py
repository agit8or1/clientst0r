"""16.1 relationship model and creation; 16.2 the relationship map's nodes and edges."""
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from assets.models import Asset, Relationship
from core.models import Organization
from core.tests.test_page_budgets import PageBudgetBase


class RelationshipModelTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name='Rel Co', slug='rel-co')

    def test_all_relation_types_are_offered(self):
        self.assertEqual({k for k, _ in Relationship.RELATION_TYPES},
                         {'related', 'parent', 'child', 'depends', 'documents'})

    def test_same_link_cannot_exist_twice_but_other_types_can(self):
        kw = dict(organization=self.org, source_type='asset', source_id=1,
                  target_type='asset', target_id=2)
        Relationship.objects.create(relation_type='depends', **kw)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Relationship.objects.create(relation_type='depends', **kw)
        Relationship.objects.create(relation_type='parent', **kw)
        self.assertEqual(Relationship.objects.count(), 2)


class RelationshipMapTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        self.org = self.orgs[0]
        self.login(self.superuser, self.org)
        self.db = Asset.objects.create(organization=self.org, name='DB server')
        self.app = Asset.objects.create(organization=self.org, name='App server')
        self.sw = Asset.objects.create(organization=self.org, name='Core switch')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=self.app.pk,
                                    target_type='asset', target_id=self.db.pk, relation_type='depends')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=self.db.pk,
                                    target_type='asset', target_id=self.sw.pk, relation_type='depends')

    def test_map_for_one_asset_has_its_nodes_and_edges(self):
        r = self.client.get(reverse('assets:relationship_map'), {'type': 'asset', 'id': self.db.pk})
        self.assertEqual(r.status_code, 200)
        nodes = r.context['nodes']
        self.assertEqual({n['label'] for n in nodes}, {'DB server', 'App server', 'Core switch'})
        self.assertEqual(len(nodes), 3)
        self.assertEqual(len(r.context['edges']), 2)
        self.assertEqual({e['type'] for e in r.context['edges']}, {'depends'})
        for name in ('DB server', 'App server', 'Core switch'):
            self.assertContains(r, name)

    def test_map_never_includes_another_customers_links(self):
        other = self.orgs[1]
        x = Asset.objects.create(organization=other, name='Foreign box')
        y = Asset.objects.create(organization=other, name='Foreign peer')
        Relationship.objects.create(organization=other, source_type='asset', source_id=x.pk,
                                    target_type='asset', target_id=y.pk)
        r = self.client.get(reverse('assets:relationship_map'), {'type': 'asset', 'id': x.pk})
        self.assertEqual(len(r.context['edges']), 0)
        self.assertNotContains(r, 'Foreign peer')

    def test_unknown_object_type_is_rejected(self):
        r = self.client.get(reverse('assets:relationship_map'), {'type': 'user', 'id': 1})
        self.assertRedirects(r, reverse('assets:relationship_map'))
