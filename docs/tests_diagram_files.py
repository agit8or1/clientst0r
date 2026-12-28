"""Diagram pictures: replaced files go, used ones stay (roadmap 51.164)."""
import base64
import io
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Organization
from core.tests._r681_fixture import TEST_MIDDLEWARE
from docs.models import Diagram


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DiagramFileTests(TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        s = override_settings(MEDIA_ROOT=self.root)
        s.enable()
        self.addCleanup(s.disable)
        self.org = Organization.objects.create(name='Pic Co', slug='pic-co')
        self.d = Diagram.objects.create(organization=self.org, title='Net', slug='net', diagram_type='network')

    def _files(self):
        return sorted(str(p.relative_to(self.root)) for p in Path(self.root).rglob('*') if p.is_file())

    def _run(self, *args, name='generate_diagram_previews'):
        out = io.StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command(name, *args, stdout=out)
        self.d.refresh_from_db()
        return out.getvalue()

    def _age(self):
        for f in self._files():
            os.utime(Path(self.root) / f, (time.time() - 90000,) * 2)

    def test_forced_previews_leave_one_set_of_files(self):
        for _ in range(3):
            self._run('--force')
        self.assertEqual(self._files(), sorted([self.d.png_export.name, self.d.thumbnail.name]))

    def test_update_keeps_a_drawn_picture_and_adds_no_files(self):
        from core.management.commands.post_update_steps import DB_STEPS
        self.d.png_export.save('mine.png', ContentFile(b'drawn by a person'))
        args = next(a for name, a, _, _ in DB_STEPS if name == 'generate_diagram_previews')
        self._run(*args)
        self.assertEqual(self.d.png_export.read(), b'drawn by a person')
        self.assertEqual(self._files(), [self.d.png_export.name])

    def test_file_shared_with_another_diagram_stays(self):
        self._run('--force')
        shared = self.d.png_export.name
        Diagram.objects.create(organization=self.org, title='Copy', slug='copy', diagram_type='network',
                               png_export=shared, thumbnail=self.d.thumbnail.name)
        from docs.diagram_files import names, remove_replaced
        before = names(self.d)
        self.d.png_export.save('new.png', ContentFile(b'n'), save=True)
        with self.captureOnCommitCallbacks(execute=True):
            remove_replaced(self.d, before)
        self.assertIn(shared, self._files())

    def test_saving_in_the_editor_replaces_the_picture(self):
        su = User.objects.create_superuser('pic_su', 'su@pic.test', 'pw-pic-1')
        self.client.force_login(su)
        s = self.client.session
        s['current_organization_id'] = self.org.pk
        s.save()
        for n in range(3):
            body = {'diagram_xml': f'<x n="{n}"/>',
                    'png_export': 'data:image/png;base64,' + base64.b64encode(b'png%d' % n).decode()}
            with self.captureOnCommitCallbacks(execute=True):
                r = self.client.post(reverse('docs:diagram_save', args=[self.d.pk]), json.dumps(body),
                                     content_type='application/json')
            self.assertEqual(r.status_code, 200, r.content)
        self.d.refresh_from_db()
        self.assertEqual(self._files(), [self.d.png_export.name])
        self.assertEqual(self.d.png_export.read(), b'png2')

    def test_cleanup_lists_first_and_keeps_used_and_recent_files(self):
        self._run('--force')
        used = self._files()
        (Path(self.root) / 'diagrams/png/old.png').write_bytes(b'x' * 10)
        self._age()
        (Path(self.root) / 'diagrams/png/fresh.png').write_bytes(b'y')
        self.assertIn('Unused: 1 ', self._run(name='clean_diagram_files'))
        self.assertIn('diagrams/png/old.png', self._files())
        self.assertIn('Deleted: 1 ', self._run('--apply', name='clean_diagram_files'))
        self.assertEqual(self._files(), sorted([*used, 'diagrams/png/fresh.png']))
