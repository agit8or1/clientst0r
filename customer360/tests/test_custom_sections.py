"""116.23: profile templates and custom sections (customer360.custom_sections,
views_templates, register_custom) and the template's readiness standards."""
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from customer360 import custom_sections as cs
from customer360.models import (CustomerProfile, CustomerTemplate, CustomSection, CustomSectionRecord,
                                ProfileTemplate, RecordChange)
from psa.tests._base import TEST_MIDDLEWARE
from vault.models import Password

from .test_governance import EDIT, MANAGER, VIEW, C360GovBase, make_tech, web

FIELDS = """
provider | Insurance provider | text | required
policy_type | Policy type | choice | required | choices: Cyber; General
covers_ransom | Covers ransomware | boolean
ransom_limit | Ransomware limit | number | show if: covers_ransom = yes | required
portal | Portal | url
login | Portal login | credential | help: vault entry
"""


class C360FieldSpecTests(SimpleTestCase):

    def test_parse_round_trip(self):
        fields = cs.parse_fields(FIELDS)
        self.assertEqual([f['name'] for f in fields],
                         ['provider', 'policy_type', 'covers_ransom', 'ransom_limit', 'portal', 'login'])
        self.assertEqual(fields[1]['choices'], ['Cyber', 'General'])
        self.assertEqual(fields[3]['show_if'], {'field': 'covers_ransom', 'equals': 'yes'})
        self.assertEqual(cs.parse_fields(cs.fields_to_text(fields)), fields)

    def test_invalid_specs(self):
        for text, msg in [('Bad Name | x | text', 'lowercase'), ('a | A | colour', 'unknown type'),
                          ('a | A | choice', 'choices'), ('a | A | text\na | B | text', 'twice'),
                          ('a | A | text | show if: b = 1', 'not another field'), ('', 'at least one')]:
            with self.subTest(text=text):
                with self.assertRaisesMessage(cs.FieldSpecError, msg):
                    cs.parse_fields(text)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360CustomSectionTests(C360GovBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.section = CustomSection.objects.create(key='insurance', title='Cyber insurance',
                                                   fields=cs.parse_fields(FIELDS), repeatable=True)
        cls.template = ProfileTemplate.objects.create(name='Healthcare clinic', kind='healthcare',
                                                      industry='Healthcare', sections=['profile', 'custom'])
        cls.template.custom_sections.add(cls.section)
        cls.pw = Password.objects.create(organization=cls.org, title='Insurer portal', username='never-shown')
        cls.foreign_pw = Password.objects.create(organization=cls.other, title='Foreign', username='x')

    def assign(self):
        return CustomerTemplate.objects.create(organization=self.org, template=self.template)

    def test_settings_pages_need_manage_settings(self):
        self.assertEqual(web(self.tech, self.org).get(reverse('customer360:profile_templates')).status_code, 403)
        self.assertEqual(web(self.customer, self.org).get(reverse('customer360:profile_templates')).status_code, 404)
        admin = make_tech('c360cs-admin', self.org, MANAGER)
        r = web(admin, self.org).post(reverse('customer360:custom_section_new'), {
            'key': 'lab-systems', 'title': 'Lab systems', 'icon': 'fa-flask', 'fields_text': 'name | Name | text',
            'view_perm': 'assets_view', 'edit_perm': 'assets_edit', 'order': 10, 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        sec = CustomSection.objects.get(key='lab-systems')
        self.assertEqual(sec.fields[0]['type'], 'text')
        r = web(admin, self.org).post(reverse('customer360:profile_template_new'), {
            'name': 'Law office', 'kind': 'legal', 'industry': 'Legal', 'sections': ['profile'],
            'custom_sections': [sec.pk], 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        tpl = ProfileTemplate.objects.get(name='Law office')
        self.assertEqual(tpl.sections, ['profile'])
        self.assertTrue(AuditLog.objects.filter(object_type='custom_section').exists())
        r = web(admin, self.org).post(reverse('customer360:custom_section_new'), {
            'key': 'bad', 'title': 'Bad', 'icon': 'fa-x', 'fields_text': 'x | X | colour',
            'view_perm': 'assets_view', 'edit_perm': 'assets_edit', 'order': 1})
        self.assertContains(r, 'unknown type')

    def test_assigning_a_template_sets_industry_and_tucks_other_tabs(self):
        url = reverse('customer360:customer_template', args=[self.org.pk])
        self.assertEqual(web(self.tech, self.org).get(url).status_code, 403)
        self.assertEqual(web(self.customer, self.org).get(url).status_code, 404)
        r = web(self.manager, self.org).post(url, {'template': self.template.pk})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CustomerTemplate.objects.get(organization=self.org).template, self.template)
        self.assertEqual(CustomerProfile.objects.get(organization=self.org).industry, 'Healthcare')

        class Req:
            pass
        self.assertEqual(cs.template_tucked(Req(), self.org, ['profile', 'vendors', 'custom']), {'vendors'})
        self.assertEqual(cs.template_tucked(Req(), self.other, ['profile', 'vendors']), set())

    def test_records_with_conditional_and_credential_fields(self):
        self.assign()
        url = reverse('customer360:custom_record_new', args=[self.org.pk, 'insurance'])
        base = {'provider': 'Acme Mutual', 'policy_type': 'Cyber'}
        r = web(self.tech, self.org).post(url, {**base, 'covers_ransom': 'on'})
        self.assertEqual(r.status_code, 200)      # the limit is required while it is shown
        self.assertContains(r, 'This field is required.')
        r = web(self.tech, self.org).post(url, {**base, 'login': self.foreign_pw.pk})
        self.assertEqual(r.status_code, 200)      # another customer's vault entry is not a choice
        r = web(self.tech, self.org).post(url, {**base, 'ransom_limit': '5', 'login': self.pw.pk})
        self.assertEqual(r.status_code, 302)
        rec = CustomSectionRecord.objects.get(organization=self.org)
        self.assertNotIn('ransom_limit', rec.data)   # hidden conditional field keeps no value
        self.assertEqual(rec.data['login'], self.pw.pk)
        self.assertTrue(RecordChange.objects.filter(record_key='customer360.customsectionrecord',
                                                    record_id=rec.pk, action='create').exists())
        page = web(self.tech, self.org).get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=custom')
        self.assertContains(page, 'Cyber insurance')
        self.assertContains(page, 'Acme Mutual')
        self.assertContains(page, 'Insurer portal')
        self.assertNotContains(page, 'never-shown')

    def test_section_permissions_and_boundaries(self):
        self.assign()
        rec = CustomSectionRecord.objects.create(organization=self.org, section=self.section,
                                                 data={'provider': 'X', 'policy_type': 'Cyber'})
        edit = reverse('customer360:custom_record_edit', args=[self.org.pk, 'insurance', rec.pk])
        self.assertEqual(web(self.viewer, self.org).get(edit).status_code, 403)
        self.assertEqual(web(self.customer, self.org).get(edit).status_code, 404)
        self.assertEqual(web(self.tech, self.org).get(reverse('customer360:custom_record_edit',
                                                              args=[self.other.pk, 'insurance', rec.pk])).status_code,
                         404)
        # A section the customer's template does not include is not there.
        self.assertEqual(web(self.tech, self.org).get(reverse('customer360:custom_record_new',
                                                              args=[self.org.pk, 'nope'])).status_code, 404)
        # Its own view permission.
        self.section.view_perm = 'reports_view_financial'
        self.section.save()
        self.assertEqual(web(self.tech, self.org).get(edit).status_code, 404)
        delete = reverse('customer360:custom_record_delete', args=[self.org.pk, 'insurance', rec.pk])
        self.assertEqual(web(self.manager, self.org).post(delete).status_code, 302)
        self.assertFalse(CustomSectionRecord.objects.filter(pk=rec.pk).exists())

    def test_template_standards_apply_to_its_customers(self):
        from readiness.models import DocumentationStandard
        from readiness.scoring import _Data, standard_applies
        std = DocumentationStandard.objects.create(name='Clinic docs', scope='org_type', scope_value='nonexistent')
        self.template.readiness_standards.add(std)
        self.assign()
        data = _Data([self.org.pk, self.other.pk], [std])
        self.assertTrue(standard_applies(std, self.org, data))
        self.assertFalse(standard_applies(std, self.other, data))

    def test_viewer_without_flags_does_not_see_the_tab(self):
        self.assign()
        CustomSectionRecord.objects.create(organization=self.org, section=self.section, data={'provider': 'Hidden'})
        self.section.view_perm = 'reports_view_financial'
        self.section.save()
        page = web(make_tech('c360cs-v', self.org, dict(VIEW)), self.org).get(
            reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=custom')
        self.assertIn(page.status_code, (200, 404))   # no Custom tab at all for this user
        self.assertNotIn(b'Hidden', page.content)
        _unused = EDIT
