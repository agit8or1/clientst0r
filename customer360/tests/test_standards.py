"""Customer 360 technology standards (116.6) and conflict warnings (116.7)."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.models import Organization, SystemSetting
from customer360 import standards as engine
from customer360.models import StandardEntry, StandardOverride, TechnologyCategory, TechnologyStandard
from customer360.standards_section import section_context
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _make_msp_tech, _setup_seed


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


class _Base(TestCase):

    def setUp(self):
        self.laptops = TechnologyCategory.objects.get(slug='desktops-laptops')
        self.firewalls = TechnologyCategory.objects.get(slug='firewalls')
        self.org = Organization.objects.create(name='Acme Dental', slug='acme-dental')
        self.other = Organization.objects.create(name='Other Co', slug='other-co')
        # Install defaults: laptops prefer Dell, prohibit Acer; 3-year onsite warranty.
        self.default = TechnologyStandard.objects.create(
            category=self.laptops, warranty_years=3, warranty_type='onsite', replacement_months=48,
            min_ram_gb=16, min_storage_gb=256)
        StandardEntry.objects.create(standard=self.default, kind='preferred', manufacturer_name='Dell')
        StandardEntry.objects.create(standard=self.default, kind='approved', manufacturer_name='Lenovo')
        StandardEntry.objects.create(standard=self.default, kind='prohibited', manufacturer_name='Acer')
        self.fw_default = TechnologyStandard.objects.create(category=self.firewalls)
        StandardEntry.objects.create(standard=self.fw_default, kind='preferred', manufacturer_name='Fortinet')

    def check(self, org=None, **kw):
        return engine.check_product(org or self.org, **kw)

    def kinds(self, org=None, **kw):
        return sorted(f.kind for f in self.check(org, **kw))


class CategorySeedTests(TestCase):

    def test_catalog_seeded(self):
        slugs = set(TechnologyCategory.objects.values_list('slug', flat=True))
        for slug in ('desktops-laptops', 'servers', 'storage-nas', 'firewalls', 'switches', 'wireless-aps',
                     'ups', 'printers-scanners', 'monitors', 'docking-stations', 'mobile-devices',
                     'telephone-systems', 'security-cameras', 'access-control', 'operating-systems',
                     'productivity-software', 'virtualization', 'cloud-platforms', 'backup-software',
                     'endpoint-security', 'remote-access'):
            self.assertIn(slug, slugs)


class InheritanceTests(_Base):

    def test_customer_inherits_default(self):
        eff = engine.load_effective(self.org)
        self.assertEqual(eff.get(self.laptops.pk).source, 'default')
        self.assertEqual(eff.get(self.laptops.pk).standard, self.default)

    def test_customer_override_replaces_default_for_that_category_only(self):
        own = TechnologyStandard.objects.create(category=self.laptops, organization=self.org)
        StandardEntry.objects.create(standard=own, kind='preferred', manufacturer_name='HP')
        eff = engine.load_effective(self.org)
        self.assertEqual(eff.get(self.laptops.pk).source, 'customer')
        self.assertEqual(eff.get(self.laptops.pk).standard, own)
        self.assertEqual(eff.get(self.firewalls.pk).source, 'default')
        # Another customer still gets the default.
        self.assertEqual(engine.load_effective(self.other).get(self.laptops.pk).source, 'default')
        # HP is now fine for Acme, Dell is not approved there; the reverse elsewhere.
        self.assertEqual(self.kinds(text='HP EliteBook 840 3 year warranty', manufacturer='HP'), [])
        self.assertIn('not_approved', self.kinds(text='Dell Latitude 5440 laptop', manufacturer='Dell'))
        self.assertIn('not_approved', self.kinds(self.other, text='HP EliteBook laptop', manufacturer='HP'))

    def test_effective_load_is_two_queries(self):
        with CaptureQueriesContext(connection) as ctx:
            engine.load_effective(self.org)
        self.assertEqual(len(ctx.captured_queries), 2)


class CheckProductTests(_Base):

    def test_prohibited_manufacturer_by_text(self):
        findings = self.check(text='Acer Aspire 5 laptop')
        self.assertEqual(findings[0].kind, 'prohibited')
        self.assertEqual(findings[0].severity, 'danger')
        self.assertEqual(findings[0].category_id, self.laptops.pk)

    def test_prohibited_manufacturer_by_catalog_row(self):
        from hardware.models import Manufacturer
        acer = Manufacturer.objects.create(name='Acer', slug='acer')
        entry = self.default.entries.get(kind='prohibited')
        entry.manufacturer = acer
        entry.manufacturer_name = ''
        entry.save()
        self.assertIn('prohibited', self.kinds(manufacturer=acer, text='TravelMate laptop'))

    def test_preferred_product_has_only_warranty_note_when_not_stated(self):
        self.assertEqual(self.kinds(text='Dell Latitude 5440 laptop'), ['missing_warranty'])
        self.assertEqual(self.kinds(text='Dell Latitude 5440 laptop, 3 year ProSupport'), [])
        self.assertEqual(self.kinds(text='Dell Latitude 5440 laptop 1yr'), ['missing_warranty'])

    def test_not_approved_for_identified_product(self):
        from assets.models import Vendor
        from pricing.models import PriceBook, PriceBookItem
        hp = Vendor.objects.create(name='HP', slug='hp')
        book = PriceBook.objects.create(name='Main')
        item = PriceBookItem.objects.create(price_book=book, name='HP ProBook 450 laptop', sku='HP450',
                                            item_type='hardware', vendor=hp)
        findings = self.check(price_book_item=item)
        self.assertEqual(findings[0].kind, 'not_approved')
        self.assertIn('Dell', findings[0].message)

    def test_product_level_entry_beats_manufacturer(self):
        StandardEntry.objects.create(standard=self.default, kind='prohibited', manufacturer_name='Dell',
                                     product_name='Inspiron')
        self.assertIn('prohibited', self.kinds(text='Dell Inspiron 15 laptop 3 year'))
        self.assertEqual(self.kinds(text='Dell Latitude laptop 3 year'), [])

    def test_below_minimum_only_with_comparable_specs(self):
        from assets.models import EquipmentModel, Vendor
        dell = Vendor.objects.create(name='Dell', slug='dell')
        small = EquipmentModel.objects.create(vendor=dell, model_name='Latitude 3000', slug='lat-3000',
                                              equipment_type='laptop',
                                              specifications={'ram_gb': 8, 'storage_gb': '512 GB',
                                                              'warranty_years': 3})
        findings = self.check(model=small)
        self.assertEqual([f.kind for f in findings], ['below_minimum'])
        self.assertIn('RAM', findings[0].message)
        # No spec data: never "below minimum".
        bare = EquipmentModel.objects.create(vendor=dell, model_name='Latitude 7000', slug='lat-7000',
                                             equipment_type='laptop')
        self.assertNotIn('below_minimum', self.kinds(model=bare))

    def test_unknown_product_warns(self):
        findings = self.check(text='Frobnicator 3000')
        self.assertEqual([f.kind for f in findings], ['unknown'])
        self.assertFalse(findings[0].requires_approval)

    def test_unrecognised_product_in_a_category_is_unknown_not_not_approved(self):
        self.assertIn('unknown', self.kinds(text='Generic notebook 14 inch 3 year'))

    def test_exception_covers_product(self):
        StandardEntry.objects.create(standard=self.default, kind='exception', manufacturer_name='Apple',
                                     product_name='MacBook Pro', reason='Design team uses macOS')
        self.assertEqual(self.kinds(text='Apple MacBook Pro laptop', manufacturer='Apple'), [])

    def test_explicit_category_without_standard_is_quiet(self):
        self.assertEqual(self.check(category='servers', text='Anything'), [])

    def test_no_standards_no_findings(self):
        TechnologyStandard.objects.all().delete()
        self.assertEqual(self.check(text='Acer laptop'), [])


class _PageBase(_Base):

    def setUp(self):
        super().setUp()
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        _enable_psa_for(self.org)
        self.admin = User.objects.create_superuser('c360admin', 'a@x.com', 'pw')

    def role(self, name, **flags):
        return RoleTemplate.objects.create(name=name, is_system_template=False, **flags)

    def staff(self, username, org=None, **flags):
        user = _make_msp_tech(User.objects.create_user(username=username, password='pw'))
        if flags:
            Membership.objects.create(user=user, organization=org or self.org, role=Role.EDITOR,
                                      role_template=self.role(f'r-{username}', **flags), is_active=True)
        return user

    def requisition(self, *descriptions, org=None):
        from psa.models import PurchaseRequisition, PurchaseRequisitionLineItem
        pr = PurchaseRequisition.objects.create(organization=org or self.org, title='Laptops',
                                                requested_by=self.admin)
        for d in descriptions:
            PurchaseRequisitionLineItem.objects.create(requisition=pr, description=d, quantity=1,
                                                       unit_price=Decimal('900'))
        return pr

    def quote(self, *descriptions):
        from psa.models import Quote, QuoteLineItem
        q = Quote.objects.create(organization=self.org, client_org=self.org, title='Refresh',
                                 created_by=self.admin)
        for i, d in enumerate(descriptions):
            QuoteLineItem.objects.create(quote=q, sort_order=i, description=d, quantity=1,
                                         unit_price=Decimal('1000'))
        return q


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DocumentWarningTests(_PageBase):

    def test_quote_detail_shows_warning(self):
        q = self.quote('Acer Aspire laptop', 'Onsite labour 4 hours')
        r = _login(self.admin).get(reverse('psa:quote_detail', args=[q.pk]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('data-standards-warnings', html)
        self.assertIn('Acer', html)
        self.assertIn('Prohibited', html)
        self.assertNotIn('Onsite labour 4 hours</strong>', html)   # labour lines are not flagged

    def test_quote_editor_shows_warning_and_live_check(self):
        q = self.quote('Acer Aspire laptop')
        html = _login(self.admin).get(reverse('psa:quote_edit', args=[q.pk])).content.decode()
        self.assertIn('data-standards-warnings', html)
        self.assertIn('id="standards-live"', html)

    def test_requisition_and_po_pages_show_warning(self):
        from psa.models import PurchaseOrder, PurchaseOrderLineItem
        pr = self.requisition('Acer Aspire laptop')
        c = _login(self.admin)
        html = c.get(reverse('psa:requisition_detail', args=[pr.pk])).content.decode()
        self.assertIn('data-standards-warnings', html)
        po = PurchaseOrder.objects.create(organization=self.org, vendor_name='Ingram', title='Laptops')
        PurchaseOrderLineItem.objects.create(po=po, description='Acer Aspire laptop', sku='NX.123')
        html = c.get(reverse('psa:po_detail', args=[po.pk])).content.decode()
        self.assertIn('data-standards-warnings', html)
        self.assertIn('Prohibited', html)

    def test_ticket_kit_shows_warning(self):
        from psa.models import Queue, Ticket, TicketKitItem, TicketPriority, TicketStatus, TicketType
        t = Ticket.objects.create(organization=self.org, subject='New laptop', queue=Queue.objects.first(),
                                  priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
                                  status=TicketStatus.objects.filter(slug='new').first())
        TicketKitItem.objects.create(organization=self.org, ticket=t, kind='other',
                                     description='Acer Aspire laptop')
        html = _login(self.admin).get(reverse('psa:ticket_detail', args=[t.ticket_number])).content.decode()
        self.assertIn('data-standards-warnings', html)

    def test_document_check_query_count_does_not_grow_with_lines(self):
        few = self.requisition('Acer laptop', 'Dell laptop')
        many = self.requisition(*(['Acer laptop', 'Dell laptop', 'HP laptop', 'Fortinet firewall'] * 5))

        def count(pr):
            lines = list(pr.line_items.all())
            with CaptureQueriesContext(connection) as ctx:
                engine.check_subject('requisition', pr, lines)
            return len(ctx.captured_queries)
        self.assertEqual(count(few), count(many))
        self.assertLessEqual(count(many), 3)
        empty = self.requisition()
        self.assertEqual(count(empty), 0)

    def test_json_check(self):
        url = reverse('customer360:standards_check', args=[self.org.pk])
        data = _login(self.admin).get(url, {'text': 'Acer Aspire laptop'}).json()
        self.assertEqual(data['findings'][0]['kind'], 'prohibited')
        self.assertEqual(_login(self.admin).get(url).json(), {'findings': []})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OverrideTests(_PageBase):

    def setUp(self):
        super().setUp()
        self.approver = self.staff('approver', assets_view=True, procurement_view=True,
                                   procurement_create_pr=True, procurement_approve_pr=True)
        self.requester = self.staff('requester', assets_view=True, procurement_view=True,
                                    procurement_create_pr=True)
        self.pr = self.requisition('Acer Aspire laptop')
        self.finding = engine.check_subject('requisition', self.pr).findings[0]

    def post(self, user, **extra):
        data = {'subject_type': 'requisition', 'subject_id': self.pr.pk,
                'product_key': self.finding.product_key, 'finding_kind': self.finding.kind,
                'category_id': self.finding.category_id,
                'justification': 'Customer already owns Acer docks; one-off replacement.'}
        data.update(extra)
        return _login(user).post(reverse('customer360:standards_override', args=[self.org.pk]), data)

    def test_approver_records_override_with_audit(self):
        r = self.post(self.approver)
        self.assertEqual(r.status_code, 302)
        o = StandardOverride.objects.get()
        self.assertEqual(o.approved_by, self.approver)
        self.assertEqual(o.finding_kind, 'prohibited')
        self.assertEqual(o.subject_id, self.pr.pk)
        self.assertTrue(AuditLog.objects.filter(object_type='customer360.StandardOverride',
                                                object_id=o.pk, user=self.approver).exists())
        # The warning stays visible, marked accepted.
        check = engine.check_subject('requisition', self.pr)
        self.assertEqual(len(check.findings), 1)
        self.assertIsNotNone(check.findings[0].override)
        self.assertEqual(check.open_count, 0)

    def test_without_approval_permission_refused(self):
        self.assertEqual(self.post(self.requester).status_code, 403)
        self.assertFalse(StandardOverride.objects.exists())

    def test_other_customers_subject_refused(self):
        other_pr = self.requisition('Acer Aspire laptop', org=self.other)
        r = self.post(self.admin, subject_id=other_pr.pk)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(StandardOverride.objects.exists())

    def test_customer_approval_needs_reference(self):
        self.default.approval_requirement = 'customer'
        self.default.save()
        self.post(self.approver)
        self.assertFalse(StandardOverride.objects.exists())
        self.post(self.approver, customer_approval_reference='Dr. Lee, e-mail 2026-12-01')
        self.assertEqual(StandardOverride.objects.get().customer_approval_reference,
                         'Dr. Lee, e-mail 2026-12-01')

    def test_short_justification_refused(self):
        self.post(self.approver, justification='ok')
        self.assertFalse(StandardOverride.objects.exists())

    def test_approval_requirement_holds_submission_until_override(self):
        from psa.models import PurchaseRequisition
        self.default.approval_requirement = 'manager'
        self.default.save()
        c = _login(self.admin)
        c.post(reverse('psa:requisition_submit', args=[self.pr.pk]))
        self.assertEqual(PurchaseRequisition.objects.get(pk=self.pr.pk).status, 'draft')
        self.post(self.approver)
        c.post(reverse('psa:requisition_submit', args=[self.pr.pk]))
        self.assertEqual(PurchaseRequisition.objects.get(pk=self.pr.pk).status, 'submitted')

    def test_unknown_products_never_block(self):
        from psa.models import PurchaseRequisition
        self.default.approval_requirement = 'manager'
        self.default.save()
        pr = self.requisition('Generic notebook 14 inch', 'Mystery widget')
        check = engine.check_subject('requisition', pr)
        self.assertTrue(check.has_findings)          # warned
        self.assertEqual(check.blocking, [])          # never blocks
        _login(self.admin).post(reverse('psa:requisition_submit', args=[pr.pk]))
        self.assertEqual(PurchaseRequisition.objects.get(pk=pr.pk).status, 'submitted')

    def test_warn_only_standard_never_blocks(self):
        from psa.models import PurchaseRequisition
        _login(self.admin).post(reverse('psa:requisition_submit', args=[self.pr.pk]))
        self.assertEqual(PurchaseRequisition.objects.get(pk=self.pr.pk).status, 'submitted')

    def test_override_form_only_for_approvers(self):
        url = reverse('psa:requisition_detail', args=[self.pr.pk])
        self.assertIn('name="justification"', _login(self.admin).get(url).content.decode())
        self.assertTrue(engine.can_override(self.approver, self.org))
        self.assertFalse(engine.can_override(self.requester, self.org))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StandardsPageTests(_PageBase):

    def setUp(self):
        super().setUp()
        self.editor = self.staff('editor', assets_view=True, assets_edit=True)
        self.viewer = self.staff('viewer', assets_view=True)

    def test_customer_list_shows_source(self):
        TechnologyStandard.objects.create(category=self.firewalls, organization=self.org)
        html = _login(self.viewer).get(reverse('customer360:customer_standards', args=[self.org.pk])).content.decode()
        self.assertIn('Install default', html)
        self.assertIn('Customer override', html)
        self.assertIn('Dell', html)

    def test_customize_copies_default_and_revert(self):
        c = _login(self.editor)
        url = reverse('customer360:customer_standard_customize', args=[self.org.pk, self.laptops.slug])
        self.assertEqual(c.post(url).status_code, 302)
        own = TechnologyStandard.objects.get(organization=self.org, category=self.laptops)
        self.assertEqual(own.warranty_years, 3)
        self.assertEqual(sorted(own.entries.values_list('manufacturer_name', flat=True)),
                         ['Acer', 'Dell', 'Lenovo'])
        self.assertTrue(AuditLog.objects.filter(object_type='customer360.TechnologyStandard',
                                                object_id=own.pk, action='create').exists())
        # Edit the override; the default is untouched.
        edit = reverse('customer360:customer_standard_edit', args=[self.org.pk, self.laptops.slug])
        r = c.post(edit, {'warranty_years': 5, 'approval_requirement': 'manager', 'warranty_type': 'onsite'})
        self.assertEqual(r.status_code, 302)
        own.refresh_from_db()
        self.default.refresh_from_db()
        self.assertEqual((own.warranty_years, self.default.warranty_years), (5, 3))
        self.assertTrue(AuditLog.objects.filter(object_type='customer360.TechnologyStandard',
                                                object_id=own.pk, action='update').exists())
        # Add and remove an entry.
        c.post(reverse('customer360:standard_entry_add', args=[own.pk]),
               {'kind': 'preferred', 'manufacturer_name': 'HP', 'product_name': 'EliteBook'})
        hp = own.entries.get(manufacturer_name='HP')
        c.post(reverse('customer360:standard_entry_delete', args=[hp.pk]))
        self.assertFalse(own.entries.filter(pk=hp.pk).exists())
        # Revert: the default applies again.
        c.post(reverse('customer360:customer_standard_revert', args=[self.org.pk, self.laptops.slug]))
        self.assertFalse(TechnologyStandard.objects.filter(organization=self.org).exists())
        self.assertEqual(engine.load_effective(self.org).get(self.laptops.pk).source, 'default')

    def test_entry_links_catalog_rows(self):
        from hardware.models import HardwareModel, Manufacturer
        m = Manufacturer.objects.create(name='Fortinet', slug='fortinet')
        hm = HardwareModel.objects.create(manufacturer=m, model='FortiGate 60F', slug='fortigate-60f',
                                          category='firewall')
        _login(self.admin).post(reverse('customer360:standard_entry_add', args=[self.fw_default.pk]),
                                {'kind': 'approved', 'manufacturer_name': 'fortinet', 'product_name': 'FortiGate 60F'})
        entry = self.fw_default.entries.get(product_name='FortiGate 60F')
        self.assertEqual((entry.manufacturer, entry.hardware_model), (m, hm))
        self.assertEqual(self.kinds(model=hm), [])

    def test_exception_requires_reason(self):
        _login(self.admin).post(reverse('customer360:standard_entry_add', args=[self.default.pk]),
                                {'kind': 'exception', 'manufacturer_name': 'Apple'})
        self.assertFalse(self.default.entries.filter(kind='exception').exists())

    def test_viewer_cannot_edit(self):
        c = _login(self.viewer)
        url = reverse('customer360:customer_standard_customize', args=[self.org.pk, self.laptops.slug])
        self.assertEqual(c.post(url).status_code, 403)
        self.assertEqual(c.post(reverse('customer360:standard_entry_add', args=[self.default.pk]),
                                {'kind': 'preferred', 'manufacturer_name': 'HP'}).status_code, 403)

    def test_defaults_need_settings_permission(self):
        edit = reverse('customer360:standards_default_edit', args=[self.laptops.slug])
        self.assertEqual(_login(self.editor).get(reverse('customer360:standards_defaults')).status_code, 200)
        self.assertEqual(_login(self.editor).post(edit, {'warranty_years': 1, 'approval_requirement': 'none'}).status_code, 403)
        admin_staff = self.staff('settingsadmin', org_manage_settings=True, assets_view=True)
        r = _login(admin_staff).post(edit, {'warranty_years': 2, 'approval_requirement': 'none'})
        self.assertEqual(r.status_code, 302)
        self.default.refresh_from_db()
        self.assertEqual(self.default.warranty_years, 2)

    def test_customer_user_gets_404(self):
        customer = User.objects.create_user('portaluser', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN, is_active=True)
        c = _login(customer)
        for url in (reverse('customer360:customer_standards', args=[self.org.pk]),
                    reverse('customer360:standards_defaults'),
                    reverse('customer360:customer_standard_edit', args=[self.org.pk, self.laptops.slug]),
                    reverse('customer360:standards_check', args=[self.org.pk])):
            self.assertEqual(c.get(url).status_code, 404, url)

    def test_other_customer_gets_404(self):
        scoped = self.staff('scoped', assets_view=True, assets_edit=True)
        profile = scoped.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.add(self.org)
        c = _login(scoped)
        self.assertEqual(c.get(reverse('customer360:customer_standards', args=[self.org.pk])).status_code, 200)
        self.assertEqual(c.get(reverse('customer360:customer_standards', args=[self.other.pk])).status_code, 404)
        self.assertEqual(c.post(reverse('customer360:customer_standard_customize',
                                        args=[self.other.pk, self.laptops.slug])).status_code, 404)
        self.assertEqual(c.get(reverse('customer360:standards_check', args=[self.other.pk]),
                               {'text': 'Acer'}).status_code, 404)
        self.assertFalse(TechnologyStandard.objects.filter(organization=self.other).exists())

    def test_section_context(self):
        TechnologyStandard.objects.create(category=self.firewalls, organization=self.org)

        class R:
            pass
        req = R()
        req.user = self.admin
        ctx = section_context(req, self.org)['standards_section']
        self.assertEqual((ctx['customer_count'], ctx['default_count'], ctx['covered_count']), (1, 1, 2))
        customer = User.objects.create_user('portal2', password='pw')
        req.user = customer
        self.assertIsNone(section_context(req, self.org)['standards_section'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class A11yTests(_PageBase):

    def assertClean(self, html, where):
        findings = check_html(html)
        self.assertEqual(findings, [], f'{where}: {summarize(findings)}')

    def test_pages_are_a11y_clean(self):
        own = TechnologyStandard.objects.create(category=self.laptops, organization=self.org)
        StandardEntry.objects.create(standard=own, kind='prohibited', manufacturer_name='Acer')
        c = _login(self.admin)
        for url in (reverse('customer360:standards_defaults'),
                    reverse('customer360:standards_default_edit', args=[self.laptops.slug]),
                    reverse('customer360:customer_standards', args=[self.org.pk]),
                    reverse('customer360:customer_standard_edit', args=[self.org.pk, self.laptops.slug]),
                    reverse('customer360:customer_standard_edit', args=[self.org.pk, self.firewalls.slug])):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertClean(r.content.decode(), url)

    def test_warning_panel_is_a11y_clean(self):
        pr = self.requisition('Acer Aspire laptop', 'Dell laptop')
        html = _login(self.admin).get(reverse('psa:requisition_detail', args=[pr.pk])).content.decode()
        start = html.index('<section class="card mb-3 border-warning"')
        panel = html[start:html.index('</section>', start) + len('</section>')]
        self.assertIn('name="justification"', panel)
        self.assertClean(panel, 'warnings panel')
