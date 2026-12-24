"""Quote to billing contract (roadmap 70.1): psa.quote_contracting and psa:quote_contract."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from audit.models import AuditLog
from core.models import Organization
from pricing.models import PriceBook, PriceBookItem
from psa import quote_contracting as qc
from psa.models import Contract, Quote, QuoteLineItem, QuoteSignature

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech


def _sign(q):
    QuoteSignature.objects.create(quote=q, signed_by_name='Pat', signed_by_email='pat@acme.test',
                                  signature_data='data:image/png;base64,AA', content_hash=q.content_hash(),
                                  content_json=q.content_json().decode())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QuoteToContractTests(TestCase):

    def setUp(self):
        _enable_psa_global()
        self.org = Organization.objects.create(name='Acme', slug='q2c-acme')
        self.owner = _make_msp_tech(User.objects.create_superuser('q2c-owner', 'o@msp.test', 'pw'))
        book = PriceBook.objects.create(name='Standard')

        def item(sku, freq):
            return PriceBookItem.objects.create(price_book=book, sku=sku, name=sku, default_price=D('10'),
                                                is_recurring=True, billing_frequency=freq)
        self.q = Quote.objects.create(organization=self.org, client_org=self.org, title='Managed services')
        mk = lambda desc, qty, price, pbi=None: QuoteLineItem.objects.create(  # noqa: E731
            quote=self.q, description=desc, quantity=D(qty), unit_price=D(price), price_book_item=pbi)
        self.seats = mk('Managed seats', '10', '50', item('SEAT', 'monthly'))
        self.backup = mk('Backup', '1', '25.50', item('BKP', 'monthly'))
        self.domain = mk('Domain', '1', '20', item('DOM', 'yearly'))
        self.odd = mk('Six-monthly review', '1', '300', item('REV', 'semiannual'))
        self.laptop = mk('Laptop', '1', '900')
        self.q.recompute_totals()
        self.q.save()
        _sign(self.q)
        self.q.mark_accepted(user=self.owner, create_ticket=False)

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_draft_contract_from_monthly_lines(self):
        bc, created = qc.create_contract(self.q, self.owner, [self.seats.pk, self.backup.pk],
                                         start_date=date(2027, 1, 1), term_type='annual', auto_renew=True)
        self.assertTrue(created)
        # 70.4: the lines are billed as bundled services; the period amount is their sum.
        self.assertEqual((bc.status, bc.billing_frequency, bc.effective_recurring_amount, bc.source_quote,
                          bc.client_org, bc.bill_bundle_items, bc.recurring_amount),
                         ('draft', 'monthly', D('525.50'), self.q, self.org, True, D('0')))
        self.assertEqual((bc.start_date, bc.term_type, bc.term_months, bc.auto_renew),
                         (date(2027, 1, 1), 'annual', 12, True))
        self.assertIn('Managed seats', bc.notes)
        self.assertTrue(AuditLog.objects.filter(object_type='psa.Contract', object_id=bc.pk).exists())
        # Draft only: activating still needs the signed contract document.
        self.assertFalse(bc.esign_status()['satisfied'])

    def test_idempotent(self):
        # 103.2 (2026-12-24): one contract per quote and billing frequency.
        first, _ = qc.create_contract(self.q, self.owner, [self.seats.pk])
        again, created = qc.create_contract(self.q, self.owner, [self.seats.pk, self.backup.pk])
        self.assertEqual((again, created), (first, False))
        yearly, created = qc.create_contract(self.q, self.owner, [self.domain.pk])
        self.assertTrue(created)
        self.assertEqual(yearly.billing_frequency, 'yearly')
        self.assertEqual(qc.create_contract(self.q, self.owner, [self.domain.pk]), (yearly, False))
        Contract.objects.filter(pk=first.pk).update(status='cancelled')
        third, created = qc.create_contract(self.q, self.owner, [self.seats.pk])
        self.assertTrue(created)
        self.assertEqual(third.billing_frequency, 'monthly')

    def test_refusals(self):
        cases = {
            'mixed frequencies': [self.seats.pk, self.domain.pk],
            'unsupported frequency': [self.odd.pk],
            'one-off line': [self.laptop.pk],
            'nothing chosen': [],
            'not a number': ['x'],
        }
        for name, ids in cases.items():
            with self.subTest(name), self.assertRaises(qc.QuoteContractError):
                qc.create_contract(self.q, self.owner, ids)
        self.assertFalse(Contract.objects.filter(source_quote=self.q).exists())

    def test_changed_quote_refused(self):
        Quote.objects.filter(pk=self.q.pk).update(title='Changed after signing')
        self.q.refresh_from_db()
        with self.assertRaises(qc.QuoteContractError):
            qc.create_contract(self.q, self.owner, [self.seats.pk])

    def test_view_get_and_post(self):
        c = self.client_for(self.owner)
        page = c.get(f'/psa/quotes/{self.q.pk}/contract/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'value="{self.seats.pk}"')
        self.assertNotContains(page, f'value="{self.laptop.pk}"')
        self.assertNotContains(page, f'value="{self.odd.pk}"')
        r = c.post(f'/psa/quotes/{self.q.pk}/contract/', {'line': [self.seats.pk, self.backup.pk],
                                                          'start_date': '2027-02-01', 'term_type': 'month_to_month',
                                                          'name': 'Acme managed'})
        bc = Contract.objects.get(source_quote=self.q)
        self.assertRedirects(r, f'/psa/contracts/{bc.pk}/', fetch_redirect_response=False)
        self.assertEqual((bc.name, bc.effective_recurring_amount), ('Acme managed', D('525.50')))
        self.assertContains(c.get(f'/psa/quotes/{self.q.pk}/'), 'Acme managed')
        # 103.2: the yearly line can still get its own contract; the monthly
        # lines are no longer offered.
        page = c.get(f'/psa/quotes/{self.q.pk}/contract/')
        self.assertContains(page, f'value="{self.domain.pk}"')
        self.assertNotContains(page, f'value="{self.seats.pk}"')
        c.post(f'/psa/quotes/{self.q.pk}/contract/', {'line': [self.domain.pk], 'start_date': '2027-02-01',
                                                      'term_type': 'month_to_month'})
        self.assertEqual(Contract.objects.filter(source_quote=self.q).count(), 2)
        self.assertRedirects(c.get(f'/psa/quotes/{self.q.pk}/contract/'), f'/psa/contracts/{bc.pk}/',
                             fetch_redirect_response=False)

    def test_view_needs_billing_permission(self):
        plain = _make_msp_tech(User.objects.create_user('q2c-plain', 'p@msp.test', 'pw'), explicit_role=False)
        r = self.client_for(plain).post(f'/psa/quotes/{self.q.pk}/contract/',
                                        {'line': [self.seats.pk], 'start_date': '2027-01-01'})
        self.assertIn(r.status_code, (302, 403))
        self.assertFalse(Contract.objects.filter(source_quote=self.q).exists())
