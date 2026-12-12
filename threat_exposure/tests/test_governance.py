"""118.14 Physical, third-party, human risk and governance: location-scoped
capture, pre-fill from physical security systems and verifiable vendor
accounts (116.41), governance factors (review interval, regulated and insured
status, required controls, data sensitivity floor, applicability facts) for
the scoring adapter, permissions and customer isolation."""
from datetime import date, timedelta

from django.urls import reverse
from django.utils import timezone

from assets.models import Vendor
from customer360.models import AccessControlSystem, CustomerVendorAccount, LocationFacility
from locations.models import Location
from threat_exposure.models import (Assessment, BusinessProfile, ControlAssessment, DataClassificationRecord,
                                    IndustryTemplate)
from threat_exposure.resilience import capture, governance, governance_factors

from .resilience_helpers import ResilienceBase, make_tech


class GovernanceFactorTests(ResilienceBase):
    def test_defaults_without_records(self):
        f = governance_factors(self.a)
        self.assertEqual(f.review_interval_days, 365)
        self.assertEqual(f.review_reasons, ('Install reassessment interval',))
        self.assertIsNone(f.regulated)
        self.assertIsNone(f.cyber_insurance)
        self.assertIsNone(f.next_review_due)
        self.assertEqual(f.facts, {})  # nothing known: every control stays applicable

    def test_regulation_template_and_schedule_shorten_the_interval(self):
        template = IndustryTemplate.objects.get(key='healthcare')
        BusinessProfile.objects.create(organization=self.a, industry_template=template,
                                       regulatory_requirements=['HIPAA'])
        f = governance_factors(self.a)
        self.assertTrue(f.regulated)
        self.assertEqual(f.review_interval_days, 180)
        self.assertIn('governance-regulatory-requirements-identified', f.required_controls)
        ctl = self.control(governance.REVIEW_SCHEDULE_CONTROL)
        capture.save_answer(self.su, self.a, ctl, 'customer', None, {'state': 'enabled_unverified',
                                                                    'detail': {'interval_days': 90}})
        f = governance_factors(self.a)
        self.assertEqual(f.review_interval_days, 90)
        self.assertEqual(f.review_reasons, ('Customer security review schedule',))

    def test_data_sensitivity_floor_and_insurance(self):
        DataClassificationRecord.objects.create(organization=self.a, classification='phi', present=True)
        renewal = date.today() + timedelta(days=90)
        BusinessProfile.objects.create(organization=self.a, has_cyber_insurance=True,
                                       cyber_insurance_renewal=renewal)
        Assessment.objects.create(organization=self.a, status='approved',
                                  approved_at=timezone.now() - timedelta(days=30))
        f = governance_factors(self.a)
        self.assertEqual(f.data_sensitivity_floor, 5)
        self.assertTrue(f.regulated)
        self.assertTrue(f.cyber_insurance)
        self.assertIn('governance-cyber-insurance', f.required_controls)
        # Due before the renewal, not a full interval after the last assessment.
        self.assertEqual(f.next_review_due, renewal - timedelta(days=governance.INSURANCE_RENEWAL_LEAD_DAYS))

    def test_facts_from_records(self):
        loc = Location.objects.create(organization=self.a, name='HQ')
        LocationFacility.objects.create(organization=self.a, location=loc, server_room='Basement, room 2')
        vendor = Vendor.objects.get_or_create(name='Res Vendor', slug='res-vendor')[0]
        CustomerVendorAccount.objects.create(organization=self.a, vendor=vendor)
        f = governance_factors(self.a)
        self.assertEqual(f.facts, {'has_locations': True, 'has_server_room': True, 'has_vendors': True})
        self.assertEqual(governance_factors(self.b).facts, {})


class GovernancePrefillTests(ResilienceBase):
    def suggestion(self, key, org=None, location=None):
        return next((s for s in governance.suggestions(org or self.a) if s.control_key == key
                     and (location is None or s.location_id == location.pk)), None)

    def test_vendor_inventory_uses_verification(self):
        vendor = Vendor.objects.get_or_create(name='Res Vendor', slug='res-vendor')[0]
        acct = CustomerVendorAccount.objects.create(organization=self.a, vendor=vendor)
        s = self.suggestion('third-party-vendor-inventory')
        self.assertEqual((s.state, s.coverage_numerator, s.coverage_denominator), ('enabled_unverified', 0, 1))
        from customer360.verification import verify
        verify(acct, self.su, note='Checked with the customer')
        s = self.suggestion('third-party-vendor-inventory')
        self.assertEqual((s.state, s.coverage_numerator), ('verified_effective', 1))

    def test_physical_systems_prefill_per_location(self):
        hq = Location.objects.create(organization=self.a, name='HQ')
        branch = Location.objects.create(organization=self.a, name='Branch')
        acs = AccessControlSystem.objects.create(organization=self.a, name='Badge system')
        acs.locations.add(hq)
        s = self.suggestion('physical-door-access-control', location=hq)
        self.assertEqual((s.state, s.scope_kind), ('enabled_unverified', 'location'))
        self.assertIsNone(self.suggestion('physical-door-access-control', location=branch))
        capture.apply_suggestions(self.su, self.a, governance.suggestions(self.a), area='governance')
        ca = ControlAssessment.objects.get(organization=self.a, control__key='physical-door-access-control')
        self.assertEqual((ca.scope_kind, ca.location), ('location', hq))
        sections = capture.area_rows(self.a, 'governance')
        physical = next(sec for sec in sections if sec['category'] == 'physical')
        door_rows = [r for g in physical['groups'] for r in g['rows'] if r.control.key == 'physical-door-access-control']
        self.assertEqual({r.scope_label for r in door_rows}, {'HQ', 'Branch'})

    def test_cyber_insurance_from_profile(self):
        BusinessProfile.objects.create(organization=self.a, has_cyber_insurance=False, provenance='manual')
        self.assertEqual(self.suggestion('governance-cyber-insurance').state, 'missing')

    def test_no_records_no_suggestions(self):
        self.assertEqual(governance.suggestions(self.b), [])


class GovernancePageTests(ResilienceBase):
    def test_location_scope_capture_and_isolation(self):
        hq = Location.objects.create(organization=self.a, name='HQ')
        loc_b = Location.objects.create(organization=self.b, name='B office')
        url = reverse('threat_exposure:resilience_control_edit', args=[self.a.pk, 'governance', 'physical-ups'])
        r = self.client.post(url, {'scope': f'location:{hq.pk}', 'state': 'missing', 'evidence_source': 'technician'})
        self.assertEqual(r.status_code, 302)
        ca = ControlAssessment.objects.get(organization=self.a, control__key='physical-ups')
        self.assertEqual(ca.scope_key, f'location:{hq.pk}')
        r = self.client.post(url, {'scope': f'location:{loc_b.pk}', 'state': 'missing',
                                   'evidence_source': 'technician'})
        self.assertEqual(r.status_code, 404)

    def test_review_schedule_interval_saved_in_detail(self):
        url = reverse('threat_exposure:resilience_control_edit',
                      args=[self.a.pk, 'governance', governance.REVIEW_SCHEDULE_CONTROL])
        r = self.client.post(url, {'state': 'enabled_unverified', 'evidence_source': 'document', 'interval_days': 120})
        self.assertEqual(r.status_code, 302)
        ca = ControlAssessment.objects.get(organization=self.a, control__key=governance.REVIEW_SCHEDULE_CONTROL)
        self.assertEqual(ca.detail, {'interval_days': 120})

    def test_page_renders_and_scoped_isolation(self):
        r = self.client.get(reverse('threat_exposure:governance_home', args=[self.a.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-review-days="365"')
        self.assertContains(r, 'data-category="third_party"')
        tech = make_tech('gov-scoped', 'tech_l1', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:governance_home', args=[self.a.pk])).status_code,
                         200)
        self.assertEqual(self.client.get(reverse('threat_exposure:governance_home', args=[self.b.pk])).status_code,
                         404)

    def test_customer_user_cannot_open(self):
        from django.contrib.auth.models import User
        from accounts.models import Membership, Role
        cust = User.objects.create_user('gov-cust', password='pw')
        Membership.objects.create(user=cust, organization=self.a, role=Role.OWNER, is_active=True)
        self.login(cust)
        # Refused (the MSP-staff section middleware answers 403, the access helper 404).
        self.assertIn(self.client.get(reverse('threat_exposure:governance_home', args=[self.a.pk])).status_code,
                      (403, 404))
