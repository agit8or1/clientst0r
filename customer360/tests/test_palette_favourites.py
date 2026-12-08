"""Customer 360 record pages in Favorites and Recent (116.27, core.palette +
customer360.palette_records)."""
from django.urls import resolve, reverse

from core import palette
from core.models import PageFavorite, RecentPage
from core.tests.test_command_palette import PaletteBase
from customer360.palette_records import READERS


class Customer360FavouritesTests(PaletteBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from locations.models import Location
        cls.hq = Location.objects.create(organization=cls.a, name='Alpha HQ')
        cls.sheet = reverse('customer360:site_sheet', args=[cls.a.pk, cls.hq.pk])

    def home(self, client, **params):
        return client.get(reverse('core:palette_home'), params).json()

    def test_every_reader_is_a_record_view(self):
        for name in READERS:
            self.assertIn(name, palette.RECORD_VIEWS)
            path = reverse(name, args=[1, 1])
            self.assertEqual(resolve(path).view_name, name)

    def test_star_site_sheet(self):
        c = self.c(self.su)
        r = c.post(reverse('core:palette_favorite'), {'path': self.sheet})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['current']['favorited'])
        favs = self.home(c, parts='favorites')['favorites']
        item = next(f for f in favs if f['href'] == self.sheet)
        self.assertEqual(item['label'], 'Site sheet: Alpha HQ')
        self.assertEqual(item['detail'], 'Palette Alpha')

    def test_site_sheet_of_another_customer_path_is_refused(self):
        # Location of Alpha addressed through Bravo: the page 404s, so no star.
        c = self.c(self.su)
        wrong = reverse('customer360:site_sheet', args=[self.b.pk, self.hq.pk])
        r = c.post(reverse('core:palette_favorite'), {'path': wrong})
        self.assertIn(r.status_code, (400, 404))
        self.assertFalse(PageFavorite.objects.filter(user=self.su, path=wrong).exists())

    def test_customer_user_cannot_star_or_list(self):
        c = self.c(self.cust_a, self.a)
        r = c.post(reverse('core:palette_favorite'), {'path': self.sheet})
        self.assertIn(r.status_code, (400, 404))
        PageFavorite.objects.create(user=self.cust_a, path=self.sheet)
        self.assertNotIn(self.sheet, [f['href'] for f in self.home(c, parts='favorites')['favorites']])

    def test_visit_is_recent_and_deleted_location_drops_out(self):
        c = self.c(self.su)
        self.assertEqual(c.get(self.sheet).status_code, 200)
        self.assertTrue(RecentPage.objects.filter(user=self.su, path=self.sheet).exists())
        PageFavorite.objects.create(user=self.su, path=self.sheet)
        got = self.home(c, parts='favorites,recent')
        self.assertIn(self.sheet, [f['href'] for f in got['recent']])
        self.hq.delete()
        got = self.home(c, parts='favorites,recent')
        self.assertNotIn(self.sheet, [f['href'] for f in got['favorites'] + got['recent']])
