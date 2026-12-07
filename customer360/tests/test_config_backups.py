"""116.14: configuration backups in the site and customer infrastructure views."""
from datetime import timedelta

from django.utils import timezone

from core.models import SystemSetting
from customer360.tests.test_sites import SitesBase
from netconfig.models import ConfigBackup

BODY = 'hostname FW-1\nsnmp-server community Very-Secret-Community\n'


class ConfigBackupViewTests(SitesBase):

    def setUp(self):
        self.backup, _ = ConfigBackup.record_for_asset(self.fw, BODY, source='ssh')

    def site(self):
        return self.client.get(self.url('site_infrastructure', self.org.pk, self.location.pk))

    def test_site_lists_latest_backup_without_body(self):
        self.login(self.tech)
        r = self.site()
        self.assertContains(r, 'id="infra-config-backups"')
        self.assertContains(r, f'data-config-asset="{self.fw.pk}"')
        self.assertContains(r, 'Collected over SSH')
        self.assertNotContains(r, 'Very-Secret-Community')
        self.assertNotContains(r, 'data-config-stale')
        # DC-1 is at the site but is a server without backups: not listed.
        self.assertNotContains(r, f'data-config-asset="{self.srv.pk}"')

    def test_stale_and_missing(self):
        ConfigBackup.objects.filter(pk=self.backup.pk).update(last_seen_at=timezone.now() - timedelta(days=30))
        from assets.models import Asset, Relationship
        sw = Asset.objects.create(organization=self.org, name='SW-1', asset_type='switch')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=sw.pk,
                                    target_type='location', target_id=self.location.pk)
        self.login(self.tech)
        r = self.site()
        self.assertContains(r, 'data-config-stale')
        self.assertContains(r, f'data-config-asset="{sw.pk}"')
        self.assertContains(r, 'data-config-missing')

    def test_customer_view_and_other_site(self):
        self.login(self.tech)
        r = self.client.get(self.url('infrastructure', self.org.pk))
        self.assertContains(r, f'data-config-asset="{self.fw.pk}"')
        r = self.client.get(self.url('site_infrastructure', self.org.pk, self.branch.pk))
        self.assertNotContains(r, f'data-config-asset="{self.fw.pk}"')

    def test_module_off_hides_section(self):
        s = SystemSetting.get_settings()
        s.netconfig_enabled = False
        s.save()
        self.login(self.tech)
        self.assertNotContains(self.site(), 'id="infra-config-backups"')
        self.assertNotContains(self.client.get(self.url('infrastructure', self.org.pk)), 'id="infra-config-backups"')
