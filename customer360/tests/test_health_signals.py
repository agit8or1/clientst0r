"""116.21 health and risk signals from the Customer 360 profile, and 116.22
documentation completeness requirements (readiness kinds)."""
from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, RoleTemplate, UserType
from assets.models import Asset, Relationship, Service, Vendor
from core.models import Organization
from customer360 import health_signals as hs, lifecycle, policies, verification
from customer360.completeness import STALE, VERIFIED, profile_areas, record_states
from customer360.models import (BackupPlan, BusinessApplication, CloudService, CustomerDomain,
                                CustomerVendorAccount, DisasterRecoveryPlan, DomainFinding, RecordVerification,
                                RecoveryObjective, SecurityAssessment, SecurityControl, SecurityException,
                                SupportPolicy)
from docs.models import Document
from health_score import registry, scoring
from health_score.models import HealthScoreConfig
from locations.models import WAN, Location
from monitoring.models import Expiration, WebsiteMonitor
from psa.tests._base import TEST_MIDDLEWARE
from readiness import scoring as rscoring
from readiness.forms import RequirementForm
from readiness.models import DocumentationStandard, StandardException, StandardRequirement as R
from readiness.params import support_policy_field_choices, validate_params
from readiness.permissions import LinkPerms

NOW = timezone.now()
TODAY = timezone.localdate(NOW)
SC = SecurityControl


def _switches(*off):
    """Patch core.feature_gates.feature_on: the named module switches are off."""
    return mock.patch('core.feature_gates.feature_on', side_effect=lambda field: field not in off)


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360hs')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360hs')
        cls.user = User.objects.create_user('c360hs-su', 'su@x.test', 'pw', is_superuser=True, is_staff=True)
        cls.vendor = Vendor.objects.create(name='Fibrelink HS', slug='fibrelink-hs', category='isp')

    def ctx(self, org=None, now=NOW):
        return registry.Context(client=org or self.org, now=now, config=HealthScoreConfig(),
                                today=timezone.localdate(now))

    def refs(self, out):
        return [r['label'] for r in out['refs']]

    def domain(self, name='acme-hs.com', org=None, **kw):
        return CustomerDomain.objects.create(organization=org or self.org, name=name, **kw)


# ============================================================ 116.21 health signals

class DomainExpiryTests(_Base):
    def test_absent_is_unknown(self):
        self.assertEqual(hs.domain_expiry(self.ctx())['status'], 'unknown')

    def test_dated_domains_scored_undated_listed_never_healthy(self):
        self.domain('soon-hs.com', expires_on=TODAY + timedelta(days=10))
        self.domain('later-hs.com', expires_on=TODAY + timedelta(days=200))
        self.domain('nodate-hs.com')
        self.domain('corp.local', internal_name=True)          # internal names are not public domains
        out = hs.domain_expiry(self.ctx())
        self.assertEqual(out['value'], 70.0)                   # (40 + 100) / 2; the undated one is not scored
        self.assertEqual(out['status'], 'warn')
        labels = ' | '.join(self.refs(out))
        self.assertIn('soon-hs.com: expires in', labels)
        self.assertIn('nodate-hs.com: expiry date unknown', labels)
        self.assertNotIn('corp.local', labels)
        self.assertIn('not counted', out['explanation'])

    def test_only_undated_is_unknown_with_evidence(self):
        self.domain('nodate-hs.com')
        out = hs.domain_expiry(self.ctx())
        self.assertEqual((out['status'], out['value']), ('unknown', None))
        self.assertTrue(out['refs'])

    def test_expired_is_critical(self):
        self.domain('gone-hs.com', expires_on=TODAY - timedelta(days=2))
        out = hs.domain_expiry(self.ctx())
        self.assertEqual((out['value'], out['status']), (0.0, 'critical'))

    def test_monitoring_off_skips_linked_expiry_rows(self):
        exp = Expiration.objects.create(organization=self.org, name='acme-hs.com', expiration_type='domain',
                                        expires_at=NOW - timedelta(days=1))
        self.domain(domain_expiration=exp)
        self.assertEqual(hs.domain_expiry(self.ctx())['value'], 0.0)
        with _switches('monitoring_enabled'):
            self.assertEqual(hs.domain_expiry(self.ctx())['status'], 'unknown')


class CertificateExpiryTests(_Base):
    def test_absent_is_unknown(self):
        self.assertEqual(hs.certificate_expiry(self.ctx())['status'], 'unknown')

    def test_monitor_and_expiry_rows_scored_with_evidence(self):
        WebsiteMonitor.objects.create(organization=self.org, name='Shop', url='https://shop-hs.com',
                                      ssl_enabled=True, ssl_expires_at=NOW - timedelta(days=1))
        Expiration.objects.create(organization=self.org, name='VPN cert', expiration_type='ssl_cert',
                                  expires_at=NOW + timedelta(days=300))
        out = hs.certificate_expiry(self.ctx())
        self.assertEqual(out['value'], 50.0)
        self.assertIn('Shop: certificate expired', ' '.join(self.refs(out)))

    def test_monitoring_off_contributes_nothing(self):
        WebsiteMonitor.objects.create(organization=self.org, name='Shop', url='https://shop-hs.com',
                                      ssl_enabled=True, ssl_expires_at=NOW - timedelta(days=1))
        with _switches('monitoring_enabled'):
            out = hs.certificate_expiry(self.ctx())
        self.assertEqual((out['status'], out['value']), ('unknown', None))


class UnsupportedHardwareTests(_Base):
    def test_absent_is_unknown(self):
        self.assertEqual(hs.unsupported_hardware(self.ctx())['status'], 'unknown')
        Asset.objects.create(organization=self.org, name='No dates', asset_type='server')
        out = hs.unsupported_hardware(self.ctx())
        self.assertEqual(out['status'], 'unknown')
        self.assertIn('None of 1 asset', out['explanation'])

    def test_out_of_support_and_eol_scored(self):
        Asset.objects.create(organization=self.org, name='Old FW', asset_type='firewall',
                             vendor_end_of_support=TODAY - timedelta(days=10))
        Asset.objects.create(organization=self.org, name='EOL switch', asset_type='switch',
                             vendor_end_of_life=TODAY - timedelta(days=10))
        Asset.objects.create(organization=self.org, name='New srv', asset_type='server',
                             vendor_end_of_life=TODAY + timedelta(days=500))
        Asset.objects.create(organization=self.org, name='Undated', asset_type='server')
        out = hs.unsupported_hardware(self.ctx())
        self.assertEqual(out['value'], 50.0)                   # (0 + 50 + 100) / 3
        self.assertEqual(self.refs(out)[0][:6], 'Old FW')      # worst first
        self.assertIn('1 asset(s) have no lifecycle date', out['explanation'])

    def test_scan_limit_does_not_count_dated_assets_as_undated(self):
        # Past the scan limit the list is truncated; the undated remainder is
        # counted in the database, not as total minus the scanned list.
        for i in range(3):
            Asset.objects.create(organization=self.org, name=f'Dated {i}', asset_type='server',
                                 vendor_end_of_life=TODAY + timedelta(days=500))
        Asset.objects.create(organization=self.org, name='Undated', asset_type='server')
        with mock.patch.object(hs, 'ASSET_SCAN_LIMIT', 2):
            out = hs.unsupported_hardware(self.ctx())
        self.assertEqual(out['value'], 100.0)
        self.assertIn('All 2 asset(s) with lifecycle dates are supported.', out['explanation'])
        self.assertIn(' 1 asset(s) have no lifecycle date', out['explanation'])
        self.assertNotIn('2 asset(s) have no lifecycle date', out['explanation'])
        self.assertIn('Only the first 2 assets with lifecycle dates are checked', out['explanation'])

    def test_no_truncation_note_under_the_limit(self):
        Asset.objects.create(organization=self.org, name='Dated', asset_type='server',
                             vendor_end_of_life=TODAY + timedelta(days=500))
        out = hs.unsupported_hardware(self.ctx())
        self.assertEqual(out['explanation'], 'All 1 asset(s) with lifecycle dates are supported.')


class UnsupportedOsSignalTests(_Base):
    def os_asset(self, name, os_name='', os_version='', org=None, **kw):
        return Asset.objects.create(organization=org or self.org, name=name, asset_type='workstation',
                                    os_name=os_name, os_version=os_version, **kw)

    def test_registered_in_the_technical_dimension(self):
        self.assertIn('unsupported_os', [s.key for s in registry.signals_for('technical')])

    def test_release_lookup_reuses_the_lifecycle_table(self):
        self.assertEqual(lifecycle.os_release(Asset(os_name='Windows 10 Pro')), ('Windows 10', date(2025, 10, 14)))
        self.assertIsNone(lifecycle.os_release(Asset(os_name='Windows 11 Pro')))
        self.assertIsNone(lifecycle.os_release(Asset()))

    def test_kernel_version_is_not_windows_10(self):
        # Servers and Windows 11 report the NT kernel version "10.0.x".
        self.assertIsNone(lifecycle.os_release(Asset(os_name='Windows', os_version='10.0.17763')))
        self.assertIsNone(lifecycle.os_release(Asset(os_name='Microsoft Windows 10.0.26100')))
        self.assertEqual(lifecycle.os_release(Asset(os_name='Windows 10 Pro', os_version='10.0.19045'))[0],
                         'Windows 10')
        self.assertEqual(lifecycle.os_release(Asset(os_name='Windows Server 2019', os_version='10.0.17763'))[0],
                         'Windows Server 2019')
        self.assertEqual(lifecycle.os_release(Asset(os_name='Windows Server 2025 Standard')),
                         ('Windows Server 2025', date(2034, 10, 10)))

    def test_windows_11_by_feature_version_and_edition(self):
        def rel(name, version=''):
            return lifecycle.os_release(Asset(os_name=name, os_version=version))
        self.assertEqual(rel('Microsoft Windows 11 Pro', '10.0.22631.4317'),
                         ('Windows 11 23H2 (Pro)', date(2025, 11, 11)))
        self.assertEqual(rel('Windows 11 Enterprise', '23H2'), ('Windows 11 23H2 (Enterprise)', date(2026, 11, 10)))
        self.assertEqual(rel('Windows 11 Education', '10.0.22621'), ('Windows 11 22H2 (Education)', date(2025, 10, 14)))
        self.assertEqual(rel('Windows 11 Pro Education', '10.0.26100'),
                         ('Windows 11 24H2 (Pro Education)', date(2026, 10, 13)))
        self.assertEqual(rel('Windows 11 Pro for Workstations', '22000'),
                         ('Windows 11 21H2 (Pro for Workstations)', date(2023, 10, 10)))
        self.assertEqual(rel('Windows 11 IoT Enterprise', '24H2'), ('Windows 11 24H2 (Enterprise)', date(2027, 10, 12)))
        self.assertEqual(rel('Windows 11 Home', '10.0.26200'), ('Windows 11 25H2 (Home)', date(2027, 10, 12)))
        # No edition, unknown build, or LTSC (own lifecycle): unknown, never healthy.
        self.assertIsNone(rel('Windows 11', '23H2'))
        self.assertIsNone(rel('Windows 11 Pro'))
        self.assertIsNone(rel('Windows 11 Pro', '10.0.28000'))
        self.assertIsNone(rel('Windows 11 Enterprise LTSC 2024', '10.0.26100'))
        # Windows 10 still matches only "Windows 10", not the kernel version.
        self.assertEqual(rel('Windows 10 Pro', '10.0.19045')[0], 'Windows 10')

    def test_windows_11_past_servicing_scores(self):
        self.os_asset('Old', 'Windows 11 Pro', '10.0.22621')            # 22H2 Pro ended 2024-10-08
        self.os_asset('Current', 'Windows 11 Enterprise', '10.0.26100')
        out = hs.unsupported_os(self.ctx(now=datetime(2026, 12, 8, 12, tzinfo=dt_timezone.utc)))
        self.assertEqual(out['value'], 50.0)                            # one of two past its date
        self.assertEqual(self.refs(out)[0], 'Old: Windows 11 22H2 (Pro), publisher support ended 2024-10-08')

    def test_nothing_to_score_is_unknown(self):
        self.assertIn('No assets', hs.unsupported_os(self.ctx())['explanation'])
        self.os_asset('Bare')
        out = hs.unsupported_os(self.ctx())
        self.assertEqual((out['status'], out['value']), ('unknown', None))
        self.assertIn('None of 1 asset(s) records an operating system', out['explanation'])

    def test_unrecognised_releases_are_listed_never_healthy(self):
        self.os_asset('Laptop', 'Windows 11 Pro')
        self.os_asset('Box', '', '23H2')
        out = hs.unsupported_os(self.ctx())
        self.assertEqual((out['status'], out['value']), ('unknown', None))
        self.assertEqual(self.refs(out), ['Box: "23H2" has no known end-of-support date',
                                          'Laptop: "Windows 11 Pro" has no known end-of-support date'])

    def test_past_end_of_support_scored_with_evidence(self):
        self.os_asset('DC01', 'Windows Server 2012 R2 Standard')
        self.os_asset('Front desk', 'Windows', '7 Professional')
        self.os_asset('Web', 'FreeBSD', '14.1')                         # not in the table
        self.os_asset('Printer')                                        # no OS text
        new = self.os_asset('New PC', 'Windows 11')
        self.os_asset('Old XP', 'Windows XP', replaced_by=new)          # replaced: left out
        out = hs.unsupported_os(self.ctx())
        self.assertEqual((out['value'], out['status']), (0.0, 'critical'))
        self.assertEqual(self.refs(out), [
            'Front desk: Windows 7, publisher support ended 2020-01-14',          # longest out of support first
            'DC01: Windows Server 2012 R2, publisher support ended 2023-10-10',
            'New PC: "Windows 11" has no known end-of-support date',
            'Web: "FreeBSD 14.1" has no known end-of-support date',
        ])
        self.assertEqual(out['refs'][0]['model'], 'assets.asset')
        self.assertTrue(out['refs'][0]['url'])
        self.assertIn('2 of 2 asset(s) with a known OS release', out['explanation'])
        self.assertIn('2 asset(s) run a release with no known end-of-support date', out['explanation'])
        self.assertIn('1 asset(s) have no operating system recorded', out['explanation'])

    def test_release_still_supported_scores_healthy(self):
        # Before Windows 10's end of support it is a known, supported release.
        then = datetime(2025, 1, 1, 12, tzinfo=dt_timezone.utc)
        self.os_asset('W10', 'Windows 10 Pro')
        out = hs.unsupported_os(self.ctx(now=then))
        self.assertEqual((out['value'], out['status']), (100.0, 'ok'))
        self.assertIn('All 1 asset(s) with a known OS release are supported', out['explanation'])
        self.os_asset('W7', 'Windows 7')
        self.assertEqual(hs.unsupported_os(self.ctx(now=then))['value'], 50.0)
        self.assertEqual(hs.unsupported_os(self.ctx())['value'], 0.0)      # today both are past

    def test_current_releases_with_a_fixed_date_score_healthy(self):
        then = datetime(2026, 1, 1, 12, tzinfo=dt_timezone.utc)
        for name, os_name, version in (('S16', 'Windows Server 2016 Standard', ''),
                                       ('S19', 'Microsoft Windows Server 2019 Datacenter', '10.0.17763'),
                                       ('S22', 'Windows Server 2022', '10.0.20348'),
                                       ('U22', 'Ubuntu', '22.04.4 LTS'), ('U24', 'Ubuntu 24.04 LTS', ''),
                                       ('D12', 'Debian GNU/Linux', '12 (bookworm)')):
            self.os_asset(name, os_name, version)
        out = hs.unsupported_os(self.ctx(now=then))
        self.assertEqual((out['value'], out['status']), (100.0, 'ok'))
        self.assertEqual(out['refs'], [])
        self.assertIn('All 6 asset(s) with a known OS release are supported', out['explanation'])

    def test_release_within_the_warning_band_scores_half(self):
        # Windows Server 2016 support ends 2027-01-12: 30 days before is the warning band.
        then = datetime(2026, 12, 13, 12, tzinfo=dt_timezone.utc)
        self.os_asset('S16', 'Windows Server 2016')
        self.os_asset('S22', 'Windows Server 2022')
        out = hs.unsupported_os(self.ctx(now=then))
        self.assertEqual(out['value'], 75.0)                            # (50 + 100) / 2
        self.assertEqual(self.refs(out), ['S16: Windows Server 2016, publisher support ends 2027-01-12 (in 30 day(s))'])
        self.assertIn('0 of 2 asset(s) with a known OS release run one past its end of support.', out['explanation'])
        self.assertIn('1 run a release whose support ends within 180 days', out['explanation'])
        # Outside the band: healthy; after the date: unsupported.
        self.assertEqual(hs.unsupported_os(self.ctx(now=then - timedelta(days=200)))['value'], 100.0)
        self.assertEqual(hs.unsupported_os(self.ctx(now=then + timedelta(days=60)))['value'], 50.0)

    def test_isolation_between_customers(self):
        self.os_asset('Globex XP', 'Windows XP', org=self.other)
        self.assertEqual(hs.unsupported_os(self.ctx())['status'], 'unknown')
        self.os_asset('Acme W11', 'Windows 11')
        self.assertNotIn('Globex', repr(hs.unsupported_os(self.ctx())))
        self.assertEqual(self.refs(hs.unsupported_os(self.ctx(self.other)))[0][:9], 'Globex XP')

    def test_query_count_flat(self):
        self.os_asset('a0', 'Windows 7')
        hs.unsupported_os(self.ctx())
        with CaptureQueriesContext(connection) as few:
            hs.unsupported_os(self.ctx())
        for i in range(6):
            self.os_asset(f'b{i}', 'Windows 8.1' if i % 2 else 'Windows 11')
            self.os_asset(f'c{i}')
        with CaptureQueriesContext(connection) as many:
            out = hs.unsupported_os(self.ctx())
        self.assertEqual(len(few), len(many))
        self.assertEqual(len(many), 2)
        self.assertEqual(len(out['refs']), 7)


class DnsFindingTests(_Base):
    def test_no_domain_or_no_checks_is_unknown(self):
        self.assertEqual(hs.dns_findings(self.ctx())['status'], 'unknown')
        self.domain()
        self.assertEqual(hs.dns_findings(self.ctx())['status'], 'unknown')

    def test_stale_checks_are_stale(self):
        self.domain(discovery_enabled=True, last_discovery_ok_at=NOW - timedelta(days=5))
        self.assertEqual(hs.dns_findings(self.ctx())['status'], 'stale')

    def test_open_findings_penalised_expiry_excluded(self):
        d = self.domain(discovery_enabled=True, last_discovery_ok_at=NOW - timedelta(hours=1))
        self.assertEqual(hs.dns_findings(self.ctx())['value'], 100.0)
        DomainFinding.objects.create(organization=self.org, domain=d, code='dmarc_missing', severity='warning',
                                     message='No DMARC record', key='dmarc_missing:')
        DomainFinding.objects.create(organization=self.org, domain=d, code='domain_expiry', severity='critical',
                                     message='Expired', key='domain_expiry:')
        DomainFinding.objects.create(organization=self.org, domain=d, code='spf_missing', severity='warning',
                                     message='Old', key='spf:', status='resolved')
        out = hs.dns_findings(self.ctx())
        self.assertEqual(out['value'], 90.0)
        self.assertEqual(self.refs(out), ['acme-hs.com: No DMARC record'])


class SecurityControlTests(_Base):
    def control(self, area, **kw):
        kw.setdefault('requirement', SC.REQ_REQUIRED)
        return SecurityControl.objects.create(organization=self.org, area=area, **kw)

    def test_nothing_required_is_unknown(self):
        self.assertEqual(hs.security_controls(self.ctx())['status'], 'unknown')
        self.control('mfa', requirement=SC.REQ_RECOMMENDED)
        self.assertEqual(hs.security_controls(self.ctx())['status'], 'unknown')

    def test_unverified_expired_and_excepted(self):
        self.control('mfa', verification_result=SC.VER_COMPLIANT, verified_at=NOW - timedelta(days=5))
        self.control('edr_av', configured_state=SC.CFG_CONFIGURED)                      # configured, not verified
        self.control('encryption', verification_result=SC.VER_COMPLIANT,
                     verified_at=NOW - timedelta(days=400))                             # verification expired
        self.control('dlp')
        SecurityException.objects.create(organization=self.org, area='dlp', title='No DLP', reason='Budget',
                                         approved_on=TODAY - timedelta(days=10),
                                         expires_on=TODAY + timedelta(days=100))
        self.control('removable_media')
        SecurityException.objects.create(organization=self.org, area='removable_media', title='USB', reason='x',
                                         approved_on=TODAY - timedelta(days=100),
                                         expires_on=TODAY - timedelta(days=1))
        out = hs.security_controls(self.ctx())
        self.assertEqual(out['value'], 40.0)                   # mfa + dlp (excepted) of 5
        labels = ' | '.join(self.refs(out))
        self.assertIn('EDR / antivirus', labels)
        self.assertIn('Verification expired', labels)
        self.assertIn('exception expired', labels)
        self.assertNotIn('Multi-factor', labels)
        self.assertIn('1 verification(s) have expired', out['explanation'])


class BackupCoverageTests(_Base):
    def test_absent_is_unknown(self):
        self.assertEqual(hs.backup_coverage(self.ctx())['status'], 'unknown')

    def test_gaps_listed(self):
        srv = Asset.objects.create(organization=self.org, name='SRV-1', asset_type='server')
        Asset.objects.create(organization=self.org, name='SRV-2', asset_type='server')
        plan = BackupPlan.objects.create(organization=self.org, name='Nightly')
        plan.protected_assets.add(srv)
        out = hs.backup_coverage(self.ctx())
        self.assertEqual(out['value'], 50.0)
        self.assertEqual(len(out['refs']), 1)
        self.assertTrue(out['refs'][0]['label'].startswith('SRV-2'))


class VendorRenewalTests(_Base):
    def test_absent_and_undated_are_unknown(self):
        self.assertEqual(hs.vendor_renewals(self.ctx())['status'], 'unknown')
        CustomerVendorAccount.objects.create(organization=self.org, vendor=self.vendor)
        out = hs.vendor_renewals(self.ctx())
        self.assertEqual(out['status'], 'unknown')
        self.assertIn('no contract end date', self.refs(out)[0])

    def test_renewals_scored(self):
        CustomerVendorAccount.objects.create(organization=self.org, vendor=self.vendor, account_number='A1',
                                             contract_end=TODAY + timedelta(days=5))
        CustomerVendorAccount.objects.create(organization=self.org, vendor=self.vendor, account_number='A2',
                                             contract_end=TODAY + timedelta(days=5), archived=True)
        CloudService.objects.create(organization=self.org, platform='m365', name='Tenant',
                                    renewal_date=TODAY + timedelta(days=400))
        out = hs.vendor_renewals(self.ctx())
        self.assertEqual(out['value'], 70.0)                   # (40 + 100) / 2, archived ignored
        self.assertIn('A1', self.refs(out)[0])

    def test_hosting_renewals_scored(self):
        from customer360.models import HostingService
        HostingService.objects.create(organization=self.org, name='Web hosting',
                                      renewal_date=TODAY - timedelta(days=3))
        HostingService.objects.create(organization=self.org, name='Old hosting', is_archived=True,
                                      renewal_date=TODAY - timedelta(days=3))
        out = hs.vendor_renewals(self.ctx())
        self.assertNotEqual(out['status'], 'unknown')
        self.assertEqual(len(out['refs']), 1)
        self.assertIn('Web hosting: hosting renewal', self.refs(out)[0])
        self.assertIn('/customers/360/hosting/', out['refs'][0]['url'])


class DocumentationDimensionTests(_Base):
    def test_profile_not_started_is_unknown(self):
        out = hs.profile_completeness(self.ctx())
        self.assertEqual(out['status'], 'unknown')
        self.assertTrue(out['refs'])

    def test_profile_completeness_counts_applicable_areas(self):
        self.domain()
        out = hs.profile_completeness(self.ctx())
        self.assertEqual(out['value'], 12.5)                   # 1 of 8: no locations / WAN, so those don't apply
        self.assertIn('Missing: Backup plan', self.refs(out))
        loc = Location.objects.create(organization=self.org, name='HQ')
        WAN.objects.create(organization=self.org, location=loc, name='Fibre', isp_name='Fibrelink')
        areas = {k: state for k, _l, _t, state in profile_areas(self.org)}
        self.assertIs(areas['facilities'], False)
        self.assertIs(areas['isp'], False)
        self.assertIsNone(areas['badges'])

    def test_badge_procedures_area_applies_with_access_control(self):
        from customer360.models import AccessControlSystem
        acs = AccessControlSystem.objects.create(organization=self.org, name='Doors',
                                                 provisioning_procedure='Request via portal')
        AccessControlSystem.objects.create(organization=self.other, name='Theirs')
        areas = {k: (state, tab) for k, _l, tab, state in profile_areas(self.org)}
        self.assertEqual(areas['badges'], (False, 'physicalsecurity'))
        acs.deprovisioning_procedure = 'Disable the card the same day'
        acs.save()
        self.assertIs({k: st for k, _l, _t, st in profile_areas(self.org)}['badges'], True)
        # The other customer's system (no procedures) counts only for that customer.
        self.assertIs({k: st for k, _l, _t, st in profile_areas(self.other)}['badges'], False)

    def test_verification_coverage_and_freshness(self):
        a = BackupPlan.objects.create(organization=self.org, name='A')
        b = BackupPlan.objects.create(organization=self.org, name='B')
        BackupPlan.objects.create(organization=self.org, name='C')
        BackupPlan.objects.create(organization=self.other, name='Theirs')
        self.assertEqual(hs.stale_verifications(self.ctx())['status'], 'unknown')
        verification.verify(a, self.user)
        verification.verify(b, self.user, when=NOW - timedelta(days=200))   # plan frequency is 180 days
        cov = hs.verification_coverage(self.ctx())
        self.assertAlmostEqual(cov['value'], 66.7, places=1)
        self.assertIn('Backup plan: C (never verified)', self.refs(cov))
        fresh = hs.stale_verifications(self.ctx())
        self.assertEqual(fresh['value'], 50.0)
        self.assertIn('verification overdue', self.refs(fresh)[0])
        self.assertNotIn('Theirs', repr(cov) + repr(fresh))

    def test_not_applicable_records_left_out(self):
        a = BackupPlan.objects.create(organization=self.org, name='A')
        verification.mark(a, RecordVerification.STATUS_NOT_APPLICABLE, self.user)
        self.assertEqual(hs.verification_coverage(self.ctx())['status'], 'unknown')

    def test_documentation_is_a_dimension_of_the_existing_score(self):
        self.assertIn('documentation', registry.DIMENSION_KEYS)
        keys = {s.key for s in registry.signals_for('documentation')}
        self.assertTrue({'profile_completeness', 'verification_coverage', 'stale_verifications',
                         'documentation_readiness'} <= keys)
        self.domain()
        data = scoring.compute_client(self.org, now=NOW)
        dim = data['dimensions']['documentation']
        # 116.41: the domain is itself a verifiable record, so it counts as not verified.
        self.assertEqual(dim['value'], 8.3)
        self.assertEqual(data['total_dimensions'], 7)


class ModuleSwitchTests(_Base):
    def test_readiness_signal_left_out_while_readiness_is_off(self):
        with _switches('readiness_enabled'):
            dim = scoring.compute_dimension('documentation', self.ctx(), HealthScoreConfig())
        self.assertNotIn('documentation_readiness', [s['key'] for s in dim['signals']])
        dim = scoring.compute_dimension('documentation', self.ctx(), HealthScoreConfig())
        self.assertIn('documentation_readiness', [s['key'] for s in dim['signals']])

    def test_dimension_of_switched_off_signals_is_left_out(self):
        # Load the built-in providers before emptying the registry: imported for
        # the first time inside patch.dict they would register into the emptied
        # dict, be dropped when it is restored and never register again in this
        # process (the readiness test above then fails when this class runs first
        # in a fresh --parallel worker).
        registry.all_signals()
        with mock.patch.dict(registry._SIGNALS, clear=True):
            @registry.signal('satisfaction', 'gated_x', 'Gated', module='pulse_enabled')
            def gated(ctx):
                return registry.result(10.0, 'critical')
            cfg = HealthScoreConfig()
            with _switches('pulse_enabled'):
                dim = scoring.compute_dimension('satisfaction', self.ctx(), cfg)
                self.assertEqual((dim['weight'], dim['disabled'], dim['signals']), (0, True, []))
                dims = {'satisfaction': dim, 'technical': {'weight': 20, 'value': 80.0}}
                self.assertEqual(scoring.overall_from(dims, cfg), (80.0, 'ok', 1, 1))
            dim = scoring.compute_dimension('satisfaction', self.ctx(), cfg)
            self.assertEqual((dim['value'], dim['disabled']), (10.0, False))


class IsolationAndBoundsTests(_Base):
    def _seed(self, org, n, tag, areas=()):
        for i in range(n):
            CustomerDomain.objects.create(organization=org, name=f'{tag}{i}-hs.com',
                                          expires_on=TODAY + timedelta(days=5), discovery_enabled=True,
                                          last_discovery_ok_at=NOW)
            Asset.objects.create(organization=org, name=f'{tag}-srv{i}', asset_type='server',
                                 vendor_end_of_support=TODAY - timedelta(days=1))
            CustomerVendorAccount.objects.create(organization=org, vendor=self.vendor, account_number=f'{tag}{i}',
                                                 contract_end=TODAY + timedelta(days=3))
            p = BackupPlan.objects.create(organization=org, name=f'{tag}-plan{i}')
            verification.verify(p, self.user)
            CloudService.objects.create(organization=org, platform='other', name=f'{tag}-cloud{i}',
                                        renewal_date=TODAY + timedelta(days=3))
        for area in areas:
            SecurityControl.objects.create(organization=org, area=area, requirement=SC.REQ_REQUIRED)

    def test_signals_never_read_another_customers_records(self):
        self._seed(self.other, 2, 'globex', areas=('mfa',))
        data = scoring.compute_client(self.org, now=NOW)
        self.assertNotIn('globex', repr(data['dimensions']))
        self.assertIn('globex', repr(scoring.compute_client(self.other, now=NOW)['dimensions']))

    def test_snapshot_query_count_does_not_grow_with_records(self):
        self._seed(self.org, 1, 'a', areas=('mfa',))
        scoring.compute_client(self.org, now=NOW)            # warm caches (content types, settings)
        with CaptureQueriesContext(connection) as few:
            scoring.compute_client(self.org, now=NOW)
        self._seed(self.org, 3, 'b', areas=('edr_av', 'dlp'))
        with CaptureQueriesContext(connection) as many:
            data = scoring.compute_client(self.org, now=NOW)
        self.assertEqual(len(few), len(many), [q['sql'][:120] for q in many.captured_queries])
        unsupported = next(s for s in data['dimensions']['technical']['signals'] if s['key'] == 'unsupported_hardware')
        self.assertEqual(len(unsupported['refs']), 4)


# ============================================================ 116.22 readiness kinds

def make_standard(kind, params=None, name='C360'):
    std = DocumentationStandard.objects.create(name=name)
    req = R.objects.create(standard=std, title=f'{kind} rule', kind=kind,
                           params=validate_params(kind, params or {}), description='Auditors ask.')
    return std, req


class RequirementKindBase(_Base):
    def result(self, std, org=None):
        return rscoring.evaluate(org or self.org, standards=[std], now=NOW).standards[0].results[0]


class DomainsDocumentedTests(RequirementKindBase):
    def test_kinds_registered_and_validated(self):
        for kind in R.C360_KINDS:
            self.assertIn(kind, rscoring.CHECKS)
            self.assertIn(kind, dict(R.KIND_CHOICES))
        with self.assertRaises(ValidationError):
            validate_params(R.KIND_C360_DOMAINS, {'domain_fields': ['nope']})
        with self.assertRaises(ValidationError):
            validate_params(R.KIND_C360_RECORDS_VERIFIED, {'record_types': ['auth.user']})
        with self.assertRaises(ValidationError):
            validate_params(R.KIND_C360_SECURITY_REVIEWED, {'max_age_days': 0})
        self.assertEqual(validate_params(R.KIND_C360_DOMAINS, {})['domain_fields'],
                         ['registrar', 'expires_on', 'dns_host'])
        self.assertEqual(validate_params(R.KIND_C360_RECOVERY_PLAN, {'require_verified': 'on'}),
                         {'require_verified': True})

    def test_missing_then_incomplete_then_met(self):
        std, _req = make_standard(R.KIND_C360_DOMAINS)
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertEqual(r.fix.url, reverse('customer360:domain_create', kwargs={'org_id': self.org.pk}))
        d = self.domain(registrar='Gandi')
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertEqual(r.records[0].note, 'missing expiry date, dns host')
        CustomerDomain.objects.filter(pk=d.pk).update(expires_on=TODAY, dns_host='Cloudflare')
        self.assertEqual(self.result(std).status, rscoring.MET)
        self.domain('other-hs.com', org=self.other)
        std2, _ = make_standard(R.KIND_C360_DOMAINS, {'min_count': 2}, name='Two')
        self.assertEqual(self.result(std2).status, rscoring.UNMET)       # the other customer's does not count

    def test_exception_applies(self):
        std, req = make_standard(R.KIND_C360_DOMAINS)
        StandardException.objects.create(standard=std, organization=self.org, requirement=req, reason='No web')
        r = self.result(std)
        self.assertEqual(r.status, rscoring.EXCEPTED)
        self.assertEqual(self.result(std, self.other).status, rscoring.UNMET)


class IspAccountTests(RequirementKindBase):
    def test_states(self):
        std, _ = make_standard(R.KIND_C360_ISP_ACCOUNTS)
        self.assertEqual(self.result(std).status, rscoring.NOT_APPLICABLE)
        loc = Location.objects.create(organization=self.org, name='HQ')
        wan = WAN.objects.create(organization=self.org, location=loc, name='Fibre', isp_name='Fibrelink')
        WAN.objects.create(organization=self.org, location=loc, name='Old DSL', isp_name='X', status='inactive')
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertEqual([rec.label for rec in r.records], ['Fibre'])
        acct = CustomerVendorAccount.objects.create(organization=self.org, vendor=self.vendor)
        WAN.objects.filter(pk=wan.pk).update(vendor_account=acct)
        self.assertEqual(self.result(std).status, rscoring.MET)
        CustomerVendorAccount.objects.filter(pk=acct.pk).update(archived=True)
        self.assertIn('archived', self.result(std).records[0].note)


class RecordsVerifiedTests(RequirementKindBase):
    def test_verification_states_feed_the_result(self):
        std, _ = make_standard(R.KIND_C360_RECORDS_VERIFIED, {'record_types': ['customer360.backupplan']})
        self.assertEqual(self.result(std).status, rscoring.NOT_APPLICABLE)
        a = BackupPlan.objects.create(organization=self.org, name='A')
        CloudService.objects.create(organization=self.org, platform='m365', name='Not checked here')
        r = self.result(std)
        self.assertEqual((r.status, r.records[0].note), (rscoring.UNMET, 'never verified'))
        verification.verify(a, self.user)
        self.assertEqual(self.result(std).status, rscoring.MET)
        verification.verify(a, self.user, when=NOW - timedelta(days=200))
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertTrue(r.records[0].note.startswith('verification overdue'))
        verification.mark(a, RecordVerification.STATUS_PENDING, self.user)
        self.assertEqual(self.result(std).records[0].note, 'pending verification')
        verification.mark(a, RecordVerification.STATUS_NOT_APPLICABLE, self.user)
        self.assertEqual(self.result(std).status, rscoring.NOT_APPLICABLE)

    def test_states_helper(self):
        a = BackupPlan.objects.create(organization=self.org, name='A')
        BackupPlan.objects.create(organization=self.other, name='B')
        verification.verify(a, self.user)
        states = record_states([self.org.pk], now=NOW)
        self.assertEqual([(s.obj.name, s.state) for s in states[self.org.pk]], [('A', VERIFIED)])
        later = record_states([self.org.pk], now=NOW + timedelta(days=181))
        self.assertEqual(later[self.org.pk][0].state, STALE)


    def test_every_record_kind_links_to_its_own_tab(self):
        # A record listed by a readiness result or a health signal opens the tab that shows it.
        from customer360.completeness import RECORD_TABS
        from customer360.sections import get_section
        for key, reg in verification.registered().items():
            if reg.adapter is None:
                self.assertIn(key, RECORD_TABS, key)
                self.assertIsNotNone(get_section(RECORD_TABS[key]), key)

    def test_phone_and_physical_security_records_count(self):
        from customer360.models import AccessControlSystem, PhoneSystem
        std, _ = make_standard(R.KIND_C360_RECORDS_VERIFIED, {'record_types': [
            'customer360.accesscontrolsystem', 'customer360.phonesystem']})
        self.assertEqual(self.result(std).status, rscoring.NOT_APPLICABLE)
        door = AccessControlSystem.objects.create(organization=self.org, name='Front door access')
        phones = PhoneSystem.objects.create(organization=self.org, name='Main phones')
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        urls = {rec.label: rec.url for rec in r.records}
        base = reverse('accounts:organization_detail', args=[self.org.pk])
        self.assertEqual(urls['Access control system: Front door access'], base + '?tab=physicalsecurity')
        self.assertEqual(urls['Phone system: Main phones'], base + '?tab=phone')
        verification.verify(door, self.user)
        verification.verify(phones, self.user)
        self.assertEqual(self.result(std).status, rscoring.MET)

class RecoveryPlanTests(RequirementKindBase):
    def test_states(self):
        std, _ = make_standard(R.KIND_C360_RECOVERY_PLAN, {'require_verified': True})
        self.assertEqual(self.result(std).status, rscoring.NOT_APPLICABLE)
        svc = Service.objects.create(organization=self.org, name='ERP', criticality='critical')
        Service.objects.create(organization=self.org, name='Printing', criticality='low')
        srv = Asset.objects.create(organization=self.org, name='ERP-SRV', asset_type='server')
        Relationship.objects.create(organization=self.org, source_type='service', source_id=svc.pk,
                                    target_type='asset', target_id=srv.pk, relation_type='depends')
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertIn('no active disaster recovery plan', r.explanation)
        plan = DisasterRecoveryPlan.objects.create(organization=self.org, name='DR')
        RecoveryObjective.objects.create(plan=plan, asset=srv, rto_minutes=60)
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)              # plan not verified yet
        self.assertIn('not verified and current', r.explanation)
        self.assertEqual(r.records[-1].note, 'never verified')
        verification.verify(plan, self.user)
        r = self.result(std)
        self.assertEqual(r.status, rscoring.MET)
        self.assertTrue(r.records[0].note.startswith('verified'))

    def test_application_recovery_procedure_counts(self):
        std, _ = make_standard(R.KIND_C360_RECOVERY_PLAN)
        svc = Service.objects.create(organization=self.org, name='CRM', criticality='high')
        self.assertEqual(self.result(std).status, rscoring.UNMET)
        doc = Document.objects.create(organization=self.org, title='CRM recovery', slug='c360hs-crm', body='x')
        BusinessApplication.objects.create(service=svc, recovery_procedure=doc)
        self.assertEqual(self.result(std).status, rscoring.MET)


class SecurityReviewedTests(RequirementKindBase):
    def test_states(self):
        std, _ = make_standard(R.KIND_C360_SECURITY_REVIEWED, {'max_age_days': 365})
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertIn('No security requirement', r.explanation)
        mfa = SecurityControl.objects.create(organization=self.org, area='mfa', requirement=SC.REQ_REQUIRED)
        SecurityControl.objects.create(organization=self.org, area='dlp', requirement=SC.REQ_REQUIRED)
        SecurityException.objects.create(organization=self.org, area='dlp', title='No DLP', reason='x',
                                         approved_on=TODAY, expires_on=TODAY + timedelta(days=30))
        r = self.result(std)
        self.assertEqual([(rec.label, rec.note) for rec in r.records], [('Multi-factor authentication',
                                                                         'never verified')])
        self.assertIn('No security assessment', r.explanation)
        SecurityControl.objects.filter(pk=mfa.pk).update(verification_result=SC.VER_NON_COMPLIANT,
                                                         verified_at=NOW - timedelta(days=400))
        self.assertIn('verification expired', self.result(std).records[0].note)
        SecurityControl.objects.filter(pk=mfa.pk).update(verified_at=NOW - timedelta(days=3))
        SecurityAssessment.objects.create(organization=self.org, assessed_on=TODAY - timedelta(days=10),
                                          assessor='Us', summary='ok')
        self.assertEqual(self.result(std).status, rscoring.MET)
        SecurityException.objects.filter(area='dlp').update(expires_on=TODAY - timedelta(days=1))
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertIn('exception expired', r.records[0].note)


class SupportPolicyRequirementTests(RequirementKindBase):
    KIND = R.KIND_C360_SUPPORT_POLICY

    def policy(self, org=None, **data):
        return policies.save_version(org or self.org, data, self.user)[0]

    def test_params_validated(self):
        self.assertIn(self.KIND, R.C360_KINDS)
        self.assertEqual(validate_params(self.KIND, {}), {'require_verified': False})
        self.assertEqual(validate_params(self.KIND, {'require_verified': 'on', 'required_fields': 'support_hours'}),
                         {'require_verified': True, 'required_fields': ['support_hours']})
        for bad in (['nope'], ['instructions_critical'], ['requestor_rule'], ['organization']):
            with self.assertRaises(ValidationError):
                validate_params(self.KIND, {'required_fields': bad})
        names = dict(support_policy_field_choices())
        self.assertEqual(names['onboarding_document'], 'Onboarding document')
        self.assertTrue(set(names) <= set(SupportPolicy.POLICY_FIELDS))

    def test_missing_then_present(self):
        std, _ = make_standard(self.KIND)
        self.policy(org=self.other, support_hours='24/7')         # another customer's policy does not count
        r = self.result(std)
        self.assertEqual((r.status, r.records), (rscoring.UNMET, []))
        self.assertIn('has no support policy', r.explanation)
        self.assertIn('Auditors ask.', r.explanation)
        self.assertEqual(r.fix.url, reverse('customer360:policy_edit', kwargs={'org_id': self.org.pk}))
        pol = self.policy(support_hours='8-5')
        r = self.result(std)
        self.assertEqual(r.status, rscoring.MET)
        self.assertEqual([(rec.kind, rec.id, rec.label) for rec in r.records],
                         [('support_policy', pol.pk, 'Support policy v1')])

    def test_required_fields(self):
        std, _ = make_standard(self.KIND, {'required_fields': ['support_hours', 'emergency_procedure',
                                                               'onboarding_document']})
        self.policy(support_hours='8-5', emergency_procedure='   ')
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertEqual(r.records[0].note, 'missing emergency procedure, onboarding document')
        self.assertEqual(r.fix.label, 'Complete the support policy')
        doc = Document.objects.create(organization=self.org, title='Onboarding', slug='c360hs-onb', body='x')
        self.policy(emergency_procedure='Call the owner', onboarding_document=doc)
        r = self.result(std)
        self.assertEqual(r.status, rscoring.MET)
        self.assertEqual(r.records[0].label, 'Support policy v2')

    def test_verified_and_stale_states(self):
        std, _ = make_standard(self.KIND, {'require_verified': True})
        v1 = self.policy(support_hours='8-5')
        r = self.result(std)
        self.assertEqual((r.status, r.records[0].note), (rscoring.UNMET, 'never verified'))
        self.assertEqual(r.fix.label, 'Verify the support policy')
        verification.verify(v1, self.user)
        r = self.result(std)
        self.assertEqual(r.status, rscoring.MET)
        self.assertTrue(r.records[0].note.startswith('verified'))
        verification.verify(v1, self.user, when=NOW - timedelta(days=400))      # yearly re-verification overdue
        r = self.result(std)
        self.assertEqual(r.status, rscoring.UNMET)
        self.assertTrue(r.records[0].note.startswith('verification overdue'))
        verification.mark(v1, RecordVerification.STATUS_PENDING, self.user)
        self.assertEqual(self.result(std).records[0].note, 'pending verification')
        verification.verify(v1, self.user)
        v2 = self.policy(support_hours='24/7')       # a new version is not verified by the old one's record
        r = self.result(std)
        self.assertEqual((r.status, r.records[0].id, r.records[0].note), (rscoring.UNMET, v2.pk, 'never verified'))

    def test_superseded_versions_are_not_live_records(self):
        v1 = self.policy(support_hours='8-5')
        v2 = self.policy(support_hours='24/7')
        states = [s for s in record_states([self.org.pk], now=NOW)[self.org.pk] if s.key == 'customer360.supportpolicy']
        self.assertEqual([s.obj.pk for s in states], [v2.pk])
        self.assertNotEqual(v1.pk, v2.pk)
        self.assertTrue(states[0].url.endswith('?tab=policy'))

    def test_exception_applies(self):
        std, req = make_standard(self.KIND)
        StandardException.objects.create(standard=std, organization=self.org, requirement=req, reason='Break-fix only')
        self.assertEqual(self.result(std).status, rscoring.EXCEPTED)
        self.assertEqual(self.result(std, self.other).status, rscoring.UNMET)

    def test_form_and_record_permissions(self):
        form = RequirementForm()
        self.assertTrue(form.fields['p_policy_fields'].label)
        self.assertIn(('support_hours', 'Support hours'), form.fields['p_policy_fields'].choices)
        self.assertIn(self.KIND, form.fields['p_require_verified'].widget.attrs['data-kinds'].split())
        self.assertIn(R.KIND_C360_RECOVERY_PLAN, form.fields['p_require_verified'].widget.attrs['data-kinds'].split())
        form = RequirementForm(data={'title': 'Policy', 'kind': self.KIND, 'weight': 1, 'order': 0,
                                     'p_require_verified': 'on', 'p_policy_fields': ['support_hours', 'escalation']})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.instance.params, {'require_verified': True,
                                                'required_fields': ['support_hours', 'escalation']})
        form = RequirementForm(data={'title': 'Policy', 'kind': self.KIND, 'weight': 1, 'order': 0,
                                     'p_policy_fields': ['instructions_critical']})
        self.assertFalse(form.is_valid())
        self.assertIn('support_policy', LinkPerms(self.user).kinds_for(self.org))


class ReadinessBoundsAndFormTests(RequirementKindBase):
    def test_query_count_flat_across_customers(self):
        std = DocumentationStandard.objects.create(name='All C360')
        for i, kind in enumerate(R.C360_KINDS):
            R.objects.create(standard=std, title=kind, kind=kind, params=validate_params(kind, {}), order=i)
        orgs = [Organization.objects.create(name=f'Bound {i}', slug=f'c360hs-bound-{i}') for i in range(6)]
        for o in orgs:
            CustomerDomain.objects.create(organization=o, name=f'{o.slug}.com')
            BackupPlan.objects.create(organization=o, name='P')
            SecurityControl.objects.create(organization=o, area='mfa', requirement=SC.REQ_REQUIRED)
            Service.objects.create(organization=o, name='ERP', criticality='critical')
            loc = Location.objects.create(organization=o, name='HQ')
            WAN.objects.create(organization=o, location=loc, name='Fibre', isp_name='X')
            policies.save_version(o, {'support_hours': '8-5'}, self.user)
        std = DocumentationStandard.objects.prefetch_related('requirements').get(pk=std.pk)
        rscoring.evaluate_many(orgs[:1], standards=[std], now=NOW)
        with CaptureQueriesContext(connection) as few:
            rscoring.evaluate_many(orgs[:2], standards=[std], now=NOW)
        with CaptureQueriesContext(connection) as many:
            res = rscoring.evaluate_many(orgs, standards=[std], now=NOW)
        self.assertEqual(len(few), len(many))
        self.assertTrue(all(len(r.standards[0].results) == len(R.C360_KINDS) for r in res.values()))

    def test_form_offers_labelled_parameter_fields(self):
        form = RequirementForm()
        for name in ('p_domain_fields', 'p_record_types', 'p_require_verified'):
            self.assertTrue(form.fields[name].label)
        self.assertIn(('customer360.backupplan', 'Backup plan'), form.fields['p_record_types'].choices)
        form = RequirementForm(data={'title': 'Domains', 'kind': R.KIND_C360_DOMAINS, 'weight': 1, 'order': 0,
                                     'p_min_count': 2, 'p_domain_fields': ['registrar']})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.instance.params, {'min_count': 2, 'domain_fields': ['registrar']})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReadinessPageTests(_Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_standard(R.KIND_C360_DOMAINS)
        CustomerDomain.objects.create(organization=cls.org, name='secret-name-hs.com')

    def _get(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        return self.client.get(reverse('readiness:org_readiness', kwargs={'org_id': self.org.pk}))

    def test_staff_sees_records_where_readiness_is_shown(self):
        r = self._get(self.user)
        self.assertContains(r, 'Customer 360: domains documented')
        self.assertContains(r, 'secret-name-hs.com')
        self.assertContains(r, 'missing registrar')

    def test_customer_user_never_sees_customer360_records(self):
        role = RoleTemplate.objects.create(name='Full c360hs', organization=self.org)
        user = User.objects.create_user('c360hs-cust', 'c@x.test', 'pw')
        Membership.objects.create(user=user, organization=self.org, role='readonly', role_template=role)
        self.assertNotEqual(user.profile.user_type, UserType.STAFF)
        r = self._get(user)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'secret-name-hs.com')
        self.assertContains(r, '(hidden domain)')
