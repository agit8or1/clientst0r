"""116.13: equipment and site photos uploaded from the site sheet."""
import io
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from audit.models import AuditLog
from customer360 import site_photos
from customer360.tests.test_sites import SitesBase
from files.models import Attachment

MEDIA = tempfile.mkdtemp(prefix='c360-sitephotos-')


def _jpeg(name='closet.jpg', with_gps=True):
    img = Image.new('RGB', (64, 48), (200, 30, 30))
    out = io.BytesIO()
    kwargs = {}
    if with_gps:
        exif = Image.Exif()
        exif[0x010F] = 'PhoneMaker'              # Make
        exif[0x8825] = {1: 'N', 2: (40.0, 26.0, 46.0)}  # GPS IFD
        kwargs['exif'] = exif
    img.save(out, format='JPEG', **kwargs)
    return SimpleUploadedFile(name, out.getvalue(), content_type='image/jpeg')


@override_settings(MEDIA_ROOT=MEDIA)
class SitePhotoTests(SitesBase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def upload_url(self, org=None, loc=None):
        return self.url('site_photo_upload', (org or self.org).pk, (loc or self.location).pk)

    def test_upload_reencodes_and_lists_on_sheet(self):
        self.login(self.tech)
        raw = _jpeg()
        self.assertIn(b'PhoneMaker', raw.read())
        raw.seek(0)
        r = self.client.post(self.upload_url(), {'photo': raw, 'caption': 'IDF-1 rack front'})
        self.assertEqual(r.status_code, 302)
        att = Attachment.objects.get(entity_type='location', entity_id=self.location.pk)
        self.assertEqual(att.organization, self.org)
        self.assertEqual(att.description, 'IDF-1 rack front')
        self.assertEqual(att.uploaded_by, self.tech)
        with att.file.open('rb') as fh:
            stored = fh.read()
        self.assertNotIn(b'PhoneMaker', stored)
        self.assertEqual(Image.open(io.BytesIO(stored)).getexif().get(0x8825), None)
        self.assertTrue(AuditLog.objects.filter(object_type='c360_site_photo', action='create',
                                                organization=self.org).exists())
        sheet = self.client.get(self.url('site_sheet', self.org.pk, self.location.pk))
        self.assertContains(sheet, 'IDF-1 rack front')
        self.assertContains(sheet, att.file.url)
        self.assertContains(sheet, 'id="sheet-photo-form"')
        # Served through the access-checked media view.
        self.assertEqual(self.client.get(att.file.url).status_code, 200)
        # Not on the other location's sheet.
        other = self.client.get(self.url('site_sheet', self.org.pk, self.branch.pk))
        self.assertNotContains(other, att.file.url)

    def test_non_image_is_refused(self):
        self.login(self.tech)
        fake = SimpleUploadedFile('notes.jpg', b'#!/bin/sh\necho hi\n', content_type='image/jpeg')
        self.client.post(self.upload_url(), {'photo': fake})
        self.assertFalse(Attachment.objects.filter(entity_type='location').exists())

    def test_limit_per_location(self):
        self.login(self.tech)
        old = site_photos.MAX_PER_LOCATION
        site_photos.MAX_PER_LOCATION = 1
        try:
            self.client.post(self.upload_url(), {'photo': _jpeg('a.jpg')})
            self.client.post(self.upload_url(), {'photo': _jpeg('b.jpg')})
        finally:
            site_photos.MAX_PER_LOCATION = old
        self.assertEqual(Attachment.objects.filter(entity_type='location').count(), 1)

    def test_reader_customer_and_outsider_cannot_upload_or_read(self):
        self.login(self.tech)
        self.client.post(self.upload_url(), {'photo': _jpeg()})
        att = Attachment.objects.get(entity_type='location')
        delete = self.url('site_photo_delete', self.org.pk, self.location.pk, att.pk)

        self.login(self.reader)
        sheet = self.client.get(self.url('site_sheet', self.org.pk, self.location.pk))
        self.assertNotContains(sheet, 'id="sheet-photo-form"')
        self.assertNotContains(sheet, delete)
        self.assertEqual(self.client.post(self.upload_url(), {'photo': _jpeg()}).status_code, 404)
        self.assertEqual(self.client.post(delete).status_code, 404)

        for user in (self.customer, self.outsider):
            self.login(user)
            self.assertEqual(self.client.post(self.upload_url(), {'photo': _jpeg()}).status_code, 404)
            self.assertEqual(self.client.post(delete).status_code, 404)
            self.assertEqual(self.client.get(att.file.url).status_code, 404, user.username)
        # The other customer's location under this customer's URL.
        self.login(self.tech)
        self.assertEqual(self.client.post(self.upload_url(loc=self.other_location),
                                          {'photo': _jpeg()}).status_code, 404)
        self.assertEqual(Attachment.objects.filter(entity_type='location').count(), 1)

    def test_delete_is_audited_and_scoped_to_location(self):
        self.login(self.tech)
        self.client.post(self.upload_url(), {'photo': _jpeg()})
        att = Attachment.objects.get(entity_type='location')
        wrong = self.url('site_photo_delete', self.org.pk, self.branch.pk, att.pk)
        self.assertEqual(self.client.post(wrong).status_code, 404)
        r = self.client.post(self.url('site_photo_delete', self.org.pk, self.location.pk, att.pk))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Attachment.objects.filter(pk=att.pk).exists())
        self.assertTrue(AuditLog.objects.filter(object_type='c360_site_photo', action='delete').exists())
