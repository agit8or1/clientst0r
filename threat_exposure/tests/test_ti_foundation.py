"""119.2 Phase 119 foundation: the shared data model (constraints, the
EvidenceFields base shared by both observation tables, advisory keys per
source, matches keyed by threat), the data migration of existing
AdvisoryMatch rows, customer isolation, the eight permissions and their role
defaults, the switches (all off, effective only under "Threat intelligence"),
the settings page group and every scheduled task idle while switched off."""
from io import StringIO

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.http import Http404, HttpResponse
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings

from accounts.models import RoleTemplate
from psa.tests._base import TEST_MIDDLEWARE
from assets.models import Asset
from core.models import ScheduledTask
from core.testing_migrations import migrate_to, restore_latest_schema, schema_differences
from threat_exposure import access, intel, jobs
from threat_exposure.models import (Advisory, AdvisoryMatch, CampaignTarget, ExternalService, IntelFetchRun,
                                    IntelSource, InventoryObservation, Manufacturer, NewsItem, Observation,
                                    PatchSupersedence, Product, RemediationCampaign, Threat, ThreatExposureSettings,
                                    ThreatTriage)
from threat_exposure.models.base import EvidenceFields
from threat_exposure.models.config import FEATURE_SWITCHES, INTEL_SWITCHES
from threat_exposure.tests.test_foundation import _Base, builtin_role, make_tech, set_system

NEW_PERMS = ('threat_view_intel', 'threat_manage_intel_sources', 'threat_manage_catalog',
             'threat_manage_watchlists', 'threat_confirm_applicability', 'threat_mark_not_affected',
             'threat_manage_campaigns', 'threat_run_sync')
NEW_SWITCHES = ('intel_vuln_feeds_enabled', 'intel_news_enabled', 'intel_impact_enabled',
                'intel_auto_reassess_enabled', 'intel_score_contribution_enabled', 'intel_auto_tickets_enabled',
                'intel_campaigns_enabled', 'intel_emergency_notifications_enabled', 'intel_ai_enabled',
                'intel_public_ai_enabled', 'intel_customer_reports_enabled', 'intel_portal_visibility_enabled',
                'intel_watchlists_enabled', 'intel_m365_refresh_enabled')


def settings_on(**values):
    st = ThreatExposureSettings.get()
    for k, v in values.items():
        setattr(st, k, v)
    st.save()


def source(key='nvd', **kw):
    kw.setdefault('label', key.upper())
    kw.setdefault('kind', 'vuln_catalog')
    kw.setdefault('url', f'https://{key}.example.invalid/feed')
    return IntelSource.objects.create(key=key, **kw)


class SwitchTests(_Base):
    def test_new_switches_registered_and_off(self):
        self.assertEqual(set(INTEL_SWITCHES), set(NEW_SWITCHES))
        defaults = {f: d for f, _l, d in FEATURE_SWITCHES}
        st = ThreatExposureSettings()
        for name in NEW_SWITCHES:
            self.assertIs(defaults[name], False, name)
            self.assertFalse(getattr(st, name), name)
            self.assertFalse(ThreatExposureSettings._meta.get_field(name).default, name)
            self.assertFalse(access.intel_feature_enabled(name), name)

    def test_effective_only_under_threat_intelligence_and_the_module(self):
        settings_on(intel_vuln_feeds_enabled=True)
        self.assertTrue(access.feature_enabled('intel_vuln_feeds_enabled'))
        self.assertFalse(access.intel_feature_enabled('intel_vuln_feeds_enabled'))   # threat_intel off
        settings_on(threat_intel_enabled=True)
        self.assertTrue(access.intel_feature_enabled('intel_vuln_feeds_enabled'))
        set_system(threat_exposure_enabled=False)
        self.assertFalse(access.intel_feature_enabled('intel_vuln_feeds_enabled'))

    def test_phase_118_switch_also_needed(self):
        settings_on(threat_intel_enabled=True, intel_auto_tickets_enabled=True, intel_ai_enabled=True,
                    intel_public_ai_enabled=True)
        self.assertFalse(access.intel_feature_enabled('intel_auto_tickets_enabled'))
        settings_on(automated_tickets_enabled=True)
        self.assertTrue(access.intel_feature_enabled('intel_auto_tickets_enabled'))
        # OPTIONAL AI: also AI assistance and psa_ai_enabled.
        set_system(psa_ai_enabled=True)
        self.assertFalse(access.intel_feature_enabled('intel_public_ai_enabled'))
        settings_on(ai_assistance_enabled=True)
        self.assertTrue(access.intel_feature_enabled('intel_public_ai_enabled'))
        set_system(psa_ai_enabled=False)
        self.assertFalse(access.intel_feature_enabled('intel_ai_enabled'))

    def test_new_sources_start_disabled(self):
        self.assertFalse(source().enabled)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_settings_page_groups_the_switches(self):
        c = Client()
        c.force_login(self.su)
        r = c.get('/threat-exposure/settings/')
        self.assertContains(r, 'id="intel-switches"')
        body = r.content.decode()
        group = body[body.index('id="intel-switches"'):]
        group = group[:group.index('</fieldset>')]
        for name in ('threat_intel_enabled',) + NEW_SWITCHES:
            self.assertIn(f's-{name}', group, name)


class PermissionTests(_Base):
    def test_registered_not_customer_assignable_and_fields(self):
        from accounts.permission_registry import REGISTRY
        self.assertEqual(set(access.INTEL_PERMS), set(NEW_PERMS))
        for key in NEW_PERMS:
            self.assertIn(key, REGISTRY, key)
            self.assertEqual(REGISTRY[key].module, 'threat', key)
            self.assertFalse(REGISTRY[key].customer_assignable, key)
            self.assertFalse(RoleTemplate._meta.get_field(key).default, key)

    def test_role_defaults(self):
        for key in ('org_owner', 'org_admin', 'security_admin'):
            role = builtin_role(key)
            self.assertTrue(all(getattr(role, k) for k in NEW_PERMS), key)
        l1 = builtin_role('tech_l1')
        self.assertTrue(l1.threat_view_intel and l1.threat_manage_watchlists)
        self.assertFalse(l1.threat_confirm_applicability or l1.threat_mark_not_affected)
        for key in ('tech_l2', 'tech_l3', 'security_analyst', 'service_manager'):
            role = builtin_role(key)
            self.assertTrue(role.threat_confirm_applicability and role.threat_mark_not_affected, key)
            self.assertFalse(role.threat_manage_intel_sources or role.threat_manage_catalog, key)
        self.assertTrue(builtin_role('service_manager').threat_manage_campaigns)
        self.assertTrue(builtin_role('auditor').threat_view_intel)
        self.assertFalse(builtin_role('auditor').threat_confirm_applicability)
        for key in ('customer_admin', 'customer_user', 'customer_readonly'):
            role = builtin_role(key)
            self.assertFalse(any(getattr(role, k) for k in NEW_PERMS), key)

    def test_require_intel_perm(self):
        view = access.require_intel_perm()(lambda request: HttpResponse('ok'))
        rf = RequestFactory()
        tech = make_tech('ti-tech', role_key='tech_l1', orgs=[self.a])
        nobody = make_tech('ti-cust', role_key='customer_admin', orgs=[self.a])

        def call(user):
            req = rf.get('/x/')
            req.user = user
            return view(req), req

        with self.assertRaises(Http404):         # Threat intelligence off
            call(tech)
        settings_on(threat_intel_enabled=True)
        resp, req = call(tech)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(req.threat_org_ids, {self.a.pk})
        with self.assertRaises(PermissionDenied):
            call(nobody)
        set_system(threat_exposure_enabled=False)
        with self.assertRaises(Http404):
            call(self.su)


class EvidenceBaseTests(_Base):
    def test_both_observation_tables_share_the_evidence_fields(self):
        for name in EvidenceFields.EVIDENCE_FIELD_NAMES:
            a, b = Observation._meta.get_field(name), InventoryObservation._meta.get_field(name)
            self.assertEqual(type(a), type(b), name)
            self.assertEqual(a.deconstruct()[3].get('max_length'), b.deconstruct()[3].get('max_length'), name)
            self.assertEqual(a.choices, b.choices, name)
        self.assertTrue(issubclass(Observation, EvidenceFields))
        self.assertTrue(issubclass(InventoryObservation, EvidenceFields))
        # superseded_by points at its own table.
        self.assertIs(InventoryObservation._meta.get_field('superseded_by').related_model, InventoryObservation)
        self.assertIs(Observation._meta.get_field('superseded_by').related_model, Observation)


class AdvisoryModelTests(_Base):
    def test_advisory_gets_a_threat(self):
        a = Advisory.objects.create(key='CVE-2026-1111', title='T', product='Widget')
        self.assertEqual(a.threat.canonical_key, 'CVE-2026-1111')
        b = Advisory.objects.create(key='VENDOR-SA-1', title='V', product='Widget')
        self.assertTrue(b.threat.canonical_key.startswith('TI-'))
        nvd, osv = source('nvd'), source('osv', kind='ecosystem')
        c = Advisory.objects.create(key='CVE-2026-1111', title='T', product='Widget', intel_source=nvd,
                                    source_advisory_id='CVE-2026-1111', source='feed')
        self.assertEqual(c.threat_id, a.threat_id)                       # one threat per CVE
        Advisory.objects.create(key='CVE-2026-1111', title='T', product='Widget', intel_source=osv,
                                source_advisory_id='GHSA-xxxx', source='feed')
        self.assertEqual(Threat.objects.get(canonical_key='CVE-2026-1111').advisories.count(), 3)

    def test_key_unique_per_source(self):
        nvd = source('nvd')
        Advisory.objects.create(key='CVE-2026-2222', title='T', product='Widget')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Advisory.objects.create(key='CVE-2026-2222', title='T2', product='Widget')        # local namespace
        Advisory.objects.create(key='CVE-2026-2222', title='T', product='Widget', intel_source=nvd,
                                source_advisory_id='CVE-2026-2222', source='feed')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Advisory.objects.create(key='other', title='T', product='Widget', intel_source=nvd,
                                    source_advisory_id='CVE-2026-2222', source='feed')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Advisory.objects.create(key='no-id', title='T', product='Widget', intel_source=nvd, source='feed')

    def test_advisory_form_still_refuses_a_duplicate_local_key(self):
        from threat_exposure.forms_intel import AdvisoryForm
        Advisory.objects.create(key='CVE-2026-3333', title='T', product='Widget')
        form = AdvisoryForm(data={'key': 'CVE-2026-3333', 'title': 'x', 'product': 'Widget', 'severity': 'high',
                                  'is_active': 'on'})
        self.assertFalse(form.is_valid())
        self.assertIn('key', form.errors)

    def test_threat_constraints(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Threat.objects.create(canonical_key='CVE-2026-4444', epss_probability=1.5)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Threat.objects.create(canonical_key='CVE-2026-4445', cvss_score=11)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Threat.objects.create(canonical_key='CVE-2026-4444')
            Threat.objects.create(canonical_key='CVE-2026-4444')


class MatchKeyTests(_Base):
    def setUp(self):
        super().setUp()
        settings_on(threat_intel_enabled=True)
        self.nvd = source('nvd')
        self.local = Advisory.objects.create(key='CVE-2026-5555', title='T', product='Exchange Server')
        self.feed = Advisory.objects.create(key='CVE-2026-5555', title='T', product='Exchange Server',
                                            intel_source=self.nvd, source_advisory_id='CVE-2026-5555',
                                            source='feed')

    def make(self, adv, org, key='service:1:app'):
        return AdvisoryMatch.objects.create(organization=org, advisory=adv, match_key=key, inventory_kind='service',
                                            inventory_label='x', computed_status='potentially_affected',
                                            status='potentially_affected')

    def test_match_keyed_by_threat(self):
        m = self.make(self.local, self.a)
        self.assertEqual(m.threat_id, self.local.threat_id)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(self.feed, self.a)                     # same CVE, same item: counted once
        self.make(self.feed, self.b)                         # another customer: its own row

    def test_correlation_counts_two_feeds_once(self):
        ExternalService.objects.create(organization=self.a, name='Exchange Server', app_version='15.2')
        summary = intel.correlate_org(self.a)
        self.assertEqual(summary['created'], 1)
        rows = AdvisoryMatch.objects.filter(organization=self.a)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().threat.canonical_key, 'CVE-2026-5555')
        self.assertEqual(intel.correlate_org(self.a)['created'], 0)   # idempotent

    def test_fuzzy_basis_cannot_confirm(self):
        m = self.make(self.local, self.a)
        m.status = 'confirmed_affected'
        m.match_basis = 'fuzzy'
        with self.assertRaises(ValidationError):
            m.clean()
        m.match_basis = 'range'
        m.clean()


class InventoryAndIsolationTests(_Base):
    def obs(self, org, **kw):
        kw.setdefault('kind', 'software')
        kw.setdefault('product_reported', 'Widget')
        return InventoryObservation.objects.create(organization=org, **kw)

    def test_observation_needs_a_subject_and_same_customer(self):
        o = InventoryObservation(organization=self.a, kind='software', product_reported='Widget')
        with self.assertRaises(ValidationError):
            o.full_clean()
        other = Asset.objects.create(organization=self.b, name='B1')
        o.asset = other
        with self.assertRaises(ValidationError):
            o.clean()
        o.asset = Asset.objects.create(organization=self.a, name='A1')
        o.full_clean()

    def test_one_current_row_per_source_fact(self):
        self.obs(self.a, adapter_key='ninjaone', source_record_id='dev-1', fingerprint='f', rmm_device_id='1')
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.obs(self.a, adapter_key='ninjaone', source_record_id='dev-1', fingerprint='f', rmm_device_id='1')
        self.obs(self.a, adapter_key='ninjaone', source_record_id='dev-1', fingerprint='f', rmm_device_id='1',
                 is_current=False)                                                    # history is kept
        self.obs(self.b, adapter_key='ninjaone', source_record_id='dev-1', fingerprint='f', rmm_device_id='1')

    def test_technician_scoped_to_a_never_sees_b(self):
        self.obs(self.a, subject_label='A app')
        self.obs(self.b, subject_label='B app')
        tech = make_tech('ti-iso', orgs=[self.a])
        qs = access.scope_queryset(InventoryObservation.objects.all(), tech, 'threat_view_details')
        self.assertEqual(set(qs.values_list('organization_id', flat=True)), {self.a.pk})
        self.assertEqual(qs.count(), 1)
        camp = RemediationCampaign.objects.create(title='Patch')
        CampaignTarget.objects.create(campaign=camp, organization=self.a)
        CampaignTarget.objects.create(campaign=camp, organization=self.b)
        self.assertEqual(access.scope_queryset(CampaignTarget.objects.all(), tech, 'threat_view_details').count(),
                         1)

    def test_shared_rows_have_no_customer(self):
        for model in (IntelSource, IntelFetchRun, NewsItem, Threat, Manufacturer, Product):
            self.assertFalse(any(f.name == 'organization' for f in model._meta.get_fields()), model.__name__)
        # 119.3: the catalog seed (0013_catalog_seed) already holds Microsoft, so use an unseeded vendor.
        mfr = Manufacturer.objects.create(name='Foundation Vendor', normalized_name='foundation vendor')
        p = Product.objects.create(manufacturer=mfr, name='Foundation Server', normalized_name='foundation server')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.create(manufacturer=mfr, name='Foundation server', normalized_name='foundation server')
        with self.assertRaises(IntegrityError), transaction.atomic():
            PatchSupersedence.objects.create(product=p, update_id='KB1', supersedes_id='KB1')

    def test_news_unique_per_source_and_triage_rules(self):
        src = source('news1', kind='news')
        NewsItem.objects.create(source=src, guid='g1', url='https://n.example.invalid/1', headline='H')
        with self.assertRaises(IntegrityError), transaction.atomic():
            NewsItem.objects.create(source=src, guid='g1', url='https://n.example.invalid/2', headline='H2')
        threat = Threat.objects.create(canonical_key='CVE-2026-6666')
        with self.assertRaises(IntegrityError), transaction.atomic():
            ThreatTriage.objects.create(threat=threat, action='follow')            # nobody
        t = ThreatTriage(threat=threat, action='dismiss', user=self.su)
        with self.assertRaises(ValidationError):
            t.clean()
        ThreatTriage.objects.create(threat=threat, action='follow', user=self.su)  # install-wide (no customer)


class SchedulerTests(_Base):
    def test_every_task_registered_disabled(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        choices = {k for k, _l in ScheduledTask.TASK_TYPES}
        ScheduledTask.get_or_create_defaults()
        self.assertEqual(set(jobs.TI_TASKS), {'ti_feeds_vuln', 'ti_feeds_news', 'ti_inventory', 'ti_correlate',
                                              'ti_reconcile', 'ti_connectors', 'ti_alerts', 'ti_briefings',
                                              'ti_retention'})
        for task, (command, args, switch, _owner) in jobs.TI_TASKS.items():
            with self.subTest(task=task):
                self.assertIn(task, choices)
                self.assertEqual(COMMAND_TASKS[task], (command, args))
                self.assertEqual(jobs.SCHEDULED_TASKS[task], (command, args, switch))
                self.assertFalse(ScheduledTask.objects.get(task_type=task).enabled)

    def test_every_task_idle_when_off(self):
        for task, (command, args, switch, _owner) in jobs.TI_TASKS.items():
            out = StringIO()
            call_command(command, *args, stdout=out)
            self.assertIn('Threat intelligence is off', out.getvalue(), task)
        settings_on(threat_intel_enabled=True)
        out = StringIO()
        call_command('threat_intel_feeds', '--kind', 'news', stdout=out)
        self.assertIn('"Security newsfeeds" is off', out.getvalue())
        settings_on(intel_news_enabled=True)
        out = StringIO()
        call_command('threat_intel_feeds', '--kind', 'news', stdout=out)
        # 119.8 registered the news runner: it runs (no source is enabled, so nothing is fetched).
        self.assertIn('0 source(s) fetched', out.getvalue())
        set_system(threat_exposure_enabled=False)
        out = StringIO()
        call_command('threat_intel_retention', stdout=out)
        self.assertIn('Threat & Exposure Assessment is off', out.getvalue())
        self.assertFalse(IntelFetchRun.objects.exists())

    def test_registered_runner_is_called(self):
        settings_on(threat_intel_enabled=True)
        calls = []
        before = jobs.TI_RUNNERS.get('ti_retention')   # 119.29 registers the real runner: restore it
        jobs.TI_RUNNERS['ti_retention'] = 'threat_exposure.tests.test_ti_foundation:_runner'
        try:
            _RUNNER_CALLS.clear()
            call_command('threat_intel_retention', stdout=StringIO())
            calls = list(_RUNNER_CALLS)
        finally:
            if before:
                jobs.TI_RUNNERS['ti_retention'] = before
            else:
                jobs.TI_RUNNERS.pop('ti_retention', None)
        self.assertEqual(calls, ['ran'])


_RUNNER_CALLS = []


def _runner(write, **options):
    _RUNNER_CALLS.append('ran')
    return 'done'


class AdvisoryMatchMigrationTests(TransactionTestCase):
    """Reversal to 0011 and advancement back to the latest state (roadmap 51.160).

    0012_ti_foundation re-keys existing 118.25 matches: rows built on the 0011
    schema keep their manual status and get the advisory's threat. Around it the
    supported reversal and the upgrade path keep customer data outside the
    reversed migrations, the catalog seed (0013_catalog_seed) rebuilds the same
    manufacturer aliases against its historical models, the settings row keeps
    working, and the schema ends up matching the models with every MariaDB
    conditional unique rule enforced. One reverse/forward cycle: each costs
    minutes (tens of minutes on MariaDB).
    """
    serialized_rollback = True
    migrate_from = [('threat_exposure', '0011_intel')]
    migrate_to = [('threat_exposure', '0012_ti_foundation')]

    def tearDown(self):
        # Leave the schema at the latest state for the following tests; if that
        # fails (a half-applied migration on MariaDB) or the tables do not match
        # the models, the schema is rebuilt and the failure reported, so later
        # classes never run on a broken schema.
        try:
            restore_latest_schema()
        finally:
            super().tearDown()

    def test_existing_matches_rekeyed_without_loss(self):
        from core.models import Organization
        from threat_exposure.models import ManufacturerAlias
        # Customer data and settings at the latest state, before the reversal.
        keep = Organization.objects.create(name='MIG-KEEP', slug='mig-keep')
        kept_asset = Asset.objects.create(organization=keep, name='Keep-1')
        st = ThreatExposureSettings.get()
        st.intel_dashboard_cache_seconds = 123
        st.save()
        aliases_before = set(ManufacturerAlias.objects.filter(origin='builtin')
                             .values_list('normalized_alias', 'manufacturer__normalized_name'))
        self.assertTrue(aliases_before)

        # Supported reversal. migrate_to handles the MariaDB conditional-unique
        # emulation the way the migrate command does (a bare executor.migrate
        # fails there with 1072 on 0012's RemoveField of an emulated column).
        migrate_to(self.migrate_from)
        executor = MigrationExecutor(connection)
        old = executor.loader.project_state(self.migrate_from).apps
        Org = old.get_model('core', 'Organization')
        OldAdvisory = old.get_model('threat_exposure', 'Advisory')
        OldMatch = old.get_model('threat_exposure', 'AdvisoryMatch')
        self.assertTrue(Org.objects.filter(pk=keep.pk).exists())
        org = Org.objects.create(name='MIG-A', slug='mig-a')
        cve = OldAdvisory.objects.create(key='CVE-2026-7777', title='Old CVE', product='Widget', severity='high',
                                         exploited=True)
        vendor = OldAdvisory.objects.create(key='VENDOR-1', title='Vendor', product='Widget', severity='low')
        twin = OldAdvisory.objects.create(key='CVE-2026-7777-v5', title='Copy', product='Widget', severity='low')
        for adv, status in ((cve, 'mitigated'), (vendor, 'potentially_affected'), (twin, 'version_unknown')):
            OldMatch.objects.create(organization=org, advisory=adv, match_key='service:1:app',
                                    inventory_kind='service', inventory_label='Svc', computed_status=status,
                                    status=status, manual_status='mitigated' if adv is cve else '',
                                    manual_note='kept' if adv is cve else '')

        # Historical advancement 0011 -> 0012: existing matches re-keyed, nothing lost.
        migrate_to(self.migrate_to)
        executor = MigrationExecutor(connection)
        new = executor.loader.project_state(self.migrate_to).apps
        Advisory2 = new.get_model('threat_exposure', 'Advisory')
        Match2 = new.get_model('threat_exposure', 'AdvisoryMatch')
        Threat2 = new.get_model('threat_exposure', 'Threat')
        self.assertEqual(Match2.objects.count(), 3)                     # nothing merged or deleted
        self.assertFalse(Match2.objects.filter(threat__isnull=True).exists())
        a = Advisory2.objects.get(key='CVE-2026-7777')
        self.assertEqual(a.threat.canonical_key, 'CVE-2026-7777')
        self.assertEqual(a.threat.exploitation_status, 'active')
        self.assertEqual(a.cve_ids, ['CVE-2026-7777'])
        self.assertTrue(Advisory2.objects.get(key='VENDOR-1').threat.canonical_key.startswith('TI-'))
        self.assertNotEqual(Advisory2.objects.get(key='CVE-2026-7777-v5').threat_id, a.threat_id)
        m = Match2.objects.get(advisory__key='CVE-2026-7777')
        self.assertEqual((m.threat_id, m.manual_status, m.manual_note), (a.threat_id, 'mitigated', 'kept'))
        for match in Match2.objects.all():
            self.assertEqual(match.threat_id, match.advisory.threat_id)
        self.assertEqual(Threat2.objects.count(), 3)

        # Upgrade to the latest state (0013_catalog_seed runs on its historical models).
        executor.loader.build_graph()
        migrate_to(executor.loader.graph.leaf_nodes())
        self.assertEqual(schema_differences(), [])
        matches = AdvisoryMatch.objects.filter(organization_id=org.pk)
        self.assertEqual(matches.count(), 3)
        self.assertEqual(set(matches.values_list('organization__slug', flat=True)), {'mig-a'})
        self.assertEqual(matches.get(advisory__key='CVE-2026-7777').manual_note, 'kept')
        self.assertFalse(matches.filter(threat__isnull=True).exists())
        # Customer data outside the reversed migrations is untouched.
        self.assertTrue(Asset.objects.filter(pk=kept_asset.pk, organization=keep, name='Keep-1').exists())
        # The seeded manufacturer aliases come back identical, each with its manufacturer.
        self.assertEqual(set(ManufacturerAlias.objects.filter(origin='builtin')
                             .values_list('normalized_alias', 'manufacturer__normalized_name')), aliases_before)
        self.assertFalse(ManufacturerAlias.objects.filter(manufacturer__isnull=True).exists())
        # The settings row survives; a column the reversal removed comes back at its default.
        st = ThreatExposureSettings.objects.get(pk=1)
        self.assertEqual(st.intel_dashboard_cache_seconds,
                         ThreatExposureSettings._meta.get_field('intel_dashboard_cache_seconds').default)
        if connection.vendor == 'mysql':
            out = StringIO()
            call_command('check_conditional_unique', stdout=out)
            self.assertIn('All conditional unique constraints are enforced.', out.getvalue())
        Organization.objects.filter(pk__in=[org.pk, keep.pk]).delete()


class CatalogSeedHistoricalStateTests(TestCase):
    """0013_catalog_seed runs `catalog.seed.apply(apps)` with the historical models
    of 0013_catalog, while the same function also serves the live models. Every
    field the seed names must exist in that historical state, or a fresh install
    (or a reversal and re-advancement) breaks the moment the seed changes."""

    def test_seed_runs_against_its_historical_models(self):
        from core.testing_migrations import OriginalsLoader
        from threat_exposure.catalog import seed as catalog_seed
        # The original history, not the squashed migration a new database applies (51.158).
        state = OriginalsLoader(None, ignore_no_migrations=True).project_state(('threat_exposure', '0013_catalog'))
        historical = state.apps

        class _Rollback(Exception):
            pass
        try:
            with transaction.atomic():
                # get_or_create validates the names in `defaults` too (FieldError otherwise).
                self.assertGreater(catalog_seed.apply(historical), 0)
                raise _Rollback
        except _Rollback:
            pass
        # Live models give the same products (idempotent: nothing new on a seeded database).
        before = Product.objects.count()
        catalog_seed.apply()
        self.assertEqual(Product.objects.count(), before)
