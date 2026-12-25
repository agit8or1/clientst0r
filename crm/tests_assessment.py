"""CRM assessments, estimates and opportunity_to_quote (roadmap 97 / 98 first slice)."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from core.models import Organization
from crm import assessment_services as svc
from crm.models import Opportunity
from crm.models_assessment import (
    Assessment,
    AssessmentAnswer,
    AssessmentRule,
    AssessmentServiceMap,
    AssessmentTemplate,
    TemplateLocked,
)
from pricing.models import PriceBook, PriceBookItem
from psa.models import Quote
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def _client(user, org):
    c = Client()
    c.force_login(user)
    s = c.session
    s['current_organization_id'] = org.pk
    s.save()
    return c


def _main(response):
    """The page body after the heading, without the shared layout."""
    html = response.content.decode()
    return html.split('<h1 class="h4">', 1)[1].split('</main>', 1)[0][:6000]


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.msp = Organization.objects.create(name='MSP A', slug='asmt-msp-a')
        cls.other_msp = Organization.objects.create(name='MSP B', slug='asmt-msp-b')
        cls.prospect = Organization.objects.create(name='Prospect', slug='asmt-prospect')
        cls.owner = _make_msp_tech(User.objects.create_user('asmt-owner', 'o@x.test', 'pw'))
        Membership.objects.create(user=cls.owner, organization=cls.msp, role=Role.OWNER)
        cls.viewer = _make_msp_tech(User.objects.create_user('asmt-viewer', 'v@x.test', 'pw'))
        Membership.objects.create(user=cls.viewer, organization=cls.msp, role=Role.READONLY)
        cls.intruder = _make_msp_tech(User.objects.create_user('asmt-intruder', 'i@x.test', 'pw'))
        Membership.objects.create(user=cls.intruder, organization=cls.other_msp, role=Role.OWNER)
        cls.opp = Opportunity.objects.create(
            organization=cls.msp, client_org=cls.prospect, name='Prospect deal', stage='proposal')
        cls.book = PriceBook.objects.create(name='Std', is_default=True)
        cls.edr = PriceBookItem.objects.create(
            price_book=cls.book, name='EDR', sku='EDR', default_price=Decimal('7.35'), cost=Decimal('2.10'))
        cls.tpl = svc.install_starter_template(cls.msp, cls.owner)
        AssessmentServiceMap.objects.create(
            organization=cls.msp, service_key='managed-endpoint', price_book_item=cls.edr)

    def make_assessment(self, answers=None):
        a = Assessment.objects.create(
            organization=self.msp, opportunity=self.opp, template=self.tpl, title='T', created_by=self.owner)
        for k, v in (answers or {}).items():
            AssessmentAnswer.objects.create(assessment=a, question_key=k, value=v)
        return a


class TemplateVersioningTests(Base):
    def test_unused_template_is_editable_and_used_template_is_locked(self):
        tpl = AssessmentTemplate.objects.create(organization=self.msp, slug='x', name='X', sections=[])
        tpl.name = 'Y'
        tpl.save()
        Assessment.objects.create(organization=self.msp, opportunity=self.opp, template=tpl, title='a')
        tpl.refresh_from_db()
        self.assertTrue(tpl.is_locked)
        tpl.sections = [{'key': 's', 'title': 'S', 'questions': []}]
        with self.assertRaises(TemplateLocked):
            tpl.save()
        with self.assertRaises(TemplateLocked):
            tpl.delete()

    def test_rules_of_a_used_template_are_immutable(self):
        self.make_assessment()
        rule = self.tpl.rules.first()
        rule.title = 'changed'
        with self.assertRaises(TemplateLocked):
            rule.save()
        with self.assertRaises(TemplateLocked):
            rule.delete()
        with self.assertRaises(TemplateLocked):
            AssessmentRule.objects.create(template=self.tpl, key='new', title='n', question_key='mfa')

    def test_new_version_copies_rules_and_is_editable(self):
        self.make_assessment()
        v2 = self.tpl.new_version(self.owner)
        self.assertEqual(v2.version, self.tpl.version + 1)
        self.assertEqual(v2.rules.count(), self.tpl.rules.count())
        self.assertFalse(v2.is_locked)
        v2.name = 'Renamed'
        v2.save()
        self.tpl.refresh_from_db()
        self.assertNotEqual(self.tpl.name, 'Renamed')


class EstimateTests(Base):
    def test_unknown_answer_is_never_healthy_and_findings_follow_rules(self):
        a = self.make_assessment({'mfa': 'unknown', 'endpoint_protection': 'yes', 'backup': 'no'})
        keys = {f.rule_key for f in svc.evaluate_findings(a)}
        self.assertIn('no-mfa', keys)
        self.assertIn('no-backup', keys)
        self.assertNotIn('no-edr', {k for k in keys if k == 'no-edr'})

    def test_quantity_from_answer_and_decimal_total(self):
        a = self.make_assessment({'endpoint_protection': 'no', 'workstations': '37'})
        svc.evaluate_findings(a)
        est = svc.build_estimate(a, self.owner)
        line = est.lines.get(description__startswith='Managed endpoint')
        self.assertEqual(line.quantity, Decimal('37.00'))
        self.assertEqual(line.unit_price, Decimal('7.35'))
        self.assertEqual(line.line_total, Decimal('271.95'))
        self.assertIsInstance(est.total, Decimal)
        self.assertEqual(est.total, Decimal('271.95'))

    def test_unmapped_services_stay_unpriced_not_zero(self):
        a = self.make_assessment({'mfa': 'no', 'users': '10'})
        svc.evaluate_findings(a)
        est = svc.build_estimate(a, self.owner)
        line = est.lines.get(description__startswith='MFA')
        self.assertIsNone(line.unit_price)
        self.assertTrue(line.note)
        self.assertEqual(est.unpriced_count, est.lines.filter(unit_price__isnull=True).count())
        self.assertGreater(est.unpriced_count, 1)  # unanswered questions are never treated as healthy
        self.assertEqual(est.total, Decimal('7.35'))  # only the mapped line; unpriced lines add nothing

    def test_excluded_findings_are_not_priced(self):
        a = self.make_assessment({'endpoint_protection': 'no', 'workstations': '5'})
        svc.evaluate_findings(a)
        a.findings.update(included=False)
        self.assertEqual(svc.build_estimate(a).lines.count(), 0)

    def test_number_validation(self):
        q = {'type': 'number'}
        self.assertEqual(svc.normalize_value(q, 'Unknown')[0], 'unknown')
        self.assertTrue(svc.normalize_value(q, '-4')[1])
        self.assertTrue(svc.normalize_value(q, 'NaN')[1])
        self.assertEqual(svc.normalize_value(q, '12')[0], '12')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConversionTests(Base):
    def _estimate(self):
        a = self.make_assessment({'endpoint_protection': 'no', 'workstations': '10', 'mfa': 'no', 'users': '4'})
        svc.evaluate_findings(a)
        return svc.build_estimate(a, self.owner)

    def test_converts_selected_items_only_to_draft_quote(self):
        est = self._estimate()
        priced = est.lines.get(unit_price__isnull=False)
        c = _client(self.owner, self.msp)
        r = c.post(reverse('crm:assessment_estimate_to_quote', args=[est.pk]), {'line': [priced.pk]})
        self.assertEqual(r.status_code, 302)
        self.opp.refresh_from_db()
        q = self.opp.quote
        self.assertEqual(q.status, 'draft')
        self.assertIsNone(q.sent_at)
        self.assertEqual(q.line_items.count(), 1)
        li = q.line_items.get()
        self.assertEqual((li.quantity, li.unit_price), (Decimal('10.00'), Decimal('7.35')))
        self.assertEqual(q.subtotal, Decimal('73.50'))

    def test_unselected_lines_are_not_added(self):
        est = self._estimate()
        c = _client(self.owner, self.msp)
        c.post(reverse('crm:assessment_estimate_to_quote', args=[est.pk]), {})
        self.opp.refresh_from_db()
        self.assertEqual(self.opp.quote.line_items.count(), 0)

    def test_second_conversion_is_refused(self):
        est = self._estimate()
        c = _client(self.owner, self.msp)
        c.post(reverse('crm:assessment_estimate_to_quote', args=[est.pk]), {'line': [est.lines.first().pk]})
        c.post(reverse('crm:assessment_estimate_to_quote', args=[est.pk]), {})
        self.assertEqual(Quote.objects.count(), 1)

    def test_viewer_cannot_convert(self):
        est = self._estimate()
        r = _client(self.viewer, self.msp).post(reverse('crm:assessment_estimate_to_quote', args=[est.pk]), {})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Quote.objects.count(), 0)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OpportunityToQuoteTests(Base):
    def test_drafts_empty_quote_and_links_it(self):
        r = _client(self.owner, self.msp).post(reverse('crm:opportunity_to_quote', args=[self.opp.pk]))
        self.assertEqual(r.status_code, 302)
        self.opp.refresh_from_db()
        self.assertEqual(self.opp.quote.status, 'draft')
        self.assertEqual(self.opp.quote.client_org, self.prospect)
        self.assertEqual(self.opp.quote.title, 'Prospect deal')

    def test_requires_post(self):
        r = _client(self.owner, self.msp).get(reverse('crm:opportunity_to_quote', args=[self.opp.pk]))
        self.assertEqual(r.status_code, 405)

    def test_existing_quote_is_not_replaced(self):
        c = _client(self.owner, self.msp)
        c.post(reverse('crm:opportunity_to_quote', args=[self.opp.pk]))
        c.post(reverse('crm:opportunity_to_quote', args=[self.opp.pk]))
        self.assertEqual(Quote.objects.count(), 1)

    def test_other_msp_cannot_convert(self):
        r = _client(self.intruder, self.other_msp).post(reverse('crm:opportunity_to_quote', args=[self.opp.pk]))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(Quote.objects.count(), 0)

    def test_viewer_is_forbidden(self):
        r = _client(self.viewer, self.msp).post(reverse('crm:opportunity_to_quote', args=[self.opp.pk]))
        self.assertEqual(r.status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class IsolationAndViewTests(Base):
    def test_other_msp_gets_404_everywhere(self):
        a = self.make_assessment({'endpoint_protection': 'no', 'workstations': '2'})
        svc.evaluate_findings(a)
        est = svc.build_estimate(a)
        c = _client(self.intruder, self.other_msp)
        for name, arg in (('assessment_detail', a.pk), ('assessment_report', a.pk),
                          ('assessment_summary', a.pk), ('assessment_summary_pdf', a.pk),
                          ('assessment_estimate', est.pk)):
            self.assertEqual(c.get(reverse(f'crm:{name}', args=[arg])).status_code, 404, name)
        for name, arg in (('assessment_save', a.pk), ('assessment_evaluate', a.pk),
                          ('assessment_estimate_create', a.pk)):
            self.assertEqual(c.post(reverse(f'crm:{name}', args=[arg])).status_code, 404, name)

    def test_template_from_another_msp_cannot_be_used(self):
        foreign = svc.install_starter_template(self.other_msp)
        r = _client(self.owner, self.msp).post(
            reverse('crm:assessment_create', args=[self.opp.pk]), {'template': foreign.pk})
        self.assertEqual(r.status_code, 404)

    def test_save_answers_records_provenance_and_rejects_bad_evidence(self):
        a = self.make_assessment()
        c = _client(self.owner, self.msp)
        c.post(reverse('crm:assessment_save', args=[a.pk]), {
            'a__workstations': '12', 'by__workstations': 'Pat (office manager)',
            'src__workstations': 'inventory_import', 'ver__workstations': 'verified',
            'a__mfa': 'unknown',
            'ev__backup': SimpleUploadedFile('x.exe', b'MZ'), 'a__backup': 'yes',
        })
        ans = a.answers.get(question_key='workstations')
        self.assertEqual((ans.value, ans.source, ans.verification), ('12', 'inventory_import', 'verified'))
        self.assertEqual(ans.recorded_by, self.owner)
        self.assertEqual(a.answers.get(question_key='mfa').value, 'unknown')
        self.assertFalse(a.answers.filter(question_key='backup').exists())

    def test_evidence_upload_and_download(self):
        a = self.make_assessment()
        c = _client(self.owner, self.msp)
        c.post(reverse('crm:assessment_save', args=[a.pk]), {
            'a__backup': 'yes', 'ev__backup': SimpleUploadedFile('proof.txt', b'ok')})
        r = c.get(reverse('crm:assessment_evidence', args=[a.pk, 'backup']))
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])
        self.assertEqual(_client(self.intruder, self.other_msp).get(
            reverse('crm:assessment_evidence', args=[a.pk, 'backup'])).status_code, 404)

    def test_customer_summary_and_pdf_carry_no_cost_or_internal_notes(self):
        a = self.make_assessment({'endpoint_protection': 'no', 'workstations': '3'})
        svc.evaluate_findings(a)
        a.findings.update(internal_notes='SECRET-MARGIN-NOTE')
        svc.build_estimate(a, self.owner)
        c = _client(self.owner, self.msp)
        html = _main(c.get(reverse('crm:assessment_summary', args=[a.pk])))
        self.assertIn('22.05', html)
        for forbidden in ('2.10', 'SECRET-MARGIN-NOTE', 'cost', 'margin'):
            self.assertNotIn(forbidden, html)
        pdf = c.get(reverse('crm:assessment_summary_pdf', args=[a.pk]))
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF'))
        self.assertNotIn('unit_cost', svc.customer_summary(a)['lines'][0])

    def test_staff_report_hides_cost_without_permission(self):
        a = self.make_assessment({'endpoint_protection': 'no', 'workstations': '3'})
        svc.evaluate_findings(a)
        est = svc.build_estimate(a)
        self.assertEqual(est.lines.get(description__startswith='Managed endpoint').unit_cost, Decimal('2.10'))
        url = reverse('crm:assessment_report', args=[a.pk])
        viewer_html = _main(_client(self.viewer, self.msp).get(url))
        self.assertIn('7.35', viewer_html)
        self.assertNotIn('2.10', viewer_html)
        self.assertNotIn('Unit cost', viewer_html)
        self.assertIn('2.10', _main(_client(self.owner, self.msp).get(url)))

    def test_post_requires_csrf_token(self):
        a = self.make_assessment()
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.owner)
        s = c.session
        s['current_organization_id'] = self.msp.pk
        s.save()
        self.assertEqual(c.post(reverse('crm:assessment_evaluate', args=[a.pk])).status_code, 403)

    def test_end_to_end_pages_render(self):
        c = _client(self.owner, self.msp)
        r = c.post(reverse('crm:assessment_create', args=[self.opp.pk]), {'template': self.tpl.pk})
        a = Assessment.objects.get()
        self.assertRedirects(r, reverse('crm:assessment_detail', args=[a.pk]))
        self.assertEqual(c.get(reverse('crm:assessment_detail', args=[a.pk])).status_code, 200)
        self.assertEqual(c.get(reverse('crm:assessment_templates')).status_code, 200)
        self.assertEqual(c.get(reverse('crm:assessment_service_map')).status_code, 200)
        self.assertEqual(c.get(reverse('crm:opportunity_detail', args=[self.opp.pk])).status_code, 200)
