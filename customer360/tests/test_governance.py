"""116.29: change history, soft delete with restore, change rules (field
protection and approval for verified critical records) and 116.28 webhook
events for Customer 360 records (customer360.history, change_requests)."""
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from customer360 import history
from customer360.models import (CloudService, CustomerDomain, CustomerGovernance, DeletedRecord, PendingChange,
                                RecordChange, TechnologyRoadmapItem)
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

VIEW = dict(assets_view=True, monitoring_view=True, security_alerts_view=True, view_backup_status=True,
            vault_view=True, api_access=True)
EDIT = dict(VIEW, assets_edit=True, monitoring_edit=True)
MANAGER = dict(EDIT, org_manage_settings=True, reports_view_financial=True)


def make_tech(username, org, flags, name=None):
    template = RoleTemplate.objects.create(name=name or f'{username} role', **flags)
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=Role.OWNER, role_template=template)
    return user


def web(user, org):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.pk
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360GovBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Gov', slug='acme-c360gov')
        cls.other = Organization.objects.create(name='Globex Gov', slug='globex-c360gov')
        cls.tech = make_tech('c360gov-tech', cls.org, EDIT)
        cls.viewer = make_tech('c360gov-viewer', cls.org, VIEW)
        cls.manager = make_tech('c360gov-mgr', cls.org, MANAGER)
        cls.manager2 = make_tech('c360gov-mgr2', cls.org, MANAGER)
        cls.customer = User.objects.create_user('c360gov-cust', 'c@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER)
        cls.other_cloud = CloudService.objects.create(organization=cls.other, platform='m365', name='Other tenant')


class C360HistoryTests(C360GovBase):

    def test_create_update_m2m_delete_are_recorded_with_before_and_after(self):
        from assets.models import Contact
        contact = Contact.objects.create(organization=self.org, first_name='Ann', last_name='Admin')
        with history.acting(self.tech, 'web'):
            cloud = CloudService.objects.create(organization=self.org, platform='m365', name='Tenant A')
            cloud.name = 'Tenant B'
            cloud.save()
            cloud.admin_contacts.add(contact)
        rows = list(RecordChange.objects.filter(record_key='customer360.cloudservice', record_id=cloud.pk)
                    .order_by('pk'))
        self.assertEqual([r.action for r in rows], ['create', 'update', 'update'])
        self.assertEqual(rows[1].changes['name'], ['Tenant A', 'Tenant B'])
        self.assertEqual(rows[2].changes['admin_contacts'], [[], [contact.pk]])
        self.assertEqual(rows[1].user, self.tech)
        self.assertEqual(rows[1].source, 'web')
        pk = cloud.pk
        with history.acting(self.tech, 'web'):
            cloud.delete()
        deleted = DeletedRecord.objects.get(record_key='customer360.cloudservice', record_id=pk)
        self.assertEqual(deleted.organization_id, self.org.pk)
        self.assertEqual(deleted.deleted_by, self.tech)
        self.assertTrue(RecordChange.objects.filter(record_id=pk, action='delete').exists())

    def test_bookkeeping_only_saves_are_not_history(self):
        domain = CustomerDomain.objects.create(organization=self.org, name='acme-gov.test')
        before = RecordChange.objects.count()
        from django.utils import timezone
        domain.last_discovery_at = timezone.now()
        domain.save()
        self.assertEqual(RecordChange.objects.count(), before)

    def test_history_page_lists_changes_honouring_section_rules(self):
        with history.acting(self.tech, 'web'):
            CloudService.objects.create(organization=self.org, platform='m365', name='Tenant H')
            CustomerDomain.objects.create(organization=self.org, name='hist.example.test')
        url = reverse('customer360:history', args=[self.org.pk])
        r = web(self.tech, self.org).get(url)
        self.assertContains(r, 'Tenant H')
        self.assertContains(r, 'hist.example.test')
        no_monitoring = make_tech('c360gov-nomon', self.org, dict(VIEW, monitoring_view=False))
        r = web(no_monitoring, self.org).get(url)
        self.assertContains(r, 'Tenant H')
        self.assertNotContains(r, 'hist.example.test')

    def test_customer_users_and_customers_out_of_reach_get_404(self):
        for name in ('history', 'deleted_records', 'change_requests', 'change_rules'):
            with self.subTest(name=name):
                self.assertEqual(web(self.tech, self.org).get(reverse(f'customer360:{name}',
                                                                       args=[self.other.pk])).status_code, 404)
                self.assertEqual(web(self.customer, self.org).get(reverse(f'customer360:{name}',
                                                                           args=[self.org.pk])).status_code, 404)


class C360SoftDeleteTests(C360GovBase):

    def _deleted_cloud(self):
        from assets.models import Contact
        contact = Contact.objects.create(organization=self.org, first_name='Bo', last_name='B')
        cloud = CloudService.objects.create(organization=self.org, platform='m365', name='Tenant R')
        cloud.admin_contacts.add(contact)
        pk = cloud.pk
        cloud.delete()
        return pk, contact, DeletedRecord.objects.get(record_key='customer360.cloudservice', record_id=pk)

    def test_authorized_restore_brings_the_record_back_with_its_links(self):
        pk, contact, deleted = self._deleted_cloud()
        r = web(self.tech, self.org).post(reverse('customer360:restore_record', args=[self.org.pk, deleted.pk]))
        self.assertEqual(r.status_code, 302)
        cloud = CloudService.objects.get(pk=pk)
        self.assertEqual(cloud.name, 'Tenant R')
        self.assertEqual(list(cloud.admin_contacts.all()), [contact])
        deleted.refresh_from_db()
        self.assertTrue(deleted.is_restored)
        self.assertEqual(deleted.restored_by, self.tech)
        self.assertTrue(RecordChange.objects.filter(record_id=pk, action='restore').exists())
        self.assertTrue(AuditLog.objects.filter(action='restore', organization=self.org).exists())
        # Restoring twice does nothing.
        web(self.tech, self.org).post(reverse('customer360:restore_record', args=[self.org.pk, deleted.pk]))
        self.assertEqual(CloudService.objects.filter(pk=pk).count(), 1)

    def test_restore_needs_the_edit_permission_and_the_customer(self):
        _pk, _c, deleted = self._deleted_cloud()
        url = reverse('customer360:restore_record', args=[self.org.pk, deleted.pk])
        self.assertEqual(web(self.viewer, self.org).post(url).status_code, 403)
        self.assertEqual(web(self.customer, self.org).post(url).status_code, 404)
        self.assertEqual(web(self.tech, self.org).post(
            reverse('customer360:restore_record', args=[self.other.pk, deleted.pk])).status_code, 404)
        self.assertFalse(DeletedRecord.objects.get(pk=deleted.pk).is_restored)

    def test_deleted_page_lists_and_offers_restore_by_permission(self):
        self._deleted_cloud()
        url = reverse('customer360:deleted_records', args=[self.org.pk])
        r = web(self.tech, self.org).get(url)
        self.assertContains(r, 'Tenant R')
        self.assertContains(r, '>Restore</button>')
        r = web(self.viewer, self.org).get(url)
        self.assertContains(r, 'Tenant R')
        self.assertNotContains(r, '>Restore</button>')


class C360ChangeRulesTests(C360GovBase):

    def test_rules_page_needs_manage_settings(self):
        url = reverse('customer360:change_rules', args=[self.org.pk])
        self.assertEqual(web(self.tech, self.org).get(url).status_code, 403)
        r = web(self.manager, self.org).post(url, {'require_change_approval': 'on', 'approver_perm': 'org_manage_settings',
                                                   'protect_financial': 'on', 'financial_perm': 'reports_view_financial',
                                                   'security_perm': 'org_manage_settings'})
        self.assertEqual(r.status_code, 302)
        gov = CustomerGovernance.objects.get(organization=self.org)
        self.assertTrue(gov.require_change_approval and gov.protect_financial and not gov.protect_security)
        self.assertTrue(AuditLog.objects.filter(object_type='change_rules', organization=self.org).exists())

    def test_financial_fields_are_protected_for_people_without_the_permission(self):
        CustomerGovernance.objects.create(organization=self.org, protect_financial=True)
        item = TechnologyRoadmapItem.objects.create(organization=self.org, title='Firewall refresh')
        item.estimated_cost = 5000
        with history.acting(self.tech, 'web'):
            with self.assertRaises(PermissionDenied):
                item.save()
            item.refresh_from_db()
            item.title = 'Firewall refresh 2027'
            item.save()   # not a protected field
        with history.acting(self.manager, 'web'):
            item.estimated_cost = 5000
            item.save()
        item.refresh_from_db()
        self.assertEqual(int(item.estimated_cost), 5000)

    def test_scheduled_jobs_are_not_blocked(self):
        CustomerGovernance.objects.create(organization=self.org, protect_financial=True)
        item = TechnologyRoadmapItem.objects.create(organization=self.org, title='Job', estimated_cost=10)
        item.estimated_cost = 20
        item.save()

    def _verified_cloud(self):
        from customer360.verification import verify
        CustomerGovernance.objects.create(organization=self.org, require_change_approval=True)
        cloud = CloudService.objects.create(organization=self.org, platform='m365', name='Critical tenant')
        verify(cloud, self.manager)
        return cloud

    def test_verified_critical_record_needs_approval(self):
        cloud = self._verified_cloud()
        cloud.name = 'Renamed'
        with history.acting(self.tech, 'web'):
            with self.assertRaises(history.ChangeNeedsApproval):
                cloud.save()
        with history.acting(self.manager, 'web'):
            cloud.save()

    def test_request_approve_and_apply_a_change(self):
        cloud = self._verified_cloud()
        url = reverse('customer360:change_request_new', args=[self.org.pk, 'customer360.cloudservice', cloud.pk])
        page = web(self.tech, self.org).get(url)
        self.assertEqual(page.status_code, 200)
        data = {}
        for bf in page.context['form']:
            value = bf.value()
            if value is None or value is False:
                continue
            data[bf.name] = 'on' if value is True else value
        data['name'] = 'Approved name'
        data['reason'] = 'Customer renamed the tenant'
        r = web(self.tech, self.org).post(url, data)
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        pending = PendingChange.objects.get(record_id=cloud.pk)
        self.assertEqual(pending.changes['name'], ['Critical tenant', 'Approved name'])
        self.assertEqual(pending.approval.object_type, 'customer360.PendingChange')
        decide = reverse('customer360:change_request_decide', args=[self.org.pk, pending.pk])
        # The requester cannot approve; a technician without the approver permission cannot either.
        web(self.tech, self.org).post(decide, {'decision': 'approve'})
        pending.refresh_from_db()
        self.assertTrue(pending.is_pending)
        web(self.manager, self.org).post(decide, {'decision': 'approve'})
        pending.refresh_from_db()
        self.assertEqual(pending.status, PendingChange.STATUS_APPLIED)
        cloud.refresh_from_db()
        self.assertEqual(cloud.name, 'Approved name')
        self.assertEqual(pending.approval.status, 'approved')
        change = RecordChange.objects.filter(record_id=cloud.pk, action='update').latest('pk')
        self.assertEqual(change.source, 'approval')

    def test_approvals_queue_path_and_stale_request(self):
        from customer360 import change_requests as cr
        cloud = self._verified_cloud()
        pending = PendingChange.objects.create(organization=self.org, record_key='customer360.cloudservice',
                                               record_id=cloud.pk, record_label='x',
                                               changes={'name': ['Something else', 'New']},
                                               requested_by=self.tech)
        from psa.models import PSAApproval
        pending.approval = PSAApproval.objects.create(organization=self.org, kind='change',
                                                      object_type='customer360.PendingChange', object_id=pending.pk,
                                                      requested_by=self.tech)
        pending.save()
        request = mock.Mock(user=self.manager2, META={}, path='/x/')
        request._c360_access = {}
        with mock.patch('customer360.access.can_view', return_value=True), \
                mock.patch('customer360.change_requests.is_approver', return_value=True):
            cr.decide_from_approval(request, pending.approval, True)
        pending.refresh_from_db()
        self.assertEqual(pending.status, PendingChange.STATUS_FAILED)   # the record changed since
        cloud.refresh_from_db()
        self.assertEqual(cloud.name, 'Critical tenant')


@override_settings(WEBHOOK_DELIVERY_ASYNC=False)
class C360WebhookTests(C360GovBase):

    def test_record_events_reach_subscribed_webhooks_without_values(self):
        from core.models import SystemSetting, Webhook
        s = SystemSetting.get_settings()
        s.webhooks_enabled = True
        s.save()
        Webhook.objects.create(organization=self.org, name='c360', url='https://hooks.example.test/x',
                               events=['customer360.record.created', 'customer360.record.updated',
                                       'customer360.record.deleted'])
        with mock.patch('core.webhook_sender.deliver_webhook') as deliver:
            with self.captureOnCommitCallbacks(execute=True):
                with history.acting(self.tech, 'api'):
                    cloud = CloudService.objects.create(organization=self.org, platform='m365', name='Hooked',
                                                        tenant_identifier='secret-tenant-id')
            with self.captureOnCommitCallbacks(execute=True):
                cloud.delete()
            with self.captureOnCommitCallbacks(execute=True):
                self.other_cloud.name = 'other'
                self.other_cloud.save()
        events = [c.args[1] for c in deliver.call_args_list]
        self.assertEqual(events, ['customer360.record.created', 'customer360.record.deleted'])
        payload = deliver.call_args_list[0].args[2]
        self.assertEqual(payload['record_type'], 'customer360.cloudservice')
        self.assertEqual(payload['source'], 'api')
        self.assertIn('tenant_identifier', payload['fields'])
        self.assertNotIn('secret-tenant-id', str(payload))

    def test_events_are_offered_on_the_webhook_form(self):
        from core.webhook_forms import OFFERED_EVENT_CHOICES
        offered = {v for v, _l in OFFERED_EVENT_CHOICES}
        self.assertLessEqual(set(history.EVENTS), offered)
