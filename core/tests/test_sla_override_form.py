"""Customer SLA overrides editable where customers are edited.

`Organization.sla_overrides` (applied to ticket due dates by psa/sla.py since
116.34) could only be set in the onboarding wizard's SLA step. The customer
now has its own form (accounts:organization_sla_overrides), linked from the
customer edit form and the Customer 360 support policy, with the inherited
value (parent customer override, else active contract, else priority default)
shown as the hint. The onboarding SLA step's placeholders use the same
inherited values instead of the bare priority defaults.
"""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa import sla
from psa.models import Contract, TicketPriority
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def _login(client, user):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s.save()
    return client


class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.parent = Organization.objects.create(name='Parent Co', slug='slaform-parent')
        cls.org = Organization.objects.create(name='Child Co', slug='slaform-child', parent=cls.parent)
        cls.p1 = TicketPriority.objects.create(code='SFP1', name='Urgent', sort_order=0,
                                               response_target_minutes=240, resolution_target_minutes=4320)
        cls.p2 = TicketPriority.objects.create(code='SFP2', name='Routine', sort_order=1,
                                               response_target_minutes=480, resolution_target_minutes=9000)
        cls.admin = User.objects.create_superuser('slaform-admin', 'a@x.test', 'pw')

    def url(self, org=None):
        return reverse('accounts:organization_sla_overrides', args=[(org or self.org).pk])

    def contract(self, matrix):
        return Contract.objects.create(organization=self.org, client_org=self.org, name='Gold',
                                       start_date=date.today() - timedelta(days=1), status='active',
                                       sla_matrix=matrix)

    def data(self, **values):
        out = {}
        for p in TicketPriority.objects.all():
            out[f'response_{p.code}'] = ''
            out[f'resolution_{p.code}'] = ''
        out.update(values)
        return out


class InheritedTargetsTests(_Base):

    def test_priority_default_when_nothing_else(self):
        t = sla.inherited_targets(self.org)['SFP1']
        self.assertEqual(t['response'], (240, 'priority default'))
        self.assertEqual(t['resolution'], (4320, 'priority default'))

    def test_contract_then_parent_override_per_target(self):
        self.contract({'SFP1': {'response_minutes': 60, 'resolution_minutes': 480}})
        self.assertEqual(sla.inherited_targets(self.org)['SFP1']['response'], (60, 'contract Gold'))
        # A parent override that sets only the response leaves the resolution to the contract,
        # the same per-target precedence as compute_due_dates.
        self.parent.sla_overrides = {'SFP1': {'response_minutes': 30}}
        self.parent.save()
        t = sla.inherited_targets(Organization.objects.get(pk=self.org.pk))['SFP1']
        self.assertEqual(t['response'], (30, 'parent customer Parent Co'))
        self.assertEqual(t['resolution'], (480, 'contract Gold'))

    def test_each_target_from_the_nearest_ancestor_that_sets_it(self):
        grand = Organization.objects.create(name='Group Co', slug='slaform-group')
        Organization.objects.filter(pk=self.parent.pk).update(parent=grand)
        grand.sla_overrides = {'SFP1': {'response_minutes': 45, 'resolution_minutes': 450}}
        grand.save()
        Organization.objects.filter(pk=self.parent.pk).update(sla_overrides={'SFP1': {'resolution_minutes': 300}})
        org = Organization.objects.get(pk=self.org.pk)
        t = sla.inherited_targets(org)['SFP1']
        self.assertEqual(t['response'], (45, 'parent customer Group Co'))
        self.assertEqual(t['resolution'], (300, 'parent customer Parent Co'))

    def test_hint_matches_what_a_ticket_gets(self):
        """inherited_targets and compute_due_dates follow the same per-target rule."""
        from psa.models import Queue, Ticket, TicketStatus, TicketType
        self.parent.sla_overrides = {'SFP1': {'response_minutes': 30, 'resolution_minutes': 600}}
        self.parent.save()
        self.org.sla_overrides = {'SFP1': {'response_minutes': 15}}
        self.org.save()
        org = Organization.objects.get(pk=self.org.pk)
        self.assertEqual(sla.inherited_targets(org)['SFP1']['resolution'], (600, 'parent customer Parent Co'))
        t = Ticket.objects.create(organization=org, subject='Hint', priority=self.p1,
                                  status=TicketStatus.objects.create(name='Open', slug='slaform-open'),
                                  ticket_type=TicketType.objects.create(name='slaform-type'),
                                  queue=Queue.objects.create(name='slaform-queue'))
        fr, res = sla.compute_due_dates(t)
        self.assertEqual(((fr - t.created_at).total_seconds() / 60, (res - t.created_at).total_seconds() / 60),
                         (15, 600))

    def test_own_override_is_not_part_of_the_inherited_value(self):
        self.org.sla_overrides = {'SFP1': {'response_minutes': 5, 'resolution_minutes': 50}}
        self.org.save()
        self.assertEqual(sla.inherited_targets(self.org)['SFP1']['response'], (240, 'priority default'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SLAOverrideFormViewTests(_Base):

    def test_form_shows_current_values_and_parent_hint(self):
        self.parent.sla_overrides = {'SFP1': {'response_minutes': 30, 'resolution_minutes': 600}}
        self.parent.save()
        self.org.sla_overrides = {'SFP1': {'response_minutes': 15}}
        self.org.save()
        html = _login(self.client, self.admin).get(self.url()).content.decode()
        self.assertIn('Inherited: 30 min (parent customer Parent Co)', html)
        self.assertIn('Inherited: 600 min (parent customer Parent Co)', html)
        self.assertIn('Inherited: 480 min (priority default)', html)
        self.assertIn('name="response_SFP1" value="15"', html)
        self.assertIn('placeholder="600"', html)
        self.assertIn('data-sla-recalc-note', html)
        self.assertIn('aria-describedby="id_response_SFP1-hint"', html)

    def test_edit_saves_the_wizard_shape_and_audits_before_after(self):
        self.org.sla_overrides = {'SFP2': {'response_minutes': 99, 'resolution_minutes': 999},
                                  'GONE': {'response_minutes': 1}}
        self.org.save()
        r = _login(self.client, self.admin).post(self.url(), self.data(
            response_SFP1='20', resolution_SFP1='', response_SFP2='', resolution_SFP2='700'))
        self.assertRedirects(r, reverse('accounts:organization_detail', args=[self.org.pk]),
                             fetch_redirect_response=False)
        self.org.refresh_from_db()
        # Blank means no override for that target; a code no priority has any more is kept.
        self.assertEqual(self.org.sla_overrides, {'SFP1': {'response_minutes': 20},
                                                  'SFP2': {'resolution_minutes': 700},
                                                  'GONE': {'response_minutes': 1}})
        log = AuditLog.objects.get(extra_data__event='organization.sla_overrides_changed')
        self.assertEqual(log.action, 'update')
        self.assertEqual(log.organization, self.org)
        self.assertEqual(log.user, self.admin)
        self.assertEqual(log.extra_data['before']['sla_overrides']['SFP2'],
                         {'response_minutes': 99, 'resolution_minutes': 999})
        self.assertEqual(log.extra_data['after']['sla_overrides']['SFP1'], {'response_minutes': 20})
        # The new value is what the SLA engine reads.
        self.assertEqual(self.org.sla_override_for('SFP1'), {'response_minutes': 20})

    def test_clearing_every_field_removes_the_overrides(self):
        self.org.sla_overrides = {'SFP1': {'response_minutes': 10, 'resolution_minutes': 100}}
        self.org.save()
        _login(self.client, self.admin).post(self.url(), self.data())
        self.org.refresh_from_db()
        self.assertEqual(self.org.sla_overrides, {})

    def test_unchanged_post_writes_no_audit(self):
        _login(self.client, self.admin).post(self.url(), self.data())
        self.assertFalse(AuditLog.objects.filter(extra_data__event='organization.sla_overrides_changed').exists())

    def test_only_positive_whole_minutes_are_accepted(self):
        c = _login(self.client, self.admin)
        for bad in ('0', '-5', 'abc', '1.5'):
            r = c.post(self.url(), self.data(response_SFP1=bad))
            self.assertEqual(r.status_code, 200, bad)
            self.assertIn('invalid-feedback', r.content.decode(), bad)
        self.org.refresh_from_db()
        self.assertEqual(self.org.sla_overrides, {})
        self.assertFalse(AuditLog.objects.filter(extra_data__event='organization.sla_overrides_changed').exists())

    def test_without_org_manage_settings_refused(self):
        user = _make_msp_tech(User.objects.create_user('slaform-tech', 't@x.test', 'pw'))
        profile = user.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.add(self.org)
        tpl = RoleTemplate.objects.create(name='slaform-viewer', is_system_template=False, assets_view=True,
                                          org_manage_settings=False)
        Membership.objects.create(user=user, organization=self.org, role=Role.EDITOR, role_template=tpl,
                                  is_active=True)
        c = _login(self.client, user)
        for r in (c.get(self.url()), c.post(self.url(), self.data(response_SFP1='5'))):
            self.assertIn(r.status_code, (302, 403, 404))
            self.assertNotIn(b'name="response_SFP1"', r.content)
        self.org.refresh_from_db()
        self.assertEqual(self.org.sla_overrides, {})

    def test_customer_edit_form_links_to_it(self):
        html = _login(self.client, self.admin).get(
            reverse('accounts:organization_edit', args=[self.org.pk])).content.decode()
        self.assertIn(self.url(), html)
        self.assertIn('Edit SLA overrides', html)


class OnboardingPlaceholderTests(_Base):

    def test_placeholders_show_the_inherited_target_not_only_the_priority_default(self):
        from onboarding.steps.core import SLAForm
        self.contract({'SFP1': {'response_minutes': 60, 'resolution_minutes': 480}})
        form = SLAForm(client=self.org)
        self.assertEqual(form.fields['response_SFP1'].widget.attrs['placeholder'], '60')
        self.assertEqual(form.fields['resolution_SFP1'].widget.attrs['placeholder'], '480')
        self.assertEqual(form.fields['response_SFP2'].widget.attrs['placeholder'], '480')
        # No customer chosen yet: the priority default, as before.
        self.assertEqual(SLAForm().fields['response_SFP1'].widget.attrs['placeholder'], '240')
