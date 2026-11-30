"""73.6 — acquisition cost and replacement history."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role
from assets.forms import AssetForm
from assets.models import Asset
from assets.tests import TEST_MIDDLEWARE, _login_in_org
from core.models import Organization


def _data(**extra):
    d = {'name': 'NEW-FW', 'asset_type': 'firewall', 'lifespan_reminder_months': 6,
         'image_source': Asset.IMAGE_NONE, 'artwork_face': 'front'}
    d.update(extra)
    return d


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AcquisitionAndReplacementTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name='Acq Org', slug='acq-org')
        self.other = Organization.objects.create(name='Other Org', slug='other-org')
        self.user = User.objects.create_user('acq-owner', password='pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.old = Asset.objects.create(organization=self.org, name='OLD-FW', asset_type='firewall')
        self.new = Asset.objects.create(organization=self.org, name='NEW-FW', asset_type='firewall')
        self.foreign = Asset.objects.create(organization=self.other, name='THEIR-FW', asset_type='firewall')

    def test_cost_and_replacement_saved(self):
        form = AssetForm(_data(name='OLD-FW', purchase_cost='1299.50', purchased_from='Distributor A',
                               purchase_reference='PO-1001', replaced_by=self.new.pk,
                               replaced_on='2026-11-01'),
                         instance=self.old, organization=self.org)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.old.refresh_from_db()
        self.assertEqual(self.old.purchase_cost, Decimal('1299.50'))
        self.assertEqual(self.old.replaced_by, self.new)
        self.assertEqual(list(self.new.replaces.all()), [self.old])

    def test_other_customers_asset_refused(self):
        form = AssetForm(_data(name='OLD-FW', replaced_by=self.foreign.pk),
                         instance=self.old, organization=self.org)
        self.assertFalse(form.is_valid())
        self.assertIn('replaced_by', form.errors)

    def test_self_and_loop_refused(self):
        form = AssetForm(_data(name='OLD-FW', replaced_by=self.old.pk), instance=self.old, organization=self.org)
        self.assertFalse(form.is_valid())
        self.old.replaced_by = self.new
        self.old.save()
        form = AssetForm(_data(replaced_by=self.old.pk), instance=self.new, organization=self.org)
        self.assertFalse(form.is_valid())
        self.assertIn('already listed as replacing', str(form.errors['replaced_by']))

    def test_negative_cost_and_date_without_asset_refused(self):
        form = AssetForm(_data(name='OLD-FW', purchase_cost='-5', replaced_on='2026-11-01'),
                         instance=self.old, organization=self.org)
        self.assertFalse(form.is_valid())
        self.assertIn('purchase_cost', form.errors)
        self.assertIn('replaced_on', form.errors)

    def test_detail_shows_both_directions(self):
        self.old.replaced_by = self.new
        self.old.replaced_on = '2026-11-01'
        self.old.purchase_cost = Decimal('800')
        self.old.save()
        c = Client()
        _login_in_org(c, self.user, self.org)
        r = c.get(f'/assets/{self.old.pk}/')
        self.assertContains(r, 'Replaced By')
        self.assertContains(r, f'href="/assets/{self.new.pk}/"')
        self.assertContains(r, '800.00')
        r = c.get(f'/assets/{self.new.pk}/')
        self.assertContains(r, 'Replaces')
        self.assertContains(r, f'href="/assets/{self.old.pk}/"')
