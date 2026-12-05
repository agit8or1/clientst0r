"""Customer SLA overrides apply to ticket due dates (116.34).

`Organization.sla_overrides` (and `sla_override_for`, which inherits from the
parent customer) existed since v3.17.282 with help text saying the SLA engine
uses them "instead of the contract / queue defaults", but
`psa.sla.compute_due_dates` read only the priority defaults and the contract
SLA matrix, so an override never changed a due date.

Precedence, per target: customer override > contract matrix > priority default.
"""
from datetime import date, datetime, timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from core.models import Organization
from psa import sla
from psa.models import (Contract, Queue, Ticket, TicketPriority, TicketStatus,
                        TicketType)


class CustomerSlaOverrideTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.parent = Organization.objects.create(name='Parent Co', slug='ovr-parent')
        cls.org = Organization.objects.create(name='Child Co', slug='ovr-child', parent=cls.parent)
        cls.status = TicketStatus.objects.create(name='Open', slug='ovr-open')
        cls.priority = TicketPriority.objects.create(
            code='OVP1', name='Critical', sort_order=0,
            response_target_minutes=240, resolution_target_minutes=4320)
        cls.ttype = TicketType.objects.create(name='Incident-ovr')
        cls.queue = Queue.objects.create(name='Helpdesk-ovr')

    def _ticket(self, org=None):
        t = Ticket.objects.create(
            organization=org or self.org, subject='Override ticket',
            status=self.status, priority=self.priority,
            ticket_type=self.ttype, queue=self.queue)
        sla.apply_due_dates(t)
        t.refresh_from_db()
        return t

    def _minutes(self, t):
        fr = (t.first_response_due_at - t.created_at).total_seconds() / 60 if t.first_response_due_at else None
        res = (t.resolution_due_at - t.created_at).total_seconds() / 60 if t.resolution_due_at else None
        return fr, res

    def _contract(self, org=None, matrix=None):
        return Contract.objects.create(
            organization=org or self.org, client_org=org or self.org,
            name='Premium', start_date=date.today() - timedelta(days=1),
            status='active',
            sla_matrix=matrix if matrix is not None else {
                self.priority.code: {'response_minutes': 60, 'resolution_minutes': 480}},
        )

    def _set(self, org, entry):
        org.sla_overrides = {self.priority.code: entry} if entry else {}
        org.save(update_fields=['sla_overrides'])

    def test_no_override_keeps_priority_default(self):
        self.assertEqual(self._minutes(self._ticket()), (240, 4320))

    def test_no_override_keeps_contract_matrix(self):
        self._contract()
        self.assertEqual(self._minutes(self._ticket()), (60, 480))

    def test_override_beats_priority_default(self):
        self._set(self.org, {'response_minutes': 15, 'resolution_minutes': 120})
        self.assertEqual(self._minutes(self._ticket()), (15, 120))

    def test_override_beats_contract_matrix(self):
        self._contract()
        self._set(self.org, {'response_minutes': 15, 'resolution_minutes': 120})
        self.assertEqual(self._minutes(self._ticket()), (15, 120))

    def test_child_inherits_parent_override(self):
        self._contract()
        self._set(self.parent, {'response_minutes': 20, 'resolution_minutes': 200})
        self.assertEqual(self._minutes(self._ticket()), (20, 200))

    def test_child_override_beats_parent_override(self):
        self._set(self.parent, {'response_minutes': 20, 'resolution_minutes': 200})
        self._set(self.org, {'response_minutes': 5, 'resolution_minutes': 90})
        self.assertEqual(self._minutes(self._ticket()), (5, 90))

    def test_child_response_only_override_keeps_parent_resolution(self):
        """Per-target inheritance: a child that overrides only the response
        takes the parent's resolution, not the contract's or the default."""
        self._contract()
        self._set(self.parent, {'response_minutes': 20, 'resolution_minutes': 200})
        self._set(self.org, {'response_minutes': 5})
        self.assertEqual(self._minutes(self._ticket()), (5, 200))
        self.assertEqual(self.org.sla_override_for(self.priority.code),
                         {'response_minutes': 5, 'resolution_minutes': 200})

    def test_each_target_from_the_nearest_ancestor_that_sets_it(self):
        grand = Organization.objects.create(name='Group', slug='ovr-group')
        Organization.objects.filter(pk=self.parent.pk).update(parent=grand)
        self._set(grand, {'response_minutes': 40, 'resolution_minutes': 400})
        self._set(self.parent, {'resolution_minutes': 300})
        org = Organization.objects.get(pk=self.org.pk)
        self.assertEqual(self._minutes(self._ticket(org)), (40, 300))
        found = org.sla_override_sources(self.priority.code)
        self.assertEqual({k: (v, o.pk) for k, (v, o) in found.items()},
                         {'response_minutes': (40, grand.pk), 'resolution_minutes': (300, self.parent.pk)})

    def test_child_blank_or_invalid_target_inherits_parent_value(self):
        self._set(self.parent, {'response_minutes': 20, 'resolution_minutes': 200})
        self._set(self.org, {'response_minutes': 'soon', 'resolution_minutes': 90})
        self.assertEqual(self._minutes(self._ticket()), (20, 90))

    def test_lower_case_code_entry_is_read(self):
        self.org.sla_overrides = {self.priority.code.lower(): {'response_minutes': 7}}
        self.org.save(update_fields=['sla_overrides'])
        self.assertEqual(self._minutes(self._ticket()), (7, 4320))

    def test_response_only_override_leaves_resolution_to_contract(self):
        self._contract()
        self._set(self.org, {'response_minutes': 15})
        self.assertEqual(self._minutes(self._ticket()), (15, 480))

    def test_resolution_only_override_leaves_response_to_default(self):
        self._set(self.org, {'resolution_minutes': 600})
        self.assertEqual(self._minutes(self._ticket()), (240, 600))

    def test_blank_or_invalid_values_fall_back(self):
        self._contract()
        self._set(self.org, {'response_minutes': None, 'resolution_minutes': 'soon'})
        self.assertEqual(self._minutes(self._ticket()), (60, 480))

    def test_override_for_another_priority_is_ignored(self):
        self.org.sla_overrides = {'OTHER': {'response_minutes': 1, 'resolution_minutes': 2}}
        self.org.save(update_fields=['sla_overrides'])
        self.assertEqual(self._minutes(self._ticket()), (240, 4320))

    def test_existing_due_dates_are_not_recomputed(self):
        t = self._ticket()
        self._set(self.org, {'response_minutes': 15, 'resolution_minutes': 120})
        t.refresh_from_db()
        self.assertEqual(self._minutes(t), (240, 4320))

    def test_due_dates_stay_wall_clock_from_creation(self):
        """No business-hours calendar: a Saturday-night ticket's due date is
        creation + override minutes, as with the defaults."""
        saturday_night = timezone.make_aware(datetime(2026, 12, 5, 23, 0))
        self._set(self.org, {'response_minutes': 30, 'resolution_minutes': 600})
        t = Ticket.objects.create(
            organization=self.org, subject='Weekend', status=self.status,
            priority=self.priority, ticket_type=self.ttype, queue=self.queue)
        Ticket.objects.filter(pk=t.pk).update(created_at=saturday_night)
        t.refresh_from_db()
        fr, res = sla.compute_due_dates(t)
        self.assertEqual(fr, saturday_night + timedelta(minutes=30))
        self.assertEqual(res, saturday_night + timedelta(minutes=600))

    def test_pause_still_shifts_override_due_dates(self):
        self._set(self.org, {'response_minutes': 30, 'resolution_minutes': 600})
        t = self._ticket()
        before = t.resolution_due_at
        start = timezone.now()
        sla.pause_sla(t, now=start)
        sla.resume_sla(t, now=start + timedelta(minutes=45))
        self.assertEqual(t.resolution_due_at, before + timedelta(minutes=45))

    def test_override_lookup_failure_does_not_block_due_dates(self):
        self._contract()
        with mock.patch.object(Organization, 'sla_override_for', side_effect=RuntimeError):
            self.assertEqual(self._minutes(self._ticket()), (60, 480))
