"""TLS for the connection to MariaDB/MySQL (roadmap 157.14).

DB_TLS and DB_TLS_CA stand next to the other DB_* values because they are needed before the database, and so before any
setting stored in it, can be read. Used by the settings, the backup and restore tools and docker-entrypoint.sh.
"""
import os
from pathlib import Path

LOCAL_HOSTS = ('', 'localhost')


class DatabaseTlsError(ValueError):
    """The TLS values cannot be used. Never answered with a connection without TLS."""


def ca_file(env=None):
    """The CA file when the server must prove its identity, None when DB_TLS is off."""
    env = os.environ if env is None else env
    mode = (env.get('DB_TLS') or '').strip().lower()
    if mode in ('', 'off'):
        return None
    if mode != 'verify':
        raise DatabaseTlsError('DB_TLS must be "verify" or "off".')
    host = (env.get('DB_HOST') or '').strip()
    if host in LOCAL_HOSTS or host.startswith('/'):
        raise DatabaseTlsError('DB_TLS=verify needs the name of the database server in DB_HOST. '
                               'A database on this host is reached through a local socket and needs no TLS.')
    return _checked_file((env.get('DB_TLS_CA') or '').strip())


def _checked_file(path):
    if not path:
        raise DatabaseTlsError('DB_TLS=verify needs DB_TLS_CA, the file with the CA certificate of the database server.')
    if not os.path.isabs(path) or '\n' in path or '"' in path:
        raise DatabaseTlsError('DB_TLS_CA must be a full path.')
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError as e:
        raise DatabaseTlsError(f'DB_TLS_CA cannot be read: {e.strerror}.') from e
    if '-----BEGIN CERTIFICATE-----' not in text:
        raise DatabaseTlsError('DB_TLS_CA holds no PEM certificate.')
    return path


def driver_options(ca):
    """Arguments for MySQLdb.connect(): encrypted, certificate and server name checked."""
    return {'ssl_mode': 'VERIFY_IDENTITY', 'ssl': {'ca': ca}} if ca else {}


def option_file_lines(ca, mariadb_tool):
    """The same for the command line tools. The two vendors name the option differently, and a tool stops at a name
    it does not know, so a wrong guess fails instead of connecting without the check."""
    if not ca:
        return []
    check = 'ssl-verify-server-cert' if mariadb_tool else 'ssl-mode=VERIFY_IDENTITY'
    return [f'ssl-ca="{ca}"', check]
