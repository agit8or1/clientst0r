"""Fixes found while writing the Customer 360 guide (v3.17.855)."""
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.models import SystemSetting
from customer360 import lifecycle
from customer360.domain_views import badge, expiry_windows


class ExpiryBadgeWindowTests(TestCase):
    """The expiry badge uses the same warning windows as the findings and e-mails."""

    def test_badge_uses_the_install_warning_window(self):
        s = SystemSetting.get_settings()
        s.domain_expiry_warning_days = 60
        s.ssl_expiry_warning_days = 14
        s.save()
        dom_days, cert_days = expiry_windows()
        self.assertEqual((dom_days, cert_days), (60, 14))
        in_40 = timezone.now() + timedelta(days=40, hours=1)
        self.assertEqual(badge(in_40, '', dom_days)['state'], 'soon')
        self.assertEqual(badge(in_40, '', cert_days)['state'], 'ok')

    def test_badge_without_a_window_keeps_the_fallback(self):
        in_40 = timezone.now() + timedelta(days=40, hours=1)
        self.assertEqual(badge(in_40)['state'], 'ok')
        self.assertEqual(badge(timezone.now() - timedelta(days=1))['state'], 'expired')
        self.assertEqual(badge(None)['state'], 'unknown')


class UnsupportedOsLabelTests(SimpleTestCase):

    def asset(self, name, version=''):
        return SimpleNamespace(os_name=name, os_version=version)

    def test_server_2012_r2_is_named_r2(self):
        hit = lifecycle.unsupported_os(self.asset('Windows Server 2012 R2 Standard'), today=date(2026, 1, 1))
        self.assertEqual(hit[0], 'Windows Server 2012 R2')
        hit = lifecycle.unsupported_os(self.asset('Windows Server', '2012R2'), today=date(2026, 1, 1))
        self.assertEqual(hit[0], 'Windows Server 2012 R2')

    def test_server_2012_stays_2012(self):
        hit = lifecycle.unsupported_os(self.asset('Windows Server 2012 Datacenter'), today=date(2026, 1, 1))
        self.assertEqual(hit[0], 'Windows Server 2012')


class TemplateFixTests(SimpleTestCase):

    def test_security_gap_count_is_pluralised(self):
        src = (Path(settings.BASE_DIR) / 'templates/customer360/_section_security.html').read_text()
        self.assertIn('gap{{ ws.counts.gaps|pluralize }}', src)
        out = Template('{{ n }} gap{{ n|pluralize }}')
        self.assertEqual(out.render(Context({'n': 1})), '1 gap')
        self.assertEqual(out.render(Context({'n': 2})), '2 gaps')

    def test_acknowledge_button_is_not_red_on_red(self):
        src = (Path(settings.BASE_DIR) / 'templates/customer360/_policy_ticket_alert.html').read_text()
        self.assertIn('alert-danger', src)
        self.assertNotIn('btn-outline-danger', src)
        self.assertIn('btn btn-sm btn-light">Acknowledge', src)
