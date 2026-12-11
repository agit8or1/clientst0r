"""Bulk-action previews (113.11) on Timesheet Approvals: the pending weeks a
bulk approve or reject would decide, before anything is decided."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization, SystemSetting
from psa.models import (Queue, Ticket, TicketPriority, TicketStatus, TicketTimeEntry, TicketType,
                        TimesheetSubmission)
from accounts.testing import technician_role
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TimesheetBulkPreviewTests(TestCase):
    def setUp(self):
        _setup_seed()
        s = SystemSetting.get_settings(); s.psa_enabled = True; s.save()
        self.org = Organization.objects.create(name='Prev Co', slug='ts-prev-co')
        self.tech = _make_msp_tech(User.objects.create_user('tsprev-tech', password='pw'))
        self.manager = _make_msp_tech(User.objects.create_user('tsprev-mgr', password='pw', is_staff=True),
                                      global_role=technician_role())  # explicit grant (117.1)
        self.customer = User.objects.create_user('tsprev-cust', password='pw')
        for u in (self.tech, self.manager, self.customer):
            Membership.objects.create(user=u, organization=self.org, role=Role.OWNER, is_active=True)
        ticket = Ticket.objects.create(
            organization=self.org, subject='Printer', description='x',
            queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first(), status=TicketStatus.objects.first())
        start = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        TicketTimeEntry.objects.create(ticket=ticket, user=self.tech, started_at=start,
                                       ended_at=start + timedelta(minutes=30), notes='w')
        self.assertEqual(self._login(self.tech).post('/psa/timesheet/', {'notes': 'done'}).status_code, 302)
        self.sub = TimesheetSubmission.objects.get(user=self.tech)

    def _login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = self.org.id
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_preview_lists_the_week_and_decides_nothing(self):
        c = self._login(self.manager)
        self.assertContains(c.get('/psa/timesheet-approvals/'), 'name="bulk_step" value="preview"')
        r = c.post('/psa/timesheet-approvals/bulk/', {'decision': 'approve', 'submission_ids': [self.sub.pk],
                                                       'bulk_step': 'preview', 'notes': 'ok'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'tsprev-tech, week of')
        self.assertContains(r, 'bulkPreviewConfirm')
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, 'pending')
        c.post('/psa/timesheet-approvals/bulk/', {'decision': 'approve', 'submission_ids': [self.sub.pk],
                                                  'notes': 'ok'})
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, 'approved')

    def test_own_week_is_not_listed(self):
        r = self._login(self.tech).post('/psa/timesheet-approvals/bulk/', {
            'decision': 'approve', 'submission_ids': [self.sub.pk], 'bulk_step': 'preview'})
        self.assertNotContains(r, 'bulkPreviewConfirm', status_code=r.status_code)

    def test_customer_user_refused(self):
        r = self._login(self.customer).post('/psa/timesheet-approvals/bulk/', {
            'decision': 'approve', 'submission_ids': [self.sub.pk], 'bulk_step': 'preview'})
        self.assertEqual(r.status_code, 302)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, 'pending')
