"""Workers warm up (config.wsgi): the URL resolver's reverse tables before they take requests, and every template
compiled into the cached loader in a background thread, so the first visit to a page after an update's reload does
not pay for them."""
import importlib
import os
from unittest import mock

from django.template import engines
from django.test import SimpleTestCase, override_settings


def _wsgi():
    with mock.patch.dict(os.environ, {'CLIENTST0R_GC_FREEZE': '0'}):
        return importlib.import_module('config.wsgi')


def _cached_loader():
    engine = engines['django'].engine
    return next(lo for lo in engine.template_loaders if hasattr(lo, 'get_template_cache'))


class WorkerWarmupTests(SimpleTestCase):

    def test_templates_compiled_into_the_cached_loader(self):
        loader = _cached_loader()
        loader.reset()
        self.assertGreater(_wsgi().warm_templates(freeze=False), 500)
        cached = set(loader.get_template_cache)
        for name in ('base.html', 'core/_primary_nav.html', 'psa/ticket_detail.html', 'assets/asset_list.html'):
            self.assertIn(name, cached)
        self.assertGreater(len(cached), 500)

    def test_resolver_tables_built_for_namespaces(self):
        from django.urls import get_resolver
        _wsgi().warm_urls()
        root = get_resolver()
        self.assertTrue(root._populated)
        psa = root.namespace_dict['psa'][1]
        self.assertTrue(psa._populated)

    def test_template_list_covers_project_and_app_templates(self):
        names = _wsgi()._template_names(engines['django'].engine)
        self.assertIn('base.html', names)
        self.assertIn('admin/base.html', names)  # an app directory (django.contrib.admin)

    @override_settings(DEBUG=True)
    def test_debug_skips_templates(self):
        loader = _cached_loader()
        loader.reset()
        self.assertEqual(_wsgi().warm_templates(freeze=False), 0)
        self.assertEqual(loader.get_template_cache, {})

    def test_background_thread_fills_the_cache(self):
        loader = _cached_loader()
        loader.reset()
        wsgi = _wsgi()
        with mock.patch('gc.freeze') as freeze:  # keep the test process's collector as it is
            t = wsgi.start_template_warmup()
            t.join(120)
        freeze.assert_called_once()
        self.assertFalse(t.is_alive())
        self.assertTrue(t.daemon)
        self.assertIn('base.html', loader.get_template_cache)
