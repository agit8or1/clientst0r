"""
Vault security state (roadmap 151.2, WP-03): generations, worker-safe
counters, dedupe, lockdown / suspension queries, DoS resistance, the codex
table clean-up and the new permissions.

Concurrency tests run real threads, each with its own database connection,
against a FILE-backed SQLite database configured exactly like production
(WAL, busy timeout, IMMEDIATE transactions). The default test database is an
in-memory shared-cache SQLite database, where concurrent connections fail
with "table is locked" instead of waiting, so it cannot show worker
behaviour. The file database holds only the tables these tests need (created
with the schema editor from the real models), so no full migrate is needed.
What this verifies: separate connections (= separate workers) see each
other's committed writes with no cache involved, and the increment / dedupe
code is exact when writers contend for the database lock. What it does not:
MySQL row-lock behaviour (pending, no MySQL instance here).
"""
from __future__ import annotations

import shutil
import tempfile
import threading
from datetime import timedelta
from importlib import import_module

from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connections, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core import testing_scratch_db as scratch_db
from accounts.models import Membership, Role, RoleTemplate, derive_legacy_flags
from core.models import Organization
from vault import counters, generation, policy_state
from vault.models import Password
from vault.models_security import (
    VaultAccessCounter, VaultCustomerTouch, VaultLockdown, VaultLockdownTarget, VaultPolicyGeneration,
    VaultSecurityIncident, VaultSecuritySettings, VaultSessionGeneration, VaultSuspension,
)

ALIAS = 'vault_wp03_file'
EMPTY_ALIAS = 'vault_wp03_empty'
FILE_MODELS = (User, VaultPolicyGeneration, VaultSessionGeneration, VaultSecurityIncident, VaultLockdown,
               VaultLockdownTarget, VaultSuspension, VaultAccessCounter, VaultCustomerTouch)
THREADS = 8
PER_THREAD = 50


def _run_threads(target, n=THREADS):
    """Start n threads at the same moment (barrier); each closes its own
    connection. Re-raises the first error from any thread."""
    barrier = threading.Barrier(n)
    errors, results = [], [None] * n

    def run(i):
        try:
            barrier.wait()
            results[i] = target(i)
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            errors.append(exc)
        finally:
            connections[ALIAS].close()
    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    if errors:
        raise errors[0]
    return results


class FileDatabaseConcurrencyTests(SimpleTestCase):
    """Real threads, separate connections, file SQLite (production options)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.mkdtemp(prefix='vault-wp03-')
        # Allow this class's own threaded connections to the file databases
        # (set after setUpClass so the runner does not try to create test
        # databases for them).
        cls.databases = frozenset({ALIAS, EMPTY_ALIAS})
        try:
            # File SQLite with the production options, or scratch MariaDB databases.
            scratch_db.add(ALIAS, cls.tmp, 'state', FILE_MODELS)
            scratch_db.add(EMPTY_ALIAS, cls.tmp, 'empty')
            # bulk_create: no post_save receivers (they would write profiles
            # to the default database).
            users = User.objects.db_manager(ALIAS)
            users.bulk_create([User(username='wp03-file-user', password='!'),
                               User(username='wp03-file-other', password='!')])
            cls.user = users.get(username='wp03-file-user')
            cls.other = users.get(username='wp03-file-other')
        except BaseException:
            cls.tearDownClass()  # unittest skips tearDownClass when setUpClass fails
            raise

    @classmethod
    def tearDownClass(cls):
        for alias in (ALIAS, EMPTY_ALIAS):
            scratch_db.remove(alias)
        policy_state.clear_snapshot_cache()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        policy_state.clear_snapshot_cache()

    def test_journal_mode_is_wal_like_production(self):
        if not scratch_db.is_sqlite(ALIAS):
            self.skipTest('SQLite journal mode; MariaDB has no journal_mode')
        with connections[ALIAS].cursor() as cursor:
            cursor.execute('PRAGMA journal_mode')
            self.assertEqual(cursor.fetchone()[0].lower(), 'wal')

    def test_generation_bump_is_visible_to_another_connection_without_cache(self):
        seen = {}
        ready, bumped = threading.Event(), threading.Event()

        def reader():
            # This thread's connection plays a second worker: it reads, waits
            # for the other worker's bump, and reads again on the same
            # connection.
            try:
                seen['before'] = generation.read_policy_generation(using=ALIAS)
                ready.set()
                bumped.wait(30)
                seen['after'] = generation.read_policy_generation(using=ALIAS)
            finally:
                connections[ALIAS].close()

        t = threading.Thread(target=reader)
        t.start()
        ready.wait(30)
        cache.clear()
        with transaction.atomic(using=ALIAS):
            generation.bump_policy_generation(using=ALIAS)
        bumped.set()
        t.join(30)
        self.assertEqual(seen['after'], seen['before'] + 1)

        # A fresh connection (a worker started later) sees it too.
        def fresh(_):
            return generation.read_policy_generation(using=ALIAS)
        self.assertEqual(set(_run_threads(fresh, 2)), {seen['after']})

    def test_lockdown_made_by_one_worker_applies_on_the_next_request_of_another(self):
        self.assertFalse(policy_state.is_locked_down(user=self.user, using=ALIAS))  # snapshot primed
        primed = policy_state.snapshot(using=ALIAS).generation

        def activate(_):
            VaultLockdown.objects.using(ALIAS).create(scope='install', reason='test')
        _run_threads(activate, 1)
        self.assertTrue(policy_state.is_locked_down(user=self.user, using=ALIAS))
        self.assertGreater(policy_state.snapshot(using=ALIAS).generation, primed)

        lockdown = VaultLockdown.objects.using(ALIAS).filter(recovered_at__isnull=True).get()

        def recover(_):
            row = VaultLockdown.objects.using(ALIAS).get(pk=lockdown.pk)
            row.recovered_at = timezone.now()
            row.recovery_method = 'console'
            row.save()
        _run_threads(recover, 1)
        self.assertFalse(policy_state.is_locked_down(user=self.user, using=ALIAS))

    def test_counter_increments_from_8_threads_by_50_sum_exactly(self):
        at = timezone.now().replace(second=5, microsecond=0)

        def work(i):
            for n in range(PER_THREAD):
                if n % 2:
                    # Inside a transaction, like the disclosure path.
                    with transaction.atomic(using=ALIAS):
                        counters.increment('human_disclosure', actor_id=self.user.pk, at=at, using=ALIAS)
                else:
                    counters.increment('human_disclosure', actor_id=self.user.pk, at=at, using=ALIAS)
        _run_threads(work)
        self.assertEqual(
            counters.window_sum('human_disclosure', actor_id=self.user.pk, window_seconds=300, now=at,
                                using=ALIAS),
            THREADS * PER_THREAD)
        # All of it in one bucket row: the INSERT race resolved to one row.
        self.assertEqual(VaultAccessCounter.objects.using(ALIAS).filter(
            actor_id=self.user.pk, metric='human_disclosure').count(), 1)

    def test_distinct_customer_touches_under_concurrency(self):
        now = timezone.now()

        def work(i):
            for org_id in range(1, 7):  # every thread touches the same 6 customers
                counters.touch_customer(self.other.pk, 1000 + org_id, at=now, using=ALIAS)
        _run_threads(work)
        counters.touch_customer(self.other.pk, 999, at=now - timedelta(minutes=30), using=ALIAS)
        self.assertEqual(counters.distinct_customers(self.other.pk, 300, now=now, using=ALIAS), 6)
        self.assertEqual(counters.distinct_customers(self.other.pk, 3600, now=now, using=ALIAS), 7)
        self.assertEqual(VaultCustomerTouch.objects.using(ALIAS).filter(
            actor_id=self.other.pk, bucket=counters.bucket_for(now)).count(), 6)

    def test_incident_dedupe_key_unique_under_concurrent_inserts(self):
        now = timezone.now()

        def work(i):
            _, created = VaultSecurityIncident.record(
                'reveal_burst_alert:1:42', rule_key='reveal_burst_alert', severity='medium', actor_id=1,
                summary='10 disclosures in 5 minutes', now=now, using=ALIAS)
            return created
        results = _run_threads(work)
        self.assertEqual(results.count(True), 1)
        rows = VaultSecurityIncident.objects.using(ALIAS).filter(dedupe_key='reveal_burst_alert:1:42')
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().occurrences, THREADS)

    def test_suspension_dedupe_under_concurrent_evaluators(self):
        now = timezone.now()
        for _ in range(25):
            counters.increment('human_disclosure', actor_id=self.other.pk, at=now, using=ALIAS)

        def work(i):
            _, created = VaultSuspension.open_for_threshold(
                self.other, metric='human_disclosure', threshold=25, window_seconds=900,
                rule_key='reveal_burst_suspend', channels=('web', 'api'), now=now, using=ALIAS)
            return created
        results = _run_threads(work)
        self.assertEqual(results.count(True), 1)
        susp = VaultSuspension.objects.using(ALIAS).get(user=self.other)
        self.assertEqual(susp.occurrences, THREADS)
        self.assertEqual(susp.channels, ['api', 'web'])
        self.assertTrue(policy_state.is_suspended(self.other, 'web', using=ALIAS))
        self.assertTrue(policy_state.is_suspended(self.other, 'api', using=ALIAS))
        self.assertFalse(policy_state.is_suspended(self.other, 'extension', using=ALIAS))
        self.assertFalse(policy_state.is_suspended(self.user, using=ALIAS))

    def test_unreadable_state_fails_closed(self):
        # A database without the tables (before migrate, wrong database).
        with self.assertRaises(generation.PolicyStateUnavailable):
            generation.read_policy_generation(using=EMPTY_ALIAS)
        with self.assertRaises(generation.PolicyStateUnavailable):
            policy_state.active_lockdowns(using=EMPTY_ALIAS)
        with self.assertRaises(generation.PolicyStateUnavailable):
            policy_state.is_suspended(self.user, using=EMPTY_ALIAS)
        self.assertFalse(generation.session_stamp_valid(0, self.user, using=EMPTY_ALIAS))
        connections[EMPTY_ALIAS].close()


class _Fixtures(TestCase):
    def setUp(self):
        policy_state.clear_snapshot_cache()
        self.org = Organization.objects.create(name='WP03 A', slug='wp03-a')
        self.org_b = Organization.objects.create(name='WP03 B', slug='wp03-b')
        self.alice = User.objects.create_user('wp03-alice', password='x')
        self.bob = User.objects.create_user('wp03-bob', password='x')
        self.pw = Password.objects.create(organization=self.org, title='wp03 router', username='admin')
        self.pw_b = Password.objects.create(organization=self.org_b, title='wp03 other', username='admin')

    def tearDown(self):
        policy_state.clear_snapshot_cache()


class GenerationTests(_Fixtures):
    def test_migration_seeds_the_generation_row(self):
        self.assertTrue(VaultPolicyGeneration.objects.filter(pk=1).exists())

    def test_every_state_change_bumps_the_policy_generation(self):
        g0 = generation.read_policy_generation()
        lockdown = VaultLockdown.objects.create(scope='credentials')
        g1 = generation.read_policy_generation()
        VaultLockdownTarget.objects.create(lockdown=lockdown, password=self.pw)
        g2 = generation.read_policy_generation()
        VaultSuspension.objects.create(user=self.alice, rule_key='manual', dedupe_key='manual:1')
        g3 = generation.read_policy_generation()
        settings_row = VaultSecuritySettings.get_solo()
        g4 = generation.read_policy_generation()
        settings_row.ticket_min_severity = 'critical'
        settings_row.save()
        g5 = generation.read_policy_generation()
        self.assertEqual([g1, g2, g3, g4, g5], [g0 + 1, g0 + 2, g0 + 3, g0 + 4, g0 + 5])

    def test_rolled_back_change_takes_its_bump_with_it(self):
        g0 = generation.read_policy_generation()
        try:
            with transaction.atomic():
                VaultLockdown.objects.create(scope='install')
                raise RuntimeError('abort')
        except RuntimeError:
            pass
        self.assertEqual(generation.read_policy_generation(), g0)
        self.assertFalse(policy_state.is_locked_down())

    def test_current_generation_is_read_once_per_request_unless_fresh(self):
        class Req:
            pass
        req = Req()
        g0 = generation.current_generation(req)
        generation.bump_policy_generation()
        self.assertEqual(generation.current_generation(req), g0)
        self.assertEqual(generation.current_generation(req, fresh=True), g0 + 1)

    def test_snapshot_read_in_a_rolled_back_transaction_is_never_served_later(self):
        # A transaction activates a lockdown, reads the snapshot (generation N+1) and rolls back.
        # A later committed change reuses N+1: the rolled-back lockdown must not appear.
        policy_state.clear_snapshot_cache()
        try:
            with transaction.atomic():
                VaultLockdown.objects.create(scope='install')
                self.assertTrue(policy_state.is_locked_down(user=self.alice, channel='web'))
                raise RuntimeError('abort')
        except RuntimeError:
            pass
        generation.bump_policy_generation()  # an unrelated committed change, same number
        self.assertFalse(VaultLockdown.objects.exists())
        self.assertFalse(policy_state.is_locked_down(user=self.alice, channel='web'))

    def test_one_query_per_request_when_nothing_changed(self):
        class Req:
            pass
        policy_state.active_lockdowns()  # load the snapshot
        req = Req()
        with self.assertNumQueries(1):
            policy_state.is_locked_down(user=self.alice, password=self.pw, channel='web', request=req)
            policy_state.is_suspended(self.alice, 'web', request=req)

    def test_session_generation_scopes(self):
        a_org = generation.session_generation(self.alice, self.org)
        b_org = generation.session_generation(self.bob, self.org)
        a_other = generation.session_generation(self.alice, self.org_b)
        generation.bump_session_generation('user', self.alice.pk)
        self.assertFalse(generation.session_stamp_valid(a_org, self.alice, self.org))
        self.assertTrue(generation.session_stamp_valid(b_org, self.bob, self.org))
        a_org = generation.session_generation(self.alice, self.org)
        generation.bump_session_generation('organization', self.org)
        self.assertFalse(generation.session_stamp_valid(a_org, self.alice, self.org))
        self.assertTrue(generation.session_stamp_valid(a_other + 1, self.alice, self.org_b))
        b_org_b = generation.session_generation(self.bob, self.org_b)
        generation.bump_session_generation('install')
        self.assertFalse(generation.session_stamp_valid(b_org_b, self.bob, self.org_b))
        self.assertFalse(generation.session_stamp_valid(None, self.bob))
        with self.assertRaises(ValueError):
            generation.bump_session_generation('everyone')


class LockdownQueryTests(_Fixtures):
    def test_scopes(self):
        cases = [
            (dict(scope='install'), dict(password=self.pw), True),
            (dict(scope='customer', organization=self.org), dict(password=self.pw), True),
            (dict(scope='customer', organization=self.org), dict(password=self.pw_b), False),
            (dict(scope='customer', organization=self.org), dict(organization=self.org), True),
            (dict(scope='user', target_user=self.alice), dict(user=self.alice, password=self.pw_b), True),
            (dict(scope='user', target_user=self.alice), dict(user=self.bob, password=self.pw), False),
            (dict(scope='api'), dict(channel='graphql'), True),
            (dict(scope='api'), dict(channel='web'), False),
            (dict(scope='extension'), dict(channel='extension'), True),
            (dict(scope='mobile'), dict(channel='api'), False),
            (dict(scope='classification', classification='critical'), dict(classification='critical'), True),
            (dict(scope='classification', classification='critical'), dict(classification='standard'),
             False),
        ]
        for fields, query, expected in cases:
            with self.subTest(fields=fields, query=query):
                ld = VaultLockdown.objects.create(**fields)
                self.assertEqual(policy_state.is_locked_down(**query), expected)
                ld.recovered_at = timezone.now()
                ld.save()
                self.assertFalse(policy_state.is_locked_down(**query))

    def test_credentials_scope(self):
        ld = VaultLockdown.objects.create(scope='credentials')
        VaultLockdownTarget.objects.create(lockdown=ld, password=self.pw)
        self.assertTrue(policy_state.is_locked_down(password=self.pw))
        self.assertTrue(policy_state.is_locked_down(password=self.pw.pk))
        self.assertFalse(policy_state.is_locked_down(password=self.pw_b))
        found = policy_state.active_lockdowns_for(password=self.pw)
        self.assertEqual([x.id for x in found], [ld.pk])

    def test_suspension_expiry_and_lifting(self):
        now = timezone.now()
        s = VaultSuspension.objects.create(user=self.alice, rule_key='r', dedupe_key='r:a',
                                           expires_at=now + timedelta(minutes=15))
        self.assertTrue(policy_state.is_suspended(self.alice, 'web'))
        info = policy_state.active_suspension(self.alice)
        self.assertEqual(info.id, s.pk)
        VaultSuspension.objects.create(user=self.bob, rule_key='r', dedupe_key='r:b',
                                       expires_at=now - timedelta(seconds=1))
        self.assertFalse(policy_state.is_suspended(self.bob))
        s.lifted_at = timezone.now()
        s.save()
        self.assertFalse(policy_state.is_suspended(self.alice))
        self.assertFalse(policy_state.is_suspended(None))


class CounterAndDosTests(_Fixtures):
    def test_window_boundaries_and_prune(self):
        now = timezone.now()
        counters.increment('human_disclosure', actor_id=self.alice.pk, at=now)
        counters.increment('human_disclosure', actor_id=self.alice.pk, at=now - timedelta(minutes=10))
        counters.increment('human_disclosure', actor_id=self.alice.pk, at=now - timedelta(minutes=20))
        counters.increment('human_disclosure', actor_id=self.alice.pk, at=now - timedelta(days=2))
        self.assertEqual(counters.window_sum('human_disclosure', actor_id=self.alice.pk, window_seconds=900,
                                             now=now), 2)
        self.assertEqual(counters.window_sum('human_disclosure', actor_id=self.alice.pk, window_seconds=300,
                                             now=now), 1)
        deleted, _ = counters.prune(86400, now=now)
        self.assertEqual(deleted, 1)

    def test_metric_and_key_validation(self):
        with self.assertRaises(ValueError):
            counters.increment('not_a_metric', actor_id=self.alice.pk)
        with self.assertRaises(ValueError):
            counters.increment('denied_attempt', actor_id=self.alice.pk, source='10.0.0.1')
        with self.assertRaises(ValueError):
            counters.increment('denied_attempt')
        with self.assertRaises(ValueError):
            counters.register_metric('denied_attempt', suspendable=True, human=True, description='x')

    def test_another_user_cannot_trigger_a_suspension(self):
        now = timezone.now()
        # Bob hammers Alice's credential and gets refused 100 times: the
        # refusals count against Bob (and an anonymous source), never Alice.
        for _ in range(100):
            counters.increment('denied_attempt', actor_id=self.bob.pk, at=now)
            counters.increment('unauthenticated_attempt', source='203.0.113.9', at=now)
        susp, created = VaultSuspension.open_for_threshold(
            self.alice, metric='human_disclosure', threshold=25, window_seconds=900,
            rule_key='reveal_burst_suspend', now=now)
        self.assertIsNone(susp)
        self.assertFalse(created)
        # A metric someone else can drive never suspends anyone.
        for metric in ('denied_attempt', 'unauthenticated_attempt', 'automated_use', 'extension_autofill'):
            with self.subTest(metric=metric), self.assertRaises(ValueError):
                VaultSuspension.open_for_threshold(self.bob, metric=metric, threshold=1, window_seconds=900,
                                                   rule_key='x', now=now)
        self.assertFalse(VaultSuspension.objects.exists())
        self.assertFalse(policy_state.is_suspended(self.alice))

    def test_own_disclosures_do_suspend_and_only_the_actor(self):
        now = timezone.now()
        for _ in range(24):
            counters.increment('human_disclosure', actor_id=self.alice.pk, at=now)
        self.assertEqual(VaultSuspension.open_for_threshold(
            self.alice, metric='human_disclosure', threshold=25, window_seconds=900, rule_key='b',
            now=now), (None, False))
        counters.increment('human_disclosure', actor_id=self.alice.pk, at=now)
        susp, created = VaultSuspension.open_for_threshold(
            self.alice, metric='human_disclosure', threshold=25, window_seconds=900, rule_key='b',
            channels=('web',), now=now)
        self.assertTrue(created)
        self.assertTrue(policy_state.is_suspended(self.alice, 'web'))
        self.assertFalse(policy_state.is_suspended(self.alice, 'api'))
        self.assertFalse(policy_state.is_suspended(self.bob))
        # Automated use has its own metric and does not add to the human count.
        counters.increment('automated_use', actor_id=self.bob.pk, at=now, amount=500)
        self.assertEqual(counters.suspendable_count(self.bob, 'human_disclosure', 900, now=now), 0)


CODEX_ALIAS = 'vault_wp03_codex'


class CodexTableCleanupTests(SimpleTestCase):
    """vault 0019 drops the tables of the unreleased codex branch when an
    install ever applied it, keeping its non-access events as audit rows.

    Runs on a database of its own (a file SQLite database, or a scratch
    MariaDB database): MariaDB commits implicitly on CREATE/DROP TABLE, which
    no test transaction on the shared test database could undo."""
    # The codex branch's two tables, per engine: constant statements (no
    # interpolation), the only difference is the auto-increment key.
    ORPHAN_DDL = {
        'mysql': (
            'CREATE TABLE vault_vaultstate (id integer AUTO_INCREMENT PRIMARY KEY, locked bool, generation bigint)',
            'CREATE TABLE vault_vaultevent (id integer AUTO_INCREMENT PRIMARY KEY, actor bigint, tenant bigint, '
            'entry bigint, kind varchar(32), at datetime)',
        ),
        'sqlite': (
            'CREATE TABLE vault_vaultstate (id integer PRIMARY KEY, locked bool, generation bigint)',
            'CREATE TABLE vault_vaultevent (id integer PRIMARY KEY, actor bigint, tenant bigint, '
            'entry bigint, kind varchar(32), at datetime)',
        ),
    }

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Set after setUpClass: the alias is registered per test (setUp).
        cls.databases = frozenset({CODEX_ALIAS})

    def setUp(self):
        from django.db.migrations.recorder import MigrationRecorder
        from audit.models import AuditLog
        self.tmp = tempfile.mkdtemp(prefix='vault-wp03-codex-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(scratch_db.remove, CODEX_ALIAS)
        scratch_db.add(CODEX_ALIAS, self.tmp, 'codex', (User, Organization, AuditLog))
        MigrationRecorder(connections[CODEX_ALIAS]).ensure_schema()
        self.db = connections[CODEX_ALIAS]

    def _run(self):
        mig = import_module('vault.migrations.0019_security_state')
        editor = self.db.SchemaEditorClass(self.db, atomic=False)
        mig.drop_codex_tables(django_apps, editor)

    def test_noop_on_a_clean_install(self):
        from audit.models import AuditLog
        before = AuditLog.objects.using(CODEX_ALIAS).count()
        tables = set(self.db.introspection.table_names())
        self._run()
        self.assertEqual(set(self.db.introspection.table_names()), tables)
        self.assertEqual(AuditLog.objects.using(CODEX_ALIAS).count(), before)

    def test_orphan_tables_dropped_and_events_kept(self):
        from audit.models import AuditLog
        Organization.objects.db_manager(CODEX_ALIAS).bulk_create([Organization(name='WP03 codex',
                                                                               slug='wp03-codex')])
        org = Organization.objects.using(CODEX_ALIAS).get(slug='wp03-codex')
        User.objects.db_manager(CODEX_ALIAS).bulk_create([User(id=7, username='wp03-codex-actor', password='!')])
        with self.db.cursor() as c:
            for ddl in self.ORPHAN_DDL['mysql' if self.db.vendor == 'mysql' else 'sqlite']:
                c.execute(ddl)
            c.execute("INSERT INTO vault_vaultevent (actor, tenant, entry, kind, at) VALUES "
                      "(7, %s, 3, 'access', '2026-12-12 10:00:00'), (7, %s, NULL, 'burst', "
                      "'2026-12-12 10:01:00'), (0, NULL, NULL, 'lock', '2026-12-12 10:02:00')",
                      [org.pk, org.pk])
            c.execute("INSERT INTO django_migrations (app, name, applied) VALUES "
                      "('vault', '0019_vault_security', '2026-12-12 00:00:00')")
        self._run()
        tables = set(self.db.introspection.table_names())
        self.assertNotIn('vault_vaultevent', tables)
        self.assertNotIn('vault_vaultstate', tables)
        with self.db.cursor() as c:
            c.execute("SELECT COUNT(*) FROM django_migrations WHERE app='vault' AND name='0019_vault_security'")
            self.assertEqual(c.fetchone()[0], 0)
        kept = AuditLog.objects.using(CODEX_ALIAS).filter(object_type='vault_security_event').order_by('id')
        self.assertEqual([r.extra_data['kind'] for r in kept], ['burst', 'lock'])
        self.assertEqual(kept[0].organization_id, org.pk)


class VaultSecurityPermissionTests(TestCase):
    KEYS = ('vault_security_view', 'vault_security_admin')

    def setUp(self):
        self.org = Organization.objects.create(name='WP03 perms', slug='wp03-perms')

    def test_registered_enforced_staff_only(self):
        # Enforced since the vault security pages check them (151.7-151.14, 151.20).
        from accounts import permission_registry as registry
        for key in self.KEYS:
            p = registry.get(key)
            self.assertIsNotNone(p, key)
            self.assertEqual(p.status, registry.ENFORCED)
            self.assertTrue(p.staff_only)
            self.assertFalse(p.customer_assignable)
        self.assertIn('vault_security_admin', registry.PRIVILEGED_KEYS)

    def test_new_permissions_default_off(self):
        from django.core.management import call_command
        role = RoleTemplate(name='wp03 new role')
        for key in self.KEYS:
            self.assertFalse(getattr(role, key))
        call_command('seed_roles', verbosity=0)
        for rt in RoleTemplate.objects.all():
            for key in self.KEYS:
                self.assertFalse(getattr(rt, key), f'{rt.name}: {key}')
        for simple in (Role.OWNER, Role.ADMIN, Role.EDITOR, Role.READONLY):
            class NS:
                pass
            ns = derive_legacy_flags(NS(), simple)
            for key in self.KEYS:
                self.assertFalse(getattr(ns, key), f'{simple}: {key}')

    def test_who_holds_them(self):
        root = User.objects.create_superuser('wp03-root', 'r@example.invalid', 'x')
        owner = User.objects.create_user('wp03-owner', password='x')
        Membership.objects.create(user=owner, organization=self.org, role=Role.OWNER, is_active=True)
        self.assertTrue(policy_state.can_admin_vault_security(root))
        self.assertTrue(policy_state.can_view_vault_security(root, self.org))
        self.assertFalse(policy_state.can_view_vault_security(owner, self.org))
        self.assertFalse(policy_state.can_admin_vault_security(owner, self.org))
        self.assertFalse(policy_state.can_view_vault_security(owner))

        from accounts.models import UserProfile, UserType
        viewer_role = RoleTemplate.objects.create(name='wp03 vault security viewer', audience='internal',
                                                  vault_security_view=True)
        tech = User.objects.create_user('wp03-tech', password='x')
        profile, _ = UserProfile.objects.get_or_create(user=tech)
        profile.user_type = UserType.STAFF
        profile.global_role_template = viewer_role
        profile.client_scope = 'all'
        profile.save()
        tech = User.objects.get(pk=tech.pk)  # drop the profile cached on the instance
        self.assertTrue(policy_state.can_view_vault_security(tech))
        self.assertTrue(policy_state.can_view_vault_security(tech, self.org))
        self.assertFalse(policy_state.can_admin_vault_security(tech, self.org))

    def test_accounts_0081_recomputes_untouched_builtin_checksums(self):
        from django.core.management import call_command

        from accounts.role_seeds import checksum
        call_command('seed_roles', verbosity=0)
        mig = import_module('accounts.migrations.0082_vault_security_permissions')
        names = RoleTemplate.permission_field_names()
        old = [n for n in names if n not in self.KEYS]
        untouched = RoleTemplate.objects.exclude(seed_key='').exclude(seed_key__isnull=True).first()
        customized = RoleTemplate.objects.exclude(seed_key='').exclude(pk=untouched.pk).first()
        # As before the migration: checksums over the old field set.
        for rt in (untouched, customized):
            rt.seed_checksum = checksum({n: getattr(rt, n) for n in old}, rt.rmm_tier)
            rt.save(update_fields=['seed_checksum'])
        customized.vault_view = not customized.vault_view
        customized.save(update_fields=['vault_view'])
        mig.recompute_untouched_checksums(django_apps, None)
        untouched.refresh_from_db()
        customized.refresh_from_db()
        self.assertEqual(untouched.seed_checksum, untouched.compute_checksum())
        self.assertNotEqual(customized.seed_checksum, customized.compute_checksum())
