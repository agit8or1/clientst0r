"""Roadmap 51.159: conditional unique constraints hold on every database.

SQLite and PostgreSQL enforce them as partial unique indexes; on MariaDB/MySQL
core.mysql_partial_unique emulates them after migrate. The same assertions run
on both (the MariaDB CI job runs this module too).
"""
from datetime import timedelta
from io import StringIO

from django.apps import apps
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core import mysql_partial_unique as mpu


class ConditionalUniqueEnforcedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        cls.org = Organization.objects.create(name='Cond Unique Co', slug='cond-unique-co')

    def test_status_condition(self):
        from accounts.identity_models import AccessReview
        due = timezone.now() + timedelta(days=7)
        AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='open', due_at=due)])
        # Closed reviews are not covered by the rule.
        AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='completed', due_at=due),
                                          AccessReview(organization=self.org, status='completed', due_at=due)])
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='open', due_at=due)])

    def test_null_condition_and_null_fields(self):
        from pricing.models import PriceBook
        PriceBook.objects.bulk_create([PriceBook(organization=None, name='Install book')])
        # Same name for a customer: the install-level rule does not cover it.
        PriceBook.objects.bulk_create([PriceBook(organization=self.org, name='Install book')])
        with self.assertRaises(IntegrityError), transaction.atomic():
            PriceBook.objects.bulk_create([PriceBook(organization=None, name='Install book')])

    def test_update_into_a_conflict_is_refused(self):
        from accounts.identity_models import AccessReview
        due = timezone.now() + timedelta(days=7)
        AccessReview.objects.bulk_create([AccessReview(organization=self.org, status='open', due_at=due),
                                          AccessReview(organization=self.org, status='completed', due_at=due)])
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccessReview.objects.filter(status='completed').update(status='open')

    def test_every_constraint_enforced_on_mysql(self):
        if connection.vendor != 'mysql':
            self.skipTest('emulation only exists on MariaDB/MySQL; other databases enforce them natively')
        out = StringIO()
        call_command('check_conditional_unique', stdout=out)
        self.assertIn('All conditional unique constraints are enforced.', out.getvalue())


class PlanTouchesTests(SimpleTestCase):
    def test_only_altered_tables_are_dropped_before_a_migrate(self):
        from django.db import migrations, models

        class M(migrations.Migration):
            operations = [
                migrations.AddField('accessreview', 'note', models.TextField(default='')),
                migrations.AddIndex('accessreviewitem', models.Index(fields=['id'], name='x_idx')),
            ]
        plan = [(M('0999_x', 'accounts'), False)]
        tables = mpu.tables_touched(plan, apps)
        from accounts.identity_models import AccessReview, CredentialRotationTask
        self.assertIn(AccessReview._meta.db_table, tables)
        self.assertNotIn(CredentialRotationTask._meta.db_table, tables)

    def test_runpython_counts_for_its_whole_app(self):
        from django.db import migrations

        class M(migrations.Migration):
            operations = [migrations.RunPython(migrations.RunPython.noop)]
        tables = mpu.tables_touched([(M('0999_x', 'accounts'), False)], apps)
        from accounts.identity_models import AccessReview, CredentialRotationTask
        self.assertTrue({AccessReview._meta.db_table, CredentialRotationTask._meta.db_table} <= tables)

    def test_every_conditional_constraint_is_seen(self):
        names = {c.name for _m, c in mpu.conditional_constraints(apps)}
        self.assertIn('accounts_access_review_one_open_per_org', names)
        self.assertIn('psa_one_running_timer_per_user_per_ticket', names)
        self.assertGreaterEqual(len(names), 60)

    def test_column_names_fit_mysql_identifiers(self):
        for _m, c in mpu.conditional_constraints(apps):
            self.assertLessEqual(len(mpu.column_name(c.name)), 64)
            self.assertLessEqual(len(c.name), 64, c.name)
