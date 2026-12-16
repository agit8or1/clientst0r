"""Per-connection session settings for MariaDB/MySQL (roadmap 51.156).

mysqlclient opens every connection with `SET NAMES utf8mb4`, which sets the
connection collation to the server's default for utf8mb4 (utf8mb4_general_ci
on MariaDB 10.11). Installs create the database as utf8mb4_unicode_ci
(install.sh, docker/mariadb), so every value the server computes in the
connection collation — `CAST(id AS CHAR)`, `CONCAT(...)`, `LPAD(...)` —
carries a different collation than the columns it is compared with, and
MariaDB refuses the query: "Illegal mix of collations (utf8mb4_unicode_ci,
IMPLICIT) and (utf8mb4_general_ci, IMPLICIT)". The billing "is it invoiced"
check (`CAST(<pk> AS CHAR) = source_id`) failed this way on every ticket.

Using the database's own default collation for the connection makes computed
strings match the columns, whichever collation an install was created with.
String parameters are unaffected (they are coercible). No-op elsewhere.
"""


def set_connection_collation(sender, connection, **kwargs):
    if connection.vendor != 'mysql':
        return
    with connection.cursor() as cursor:
        cursor.execute('SET collation_connection = @@collation_database')


def connect():
    from django.db.backends.signals import connection_created
    connection_created.connect(set_connection_collation, dispatch_uid='core.db_session.collation')


# --- transient lock contention -------------------------------------------------
#
# SQLite reports a held write lock as "database is locked" (or "database table
# is locked" on a shared-cache database). MariaDB/MySQL report contention as a
# deadlock (1213, the whole transaction is rolled back) or a lock wait timeout
# (1205). Callers that retry a complete unit of work outside any caller
# transaction treat all of them the same.
MYSQL_LOCK_ERRORS = (1205, 1213)
SQLITE_LOCK_MESSAGES = ('database is locked', 'database table is locked')


def is_lock_contention(exc) -> bool:
    """True for an OperationalError that means "another writer holds a lock"."""
    from django.db import OperationalError
    if not isinstance(exc, OperationalError):
        return False
    if exc.args and exc.args[0] in MYSQL_LOCK_ERRORS:
        return True
    text = str(exc).lower()
    return any(m in text for m in SQLITE_LOCK_MESSAGES)


# --- time zone tables ------------------------------------------------------------
#
# With USE_TZ, Django converts datetimes to the install's time zone in SQL
# (CONVERT_TZ) for date lookups and truncation (`__date`, TruncMonth, reports by
# day or month). MariaDB/MySQL return NULL for that when the server's time zone
# tables are empty, so those queries silently match nothing.

def converts_time_zone(conn, zone):
    """Can the MariaDB/MySQL server convert UTC to `zone`?"""
    with conn.cursor() as cursor:
        cursor.execute("SELECT CONVERT_TZ('2000-01-01 00:00:00', 'UTC', %s)", [zone])
        return cursor.fetchone()[0] is not None


def check_time_zone_tables(app_configs=None, databases=None, **kwargs):
    """System check (database tag): warn when MariaDB cannot convert time zones."""
    import logging

    from django.conf import settings
    from django.core.checks import Warning
    from django.db import connections
    problems = []
    for alias in databases or ():
        conn = connections[alias]
        if conn.vendor != 'mysql' or not settings.USE_TZ:
            continue
        try:
            ok = converts_time_zone(conn, settings.TIME_ZONE)
        except Exception:  # a database that is not reachable is reported elsewhere
            logging.getLogger('core').debug('time zone check skipped for %s', alias, exc_info=True)
            continue
        if not ok:
            problems.append(Warning(
                f'The database server cannot convert times to {settings.TIME_ZONE}: its time zone tables are empty, '
                'so dates by day or month come back empty.',
                hint='Load them once: mariadb-tzinfo-to-sql /usr/share/zoneinfo | sudo mysql mysql',
                id='core.W051'))
    return problems


def register_checks():
    from django.core.checks import Tags, register
    register(check_time_zone_tables, Tags.database)
