"""Consolidated business review (89.2): honest empty sections, immutable
published snapshot, customer isolation, no internal cost, staff access."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed, grant_portal
from reports import business_review as br
from reports.models import BusinessReview

START, END = date(2026, 1, 1), date(2026, 3, 31)


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


class BuilderTests(TestCase):
    def test_sections_without_data_say_so_and_show_no_figures(self):
        org = Organization.objects.create(name='Empty Co', slug='empty-co')
        content = br.build(org, title='T', period_start=START, period_end=END, summary='', recommendations='')
        by_key = {s['key']: s for s in content['sections']}
        for key in br.SOURCE_SECTIONS:
            s = by_key[key]
            self.assertTrue(s['empty'], key)
            self.assertEqual((s['kv'], s['tables']), ([], []), key)
        self.assertTrue(by_key['summary']['empty'])
        self.assertTrue(by_key['recommendations']['empty'])

    def test_contract_notes_and_rates_never_reach_the_review(self):
        from psa.models import Contract
        org = Organization.objects.create(name='Rate Co', slug='rate-co')
        c = Contract.objects.create(client_org=org, organization=org, name='Managed', status='draft',
                                start_date=START, hourly_rate=Decimal('987.65'), overage_rate=Decimal('555.55'),
                                total_hours=Decimal(10))
        Contract.objects.filter(pk=c.pk).update(status='active')
        content = br.build(org, title='T', period_start=START, period_end=END)
        text = str(content)
        self.assertIn('Managed', text)
        for secret in ('987.65', '555.55'):
            self.assertNotIn(secret, text)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReviewFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from psa.models import ClientPSASettings
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.a = Organization.objects.create(name='Rev A', slug='rev-a')
        cls.b = Organization.objects.create(name='Rev B', slug='rev-b')
        for o in (cls.a, cls.b):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
        cls.admin = User.objects.create_superuser('rev-admin', 'rev-admin@msp.test', 'pw')
        cls.ua = User.objects.create_user('rev-ua', 'ua@a.test', 'pw')
        cls.ub = User.objects.create_user('rev-ub', 'ub@b.test', 'pw')
        grant_portal(Membership.objects.create(user=cls.ua, organization=cls.a, role=Role.READONLY),
                     'customer_ticket_contributor')
        grant_portal(Membership.objects.create(user=cls.ub, organization=cls.b, role=Role.READONLY),
                     'customer_ticket_contributor')

    def _draft(self, org=None, **kw):
        return BusinessReview.objects.create(organization=org or self.a, title='Q1 review', period_start=START,
                                             period_end=END, sections=list(br.SOURCE_SECTIONS), **kw)

    def _publish(self, review):
        r = _login(self.admin).post(f'/reports/customers/{review.organization_id}/business-reviews/{review.pk}/publish/')
        self.assertEqual(r.status_code, 302)
        review.refresh_from_db()
        return review

    def test_published_review_is_frozen_and_cannot_be_edited_or_deleted(self):
        review = self._publish(self._draft(summary='All good'))
        self.assertEqual(review.status, 'published')
        self.assertTrue(review.content['sections'])
        review.summary = 'Changed afterwards'
        with self.assertRaises(ValidationError):
            review.save()
        review.refresh_from_db()
        review.content = {}
        with self.assertRaises(ValidationError):
            review.save()
        with self.assertRaises(ValidationError):
            review.delete()
        # Editing through the page is refused too.
        r = _login(self.admin).post(f'/reports/customers/{self.a.pk}/business-reviews/{review.pk}/',
                                    {'summary': 'x'})
        self.assertEqual(r.status_code, 403)
        review.refresh_from_db()
        self.assertEqual(review.summary, 'All good')

    def test_new_version_supersedes_and_old_content_is_unchanged(self):
        v1 = self._publish(self._draft(summary='first'))
        frozen = v1.content
        c = _login(self.admin)
        c.post(f'/reports/customers/{self.a.pk}/business-reviews/{v1.pk}/new-version/')
        v2 = BusinessReview.objects.get(series=v1.series, version=2)
        self.assertEqual(v2.status, 'draft')
        v2.summary = 'second'
        v2.save()
        v2 = self._publish(v2)
        v1.refresh_from_db()
        self.assertEqual((v1.status, v1.content), ('superseded', frozen))
        pc = _login(self.ua)
        self.assertEqual(pc.get(f'/portal/business-reviews/{v1.pk}/').status_code, 404)
        self.assertEqual(pc.get(f'/portal/business-reviews/{v2.pk}/').status_code, 200)

    def test_portal_sees_only_own_customers_published_reviews(self):
        pub = self._publish(self._draft(summary='A-VISIBLE'))
        draft = self._draft(summary='A-DRAFT-HIDDEN')
        other = self._publish(self._draft(org=self.b, summary='B-SECRET'))
        withdrawn = self._publish(self._draft(summary='A-WITHDRAWN'))
        _login(self.admin).post(f'/reports/customers/{self.a.pk}/business-reviews/{withdrawn.pk}/withdraw/')
        c = _login(self.ua)
        r = c.get('/portal/business-reviews/')
        self.assertContains(r, 'Q1 review')
        self.assertContains(c.get(f'/portal/business-reviews/{pub.pk}/'), 'A-VISIBLE')
        for review in (draft, other, withdrawn):
            self.assertEqual(c.get(f'/portal/business-reviews/{review.pk}/').status_code, 404)
            self.assertEqual(c.get(f'/portal/business-reviews/{review.pk}/pdf/').status_code, 404)
        self.assertNotContains(r, 'B-SECRET')

    def test_portal_pdf_for_published_review(self):
        pub = self._publish(self._draft(summary='for pdf'))
        r = _login(self.ua).get(f'/portal/business-reviews/{pub.pk}/pdf/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_customer_users_cannot_reach_the_staff_pages(self):
        c = _login(self.ua)
        base = f'/reports/customers/{self.a.pk}/business-reviews/'
        self.assertNotEqual(c.get(base).status_code, 200)  # redirected off the staff surface or refused
        r = c.post(base + 'new/', {'title': 'x'})
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(BusinessReview.objects.filter(title='x').exists())

    def test_staff_outside_reach_gets_404(self):
        from accounts.testing import full_access_role
        tech = _make_msp_tech(User.objects.create_user('rev-tech', 't@msp.test', 'pw'), global_role=full_access_role())
        profile = tech.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([self.b])
        c = _login(tech)
        self.assertEqual(c.get(f'/reports/customers/{self.a.pk}/business-reviews/').status_code, 404)

    def test_publish_is_audited_and_post_only(self):
        from audit.models import AuditLog
        draft = self._draft()
        c = _login(self.admin)
        self.assertEqual(c.get(f'/reports/customers/{self.a.pk}/business-reviews/{draft.pk}/publish/').status_code, 405)
        self._publish(draft)
        self.assertTrue(AuditLog.objects.filter(object_type='reports.BusinessReview', object_id=draft.pk,
                                                extra_data__channel='business_review').exists())

    def test_ticket_counts_come_from_the_customers_own_tickets(self):
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        base = dict(queue=Queue.objects.filter(is_active=True).first(), priority=TicketPriority.objects.first(),
                    ticket_type=TicketType.objects.filter(is_active=True).first(),
                    status=TicketStatus.objects.get(slug='new'))
        for org in (self.a, self.a, self.b):
            t = Ticket.objects.create(organization=org, subject='s', **base)
            Ticket.objects.filter(pk=t.pk).update(created_at=timezone.make_aware(
                timezone.datetime(2026, 2, 1, 12, 0)))
        content = br.build(self.a, title='T', period_start=START, period_end=END)
        sec = next(s for s in content['sections'] if s['key'] == 'tickets')
        self.assertEqual(dict(sec['kv'])['Tickets opened'], '2')
