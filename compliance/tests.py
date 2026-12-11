"""Tests for Phase 39 compliance evidence packs + Phase 41 frameworks."""
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone


TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class EvidencePackTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from accounts.models import Membership, Role
        from core.models import Organization
        cls.org_a = Organization.objects.create(name='OrgA', slug='cep-a')
        cls.org_b = Organization.objects.create(name='OrgB', slug='cep-b')
        cls.owner_a = User.objects.create_user('cep-owner-a', 'a@x.com', 'pw',
                                                first_name='AOwner')
        cls.owner_b = User.objects.create_user('cep-owner-b', 'b@x.com', 'pw',
                                                first_name='BOwner')
        cls.staff = User.objects.create_user('cep-staff', 's@x.com', 'pw',
                                              is_superuser=True, is_staff=True)
        Membership.objects.create(user=cls.owner_a, organization=cls.org_a,
                                  role=Role.OWNER, is_active=True)
        Membership.objects.create(user=cls.owner_b, organization=cls.org_b,
                                  role=Role.OWNER, is_active=True)

    def _login(self, c, user, org=None):
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.id
        s.save()

    def test_owner_gets_200_html_with_org_name(self):
        c = Client()
        self._login(c, self.owner_a, self.org_a)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'OrgA')
        self.assertContains(r, 'Two-Factor Authentication Status')
        self.assertContains(r, 'User Access Report')
        self.assertContains(r, 'Password Access History')
        self.assertContains(r, 'Asset Inventory')
        self.assertContains(r, 'Ticket / SLA History')
        # v3.17.226 — Phase 39 v2 sections
        self.assertContains(r, 'SSL / Domain Expiration')
        self.assertContains(r, 'Uptime Evidence')
        self.assertContains(r, 'Vulnerability Summary')
        self.assertContains(r, 'Backup Evidence')

    def test_owner_gets_200_zip(self):
        c = Client()
        self._login(c, self.owner_a, self.org_a)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/?format=zip')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/zip')
        self.assertIn('attachment', r['Content-Disposition'])
        import io
        import json
        import zipfile
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        names = zf.namelist()
        self.assertIn('manifest.json', names)
        for section in ('two_factor', 'user_access', 'password_history',
                        'asset_inventory', 'ticket_sla',
                        'ssl_domain', 'uptime', 'vulnerabilities', 'backups'):
            self.assertIn(f'{section}.csv', names)
        manifest = json.loads(zf.read('manifest.json').decode('utf-8'))
        self.assertEqual(manifest['organization'], 'OrgA')
        self.assertEqual(len(manifest['sections']), 9)

    def test_other_org_owner_gets_404(self):
        c = Client()
        self._login(c, self.owner_b, self.org_b)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertEqual(r.status_code, 404)

    def test_anonymous_redirected_to_login(self):
        c = Client()
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertIn(r.status_code, [302, 401])

    def test_superuser_can_access_any_org(self):
        c = Client()
        self._login(c, self.staff, self.org_b)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'OrgA')

    def test_scoped_technician_reaches_only_their_customers(self):
        from accounts.models import UserType
        tech = User.objects.create_user('cep-scoped', 't@x.com', 'pw')
        p = tech.profile
        from accounts.testing import technician_role
        p.user_type = UserType.STAFF
        p.client_scope = 'selected'
        p.global_role_template = technician_role()  # reach needs an explicit grant (117.3)
        p.save()
        p.scope_organizations.set([self.org_a])
        c = Client()
        self._login(c, tech, self.org_a)
        self.assertEqual(c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/').status_code, 200)
        self.assertEqual(c.get(f'/compliance/organizations/{self.org_b.id}/evidence-pack/').status_code, 404)
        self.assertEqual(c.get(f'/compliance/organizations/{self.org_b.id}/').status_code, 404)

    def test_missing_org_returns_404(self):
        c = Client()
        self._login(c, self.staff)
        r = c.get('/compliance/organizations/99999/evidence-pack/')
        self.assertEqual(r.status_code, 404)

    def test_tenant_scope_user_access(self):
        # OrgB has owner_b; that user must NOT show in OrgA's pack.
        c = Client()
        self._login(c, self.owner_a, self.org_a)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'cep-owner-b')

    def test_tenant_scope_assets(self):
        from assets.models import Asset
        Asset.objects.create(organization=self.org_b, name='OrgBSerialUnique',
                             asset_type='other', serial_number='B-SECRET-SN-12345')
        c = Client()
        self._login(c, self.owner_a, self.org_a)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertNotContains(r, 'B-SECRET-SN-12345')

    def test_tenant_scope_password_history(self):
        from audit.models import AuditLog
        AuditLog.log(
            user=self.owner_b, action='read',
            organization=self.org_b,
            object_type='password', object_id=99,
            object_repr='Cross-tenant secret name',
            description='reveal',
        )
        c = Client()
        self._login(c, self.owner_a, self.org_a)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertNotContains(r, 'Cross-tenant secret name')

    def test_v226_sections_tenant_scoped(self):
        # v3.17.226: SSL/uptime + vuln sections are tenant-scoped.
        # Create OrgB-only WebsiteMonitor + SecurityAlert; verify they
        # do not leak into OrgA's pack.
        from monitoring.models import WebsiteMonitor
        from security_alerts.models import SecurityAlert, SecurityVendorConnection
        WebsiteMonitor.objects.create(
            organization=self.org_b, name='OrgB-Monitor-XYZ',
            url='https://orgb.example.com',
        )
        conn = SecurityVendorConnection.objects.create(
            organization=self.org_b, name='OrgB Vendor',
            provider='huntress', category='edr',
            base_url='https://example.invalid/', is_active=True,
        )
        SecurityAlert.objects.create(
            connection=conn, organization=self.org_b, client_org=self.org_b,
            external_id='orgb-vuln-1',
            title='OrgB-only-CVE-99999',
            severity='critical', status='new',
        )
        c = Client()
        self._login(c, self.owner_a, self.org_a)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'OrgB-Monitor-XYZ')
        self.assertNotContains(r, 'OrgB-only-CVE-99999')

    def test_audit_log_written_on_generate(self):
        from audit.models import AuditLog
        before = AuditLog.objects.filter(
            organization=self.org_a,
            object_type='compliance.EvidencePack',
        ).count()
        c = Client()
        self._login(c, self.owner_a, self.org_a)
        r = c.get(f'/compliance/organizations/{self.org_a.id}/evidence-pack/')
        self.assertEqual(r.status_code, 200)
        after = AuditLog.objects.filter(
            organization=self.org_a,
            object_type='compliance.EvidencePack',
        ).count()
        self.assertEqual(after, before + 1)


class ComplianceFrameworkModelTests(TestCase):
    def test_framework_create_and_str(self):
        from compliance.models import ComplianceFramework
        f = ComplianceFramework.objects.create(
            slug='pci-dss-v4', name='PCI-DSS', version='v4.0',
            description='Payment Card Industry Data Security Standard',
        )
        self.assertEqual(str(f), 'PCI-DSS v4.0')
        self.assertEqual(f.recertification_default_days, 365)

    def test_category_and_item_chain(self):
        from compliance.models import (
            ComplianceFramework, ComplianceCategory, ComplianceCheckItem,
        )
        f = ComplianceFramework.objects.create(slug='hipaa', name='HIPAA')
        cat = ComplianceCategory.objects.create(
            framework=f, slug='admin', name='Administrative Safeguards', order=1,
        )
        item = ComplianceCheckItem.objects.create(
            category=cat, slug='164-308-a-1', name='Security Management Process',
            description='Policies and procedures to prevent, detect, contain, and correct security violations.',
            evidence_hint='Risk assessment, sanction policy, info system activity review.',
            order=1,
        )
        self.assertEqual(item.category.framework, f)
        self.assertIn('Administrative', str(item))


class OrganizationComplianceModelTests(TestCase):
    def setUp(self):
        from core.models import Organization
        from compliance.models import (
            ComplianceFramework, ComplianceCategory, ComplianceCheckItem,
        )
        self.org = Organization.objects.create(name='Test Co')
        self.fw = ComplianceFramework.objects.create(slug='pci', name='PCI-DSS')
        cat = ComplianceCategory.objects.create(
            framework=self.fw, slug='r1', name='Network', order=1,
        )
        self.item1 = ComplianceCheckItem.objects.create(
            category=cat, slug='1-1', name='Item 1', order=1,
        )
        self.item2 = ComplianceCheckItem.objects.create(
            category=cat, slug='1-2', name='Item 2', order=2,
        )

    def test_org_enrollment_and_status_counts(self):
        from compliance.models import (
            OrganizationCompliance, OrganizationComplianceItem,
        )
        oc = OrganizationCompliance.objects.create(
            organization=self.org, framework=self.fw,
        )
        OrganizationComplianceItem.objects.create(
            org_compliance=oc, item=self.item1, status='compliant',
        )
        OrganizationComplianceItem.objects.create(
            org_compliance=oc, item=self.item2, status='unanswered',
        )
        counts = oc.status_counts()
        self.assertEqual(counts['total'], 2)
        self.assertEqual(counts['compliant'], 1)
        self.assertEqual(counts['unanswered'], 1)
        self.assertEqual(oc.percent_compliant(), 50)

    def test_recertification_due_date(self):
        from compliance.models import OrganizationCompliance
        oc = OrganizationCompliance.objects.create(
            organization=self.org, framework=self.fw,
            recertification_interval_days=30,
        )
        # Days until recert: ~30 (just enrolled, last_recertified is None
        # so it uses enrolled_at).
        self.assertGreaterEqual(oc.days_until_recertification, 29)
        self.assertLessEqual(oc.days_until_recertification, 30)

    def test_unique_per_org_per_framework(self):
        from compliance.models import OrganizationCompliance
        OrganizationCompliance.objects.create(
            organization=self.org, framework=self.fw,
        )
        with self.assertRaises(Exception):
            OrganizationCompliance.objects.create(
                organization=self.org, framework=self.fw,
            )


class SeedPciDssTests(TestCase):
    def test_seed_creates_framework_categories_items(self):
        from django.core.management import call_command
        from compliance.models import (
            ComplianceFramework, ComplianceCategory, ComplianceCheckItem,
        )
        call_command('seed_pci_dss')
        fw = ComplianceFramework.objects.get(slug='pci-dss-v4')
        self.assertEqual(fw.name, 'PCI-DSS')
        self.assertEqual(fw.version, 'v4.0')
        # 12 categories (Requirements 1-12)
        self.assertEqual(fw.categories.count(), 12)
        # Each category has at least 2 items
        for cat in fw.categories.all():
            self.assertGreaterEqual(cat.items.count(), 2,
                msg=f'category {cat.slug} has too few items')
        # Total items > 30
        total_items = ComplianceCheckItem.objects.filter(
            category__framework=fw).count()
        self.assertGreater(total_items, 30)

    def test_seed_idempotent(self):
        from django.core.management import call_command
        from compliance.models import ComplianceCheckItem
        call_command('seed_pci_dss')
        first = ComplianceCheckItem.objects.filter(
            category__framework__slug='pci-dss-v4').count()
        call_command('seed_pci_dss')  # re-run
        second = ComplianceCheckItem.objects.filter(
            category__framework__slug='pci-dss-v4').count()
        self.assertEqual(first, second)


class SeedHipaaTests(TestCase):
    def test_seed_creates_framework_categories_items(self):
        from django.core.management import call_command
        from compliance.models import (
            ComplianceFramework, ComplianceCheckItem,
        )
        call_command('seed_hipaa')
        fw = ComplianceFramework.objects.get(slug='hipaa-security-rule')
        self.assertEqual(fw.name, 'HIPAA Security Rule')
        # 3 safeguard categories: Administrative, Physical, Technical
        self.assertEqual(fw.categories.count(), 3)
        # Total items > 25 (HIPAA Security Rule has many implementation specs)
        total = ComplianceCheckItem.objects.filter(
            category__framework=fw).count()
        self.assertGreater(total, 25)

    def test_seed_idempotent(self):
        from django.core.management import call_command
        from compliance.models import ComplianceCheckItem
        call_command('seed_hipaa')
        first = ComplianceCheckItem.objects.filter(
            category__framework__slug='hipaa-security-rule').count()
        call_command('seed_hipaa')
        second = ComplianceCheckItem.objects.filter(
            category__framework__slug='hipaa-security-rule').count()
        self.assertEqual(first, second)


class OrgComplianceDashboardTests(TestCase):
    """Phase 41 v3.17.439: per-org dashboard + enrollment."""

    def setUp(self):
        from core.models import Organization
        from accounts.models import Membership
        from django.contrib.auth.models import User
        from django.core.management import call_command
        self.org = Organization.objects.create(name='ACME')
        self.user = User.objects.create_user(
            'tester', email='t@example.com', password='x', is_staff=True,
        )
        Membership.objects.create(
            user=self.user, organization=self.org, role='admin',
            is_active=True,
        )
        # Seed PCI so we have a framework to enroll in
        call_command('seed_pci_dss')

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_dashboard_lists_frameworks(self):
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/'
        resp = c.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'PCI-DSS')
        self.assertContains(resp, 'Not enrolled')

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_enroll_creates_attestation_items(self):
        from compliance.models import (
            OrganizationCompliance, OrganizationComplianceItem,
        )
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/enroll/pci-dss-v4/'
        resp = c.post(url)
        self.assertEqual(resp.status_code, 302)  # redirect to dashboard
        oc = OrganizationCompliance.objects.get(
            organization=self.org, framework__slug='pci-dss-v4',
        )
        # 38 items per the PCI seed
        self.assertEqual(
            OrganizationComplianceItem.objects.filter(org_compliance=oc).count(),
            38,
        )
        # All start as 'unanswered'
        self.assertEqual(
            OrganizationComplianceItem.objects.filter(
                org_compliance=oc, status='unanswered').count(),
            38,
        )

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_enroll_idempotent(self):
        from compliance.models import OrganizationCompliance
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/enroll/pci-dss-v4/'
        c.post(url)
        c.post(url)  # second call should be no-op
        self.assertEqual(
            OrganizationCompliance.objects.filter(
                organization=self.org, framework__slug='pci-dss-v4').count(),
            1,
        )

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_dashboard_requires_membership(self):
        from django.contrib.auth.models import User
        from core.models import Organization
        outsider = User.objects.create_user('outsider', password='x')
        other_org = Organization.objects.create(name='Other')
        c = Client()
        c.force_login(outsider)
        url = f'/compliance/organizations/{other_org.pk}/'
        resp = c.get(url)
        self.assertEqual(resp.status_code, 404)


class ChecklistViewTests(TestCase):
    """Phase 41 v3.17.440: checklist render + per-item save."""

    def setUp(self):
        from core.models import Organization
        from accounts.models import Membership
        from django.contrib.auth.models import User
        from django.core.management import call_command
        from compliance.models import (
            ComplianceFramework, OrganizationCompliance,
            OrganizationComplianceItem,
        )
        self.org = Organization.objects.create(name='ACME-CL')
        self.user = User.objects.create_user(
            'cl-tester', email='c@example.com', password='x', is_staff=True,
        )
        Membership.objects.create(
            user=self.user, organization=self.org, role='admin',
            is_active=True,
        )
        call_command('seed_pci_dss')
        self.fw = ComplianceFramework.objects.get(slug='pci-dss-v4')
        self.oc = OrganizationCompliance.objects.create(
            organization=self.org, framework=self.fw,
            enrolled_by=self.user,
        )
        # Bulk-create attestations
        items = list(self.fw.categories.first().items.all()[:3])
        self.attestations = [
            OrganizationComplianceItem.objects.create(
                org_compliance=self.oc, item=i, status='unanswered',
            )
            for i in items
        ]
        self.target_item = self.attestations[0].item

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_checklist_renders(self):
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/'
        resp = c.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'PCI-DSS')
        # First category should appear
        first_cat = self.fw.categories.first()
        self.assertContains(resp, first_cat.name)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_save_updates_status_and_audits(self):
        from audit.models import AuditLog
        c = Client()
        c.force_login(self.user)
        save_url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/save/'
        resp = c.post(save_url, {
            'item_id': self.target_item.pk,
            'status': 'compliant',
            'notes': 'firewall config exported and stored in vault',
            'evidence_link': 'https://example.com/evidence/firewall.pdf',
        })
        self.assertEqual(resp.status_code, 302)
        self.attestations[0].refresh_from_db()
        self.assertEqual(self.attestations[0].status, 'compliant')
        self.assertEqual(
            self.attestations[0].evidence_link,
            'https://example.com/evidence/firewall.pdf',
        )
        # Audit row written
        log_count = AuditLog.objects.filter(
            object_type='compliance.OrganizationComplianceItem',
            description__icontains='compliant',
        ).count()
        self.assertGreaterEqual(log_count, 1)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_save_invalid_status_falls_back_to_unanswered(self):
        c = Client()
        c.force_login(self.user)
        save_url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/save/'
        resp = c.post(save_url, {
            'item_id': self.target_item.pk,
            'status': 'totally-bogus',
        })
        self.assertEqual(resp.status_code, 302)
        self.attestations[0].refresh_from_db()
        self.assertEqual(self.attestations[0].status, 'unanswered')

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_save_outsider_blocked(self):
        from django.contrib.auth.models import User
        outsider = User.objects.create_user('cl-outsider', password='x')
        c = Client()
        c.force_login(outsider)
        save_url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/save/'
        resp = c.post(save_url, {
            'item_id': self.target_item.pk,
            'status': 'compliant',
        })
        self.assertEqual(resp.status_code, 404)


class ReportPdfTests(TestCase):
    """Phase 41 v3.17.441: PDF report generator."""

    def setUp(self):
        from core.models import Organization
        from accounts.models import Membership
        from django.contrib.auth.models import User
        from django.core.management import call_command
        from compliance.models import (
            ComplianceFramework, OrganizationCompliance,
            OrganizationComplianceItem,
        )
        self.org = Organization.objects.create(name='ACME-PDF')
        self.user = User.objects.create_user(
            'pdf-tester', email='p@example.com', password='x', is_staff=True,
        )
        Membership.objects.create(
            user=self.user, organization=self.org, role='admin',
            is_active=True,
        )
        call_command('seed_pci_dss')
        fw = ComplianceFramework.objects.get(slug='pci-dss-v4')
        self.oc = OrganizationCompliance.objects.create(
            organization=self.org, framework=fw,
        )
        # Bulk-create attestations
        items = list(fw.categories.first().items.all()[:2])
        for i in items:
            OrganizationComplianceItem.objects.create(
                org_compliance=self.oc, item=i, status='compliant',
                notes='ok', evidence_link='https://example.com/ev',
            )

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_report_returns_pdf(self):
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/report.pdf'
        resp = c.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        # PDF magic header
        body = b''.join(resp.streaming_content) if resp.streaming else resp.content
        self.assertTrue(body.startswith(b'%PDF'),
            msg=f'response body does not start with %PDF (got {body[:8]!r})')
        self.assertGreater(len(body), 1000, msg='PDF body suspiciously short')

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_report_audit_logged(self):
        from audit.models import AuditLog
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/report.pdf'
        c.get(url)
        self.assertTrue(
            AuditLog.objects.filter(
                action='view',
                object_type='compliance.OrganizationCompliance',
                description__icontains='compliance report',
            ).exists()
        )

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_report_outsider_blocked(self):
        from django.contrib.auth.models import User
        outsider = User.objects.create_user('pdf-outsider', password='x')
        c = Client()
        c.force_login(outsider)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/report.pdf'
        resp = c.get(url)
        self.assertEqual(resp.status_code, 404)


class RecertificationCronTests(TestCase):
    """Phase 41 v3.17.442: send_compliance_recertifications cron."""

    def setUp(self):
        from datetime import timedelta
        from django.contrib.auth.models import User
        from django.core.management import call_command
        from accounts.models import Membership
        from core.models import Organization
        from compliance.models import (
            ComplianceFramework, OrganizationCompliance,
        )
        self.user = User.objects.create_user(
            'rc-admin', email='admin@example.com', password='x',
        )
        self.org = Organization.objects.create(name='ACME-RC')
        Membership.objects.create(
            user=self.user, organization=self.org, role='admin',
            is_active=True,
        )
        call_command('seed_pci_dss')
        self.fw = ComplianceFramework.objects.get(slug='pci-dss-v4')
        # Enrollment that's due NOW (interval=30, enrolled 31 days ago).
        self.due_oc = OrganizationCompliance.objects.create(
            organization=self.org, framework=self.fw,
            recertification_interval_days=30,
        )
        self.due_oc.enrolled_at = timezone.now() - timedelta(days=31)
        self.due_oc.save()

    def test_due_enrollment_gets_email(self):
        from django.core import mail
        from django.core.management import call_command
        from compliance.models import RecertificationReminder
        mail.outbox = []
        call_command('send_compliance_recertifications')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('PCI-DSS', mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ['admin@example.com'])
        # RecertificationReminder row written
        self.assertEqual(
            RecertificationReminder.objects.filter(
                org_compliance=self.due_oc).count(),
            1,
        )

    def test_dedup_within_seven_days(self):
        from django.core import mail
        from django.core.management import call_command
        mail.outbox = []
        call_command('send_compliance_recertifications')
        # Re-run immediately — should not double-send
        call_command('send_compliance_recertifications')
        self.assertEqual(len(mail.outbox), 1, 'second run should dedupe')

    def test_disabled_emails_skipped(self):
        from django.core import mail
        from django.core.management import call_command
        self.due_oc.recertification_emails_enabled = False
        self.due_oc.save()
        mail.outbox = []
        call_command('send_compliance_recertifications')
        self.assertEqual(len(mail.outbox), 0)

    def test_not_yet_due_skipped(self):
        from datetime import timedelta
        from django.core import mail
        from django.core.management import call_command
        # Reset to now -> not due for 30 days
        self.due_oc.enrolled_at = timezone.now()
        self.due_oc.save()
        mail.outbox = []
        call_command('send_compliance_recertifications')
        self.assertEqual(len(mail.outbox), 0)

    def test_dry_run_does_not_send_or_log(self):
        from django.core import mail
        from django.core.management import call_command
        from compliance.models import RecertificationReminder
        mail.outbox = []
        call_command('send_compliance_recertifications', '--dry-run')
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(
            RecertificationReminder.objects.filter(
                org_compliance=self.due_oc).count(),
            0,
        )


class RecertSettingsTests(TestCase):
    """Phase 41 v3.17.443: settings toggle + manual recertify."""

    def setUp(self):
        from django.contrib.auth.models import User
        from django.core.management import call_command
        from accounts.models import Membership
        from core.models import Organization
        from compliance.models import (
            ComplianceFramework, OrganizationCompliance,
        )
        self.user = User.objects.create_user(
            'rs-tester', email='r@example.com', password='x', is_staff=True,
        )
        self.org = Organization.objects.create(name='ACME-RS')
        Membership.objects.create(
            user=self.user, organization=self.org, role='admin',
            is_active=True,
        )
        call_command('seed_pci_dss')
        fw = ComplianceFramework.objects.get(slug='pci-dss-v4')
        self.oc = OrganizationCompliance.objects.create(
            organization=self.org, framework=fw,
        )

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_save_settings_updates_fields(self):
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/settings/'
        resp = c.post(url, {
            'emails_enabled': 'on',
            'interval_days': '30',
            'notify_email': 'compliance@example.com',
        })
        self.assertEqual(resp.status_code, 302)
        self.oc.refresh_from_db()
        self.assertTrue(self.oc.recertification_emails_enabled)
        self.assertEqual(self.oc.recertification_interval_days, 30)
        self.assertEqual(self.oc.notify_email, 'compliance@example.com')

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_settings_invalid_interval_falls_back(self):
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/settings/'
        original = self.oc.recertification_interval_days
        c.post(url, {
            'emails_enabled': 'on',
            'interval_days': '12345',  # not in VALID_INTERVAL_DAYS
        })
        self.oc.refresh_from_db()
        self.assertEqual(self.oc.recertification_interval_days, original)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_emails_unchecked_disables(self):
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/settings/'
        # Default is True; submit without 'emails_enabled' field
        c.post(url, {'interval_days': '365'})
        self.oc.refresh_from_db()
        self.assertFalse(self.oc.recertification_emails_enabled)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_mark_recertified_stamps_timestamp(self):
        from django.utils import timezone as _tz
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/recertify/'
        before = _tz.now()
        resp = c.post(url)
        self.assertEqual(resp.status_code, 302)
        self.oc.refresh_from_db()
        self.assertIsNotNone(self.oc.last_recertified_at)
        self.assertGreaterEqual(self.oc.last_recertified_at, before)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_mark_recertified_audit_logged(self):
        from audit.models import AuditLog
        c = Client()
        c.force_login(self.user)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/recertify/'
        c.post(url)
        self.assertTrue(
            AuditLog.objects.filter(
                description__icontains='Marked recertified',
                object_type='compliance.OrganizationCompliance',
            ).exists()
        )

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_outsider_blocked(self):
        from django.contrib.auth.models import User
        outsider = User.objects.create_user('rs-outsider', password='x')
        c = Client()
        c.force_login(outsider)
        url = f'/compliance/organizations/{self.org.pk}/pci-dss-v4/recertify/'
        resp = c.post(url)
        self.assertEqual(resp.status_code, 404)


def _role_117_43(name, *keys, audience='internal'):
    from accounts.models import RoleTemplate
    role = RoleTemplate(name=name, organization=None, audience=audience)
    for f in RoleTemplate.permission_field_names():
        setattr(role, f, f in keys)
    role.save()
    return role


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class EvidencePackPermissionTests(TestCase):
    """117.43: evidence packs need `compliance_evidence` at the customer in
    addition to customer reach."""

    @classmethod
    def setUpTestData(cls):
        from accounts.models import Membership, Role, UserType
        from core.models import Organization
        cls.org = Organization.objects.create(name='EvidenceCo', slug='cep-perm')
        with_flag = _role_117_43('117.43 tech with compliance', 'tickets_view', 'compliance_evidence')
        without = _role_117_43('117.43 tech without compliance', 'tickets_view', 'assets_view', 'docs_view')

        def tech(username, role):
            u = User.objects.create_user(username, password='pw')
            p = u.profile
            p.user_type = UserType.STAFF
            p.client_scope = 'all'
            p.global_role_template = role
            p.save()
            return u
        cls.tech_with = tech('cep-tech-with', with_flag)
        cls.tech_without = tech('cep-tech-without', without)
        cust_with = _role_117_43('117.43 customer admin with', 'tickets_view', 'compliance_evidence',
                                 audience='customer')
        cust_without = _role_117_43('117.43 customer admin without', 'tickets_view', audience='customer')
        cls.cust_admin_with = User.objects.create_user('cep-cadmin-with', password='pw')
        Membership.objects.create(user=cls.cust_admin_with, organization=cls.org, role=Role.ADMIN,
                                  role_template=cust_with, is_active=True)
        cls.cust_admin_without = User.objects.create_user('cep-cadmin-without', password='pw')
        Membership.objects.create(user=cls.cust_admin_without, organization=cls.org, role=Role.ADMIN,
                                  role_template=cust_without, is_active=True)
        # The flag without an Owner / Admin membership is not enough for a
        # customer user.
        cls.cust_editor_with = User.objects.create_user('cep-ceditor-with', password='pw')
        Membership.objects.create(user=cls.cust_editor_with, organization=cls.org, role=Role.EDITOR,
                                  role_template=cust_with, is_active=True)

    def _status(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        return c.get(f'/compliance/organizations/{self.org.pk}/evidence-pack/').status_code

    def test_staff_need_the_permission(self):
        self.assertEqual(self._status(self.tech_with), 200)
        self.assertEqual(self._status(self.tech_without), 404)

    def test_customer_admin_needs_the_permission(self):
        self.assertEqual(self._status(self.cust_admin_with), 200)
        self.assertEqual(self._status(self.cust_admin_without), 404)
        self.assertEqual(self._status(self.cust_editor_with), 404)

    def test_framework_pages_share_the_gate(self):
        from compliance.views import _user_can_manage_compliance
        self.assertTrue(_user_can_manage_compliance(self.tech_with, self.org))
        self.assertFalse(_user_can_manage_compliance(self.tech_without, self.org))

    def test_simple_owner_role_keeps_access(self):
        from accounts.models import Membership, Role
        from compliance.views import _user_can_access_pack
        owner = User.objects.create_user('cep-simple-owner', password='pw')
        Membership.objects.create(user=owner, organization=self.org, role=Role.OWNER, is_active=True)
        self.assertTrue(_user_can_access_pack(owner, self.org))


class EvidencePackMigrationTests(TestCase):
    """accounts 0079: roles that reached evidence packs are granted the
    permission so nobody loses access on upgrade."""

    def test_grants_follow_previous_reach(self):
        import importlib
        from django.apps import apps
        from accounts.models import Membership, Role, RoleTemplate, UserType
        from core.models import Organization
        mig = importlib.import_module('accounts.migrations.0079_roletemplate_compliance_evidence')
        org = Organization.objects.create(name='MigCo', slug='cep-mig')
        internal = _role_117_43('117.43 mig internal', 'tickets_view')
        any_role = _role_117_43('117.43 mig any', 'tickets_view', audience='any')
        cust_admin_role = _role_117_43('117.43 mig cust admin', 'tickets_view', audience='customer')
        cust_staff_role = _role_117_43('117.43 mig cust staff', 'tickets_view', audience='customer')
        cust_unused = _role_117_43('117.43 mig cust unused', 'tickets_view', audience='customer')
        cust_editor_role = _role_117_43('117.43 mig cust editor', 'tickets_view', audience='customer')
        admin = User.objects.create_user('cep-mig-admin', password='pw')
        Membership.objects.create(user=admin, organization=org, role=Role.ADMIN,
                                  role_template=cust_admin_role, is_active=True)
        editor = User.objects.create_user('cep-mig-editor', password='pw')
        Membership.objects.create(user=editor, organization=org, role=Role.EDITOR,
                                  role_template=cust_editor_role, is_active=True)
        staff = User.objects.create_user('cep-mig-staff', password='pw')
        p = staff.profile
        p.user_type = UserType.STAFF
        p.save()
        Membership.objects.create(user=staff, organization=org, role=Role.READONLY,
                                  role_template=cust_staff_role, is_active=True)
        RoleTemplate.objects.filter(pk__in=[r.pk for r in (internal, any_role, cust_admin_role, cust_staff_role,
                                                           cust_unused, cust_editor_role)]
                                    ).update(compliance_evidence=False)
        mig.grant_to_roles_that_reached_packs(apps, None)

        def has(role):
            return RoleTemplate.objects.get(pk=role.pk).compliance_evidence
        self.assertTrue(has(internal))
        self.assertTrue(has(any_role))
        self.assertTrue(has(cust_admin_role))
        self.assertTrue(has(cust_staff_role))
        self.assertFalse(has(cust_unused))
        self.assertFalse(has(cust_editor_role))
