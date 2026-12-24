"""Outage impact, probable cause, dependency correlation, maintenance preview
and customer outage notices (88.2; psa/routing/impact.py,
psa/routing/alert_policy.py, psa/routing/maintenance_preview.py).

Alerts are fed to alert_policy.process() as facts — the same entry the
Rem0te and RMM intakes use after parsing — so nothing calls a provider.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset, Contact, Relationship, Service
from core.models import Organization
from psa.models import Ticket
from psa.tests._base import TEST_MIDDLEWARE

from . import alert_policy, impact
from .models import (
    AlertIncident,
    AlertMaintenanceWindow,
    AlertPolicySettings,
    AlertTicketLink,
)
from .tests_alerts import AlertBase, policy_on


def dep(org, child, parent, rel='depends', ctype='asset', ptype='asset'):
    """A relationship row `child` -> `parent` (default: `child` depends on `parent`)."""
    return Relationship.objects.create(organization=org, source_type=ctype, source_id=child.pk,
                                       target_type=ptype, target_id=parent.pk, relation_type=rel)


class GraphWalkTests(TestCase):
    """Bounds, cycles, edge meaning and customer isolation of the walk."""

    def setUp(self):
        self.org = Organization.objects.create(name='Alpha', slug='alpha-w')
        self.other = Organization.objects.create(name='Beta', slug='beta-w')
        mk = lambda n, o=None: Asset.objects.create(organization=o or self.org, name=n)
        self.router, self.switch, self.server, self.pc = mk('Router'), mk('Switch'), mk('Server'), mk('PC')
        dep(self.org, self.switch, self.router)
        dep(self.org, self.server, self.switch)
        dep(self.org, self.pc, self.server)

    def names(self, w):
        return sorted(Asset.objects.get(pk=pk).name for t, pk in w.reached() if t == 'asset')

    def test_depth_bound_and_truncation_flag(self):
        w = impact.walk(self.org, [('asset', self.router.pk)], depth=1)
        self.assertEqual(self.names(w), ['Switch'])
        self.assertTrue(w.truncated)
        w = impact.walk(self.org, [('asset', self.router.pk)], depth=4)
        self.assertEqual(self.names(w), ['PC', 'Server', 'Switch'])
        self.assertFalse(w.truncated)
        self.assertEqual(w.depth[('asset', self.pc.pk)], 3)

    def test_depth_is_clamped(self):
        self.assertEqual(impact.clamp_depth(0), 1)
        self.assertEqual(impact.clamp_depth(999), impact.MAX_DEPTH)
        self.assertEqual(impact.clamp_depth('x'), impact.DEFAULT_DEPTH)

    def test_cycle_is_visited_once(self):
        dep(self.org, self.router, self.pc)  # loop back to the start
        w = impact.walk(self.org, [('asset', self.router.pk)], depth=10)
        self.assertEqual(self.names(w), ['PC', 'Server', 'Switch'])
        self.assertEqual(len(w.parents), 4)
        self.assertFalse(w.truncated)

    def test_node_limit(self):
        hub = Asset.objects.create(organization=self.org, name='Hub')
        for i in range(impact.MAX_NODES + 5):
            dep(self.org, Asset.objects.create(organization=self.org, name=f'n{i}'), hub)
        w = impact.walk(self.org, [('asset', hub.pk)], depth=2)
        self.assertLessEqual(len(w.parents), impact.MAX_NODES)
        self.assertTrue(w.truncated)

    def test_reverse_walk_is_upstream(self):
        w = impact.walk(self.org, [('asset', self.pc.pk)], depth=4, reverse=True)
        self.assertEqual(self.names(w), ['Router', 'Server', 'Switch'])
        self.assertEqual([Asset.objects.get(pk=pk).name for _t, pk in w.path(('asset', self.router.pk))],
                         ['PC', 'Server', 'Switch', 'Router'])

    def test_parent_and_child_relations(self):
        host = Asset.objects.create(organization=self.org, name='Host')
        vm1 = Asset.objects.create(organization=self.org, name='VM1')
        vm2 = Asset.objects.create(organization=self.org, name='VM2')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=host.pk,
                                    target_type='asset', target_id=vm1.pk, relation_type='parent')
        dep(self.org, vm2, host, rel='child')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=host.pk,
                                    target_type='asset', target_id=self.pc.pk, relation_type='related')
        w = impact.walk(self.org, [('asset', host.pk)])
        self.assertEqual(self.names(w), ['VM1', 'VM2'])  # "related" carries no impact

    def test_services_are_walked(self):
        mail = Service.objects.create(organization=self.org, name='Email', criticality='high')
        dep(self.org, mail, self.server, ctype='service')
        data = impact.impact(self.org, [('asset', self.server.pk)])
        self.assertEqual([s['name'] for s in data['services']], ['Email'])
        self.assertEqual(data['services'][0]['path'], ['Server', 'Email'])
        self.assertEqual([a['name'] for a in data['assets']], ['PC'])
        self.assertEqual(data['customers'], [{'id': self.org.pk, 'name': 'Alpha'}])

    def test_other_customers_objects_are_never_reached(self):
        foreign = Asset.objects.create(organization=self.other, name='Beta server')
        # A stray row of this customer pointing at another customer's asset.
        dep(self.org, foreign, self.router)
        # Another customer's row that names this customer's assets.
        Relationship.objects.create(organization=self.other, source_type='asset', source_id=self.pc.pk + 1000,
                                    target_type='asset', target_id=self.router.pk, relation_type='depends')
        mine = Asset.objects.create(organization=self.org, name='Mine')
        Relationship.objects.create(organization=self.other, source_type='asset', source_id=mine.pk,
                                    target_type='asset', target_id=self.router.pk, relation_type='parent')
        w = impact.walk(self.org, [('asset', self.router.pk)], depth=4)
        self.assertEqual(self.names(w), ['PC', 'Server', 'Switch'])
        # A root of another customer is dropped.
        self.assertEqual(impact.walk(self.org, [('asset', foreign.pk)]).roots, [])
        self.assertEqual(impact.impact(self.other, [('asset', self.router.pk)])['customers'], [])

    def test_contacts_and_related_tickets(self):
        from psa.tests._base import _setup_seed
        _setup_seed()
        boss = Contact.objects.create(organization=self.org, first_name='Ann', last_name='Lee', email='a@x.test')
        user = Contact.objects.create(organization=self.org, first_name='Bo', last_name='Ng')
        stranger = Contact.objects.create(organization=self.other, first_name='Cy', last_name='Od')
        self.pc.primary_contact = boss
        self.pc.save(update_fields=['primary_contact'])
        Relationship.objects.create(organization=self.org, source_type='contact', source_id=user.pk,
                                    target_type='asset', target_id=self.server.pk, relation_type='related')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=self.server.pk,
                                    target_type='contact', target_id=stranger.pk, relation_type='related')
        from psa.models import Queue, TicketPriority, TicketStatus, TicketType
        t = Ticket.objects.create(organization=self.org, subject='PC slow', queue=Queue.objects.first(),
                                  priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
                                  status=TicketStatus.objects.filter(is_terminal=False).first(),
                                  related_asset=self.pc)
        data = impact.impact(self.org, [('asset', self.switch.pk)])
        self.assertEqual(sorted(c['name'] for c in data['contacts']), ['Ann Lee', 'Bo Ng'])
        self.assertEqual(data['contact_total'], 2)
        self.assertEqual([r['number'] for r in data['related_tickets']], [t.ticket_number])


class ProbableCauseTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name='Alpha', slug='alpha-c')
        mk = lambda n: Asset.objects.create(organization=self.org, name=n)
        self.router, self.switch, self.server = mk('Router'), mk('Switch'), mk('Server')
        dep(self.org, self.switch, self.router)
        dep(self.org, self.server, self.switch)

    def test_upstream_is_the_probable_cause_with_path(self):
        found = impact.probable_causes(self.org, {self.router.pk: 'offline', self.server.pk: 'offline',
                                                  self.switch.pk: 'disk'})
        self.assertEqual([c['name'] for c in found['causes']], ['Router'])
        rows = {r['name']: r['path'] for r in found['causes'][0]['explains']}
        self.assertEqual(rows['Server'], ['Router', 'Switch', 'Server'])
        self.assertIn('depend on it', found['causes'][0]['why'])
        self.assertEqual(found['effects'][self.server.pk], self.router.pk)

    def test_non_availability_alert_upstream_is_not_a_cause(self):
        found = impact.probable_causes(self.org, {self.router.pk: 'disk', self.server.pk: 'offline'})
        self.assertEqual(found['causes'], [])

    def test_lone_alert_has_no_cause(self):
        self.assertEqual(impact.probable_causes(self.org, {self.server.pk: 'offline'})['causes'], [])

    def test_loop_names_no_cause(self):
        dep(self.org, self.router, self.server)
        found = impact.probable_causes(self.org, {self.router.pk: 'offline', self.server.pk: 'offline'})
        self.assertEqual(found['causes'], [])
        self.assertEqual(sorted(c['name'] for c in found['circular']), ['Router', 'Server'])


class _DepBase(AlertBase):
    """Switch → Server (the Server depends on the Switch)."""

    def setUp(self):
        super().setUp()
        self.switch_asset = Asset.objects.create(organization=self.org, name='Core switch', asset_type='switch')
        self.switch = self.make_device('sw01', 'SW-01', asset=self.switch_asset, device_type='network')
        dep(self.org, self.asset, self.switch_asset)

    def facts(self, ext, device, category='offline', state='open'):
        return alert_policy.AlertFacts(
            source='rem0te', connection=self.conn, external_id=ext, organization=self.org, device=device,
            asset=alert_policy._device_asset(device), endpoint_id=device.external_id,
            device_name=device.device_name, site_name=device.site_name,
            site_key=alert_policy._site_key(self.conn, device, device.site_name), category=category,
            severity='critical', state=state, title=f'{device.device_name} {category}')

    def on(self, **kw):
        return policy_on(dependency_correlation=True, offline_hold_minutes=0, site_outage_threshold=0, **kw)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DependencyCorrelationTests(_DepBase):

    def test_off_by_default(self):
        s = AlertPolicySettings.load()
        self.assertFalse(s.dependency_correlation)
        self.assertEqual(s.outage_customer_notice, 'off')
        policy_on(offline_hold_minutes=0, site_outage_threshold=0)
        alert_policy.process(self.facts('a-sw', self.switch))
        alert_policy.process(self.facts('a-srv', self.device))
        self.assertEqual(AlertTicketLink.objects.filter(disposition='created').count(), 2)
        self.assertFalse(AlertIncident.objects.exists())

    def test_downstream_joins_the_upstream_ticket_once(self):
        self.on()
        up = alert_policy.process(self.facts('a-sw', self.switch))
        self.assertEqual(up.disposition, 'created')
        before = Ticket.objects.count()
        down = alert_policy.process(self.facts('a-srv', self.device))
        self.assertEqual(Ticket.objects.count(), before)
        self.assertEqual((down.disposition, down.ticket_id), ('outage_member', up.ticket_id))
        inc = AlertIncident.objects.get()
        self.assertEqual((inc.kind, inc.root_asset_id, inc.ticket_id), ('dependency', self.switch_asset.pk,
                                                                        up.ticket_id))
        self.assertIn('Core switch', down.reason)
        self.assertEqual([a['name'] for a in inc.impact['assets']], ['Server'])
        self.assertEqual([c['name'] for c in inc.probable_cause['causes']], ['Core switch'])
        # Replays (duplicate delivery, re-poll) change nothing.
        for _ in range(3):
            alert_policy.process(self.facts('a-srv', self.device))
            alert_policy.process(self.facts('a-sw', self.switch))
        self.assertEqual(Ticket.objects.count(), before)
        self.assertEqual(AlertIncident.objects.count(), 1)
        inc.refresh_from_db()
        self.assertEqual(inc.member_count, 2)

    def test_upstream_after_downstream_becomes_the_parent(self):
        self.on()
        down = alert_policy.process(self.facts('a-srv', self.device))
        self.assertEqual(down.disposition, 'created')
        up = alert_policy.process(self.facts('a-sw', self.switch))
        self.assertEqual(up.disposition, 'created')
        self.assertNotEqual(up.ticket_id, down.ticket_id)
        down.refresh_from_db()
        self.assertEqual(down.ticket.parent_ticket_id, up.ticket_id)
        inc = AlertIncident.objects.get()
        self.assertEqual(down.incident_id, inc.pk)
        self.assertEqual(inc.ticket_id, up.ticket_id)
        self.assertTrue(up.ticket.subject.startswith('[Alert] Dependency outage: SW-01'))
        alert_policy.process(self.facts('a-sw', self.switch))
        self.assertEqual(AlertIncident.objects.count(), 1)

    def test_children_stay_open_until_they_recover(self):
        self.on()
        up = alert_policy.process(self.facts('a-sw', self.switch))
        alert_policy.process(self.facts('a-srv', self.device))
        alert_policy.process(self.facts('a-sw', self.switch, state='resolved'))
        child = self.link('a-srv')
        inc = AlertIncident.objects.get()
        self.assertEqual((child.state, inc.status), ('open', 'open'))
        up.ticket.refresh_from_db()
        self.assertFalse(up.ticket.status.is_terminal)
        alert_policy.process(self.facts('a-srv', self.device, state='resolved'))
        inc.refresh_from_db()
        self.assertEqual(inc.status, 'resolved')
        up.ticket.refresh_from_db()
        self.assertFalse(up.ticket.status.is_terminal)  # a person closes it

    def test_non_availability_upstream_alert_does_not_group(self):
        self.on()
        alert_policy.process(self.facts('a-sw', self.switch, category='disk'))
        down = alert_policy.process(self.facts('a-srv', self.device))
        self.assertEqual(down.disposition, 'created')
        self.assertFalse(AlertIncident.objects.exists())

    def test_never_across_customers(self):
        self.on()
        beta_asset = Asset.objects.create(organization=self.other, name='Beta PC')
        beta_dev = self.make_device('bpc', 'BETA-PC', asset=beta_asset)
        RMMDevice = type(beta_dev)
        RMMDevice.objects.filter(pk=beta_dev.pk).update(organization=self.other)
        beta_dev.refresh_from_db()
        # Rows in either customer claiming the Beta PC depends on Alpha's switch.
        dep(self.org, beta_asset, self.switch_asset)
        dep(self.other, beta_asset, self.switch_asset, rel='child')
        alert_policy.process(self.facts('a-sw', self.switch))
        f = self.facts('b-pc', beta_dev)
        f.organization = self.other
        link = alert_policy.process(f)
        self.assertEqual(link.disposition, 'created')
        self.assertEqual(AlertIncident.objects.count(), 0)

    def test_ticket_panel_impact(self):
        self.on()
        Service.objects.create(organization=self.org, name='Payroll')
        svc = Service.objects.get(name='Payroll')
        dep(self.org, svc, self.asset, ctype='service')
        up = alert_policy.process(self.facts('a-sw', self.switch))
        alert_policy.process(self.facts('a-srv', self.device))
        data = impact.ticket_impact(up.ticket)
        self.assertTrue(data['stored'])
        self.assertEqual([s['name'] for s in data['impact']['services']], ['Payroll'])
        self.assertEqual(data['impact']['services'][0]['path'], ['Core switch', 'Server', 'Payroll'])

    def test_single_alert_ticket_impact_live(self):
        policy_on(offline_hold_minutes=0, site_outage_threshold=0)
        link = alert_policy.process(self.facts('a-sw', self.switch))
        self.assertEqual(link.ticket.related_asset_id, self.switch_asset.pk)
        data = impact.ticket_impact(link.ticket)
        self.assertFalse(data['stored'])
        self.assertEqual([a['name'] for a in data['impact']['assets']], ['Server'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OutageNoticeTests(_DepBase):
    """Customer notices go only to the customer's own status page, off by default."""

    def setUp(self):
        super().setUp()
        from statuspage.models import StatusPage
        self.page = StatusPage.objects.create(organization=self.org, title='Alpha status', is_enabled=True)

    def outage(self):
        alert_policy.process(self.facts('a-sw', self.switch))
        alert_policy.process(self.facts('a-srv', self.device))
        return AlertIncident.objects.get()

    def test_off_by_default_posts_nothing(self):
        from statuspage.models import StatusPageIncident
        self.on()
        inc = self.outage()
        self.assertIsNone(inc.status_incident_id)
        self.assertFalse(StatusPageIncident.objects.exists())

    def test_draft_once_unpublished_and_recovery_update(self):
        from django.core import mail

        from statuspage.models import StatusPageIncident
        self.on(outage_customer_notice='draft')
        inc = self.outage()
        notice = StatusPageIncident.objects.get()
        self.assertEqual((notice.page_id, notice.is_published, notice.ticket_id),
                         (self.page.pk, False, inc.ticket_id))
        self.assertNotIn('SW-01', notice.title)  # nothing internal on the page
        alert_policy.process(self.facts('a-srv', self.device))
        self.assertEqual(StatusPageIncident.objects.count(), 1)
        alert_policy.process(self.facts('a-sw', self.switch, state='resolved'))
        alert_policy.process(self.facts('a-srv', self.device, state='resolved'))
        self.assertEqual(list(notice.updates.values_list('stage', flat=True)), ['investigating', 'monitoring'])
        self.assertIsNone(StatusPageIncident.objects.get().resolved_at)
        self.assertEqual(len(mail.outbox), 0)

    def test_no_page_of_this_customer_no_notice(self):
        from statuspage.models import StatusPage, StatusPageIncident
        StatusPage.objects.filter(pk=self.page.pk).update(organization=self.other)
        self.on(outage_customer_notice='publish')
        self.outage()
        self.assertFalse(StatusPageIncident.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MaintenancePreviewTests(AlertBase):

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('mp-admin', 'mp@msp.example', 'pw')
        self.client.force_login(self.admin)
        self.pc_asset = Asset.objects.create(organization=self.org, name='Front desk PC')
        self.make_device('pc1', 'PC-1', asset=self.pc_asset, device_type='workstation')
        self.make_device('br1', 'BRANCH-1', site='Branch', site_id='br')
        dep(self.org, self.pc_asset, self.asset)
        self.svc = Service.objects.create(organization=self.org, name='Imaging')
        dep(self.org, self.svc, self.asset, ctype='service')
        from monitoring.models import WebsiteMonitor
        WebsiteMonitor.objects.create(organization=self.org, name='Alpha website', url='https://alpha.example')
        WebsiteMonitor.objects.create(organization=self.other, name='Beta website', url='https://beta.example')
        # Another customer's device on a site with the same name.
        beta = self.make_device('b1', 'BETA-SRV')
        type(beta).objects.filter(pk=beta.pk).update(organization=self.other)

    def post(self, **extra):
        start = timezone.localtime(timezone.now() + timedelta(hours=1))
        data = {'organization': self.org.pk, 'site_name': 'HQ', 'starts_at': start.strftime('%Y-%m-%dT%H:%M'),
                'ends_at': (start + timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M'), 'reason': 'Patching'}
        data.update(extra)
        return self.client.post(reverse('ticket_routing:alert_maintenance'), data)

    def test_preview_saves_nothing_and_lists_what_is_affected(self):
        from psa.models import (
            Queue,
            RecurringTicketSchedule,
            TicketPriority,
            TicketType,
        )
        RecurringTicketSchedule.objects.create(
            organization=self.org, client_org=self.org, name='Weekly backup check', template_subject='Check',
            queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first(), next_run_at=timezone.now() + timedelta(minutes=90))
        r = self.post(preview='1')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(AlertMaintenanceWindow.objects.exists())
        p = r.context['preview']
        self.assertEqual(sorted(d.device_name for d in p['devices']), ['PC-1', 'SRV-01'])
        self.assertEqual(sorted(a.name for a in p['assets']), ['Front desk PC', 'Server'])
        self.assertEqual([m.name for m in p['monitors']], ['Alpha website'])
        self.assertEqual([j.name for j in p['schedules']], ['Weekly backup check'])
        self.assertEqual([s['name'] for s in p['dependent']['services']], ['Imaging'])
        self.assertFalse(p['policy_on'])
        self.assertContains(r, 'nothing saved')
        self.assertContains(r, 'legacy mode')
        self.assertNotContains(r, 'BETA-SRV')
        self.assertNotContains(r, 'Beta website')

    def test_preview_matches_intake(self):
        """Every device the preview lists is suppressed at intake once saved."""
        policy_on()
        r = self.post(preview='1')
        listed = {d.pk for d in r.context['preview']['devices']}
        self.post()
        w = AlertMaintenanceWindow.objects.get()
        w.starts_at = timezone.now() - timedelta(minutes=1)
        w.save(update_fields=['starts_at'])
        from integrations.models import RMMDevice
        for d in RMMDevice.objects.filter(organization=self.org):
            f = alert_policy.AlertFacts(source='rem0te', connection=self.conn, external_id='x', organization=self.org,
                                        device=d, site_name=d.site_name, category='disk')
            self.assertEqual(alert_policy.maintenance_for(f, timezone.now()) is not None, d.pk in listed, d)

    def test_save_still_works(self):
        r = self.post()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(AlertMaintenanceWindow.objects.get().reason, 'Patching')

    def test_needs_routing_permission(self):
        self.client.force_login(self.tech)
        r = self.post(preview='1')
        self.assertIn(r.status_code, (302, 403))
        self.assertFalse(AlertMaintenanceWindow.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OutagePagesTests(_DepBase):
    """The ticket page shows the outage's impact and probable cause; the alert
    policy page saves the new settings."""

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('op-admin', 'op@msp.example', 'pw')
        self.client.force_login(self.admin)

    def test_ticket_page_shows_impact_and_cause(self):
        self.on()
        up = alert_policy.process(self.facts('a-sw', self.switch))
        alert_policy.process(self.facts('a-srv', self.device))
        r = self.client.get(reverse('psa:ticket_detail', args=[up.ticket.ticket_number]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Outage impact')
        self.assertContains(r, 'Probable cause: Core switch')
        self.assertContains(r, 'Core switch → Server')

    def test_settings_saved_and_bounded(self):
        r = self.client.post(reverse('ticket_routing:alerts'), {
            'mode': 'policy', 'default_action': 'create', 'offline_hold_minutes': 5, 'site_outage_threshold': 5,
            'site_outage_window_minutes': 15, 'dependency_correlation': 'on', 'dependency_depth': 99,
            'outage_customer_notice': 'bogus'})
        self.assertEqual(r.status_code, 302)
        s = AlertPolicySettings.load()
        self.assertEqual((s.dependency_correlation, s.dependency_depth, s.outage_customer_notice), (True, 10, 'off'))
