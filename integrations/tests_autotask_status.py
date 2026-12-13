"""Autotask ticket status mapping (roadmap 51.102).

CONFIRMED: normalize_ticket's status map repeated the key '5' three times,
so only the last entry survived and the rest of the intended mapping was
dead. Status now comes from the connection's own mapping, then the
instance's status picklist labels, then Autotask's out-of-the-box values;
anything else is an open ticket ('new') logged once."""
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from core.models import Organization
from integrations.models import PSAConnection, PSATicket
from integrations.providers.autotask import AutotaskProvider

REQ = 'integrations.providers.autotask.AutotaskProvider._make_request'


def _picklist(values):
    resp = mock.Mock()
    resp.json.return_value = {'fields': [
        {'name': 'priority', 'picklistValues': [{'value': 1, 'label': 'Critical'}]},
        {'name': 'status', 'isPickList': True,
         'picklistValues': [{'value': v, 'label': lbl, 'isActive': True} for v, lbl in values]},
    ]}
    return resp


class AutotaskStatusMappingTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.org = Organization.objects.create(name='AT Status Org', slug='at-status-org')
        self.conn = PSAConnection(organization=self.org, provider_type='autotask', name='AT',
                                  base_url='https://psa.example.com')
        self.conn.set_credentials({'username': 'u', 'secret': 's', 'integration_code': 'c'})
        self.conn.save()

    def _provider(self):
        return AutotaskProvider(PSAConnection.objects.get(pk=self.conn.pk))

    def _status(self, provider, value):
        return provider.normalize_ticket({'id': 1, 'status': value})['status']

    def test_every_default_status_without_picklist_access(self):
        with mock.patch(REQ, side_effect=Exception('no metadata access')):
            p = self._provider()
            for value, expected in (('1', 'new'), ('5', 'closed'), ('7', 'waiting'), ('8', 'in_progress'),
                                    (1, 'new'), (5, 'closed'), (7, 'waiting'), (8, 'in_progress')):
                self.assertEqual(self._status(p, value), expected, value)

    def test_every_result_is_a_valid_psa_ticket_status(self):
        valid = {k for k, _ in PSATicket.STATUS_CHOICES}
        self.assertEqual(set(AutotaskProvider.GENERIC_STATUSES), valid)
        self.assertTrue(set(AutotaskProvider.DEFAULT_STATUS_MAP.values()) <= valid)
        self.assertTrue({s for _, s in AutotaskProvider._STATUS_LABEL_KEYWORDS} <= valid)

    def test_picklist_labels_drive_the_mapping(self):
        labels = [(1, 'New'), (5, 'Complete'), (7, 'Waiting Customer'), (8, 'In Progress'),
                  (9, 'Waiting Materials'), (10, 'Dispatched'), (11, 'Escalate'), (12, 'Waiting Vendor'),
                  (13, 'Resolved - Pending Confirmation'), (14, 'On Hold'), (15, 'Cancelled'),
                  (16, 'Customer Note Added')]
        with mock.patch(REQ, return_value=_picklist(labels)) as req:
            p = self._provider()
            got = {v: self._status(p, v) for v, _ in labels}
        self.assertEqual(got, {1: 'new', 5: 'closed', 7: 'waiting', 8: 'in_progress', 9: 'waiting',
                               10: 'in_progress', 11: 'in_progress', 12: 'waiting', 13: 'resolved',
                               14: 'waiting', 15: 'closed', 16: 'new'})
        self.assertEqual(req.call_count, 1)  # fetched once per provider instance
        self.assertEqual(req.call_args[0], ('GET', '/v1.0/Tickets/entityInformation/fields'))

    def test_renamed_instance_value_follows_its_label_not_the_default(self):
        with mock.patch(REQ, return_value=_picklist([(8, 'Waiting Parts')])):
            self.assertEqual(self._status(self._provider(), 8), 'waiting')

    def test_picklist_is_cached_between_sync_runs(self):
        with mock.patch(REQ, return_value=_picklist([(5, 'Complete')])) as req:
            self._status(self._provider(), 5)
            self.assertEqual(self._status(self._provider(), 5), 'closed')
        self.assertEqual(req.call_count, 1)

    def test_connection_mapping_wins_and_is_preserved(self):
        custom = {'5': 'resolved', '20': 'waiting', '21': 'not-a-status'}
        self.conn.field_mappings = {'other_key': 'kept', 'ticket_status_map': custom}
        self.conn.save()
        with mock.patch(REQ, return_value=_picklist([(5, 'Complete'), (21, 'Dispatched')])):
            p = self._provider()
            self.assertEqual(self._status(p, 5), 'resolved')
            self.assertEqual(self._status(p, '20'), 'waiting')
            # An invalid configured value is ignored, the label decides.
            self.assertEqual(self._status(p, 21), 'in_progress')
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.field_mappings['ticket_status_map'], custom)
        self.assertEqual(self.conn.field_mappings['other_key'], 'kept')

    def test_unknown_status_is_new_and_logged_once_without_ticket_data(self):
        with mock.patch(REQ, return_value=_picklist([(1, 'New')])):
            p = self._provider()
            with self.assertLogs('integrations', level='WARNING') as logs:
                for _ in range(3):
                    self.assertEqual(
                        p.normalize_ticket({'id': 77, 'status': 999, 'title': 'Secret subject'})['status'], 'new')
                self.assertEqual(p.map_ticket_status('weird text'), 'new')
                self.assertEqual(p.map_ticket_status(None), 'new')
        unknown = [m for m in logs.output if 'unmapped ticket status' in m]
        self.assertEqual(len(unknown), 3)  # 999, the non-numeric value, the missing value: once each
        joined = '\n'.join(logs.output)
        self.assertIn('999', joined)
        self.assertNotIn('Secret subject', joined)
        self.assertNotIn('weird text', joined)

    def test_malformed_picklist_falls_back_to_defaults(self):
        bad = mock.Mock()
        bad.json.return_value = {'fields': 'nonsense'}
        with mock.patch(REQ, return_value=bad):
            p = self._provider()
            self.assertEqual(self._status(p, 5), 'closed')
            self.assertEqual(self._status(p, 8), 'in_progress')
