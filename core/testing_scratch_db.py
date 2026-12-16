"""A separate database for tests that need real, independent connections
(threads racing for a claim, a lock or a counter), on whichever backend the
suite runs (roadmap 51.156).

* SQLite: a file database in `tmpdir` with the production connection options
  (WAL, IMMEDIATE transactions, busy timeout) — the shared in-memory test
  database cannot show real lock behaviour.
* MariaDB/MySQL: a scratch database on the same server, named after the test
  database, created here and dropped by `remove`. Foreign keys are left out
  (only the models a test needs are created, so some referenced tables do not
  exist; the tests are about concurrency, not referential integrity).

Test code only.
"""
import logging
import os

from django.db import connections

logger = logging.getLogger(__name__)

_SQLITE_OPTIONS = {'timeout': 20, 'transaction_mode': 'IMMEDIATE',
                   'init_command': 'PRAGMA journal_mode=WAL;PRAGMA busy_timeout=20000'}


def add(alias, tmpdir, name, models=()):
    """Register `alias` and create `models` in it. Returns the alias."""
    base = dict(connections.databases['default'])
    vendor = connections['default'].vendor
    if vendor == 'sqlite':
        options = dict(base.get('OPTIONS') or {})
        for key, value in _SQLITE_OPTIONS.items():
            options.setdefault(key, value)
        options['transaction_mode'] = 'IMMEDIATE'
        if 'journal_mode=WAL' not in options['init_command']:
            options['init_command'] = _SQLITE_OPTIONS['init_command']
        cfg = dict(base, NAME=os.path.join(tmpdir, f'{name}.sqlite3'), OPTIONS=options)
    elif vendor == 'mysql':
        db_name = f"{connections['default'].settings_dict['NAME']}_{name}"[:64]
        _admin('DROP DATABASE IF EXISTS {}', db_name)
        _admin('CREATE DATABASE {} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci', db_name)
        cfg = dict(base, NAME=db_name)
    else:
        raise NotImplementedError(f'no scratch database for {vendor}')
    cfg.update(TEST={}, CONN_MAX_AGE=0, ATOMIC_REQUESTS=False)
    connections.databases[alias] = cfg
    if models:
        conn = connections[alias]
        with conn.schema_editor() as editor:
            for model in models:
                editor.create_model(model)
            if conn.vendor == 'mysql':
                editor.deferred_sql = [sql for sql in editor.deferred_sql if 'FOREIGN KEY' not in str(sql)]
    return alias


def remove(alias):
    """Close and forget `alias`; on MariaDB/MySQL drop its scratch database."""
    cfg = connections.databases.get(alias)
    try:
        connections[alias].close()
    except Exception:
        logger.debug('closing scratch database %s failed', alias, exc_info=True)
    if cfg and 'mysql' in cfg.get('ENGINE', ''):
        try:
            _admin('DROP DATABASE IF EXISTS {}', cfg['NAME'])
        except Exception:
            logger.warning('dropping scratch database %s failed', cfg['NAME'], exc_info=True)
    connections.databases.pop(alias, None)
    try:
        delattr(connections._connections, alias)
    except AttributeError:
        pass


def _admin(sql, db_name):
    """Run CREATE/DROP DATABASE on a driver connection of its own (SimpleTestCase
    classes may not open Django connections to the default database)."""
    wrapper = connections['default']
    params = wrapper.get_connection_params()
    params.pop('database', None)
    raw = wrapper.Database.connect(**params)
    try:
        cursor = raw.cursor()
        cursor.execute(sql.format(wrapper.ops.quote_name(db_name)))  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query -- test helper: fixed statement, quoted test database name from settings
        cursor.close()
    finally:
        raw.close()


def is_sqlite(alias):
    return connections[alias].vendor == 'sqlite'
