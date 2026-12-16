"""Roadmap 51.156: MariaDB/MySQL session settings and lock classification (core/db_session.py)."""
import sqlite3

from django.db import OperationalError, connection
from django.db.models import CharField, F
from django.db.models.functions import Cast
from django.test import SimpleTestCase, TestCase

from core import db_session


class ConnectionCollationTests(TestCase):
    def test_computed_strings_use_the_database_collation(self):
        if connection.vendor != 'mysql':
            self.skipTest('collations are a MariaDB/MySQL setting')
        with connection.cursor() as cursor:
            cursor.execute('SELECT COLLATION(CAST(1 AS CHAR)), @@collation_database')
            computed, database = cursor.fetchone()
        self.assertEqual(computed, database)

    def test_cast_id_compares_with_a_text_column(self):
        """The billing "is it invoiced" check: CAST(pk AS CHAR) = a CharField."""
        from core.models import Organization
        org = Organization.objects.create(name='Collation Co', slug='collation-co')
        Organization.objects.filter(pk=org.pk).update(slug=str(org.pk))
        # A computed string against a column: refused on MariaDB when the collations differ.
        match = Organization.objects.annotate(pk_text=Cast('pk', output_field=CharField())).filter(
            pk_text=F('slug'))
        self.assertEqual(list(match), [org])
        from psa.billing.billed import billed_exists
        from psa.models import TicketTimeEntry
        self.assertEqual(list(TicketTimeEntry.objects.filter(billed_exists('time'))), [])


class LockContentionTests(SimpleTestCase):
    def test_classification(self):
        lock = db_session.is_lock_contention
        self.assertTrue(lock(OperationalError('database is locked')))
        self.assertTrue(lock(OperationalError('database table is locked: x')))
        self.assertTrue(lock(OperationalError(1213, 'Deadlock found when trying to get lock')))
        self.assertTrue(lock(OperationalError(1205, 'Lock wait timeout exceeded')))
        self.assertFalse(lock(OperationalError(2013, 'Lost connection to server during query')))
        self.assertFalse(lock(OperationalError('disk I/O error')))
        self.assertFalse(lock(sqlite3.OperationalError('database is locked')))  # not converted by Django
        self.assertFalse(lock(ValueError('database is locked')))


class TimeZoneTablesCheckTests(TestCase):
    def test_no_warning_when_the_server_converts(self):
        self.assertEqual(db_session.check_time_zone_tables(databases=['default']), [])

    def test_server_conversion_probe(self):
        if connection.vendor != 'mysql':
            self.skipTest('time zone tables are a MariaDB/MySQL server setting')
        from django.conf import settings
        self.assertTrue(db_session.converts_time_zone(connection, settings.TIME_ZONE))
        # What an empty set of time zone tables answers for every named zone.
        self.assertFalse(db_session.converts_time_zone(connection, 'Nowhere/Not_A_Zone'))
