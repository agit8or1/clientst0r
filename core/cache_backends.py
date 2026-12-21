"""Database cache for state shared by several application hosts (roadmap 59.12).

Django's DatabaseCache implements incr() as get() then set(), and that set()
uses the default timeout: a rate-limit window counter would lose its expiry on
the first increment (kept for a day instead of a minute) and two hosts counting
at the same instant could both write the same number. Here incr() reads the row
under SELECT ... FOR UPDATE (MariaDB/MySQL: a row lock; SQLite: the write lock
every transaction takes in this project's IMMEDIATE mode) and writes the new
value with the row's own expiry, in one transaction.
"""
import base64
import pickle

from django.core.cache.backends.db import DatabaseCache
from django.db import connections, models, router, transaction
from django.utils.timezone import now as tz_now


class SharedDatabaseCache(DatabaseCache):

    def incr(self, key, delta=1, version=None):
        key = self.make_and_validate_key(key, version=version)
        db = router.db_for_write(self.cache_model_class)
        connection = connections[db]
        qn = connection.ops.quote_name
        table = qn(self._table)
        lock = ' FOR UPDATE' if connection.features.has_select_for_update else ''
        with transaction.atomic(using=db), connection.cursor() as cursor:
            cursor.execute(
                f'SELECT {qn("value")}, {qn("expires")} FROM {table} WHERE {qn("cache_key")} = %s{lock}',
                [key],
            )
            row = cursor.fetchone()
            if row is None or self._expired(row[1], connection):
                raise ValueError(f"Key '{key}' not found")
            value = pickle.loads(base64.b64decode(connection.ops.process_clob(row[0]).encode()))
            new_value = value + delta
            encoded = base64.b64encode(pickle.dumps(new_value, self.pickle_protocol)).decode('latin1')
            cursor.execute(
                f'UPDATE {table} SET {qn("value")} = %s WHERE {qn("cache_key")} = %s',
                [encoded, key],
            )
        return new_value

    @staticmethod
    def _expired(expires, connection):
        expression = models.Expression(output_field=models.DateTimeField())
        for converter in connection.ops.get_db_converters(expression) + expression.get_db_converters(connection):
            expires = converter(expires, expression, connection)
        return expires < tz_now()
