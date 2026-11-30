"""Linking a signed contract document (an amendment) to an existing PSA
billing contract (roadmap 65.15): contracts.services.link_billing_contract."""
from datetime import date

from contracts import services
from contracts.models import ContractDocument as D, ContractEvent
from psa.models import Contract

from .base import ContractTestCase, links_in_outbox, make_org, make_staff


class BillingLinkTests(ContractTestCase):

    def signed(self, c=None):
        c = c or self.new_contract()
        self.issue_and_send(c)
        inv = c.invitations.get()
        cl, _ = self.signer_client(links_in_outbox()[-1])
        self.sign_post(cl, inv)
        c.refresh_from_db()
        self.assertEqual(c.status, D.SIGNED)
        return c

    def billing(self, org=None, **kw):
        org = org or self.org
        return Contract.objects.create(organization=org, client_org=org, name=kw.pop('name', 'MSA billing'),
                                       status=kw.pop('status', 'active'), contract_type='managed_services',
                                       start_date=date(2026, 1, 1), **kw)

    def test_links_amendment_to_the_original_billing_contract(self):
        original = self.signed()
        bc = services.create_billing_contract(original, self.staff)
        other = self.billing(name='Other')
        amendment = services.amend(original, self.staff)
        from contracts.content import normalize_sections
        amendment.sections = normalize_sections([
            {'title': 'Amendment', 'type': 'text', 'body': '<p>Ten more users.</p>'},
            {'title': 'Signatures', 'type': 'signatures', 'body': ''}])
        amendment.save()
        self.signed(amendment)
        # the original's billing contract is offered first
        self.assertEqual(services.billing_link_candidates(amendment)[0].pk, bc.pk)
        self.assertIn(other.pk, [b.pk for b in services.billing_link_candidates(amendment)])
        linked, _diff = services.link_billing_contract(amendment, bc.pk, self.staff)
        amendment.refresh_from_db()
        self.assertEqual((linked.pk, amendment.billing_contract_id), (bc.pk, bc.pk))
        self.assertTrue(ContractEvent.objects.filter(contract=amendment, kind='billing_linked').exists())
        self.assertIn(amendment.pk, [d.pk for d in bc.signed_documents()])

    def test_refuses_other_customer_closed_unsigned_or_already_linked(self):
        other_org = make_org('Globex', 'g@globex.test')
        foreign = self.billing(org=other_org)
        cancelled = self.billing(status='cancelled')
        draft_doc = self.new_contract(title='Not signed')
        ok = self.billing()
        with self.assertRaises(services.ContractError):
            services.link_billing_contract(draft_doc, ok.pk, self.staff)
        c = self.signed()
        for bad in (foreign.pk, cancelled.pk, 'x', None, 999999):
            with self.subTest(bad=bad), self.assertRaises(services.ContractError):
                services.link_billing_contract(c, bad, self.staff)
        c.refresh_from_db()
        self.assertIsNone(c.billing_contract_id)
        services.link_billing_contract(c, ok.pk, self.staff)
        with self.assertRaises(services.ContractError):
            services.link_billing_contract(c, ok.pk, self.staff)

    def test_needs_edit_permission(self):
        c = self.signed()
        bc = self.billing()
        viewer = make_staff('viewer', role={'contracts_view': True})
        with self.assertRaises(Exception):
            services.link_billing_contract(c, bc.pk, viewer)
        c.refresh_from_db()
        self.assertIsNone(c.billing_contract_id)

    def test_detail_page_form_and_post(self):
        c = self.signed()
        bc = self.billing()
        page = self.client.get(f'/contracts/{c.pk}/')
        self.assertContains(page, 'billing-link-form')
        self.assertContains(page, f'#{bc.pk} MSA billing')
        r = self.client.post(f'/contracts/{c.pk}/billing/link/', {'billing_contract': bc.pk})
        self.assertEqual(r.status_code, 302)
        c.refresh_from_db()
        self.assertEqual(c.billing_contract_id, bc.pk)
        page = self.client.get(f'/contracts/{c.pk}/')
        self.assertNotContains(page, 'billing-link-form')
        self.assertContains(page, 'is linked to this contract')
        self.assertEqual(self.client.get(f'/contracts/{c.pk}/billing/link/').status_code, 405)
