"""Roadmap 103.2-103.7: quote packages and options, recurring / one-time
totals, margin guardrails, versioned templates, immutable revisions,
multi-party signing, expiry and reminders, decline, quote to cash."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import DeliveryOutbox, Organization, SystemSetting
from pricing.models import PriceBook, PriceBookItem
from psa import quote_contracting as qc
from psa import quote_invoicing as qi
from psa import quote_lifecycle
from psa import quote_options as qo
from psa import quote_revisions as qr
from psa.models import (
    Contract,
    PSAApproval,
    PurchaseOrder,
    Quote,
    QuoteLineItem,
    QuoteSendBlocked,
    QuoteSignature,
    QuoteTemplateVersion,
    SignedQuoteLocked,
)
from psa.models_quote_cash import QuoteTemplateImmutable

from ._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech

BROWSER = {
    'HTTP_USER_AGENT': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                       'Chrome/131.0 Safari/537.36',
    'HTTP_ACCEPT_LANGUAGE': 'en-US,en;q=0.9',
}


def _sign(q):
    return QuoteSignature.objects.create(quote=q, signed_by_name='Pat', signed_by_email='pat@acme.test',
                                         signature_data='data:image/png;base64,AA', content_hash=q.content_hash(),
                                         content_json=q.content_json().decode())


def _login(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()
    return c


def _setting(**kw):
    s = SystemSetting.get_settings()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()


class _QuoteBase(TestCase):

    def setUp(self):
        _enable_psa_global()
        self.org = Organization.objects.create(name='Acme', slug='q103-acme')
        self.owner = _make_msp_tech(User.objects.create_superuser('q103-owner', 'o@msp.test', 'pw'))
        book = PriceBook.objects.create(name='Standard')
        self.monthly = PriceBookItem.objects.create(price_book=book, sku='SEAT', name='Seat', default_price=D(10),
                                                    is_recurring=True, billing_frequency='monthly')
        self.yearly = PriceBookItem.objects.create(price_book=book, sku='DOM', name='Domain', default_price=D(10),
                                                   is_recurring=True, billing_frequency='yearly')
        self.q = Quote.objects.create(organization=self.org, client_org=self.org, title='Office refresh',
                                      valid_until=timezone.localdate() + timedelta(days=30))

    def line(self, desc, qty, price, cost=None, pbi=None, **kw):
        return QuoteLineItem.objects.create(quote=self.q, description=desc, quantity=D(qty), unit_price=D(price),
                                            unit_cost=D(cost) if cost is not None else None, price_book_item=pbi,
                                            sort_order=QuoteLineItem.objects.filter(quote=self.q).count(), **kw)

    def packages(self):
        """Good / Better / Best plus an optional add-on and an included install."""
        self.install = self.line('Installation', '1', '500', '200')
        self.good = self.line('Good: 5 seats', '5', '20', '10', pbi=self.monthly, group_name='Plan',
                              group_kind='package')
        self.better = self.line('Better: 10 seats', '10', '20', '10', pbi=self.monthly, group_name='Plan',
                                group_kind='package')
        self.best = self.line('Best: 20 seats', '20', '20', '10', pbi=self.monthly, group_name='Plan',
                              group_kind='package')
        self.addon = self.line('Backup add-on', '1', '100', '40', is_optional=True)
        self.addon_needs = self.line('Backup reporting', '1', '50', '10', is_optional=True, requires=self.addon)
        qo.apply_defaults(self.q)
        self.q.refresh_from_db()


class QuoteOptionsSelectionTests(_QuoteBase):

    def test_defaults_and_totals(self):
        self.packages()
        chosen = set(qo.selected_lines(self.q).values_list('pk', flat=True))
        self.assertEqual(chosen, {self.install.pk, self.good.pk})
        self.assertEqual(self.q.subtotal, D('600.00'))
        t = qo.totals(self.q)
        self.assertEqual((t['one_time'], [r['amount'] for r in t['recurring']]), (D('500.00'), [D('100.00')]))

    def test_customer_choice_validated_and_recorded(self):
        self.packages()
        bad = {
            'two packages': [self.install.pk, self.good.pk, self.best.pk],
            'no package': [self.install.pk],
            'included left out': [self.good.pk],
            'dependency missing': [self.install.pk, self.good.pk, self.addon_needs.pk],
            'foreign line': [self.install.pk, self.good.pk, 999999],
        }
        for name, ids in bad.items():
            with self.subTest(name), self.assertRaises(qo.SelectionError):
                qo.apply_selection(self.q, ids, recorded_by='Pat')
        qo.apply_selection(self.q, [self.install.pk, self.best.pk, self.addon.pk, self.addon_needs.pk],
                           recorded_by='Pat (sign page)')
        self.q.refresh_from_db()
        self.assertEqual(self.q.subtotal, D('1050.00'))
        self.assertEqual(self.q.selection_recorded_by, 'Pat (sign page)')
        snap = self.q.content_snapshot()
        self.assertEqual([ln['selected'] for ln in snap['lines']], [True, False, False, True, True, True])

    def test_choice_frozen_after_signing(self):
        self.packages()
        _sign(self.q)
        with self.assertRaises(qo.SelectionError):
            qo.apply_selection(self.q, [self.install.pk, self.best.pk], recorded_by='Pat')

    def test_only_selected_lines_enter_contract_invoice_po_and_project(self):
        self.packages()
        qo.apply_selection(self.q, [self.install.pk, self.better.pk, self.addon.pk], recorded_by='Pat')
        self.q.refresh_from_db()
        _sign(self.q)
        self.q.mark_accepted(user=self.owner, create_ticket=False)
        self.assertEqual({r['line'].pk for r in qc.line_rows(self.q)}, {self.install.pk, self.better.pk,
                                                                          self.addon.pk})
        with self.assertRaises(qc.QuoteContractError):
            qc.create_contract(self.q, self.owner, [self.best.pk])
        bc, _ = qc.create_contract(self.q, self.owner, [self.better.pk])
        self.assertEqual(bc.effective_recurring_amount, D('200.00'))
        with self.assertRaises(qi.QuoteInvoiceError):
            qi.create_invoice(self.q, self.owner, [self.addon_needs.pk])
        inv, _ = qi.create_invoice(self.q, self.owner, [self.install.pk, self.addon.pk])
        self.assertEqual(sorted(inv.line_items.values_list('description', flat=True)),
                         ['Backup add-on', 'Installation'])
        c = _login(self.owner, self.org)
        with self.settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False):
            c.post(f'/psa/quotes/{self.q.pk}/to-po/')
        po = PurchaseOrder.objects.get(source_quote=self.q)
        self.assertEqual(sorted(po.line_items.values_list('description', flat=True)),
                         ['Backup add-on', 'Better: 10 seats', 'Installation'])
        project = self.q.convert_to_project(user=self.owner)
        self.assertEqual(project.tasks.count(), 3)


class QuoteTotalsAndFrequencyTests(_QuoteBase):

    def test_mixed_frequencies_become_one_contract_each(self):
        seats = self.line('Seats', '10', '50', pbi=self.monthly)
        dom = self.line('Domain', '1', '20', pbi=self.yearly)
        self.line('Laptop', '1', '900')
        self.q.recompute_totals()
        t = qo.totals(self.q)
        self.assertEqual(t['one_time'], D('900.00'))
        self.assertEqual({r['frequency']: r['amount'] for r in t['recurring']},
                         {'monthly': D('500.00'), 'yearly': D('20.00')})
        _sign(self.q)
        self.q.mark_accepted(user=self.owner, create_ticket=False)
        made = qc.create_contracts_by_frequency(self.q, self.owner, [seats.pk, dom.pk])
        self.assertEqual(sorted(c.billing_frequency for c, _ in made), ['monthly', 'yearly'])
        again = qc.create_contracts_by_frequency(self.q, self.owner, [seats.pk, dom.pk])
        self.assertEqual([created for _c, created in again], [False, False])
        self.assertEqual(Contract.objects.filter(source_quote=self.q).count(), 2)
        self.assertEqual(qc.open_frequencies(self.q), [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MarginGuardrailTests(_QuoteBase):

    def setUp(self):
        super().setUp()
        _setting(quote_min_margin_pct=D(30))
        self.line('Firewall', '1', '1000', '800')   # 20 % margin
        self.q.recompute_totals()

    def test_below_minimum_blocks_sending_until_approved(self):
        m = qo.quote_margin(self.q)
        self.assertEqual((m['pct'], m['needs_approval']), (D('20.00'), True))
        self.q.status = 'sent'
        with self.assertRaises(QuoteSendBlocked):
            self.q.save()
        self.q.refresh_from_db()
        first = qo.request_send_approval(self.q, self.owner)
        self.q.refresh_from_db()
        self.assertEqual(qo.send_state(self.q)['state'], 'pending')
        first.decide(user=self.owner, approved=True, comment='strategic deal')
        self.assertEqual(qo.send_refusal(self.q), '')
        self.q.status = 'sent'
        self.q.save()
        self.assertEqual(Quote.objects.get(pk=self.q.pk).status, 'sent')

    def test_approval_bound_to_content_and_cost(self):
        qo.request_send_approval(self.q, self.owner).decide(user=self.owner, approved=True)
        self.q.refresh_from_db()
        self.assertEqual(qo.send_state(self.q)['state'], 'approved')
        QuoteLineItem.objects.filter(quote=self.q).update(unit_cost=D(900))
        self.assertEqual(qo.send_state(self.q)['state'], 'missing')

    def test_sign_page_refuses_while_unapproved(self):
        Quote.objects.filter(pk=self.q.pk).update(status='sent')
        page = Client(**BROWSER).get(f'/portal/quote/{self.q.customer_token}/sign/')
        self.assertEqual(page.status_code, 200)
        r = Client(**BROWSER).post(f'/portal/quote/{self.q.customer_token}/sign/', {
            'content_hash': page.context['content_hash'], 'signed_by_name': 'Pat',
            'signed_by_email': 'pat@acme.test', 'signature_data': 'data:image/png;base64,AA'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(QuoteSignature.objects.filter(quote=self.q).exists())

    def test_staff_send_requests_approval(self):
        c = _login(self.owner, self.org)
        with self.settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False):
            c.post(f'/psa/quotes/{self.q.pk}/edit/', {'title': self.q.title, 'client_org': self.org.pk,
                                                      'status': 'sent', 'tax_rate': '0'})
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, 'draft')
        self.assertTrue(PSAApproval.objects.filter(object_type='psa.Quote', object_id=self.q.pk,
                                                   status='pending').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CustomerSurfacesHideCostTests(_QuoteBase):

    def setUp(self):
        super().setUp()
        self.packages()
        Quote.objects.filter(pk=self.q.pk).update(status='sent')

    def test_sign_page_and_pdf_show_no_cost(self):
        page = Client(**BROWSER).get(f'/portal/quote/{self.q.customer_token}/sign/')
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        self.assertIn('Choose your options', body)
        self.assertIn('One-time charges', body)
        for word in ('Margin', 'margin', 'unit_cost', '200.00 cost'):
            self.assertNotIn(word, body)
        from psa.pdf import render_quote_pdf
        self.assertTrue(render_quote_pdf(self.q).startswith(b'%PDF'))

    def test_customer_user_sees_no_margin_on_quote_page(self):
        cust = User.objects.create_user('q103-cust', 'c@acme.test', 'pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.ADMIN, is_active=True)
        page = _login(cust, self.org).get(f'/psa/quotes/{self.q.pk}/')
        if page.status_code == 200:
            self.assertNotIn('Margin on the chosen lines', page.content.decode())
            self.assertNotIn('title="Internal: never shown to the customer"', page.content.decode())
        staff_page = _login(self.owner, self.org).get(f'/psa/quotes/{self.q.pk}/')
        self.assertContains(staff_page, 'Margin on the chosen lines')

    def test_customer_chooses_and_declines_on_sign_page(self):
        url = f'/portal/quote/{self.q.customer_token}/sign/'
        Client(**BROWSER).post(url, {'action': 'select', 'name': 'Pat',
                                     'line': [self.install.pk, self.best.pk, self.addon.pk]})
        self.q.refresh_from_db()
        self.assertEqual(self.q.subtotal, D('1000.00'))
        Client(**BROWSER).post(url, {'action': 'decline', 'reason': ''})
        self.assertEqual(Quote.objects.get(pk=self.q.pk).status, 'sent')
        Client(**BROWSER).post(url, {'action': 'decline', 'reason': 'Too expensive', 'name': 'Pat'})
        self.q.refresh_from_db()
        self.assertEqual((self.q.status, self.q.rejection_reason), ('rejected', 'Too expensive'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RevisionTests(_QuoteBase):

    def setUp(self):
        super().setUp()
        self.line('Firewall', '1', '1000', '500')
        self.q.recompute_totals()
        Quote.objects.filter(pk=self.q.pk).update(status='sent')
        self.q.refresh_from_db()

    def test_revision_of_signed_quote_needs_renewed_approval_and_signature(self):
        _sign(self.q)
        self.q.mark_accepted(user=self.owner, create_ticket=False)
        new = qr.revise(self.q, self.owner)
        self.q.refresh_from_db()
        self.assertEqual((new.revision, new.previous_revision, new.status), (2, self.q, 'draft'))
        self.assertTrue(new.quote_number.endswith('-R2'))
        self.assertEqual(self.q.status, 'accepted')
        self.assertTrue(self.q.frozen_content_hash)
        with self.assertRaises(SignedQuoteLocked):
            QuoteLineItem.objects.create(quote=self.q, description='Sneaky', quantity=1, unit_price=1)
        # The change after signing: renewed approval before sending ...
        self.assertIn('revision of a signed quote', qo.send_reasons(new))
        new.status = 'sent'
        with self.assertRaises(QuoteSendBlocked):
            new.save()
        new.refresh_from_db()
        qo.request_send_approval(new, self.owner).decide(user=self.owner, approved=True)
        new.refresh_from_db()
        new.status = 'sent'
        new.save()
        # ... and a new signature: the old one does not carry over.
        self.assertFalse(new.esign_status()['satisfied'])
        with self.assertRaises(qr.RevisionError):
            qr.revise(self.q, self.owner)

    def test_superseded_link_stops_working(self):
        new = qr.revise(self.q, self.owner)
        self.q.refresh_from_db()
        self.assertEqual(self.q.status, 'superseded')
        self.assertEqual(qr.revision_chain(new), [self.q, new])
        r = Client(**BROWSER).post(f'/portal/quote/{self.q.customer_token}/sign/', {
            'content_hash': self.q.content_hash(), 'signed_by_name': 'Pat', 'signed_by_email': 'p@a.test',
            'signature_data': 'data:image/png;base64,AA'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(QuoteSignature.objects.filter(quote=self.q).exists())


class QuoteTemplateTests(_QuoteBase):

    def test_versions_are_immutable_and_reprice(self):
        self.line('Seats', '10', '12', pbi=self.monthly, group_name='Plan', group_kind='package')
        self.line('Setup', '1', '300')
        v1 = qr.save_as_template(self.q, self.owner, name='Office refresh')
        v2 = qr.save_as_template(self.q, self.owner, template=v1.template, note='second')
        self.assertEqual((v1.version_number, v2.version_number), (1, 2))
        v1.note = 'changed'
        with self.assertRaises(QuoteTemplateImmutable):
            v1.save()
        other = Organization.objects.create(name='Globex', slug='q103-globex')
        q2 = qr.create_from_template(v2, organization=other, client_org=other, user=self.owner)
        self.assertEqual(q2.template_version, v2)
        lines = list(q2.line_items.order_by('sort_order'))
        self.assertEqual(lines[0].price_book_item, self.monthly)
        self.assertEqual(lines[0].unit_price, D('10.00'))  # re-priced from the price book
        self.assertEqual(lines[0].group_kind, 'package')
        self.assertEqual(QuoteTemplateVersion.objects.count(), 2)


class MultiPartySigningTests(_QuoteBase):

    def test_quote_signed_through_contract_document(self):
        self.line('Project', '1', '5000')
        self.q.recompute_totals()
        doc = qr.prepare_signing_document(self.q, self.owner, signers=[
            {'name': 'Pat', 'email': 'pat@acme.test'}, {'name': 'Sam', 'email': 'sam@acme.test'}],
            countersigner=self.owner)
        self.q.refresh_from_db()
        self.assertEqual(self.q.signing_document, doc)
        signers = list(doc.signers.order_by('role', 'order').values_list('role', 'order'))
        self.assertEqual(signers, [('client', 1), ('client', 2), ('internal', 1)])
        self.assertTrue(doc.require_countersignature)
        self.assertEqual(doc.signing_order, 'sequential')
        self.assertFalse(self.q.esign_status()['satisfied'])
        type(doc).objects.filter(pk=doc.pk).update(status='signed')
        self.q.refresh_from_db()
        self.assertTrue(self.q.esign_status()['satisfied'])
        Quote.objects.filter(pk=self.q.pk).update(status='sent')
        self.assertEqual(quote_lifecycle.run()['accepted'], 1)
        self.assertEqual(Quote.objects.get(pk=self.q.pk).status, 'accepted')


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class QuoteLifecycleJobTests(_QuoteBase):

    def test_expiry_and_reminders(self):
        self.line('Item', '1', '100')
        Quote.objects.filter(pk=self.q.pk).update(status='sent', valid_until=timezone.localdate() + timedelta(days=2))
        self.org.primary_contact_email = 'buyer@acme.test'
        self.org.save()
        late = Quote.objects.create(organization=self.org, client_org=self.org, title='Old', status='sent',
                                    valid_until=timezone.localdate() - timedelta(days=1))
        result = quote_lifecycle.run()
        self.assertEqual((result['expired'], result['reminders']), (1, 1))
        self.assertEqual(Quote.objects.get(pk=late.pk).status, 'expired')
        row = DeliveryOutbox.objects.get(kind='quote_reminder')
        self.assertEqual(row.payload['email'], 'buyer@acme.test')
        from core import delivery_outbox
        self.assertEqual(delivery_outbox.deliver_one(row.pk), 'delivered')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/portal/quote/', mail.outbox[0].body)
        self.assertEqual(quote_lifecycle.run()['reminders'], 0)  # once per quote

    def test_scheduler_knows_the_job(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        self.assertIn('psa_quote_lifecycle', COMMAND_TASKS)
        self.assertIn('psa_quote_lifecycle', {d['task_type'] for d in ScheduledTask.PERIODIC_COMMAND_DEFAULTS})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class QuoteToCashPageTests(_QuoteBase):

    def test_page_lists_scoped_quotes_and_refuses_customers(self):
        self.line('Item', '1', '100')
        self.q.recompute_totals()
        other = Organization.objects.create(name='Globex', slug='q103-globex2')
        Quote.objects.create(organization=other, client_org=other, title='Hidden deal')
        r = _login(self.owner, self.org).get('/psa/quotes/to-cash/')
        self.assertContains(r, self.q.quote_number)
        self.assertNotContains(r, 'Hidden deal')
        cust = User.objects.create_user('q103-cust2', 'c2@acme.test', 'pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.ADMIN, is_active=True)
        self.assertIn(_login(cust, self.org).get('/psa/quotes/to-cash/').status_code, (403, 302, 404))
