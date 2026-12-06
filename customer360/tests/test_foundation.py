"""Customer 360 foundations (Phase 116.1–116.4).

Verification metadata and its Verify action, the section registry on the
customer page, the overview profile with computed counts, contact roles, and
that every one of them refuses customer users and customers outside the
user's reach.
"""
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, RoleTemplate
from assets.models import Asset, Contact, Service
from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.models import Organization
from customer360 import sections as c360_sections
from customer360 import verification as V
from customer360.models import ContactPreference, ContactRole, CustomerProfile, CustomerTerm, RecordVerification
from locations.models import Location
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

User = get_user_model()


def _tabs(html):
    m = re.search(r'data-cw-tabs>(.*?)data-cw-more', html, re.S)
    return re.findall(r'data-key="([a-z]+)"', m.group(1)) if m else []


def _pane(html):
    """The open tab's content (the workspace pane), for the a11y check."""
    start = html.index('id="cw-pane-')
    return html[start:]


class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='C360 Acme', slug='c360-acme')
        cls.b = Organization.objects.create(name='C360 Beta', slug='c360-beta')
        cls.su = User.objects.create_superuser('c360_su', 'su@x.test', 'pw')
        # Staff with every customer in reach and a read-only global role: may
        # look, not change. (Staff with no global role and no membership keep
        # the historical full data reach, edits included.)
        cls.viewer_role = RoleTemplate.objects.create(name='C360 viewer', assets_view=True, assets_create=False,
                                                      assets_edit=False, assets_delete=False, docs_edit=False)
        cls.viewer = _make_msp_tech(User.objects.create_user('c360_viewer', 'v@x.test', 'pw'))
        cls.viewer.profile.global_role_template = cls.viewer_role
        cls.viewer.profile.save()
        # Staff whose global role edits assets, limited to Acme.
        cls.editor_role = RoleTemplate.objects.create(name='C360 editor', assets_view=True, assets_create=True,
                                                      assets_edit=True, docs_view=True, docs_edit=True)
        cls.editor = _make_msp_tech(User.objects.create_user('c360_editor', 'e@x.test', 'pw'))
        profile = cls.editor.profile
        profile.global_role_template = cls.editor_role
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([cls.a])
        # A customer user (owner of Acme): never sees Customer 360.
        cls.customer = User.objects.create_user('c360_customer', 'c@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.a, role='owner')

        cls.ca = Contact.objects.create(organization=cls.a, first_name='Ada', last_name='Acme', title='CFO')
        cls.cb = Contact.objects.create(organization=cls.b, first_name='Bob', last_name='Beta')
        cls.profile_a = CustomerProfile.objects.create(organization=cls.a, dba='Acme Co', industry='Legal')
        cls.profile_b = CustomerProfile.objects.create(organization=cls.b, dba='Beta Co')

    def login(self, user, org=None):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.pk
        s.save()

    def workspace(self, user, org, tab=None):
        self.login(user, org)
        url = reverse('accounts:organization_detail', args=[org.pk])
        return self.client.get(url + (f'?tab={tab}' if tab else ''))


# -- 116.1 verification ---------------------------------------------------------

class VerificationApiTests(Base):

    def test_unknown_until_verified(self):
        info = V.verification_for(self.profile_a)
        self.assertEqual(info.status, RecordVerification.STATUS_UNKNOWN)
        self.assertFalse(info.stale)
        self.assertIsNone(info.last_verified_at)
        self.assertEqual(info.frequency_days, 365)
        self.assertEqual(info.record_updated_at, self.profile_a.updated_at)

    def test_verify_records_who_when_source_and_customer(self):
        info = V.verify(self.profile_a, self.su, source='imported', confidence='high', note='Checked')
        row = RecordVerification.objects.get()
        self.assertEqual(row.organization, self.a)
        self.assertEqual(row.verified_by, self.su)
        self.assertEqual(row.source, 'imported')
        self.assertEqual(row.confidence, 'high')
        self.assertTrue(info.is_verified)
        self.assertEqual(info.verified_by, self.su)
        with self.assertRaises(ValueError):
            V.verify(self.profile_a, self.su, source='rumour')

    def test_stale_when_frequency_lapses(self):
        V.verify(self.profile_a, self.su, when=timezone.now() - timedelta(days=400))
        self.assertTrue(V.is_stale(self.profile_a))
        self.assertFalse(V.is_stale(self.profile_a, now=timezone.now() - timedelta(days=100)))
        self.assertEqual([r.object_id for r in V.stale_rows(self.a)], [self.profile_a.pk])
        self.assertEqual(V.stale_rows(self.b), [])
        V.configure(self.profile_a, frequency_days=0)           # never re-verify
        self.assertFalse(V.is_stale(self.profile_a))
        V.configure(self.profile_a, frequency_days=500)
        self.assertFalse(V.is_stale(self.profile_a))

    def test_mark_keeps_last_verification(self):
        V.verify(self.profile_a, self.su)
        info = V.mark(self.profile_a, RecordVerification.STATUS_NOT_APPLICABLE, self.viewer)
        self.assertEqual(info.status, 'not_applicable')
        self.assertEqual(info.verified_by, self.su)
        self.assertIsNotNone(info.last_verified_at)
        self.assertFalse(info.stale)
        with self.assertRaises(ValueError):
            V.mark(self.profile_a, 'bogus', self.su)

    def test_unregistered_model_is_refused(self):
        with self.assertRaises(LookupError):
            V.verification_for(self.ca)

    def test_bulk_lookup_is_two_queries(self):
        roles = [ContactRole.objects.create(contact=self.ca, role=r)
                 for r in (ContactRole.BILLING, ContactRole.TECHNICAL, ContactRole.EMERGENCY)]
        V.verify(roles[0], self.su)
        V.verifications_for(roles)   # warm the content type cache
        with CaptureQueriesContext(connection) as ctx:
            infos = V.verifications_for(roles)
        # The verification rows, and the pending documentation proposals (116.24).
        self.assertEqual(len(ctx.captured_queries), 2)
        self.assertEqual(infos[roles[0].pk].status, 'verified')
        self.assertEqual(infos[roles[1].pk].status, 'unknown')

    def test_documents_are_read_through_their_review_fields(self):
        from docs.models import Document
        doc = Document.objects.create(organization=self.a, title='Runbook', body='x', owner=self.su,
                                      review_interval_days=30)
        info = V.verification_for(doc)
        self.assertEqual(info.adapter, 'document')
        self.assertEqual(info.status, 'pending')
        self.assertEqual(info.owner, self.su)
        V.verify(doc, self.su)
        doc.refresh_from_db()
        self.assertIsNotNone(doc.last_reviewed_at)
        self.assertEqual(V.verification_for(doc).status, 'verified')
        self.assertFalse(RecordVerification.objects.exists())   # nothing copied
        Document.objects.filter(pk=doc.pk).update(last_reviewed_at=timezone.now() - timedelta(days=40))
        doc.refresh_from_db()
        self.assertTrue(V.is_stale(doc))
        with self.assertRaises(ValueError):
            V.mark(doc, 'not_applicable', self.su)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VerifyViewTests(Base):

    def url(self, obj):
        return reverse('customer360:verify', args=[V.model_key(obj), obj.pk])

    def test_verify_writes_audit_and_redirects_back(self):
        self.login(self.editor, self.a)
        nxt = reverse('accounts:organization_detail', args=[self.a.pk]) + '?tab=profile'
        r = self.client.post(self.url(self.profile_a), {'action': 'verify', 'source': 'manual',
                                                        'confidence': 'medium', 'next': nxt})
        self.assertRedirects(r, nxt, fetch_redirect_response=False)
        info = V.verification_for(self.profile_a)
        self.assertEqual(info.status, 'verified')
        self.assertEqual(info.verified_by, self.editor)
        log = AuditLog.objects.get(object_type='verification')
        self.assertEqual(log.organization, self.a)
        self.assertEqual(log.user, self.editor)
        self.assertEqual(log.extra_data['record'], 'customer360.customerprofile')
        self.assertEqual(log.extra_data['status'], 'verified')

    def test_mark_status_and_unverify(self):
        V.verify(self.profile_a, self.su)
        self.login(self.su)
        self.client.post(self.url(self.profile_a), {'action': 'mark', 'status': 'pending'})
        self.assertEqual(V.verification_for(self.profile_a).status, 'pending')
        self.assertEqual(AuditLog.objects.filter(object_type='verification').count(), 1)

    def test_offsite_next_is_ignored(self):
        self.login(self.su)
        r = self.client.post(self.url(self.profile_a), {'action': 'verify', 'next': 'https://evil.example/'})
        self.assertEqual(r['Location'], reverse('accounts:organization_detail', args=[self.a.pk]))

    def test_cross_customer_refusal(self):
        """The editor's scope is Acme only: Beta's records are a 404."""
        self.login(self.editor, self.a)
        r = self.client.post(self.url(self.profile_b), {'action': 'verify'})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(RecordVerification.objects.exists())

    def test_role_without_edit_permission_is_refused(self):
        self.login(self.viewer, self.a)
        r = self.client.post(self.url(self.profile_a), {'action': 'verify'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(RecordVerification.objects.exists())
        self.assertFalse(AuditLog.objects.filter(object_type='verification').exists())

    def test_customer_user_gets_404(self):
        self.login(self.customer, self.a)
        r = self.client.post(self.url(self.profile_a), {'action': 'verify'})
        self.assertEqual(r.status_code, 404)

    def test_unknown_model_and_get(self):
        self.login(self.su)
        r = self.client.post(reverse('customer360:verify', args=['assets.contact', self.ca.pk]), {'action': 'verify'})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.client.get(self.url(self.profile_a)).status_code, 405)

    def test_document_needs_the_documents_own_edit_rule(self):
        from docs.models import Document
        doc = Document.objects.create(organization=self.a, title='Runbook', body='x')
        self.login(self.su)
        r = self.client.post(self.url(doc), {'action': 'verify'})
        self.assertEqual(r.status_code, 302)
        doc.refresh_from_db()
        self.assertIsNotNone(doc.last_reviewed_at)
        with mock.patch('docs.permissions.can_edit', return_value=False):
            self.login(self.editor, self.a)
            self.assertEqual(self.client.post(self.url(doc), {'action': 'verify'}).status_code, 403)


# -- 116.2 sections ----------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SectionRegistryTests(Base):

    def test_keys_are_validated(self):
        for key in ('tickets', 'overview', 'Bad-Key', 'x', ''):
            with self.subTest(key=key), self.assertRaises(ValueError):
                c360_sections.register_section(key, 'T', 'fa-x', 'customer360/_verification_badge.html')
        with self.assertRaises(ValueError):
            c360_sections.register_section('okay', 'T', 'fa-x', 't.html', group='nowhere')

    def test_sections_appear_among_existing_tabs_with_unchanged_urls(self):
        html = self.workspace(self.su, self.a).content.decode()
        tabs = _tabs(html)
        self.assertIn('profile', tabs)
        self.assertIn('roles', tabs)
        self.assertEqual(tabs.index('profile'), tabs.index('overview') + 1)
        self.assertGreater(tabs.index('roles'), tabs.index('contacts'))
        base = reverse('accounts:organization_detail', args=[self.a.pk])
        for key in ('tickets', 'assets', 'contacts', 'documents', 'activity'):
            if key in tabs:
                self.assertIn(f'href="{base}?tab={key}"', html)
        self.assertIn(f'href="{base}?tab=profile"', html)
        self.assertIn('data-group="profile"', html)
        for key in ('contacts', 'activity', 'members'):
            self.assertEqual(self.workspace(self.su, self.a, key).status_code, 200, key)

    def test_customer_user_never_sees_sections(self):
        r = self.workspace(self.customer, self.a)
        self.assertEqual(r.status_code, 200)
        tabs = _tabs(r.content.decode())
        self.assertNotIn('profile', tabs)
        self.assertNotIn('roles', tabs)
        for key in ('profile', 'roles'):
            self.assertEqual(self.workspace(self.customer, self.a, key).status_code, 404)

    def test_section_needs_data_or_a_create_action(self):
        empty = Organization.objects.create(name='C360 Empty', slug='c360-empty')
        # The viewer may not edit: no profile, no role rows -> no sections.
        tabs = _tabs(self.workspace(self.viewer, empty).content.decode())
        self.assertNotIn('profile', tabs)
        self.assertNotIn('roles', tabs)
        self.assertEqual(self.workspace(self.viewer, empty, 'profile').status_code, 404)
        # Data appears -> visible to the viewer, read-only.
        CustomerProfile.objects.create(organization=empty, industry='Retail')
        c = Contact.objects.create(organization=empty, first_name='Eve', last_name='E')
        ContactRole.objects.create(contact=c, role=ContactRole.BILLING)
        tabs = _tabs(self.workspace(self.viewer, empty).content.decode())
        self.assertIn('profile', tabs)
        self.assertIn('roles', tabs)
        html = self.workspace(self.viewer, empty, 'profile').content.decode()
        self.assertNotIn(reverse('customer360:profile_edit', args=[empty.pk]), html)
        # A superuser may create the profile -> visible with no data.
        other = Organization.objects.create(name='C360 Fresh', slug='c360-fresh')
        self.assertIn('profile', _tabs(self.workspace(self.su, other).content.decode()))

    def test_inactive_customer_shows_no_sections(self):
        """As for the built-in data tabs: a customer the user cannot switch
        to (inactive) shows its record only."""
        Organization.objects.filter(pk=self.a.pk).update(is_active=False)
        r = self.workspace(self.su, self.a)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('profile', _tabs(r.content.decode()))
        self.assertEqual(self.workspace(self.su, self.a, 'profile').status_code, 404)

    def test_only_the_open_sections_context_runs(self):
        context = mock.Mock(return_value={})
        visible = mock.Mock(return_value=True)
        c360_sections.register_section('probe', 'Probe', 'fa-flask', 'customer360/_verification_badge.html',
                                       order=300, visible=visible, context=context, group='quality')
        self.addCleanup(c360_sections.unregister_section, 'probe')
        r = self.workspace(self.su, self.a)
        self.assertIn('probe', _tabs(r.content.decode()))
        self.assertTrue(visible.called)
        context.assert_not_called()
        self.workspace(self.su, self.a, 'profile')
        context.assert_not_called()
        r = self.workspace(self.su, self.a, 'probe')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(context.call_count, 1)

    def test_broken_visibility_rule_hides_section_only(self):
        c360_sections.register_section('broken', 'Broken', 'fa-bug', 'customer360/_verification_badge.html',
                                       visible=mock.Mock(side_effect=RuntimeError('boom')), group='quality')
        self.addCleanup(c360_sections.unregister_section, 'broken')
        with self.assertLogs('customer360.sections', level='ERROR'):
            r = self.workspace(self.su, self.a)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('broken', _tabs(r.content.decode()))


# -- 116.3 overview ------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OverviewTests(Base):

    def test_counts_are_computed_from_assets_and_locations(self):
        for name, kind in (('pc1', 'desktop'), ('nb1', 'laptop'), ('ws1', 'workstation'),
                           ('srv1', 'server'), ('srv2', 'server'), ('fw1', 'firewall')):
            Asset.objects.create(organization=self.a, name=name, asset_type=kind)
        Asset.objects.create(organization=self.b, name='beta-srv', asset_type='server')
        Location.objects.create(organization=self.a, name='HQ')
        Location.objects.create(organization=self.a, name='Old office', status='closed')
        shared = Location.objects.create(name='Colo', is_shared=True)
        shared.associated_organizations.add(self.a)
        html = self.workspace(self.su, self.a, 'profile').content.decode()
        self.assertIn('data-c360-count="workstations">3<', html)
        self.assertIn('data-c360-count="servers">2<', html)
        self.assertIn('data-c360-count="locations">2<', html)
        self.assertIn('data-c360-count="employees">—<', html)
        self.assertFalse(hasattr(CustomerProfile, 'workstation_count'))

    def test_critical_services_technicians_and_hours(self):
        from psa.models import CustomerTechnicianPreference
        Service.objects.create(organization=self.a, name='Practice management', criticality='critical')
        Service.objects.create(organization=self.a, name='Coffee machine', criticality='low')
        Service.objects.create(organization=self.b, name='Beta ERP', criticality='critical')
        tech = _make_msp_tech(User.objects.create_user('c360_tech2', 't2@x.test', 'pw', first_name='Tina',
                                                       last_name='Tech'))
        CustomerTechnicianPreference.objects.create(organization=self.a, technician=tech, kind='preferred')
        html = self.workspace(self.su, self.a, 'profile').content.decode()
        self.assertIn('Practice management', html)
        self.assertNotIn('Coffee machine', html)
        self.assertNotIn('Beta ERP', html)
        self.assertIn('Tina Tech', html)
        self.assertIn('data-c360="customer-hours">Not configured', html)

    def test_profile_edit_creates_and_audits(self):
        fresh = Organization.objects.create(name='C360 New', slug='c360-new')
        self.login(self.su)
        url = reverse('customer360:profile_edit', args=[fresh.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {'dba': 'New Co', 'industry': 'Dental', 'business_type': 'llc',
                                   'employee_count': '42', 'special_instructions': 'Call before onsite.',
                                   'account_manager': ''})
        self.assertEqual(r.status_code, 302)
        p = CustomerProfile.objects.get(organization=fresh)
        self.assertEqual((p.dba, p.employee_count, p.updated_by), ('New Co', 42, self.su))
        self.assertTrue(AuditLog.objects.filter(object_type='customer_profile', organization=fresh,
                                                action='create').exists())
        html = self.workspace(self.su, fresh, 'profile').content.decode()
        self.assertIn('data-c360-count="employees">42<', html)
        self.assertIn('Call before onsite.', html)

    def test_profile_edit_permissions(self):
        url = reverse('customer360:profile_edit', args=[self.a.pk])
        self.login(self.viewer, self.a)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.login(self.customer, self.a)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.login(self.editor, self.a)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse('customer360:profile_edit', args=[self.b.pk])).status_code, 404)

    def test_terms_add_and_delete_are_scoped(self):
        self.login(self.editor, self.a)
        self.client.post(reverse('customer360:term_add', args=[self.a.pk]), {'term': 'The Annex', 'meaning': 'Building B'})
        term = CustomerTerm.objects.get(organization=self.a)
        r = self.client.post(reverse('customer360:term_add', args=[self.a.pk]), {'term': 'the annex', 'meaning': 'dup'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CustomerTerm.objects.count(), 1)
        beta_term = CustomerTerm.objects.create(organization=self.b, term='Beta', meaning='x')
        # Beta's term through Acme's URL, and through Beta's URL (out of scope): both 404.
        self.assertEqual(self.client.post(reverse('customer360:term_delete', args=[self.a.pk, beta_term.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('customer360:term_delete', args=[self.b.pk, beta_term.pk])).status_code, 404)
        self.client.post(reverse('customer360:term_delete', args=[self.a.pk, term.pk]))
        self.assertFalse(CustomerTerm.objects.filter(pk=term.pk).exists())
        self.assertEqual(AuditLog.objects.filter(object_type='customer_term').count(), 2)


# -- 116.4 contact roles ----------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ContactRoleTests(Base):

    def test_role_takes_the_contacts_customer(self):
        r = ContactRole(contact=self.ca, role=ContactRole.BILLING, organization=self.b)
        r.save()
        self.assertEqual(r.organization, self.a)

    def test_edit_roles_and_channel(self):
        self.login(self.editor, self.a)
        url = reverse('customer360:contact_roles', args=[self.a.pk, self.ca.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {'roles': [ContactRole.BILLING, ContactRole.DECISION_MAKER],
                                   'preferred_channel': 'email', 'preference_note': 'Mornings only'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(set(ContactRole.objects.filter(contact=self.ca).values_list('role', flat=True)),
                         {ContactRole.BILLING, ContactRole.DECISION_MAKER})
        pref = ContactPreference.objects.get(contact=self.ca)
        self.assertEqual((pref.preferred_channel, pref.note, pref.organization), ('email', 'Mornings only', self.a))
        log = AuditLog.objects.get(object_type='contact_roles')
        self.assertEqual(log.extra_data['added'], ['billing', 'decision_maker'])
        self.client.post(url, {'roles': [ContactRole.BILLING], 'preferred_channel': 'email',
                               'preference_note': 'Mornings only'})
        self.assertEqual(list(ContactRole.objects.filter(contact=self.ca).values_list('role', flat=True)),
                         [ContactRole.BILLING])
        html = self.workspace(self.editor, self.a, 'roles').content.decode()
        self.assertIn('data-role="billing"', html)
        self.assertIn('Ada', html)
        self.assertIn('E-mail', html)

    def test_contact_of_another_customer_is_refused(self):
        self.login(self.su)
        r = self.client.get(reverse('customer360:contact_roles', args=[self.a.pk, self.cb.pk]))
        self.assertEqual(r.status_code, 404)
        self.login(self.editor, self.a)
        r = self.client.post(reverse('customer360:contact_roles', args=[self.b.pk, self.cb.pk]),
                             {'roles': [ContactRole.BILLING]})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(ContactRole.objects.exists())

    def test_viewer_and_customer_cannot_edit(self):
        url = reverse('customer360:contact_roles', args=[self.a.pk, self.ca.pk])
        self.login(self.viewer, self.a)
        self.assertEqual(self.client.post(url, {'roles': ['billing']}).status_code, 403)
        self.login(self.customer, self.a)
        self.assertEqual(self.client.post(url, {'roles': ['billing']}).status_code, 404)
        self.assertFalse(ContactRole.objects.exists())

    def test_role_verification_badge(self):
        role = ContactRole.objects.create(contact=self.ca, role=ContactRole.EMERGENCY)
        V.verify(role, self.su, when=timezone.now() - timedelta(days=200))   # 180-day default
        html = self.workspace(self.su, self.a, 'roles').content.decode()
        self.assertIn(f'data-verification="customer360.contactrole:{role.pk}"', html)
        self.assertIn('data-stale="1"', html)
        self.assertIn(reverse('customer360:verify', args=['customer360.contactrole', role.pk]), html)


# -- accessibility -----------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AccessibilityTests(Base):

    def test_sections_and_forms_have_labelled_controls(self):
        CustomerTerm.objects.create(organization=self.a, term='Annex', meaning='Building B')
        role = ContactRole.objects.create(contact=self.ca, role=ContactRole.BILLING)
        V.verify(self.profile_a, self.su)
        V.verify(role, self.su)
        problems = {}
        for tab in ('profile', 'roles'):
            r = self.workspace(self.su, self.a, tab)
            self.assertEqual(r.status_code, 200)
            found = check_html(_pane(r.content.decode()))
            if found:
                problems[tab] = found
        for url in (reverse('customer360:profile_edit', args=[self.a.pk]),
                    reverse('customer360:contact_roles', args=[self.a.pk, self.ca.pk])):
            html = self.client.get(url).content.decode()
            found = check_html(html[html.index('<form method="post" class="card"'):])
            if found:
                problems[url] = found
        self.assertEqual(problems, {}, '\n'.join(f'{k}\n{summarize(v)}' for k, v in problems.items()))
