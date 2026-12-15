"""vault.raw_columns (audit 2026-12-15 item 1): the stored-value reads and the
compare-and-set that replaced hand-written SQL in vault.crypto.jobs,
vault.migration_tools and vault.secret_fields_v3. The end-to-end migration,
rollback and concurrency behaviour is covered by tests_migration_tools."""
from django.core.exceptions import FieldDoesNotExist, FieldError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from vault import raw_columns as rc
from vault.crypto import jobs
from vault.models import Password
from vault.tests_envelope import LICENSE, _RootKeyMixin


class RawColumnsTests(_RootKeyMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.e = self.new_entry(title='Raw')

    def test_reads_the_stored_value_not_the_plaintext(self):
        stored = rc.stored_value(Password, self.e.pk, 'license_key')
        self.assertNotEqual(stored, LICENSE)
        self.assertNotIn(LICENSE, stored)
        self.assertEqual(stored, self.raw(Password._meta.db_table, 'license_key', self.e.pk))
        raws = jobs._raw_columns(Password, [self.e.pk])[self.e.pk]
        self.assertEqual(set(raws), {c for c, _p in jobs.PASSWORD_COLUMNS})
        self.assertEqual(raws['license_key'], stored)

    def test_compare_and_set_writes_only_over_the_expected_value(self):
        stored = rc.stored_value(Password, self.e.pk, 'license_key')
        self.assertEqual(rc.set_stored(Password, self.e.pk, 'license_key', 'not-what-is-stored', 'x'), 0)
        self.assertEqual(rc.stored_value(Password, self.e.pk, 'license_key'), stored)
        # The new value is written as given (no second encryption by the field).
        self.assertEqual(rc.set_stored(Password, self.e.pk, 'license_key', stored, stored + 'A'), 1)
        self.assertEqual(self.raw(Password._meta.db_table, 'license_key', self.e.pk), stored + 'A')

    def test_null_and_value_conditions(self):
        qs = Password.objects.filter(pk=self.e.pk)
        stored = rc.stored_value(Password, self.e.pk, 'license_key')
        self.assertEqual(rc.stored_equals(qs, {'license_key': stored}).count(), 1)
        self.assertEqual(rc.stored_equals(qs, {'license_key': None}).count(), 0)

    def test_hostile_identifiers_are_refused(self):
        with self.assertRaises(FieldDoesNotExist):
            rc.column_field(Password, 'license_key" = 1; DROP TABLE x; --')
        with self.assertRaises(FieldError):
            rc.rows(Password.objects.all(), ['license_key) FROM vault_password; --'])
        with self.assertRaises(FieldError):
            rc.stored_value(Password, self.e.pk, 'id"--')

    def test_sql_quotes_identifiers_and_binds_values(self):
        hostile = "x' OR '1'='1"
        with CaptureQueriesContext(connection) as ctx:
            n = rc.set_stored(Password, self.e.pk, 'license_key', hostile, 'y')
        self.assertEqual(n, 0)
        sql = ctx.captured_queries[-1]['sql']
        self.assertIn('UPDATE', sql)
        self.assertIn(connection.ops.quote_name('license_key'), sql)
