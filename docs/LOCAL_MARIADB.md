# Local MariaDB for development and tests (developer note)

Production installs (`bash install.sh`, `docker compose`) run on MariaDB, while the quick local test runner uses
SQLite. To reproduce MariaDB-only behaviour (strict SQL mode, utf8mb4 collation, row locking, conditional unique
constraints, string-typed expressions) on a host without root or Docker, run the official MariaDB binary tarball
in user space with `scripts/dev/local_mariadb.sh`. It is a development tool only: nothing here is used by an
install, and it never listens beyond 127.0.0.1.

## One-time setup

1. Download the MariaDB 10.11 Linux x86_64 binary tarball (the version `docker-compose.yml` and
   `.github/workflows/tests-mariadb.yml` use) from `https://archive.mariadb.org/mariadb-10.11.<N>/bintar-linux-systemd-x86_64/`
   into an empty directory, together with `sha256sums.txt` / `sha512sums.txt` from the same folder, and verify:

   ```bash
   grep 'tar.gz$' sha256sums.txt | sha256sum -c
   grep 'tar.gz$' sha512sums.txt | sha512sum -c
   ```

2. Unpack it into its own directory:

   ```bash
   mkdir -p ~/.cache/mariadb-10.11
   tar -xzf mariadb-10.11.<N>-linux-systemd-x86_64.tar.gz -C ~/.cache/mariadb-10.11 --strip-components=1 --no-same-owner
   ```

3. The Python driver is `mysqlclient` (already in `requirements-lock.txt`); a venv built from the lock files has it.

## Start, stop, status

```bash
scripts/dev/local_mariadb.sh start     # first start initialises the data directory
scripts/dev/local_mariadb.sh status
scripts/dev/local_mariadb.sh client -e 'SHOW DATABASES'
scripts/dev/local_mariadb.sh stop
```

Defaults: binaries in `~/.cache/mariadb-10.11`, data/socket/log in `~/.cache/mariadb-10.11-state`, TCP
`127.0.0.1:3307`, root password `dev-root` for TCP connections (the unix socket root account has no password and is
only reachable by your user, the state directory is mode 700). Override with `MARIADB_HOME`, `MARIADB_STATE`,
`MARIADB_PORT`, `MARIADB_SOCKET`, `MARIADB_ROOT_PASSWORD`, `MARIADB_BUFFER_POOL`. The server reads no global option
files (`--no-defaults`) and gets the settings of the `db` service in `docker-compose.yml` and
`docker/mariadb/conf.d/clientst0r.cnf` (utf8mb4 / utf8mb4_unicode_ci, 256M packets, 512M buffer pool,
`local_infile=0`); strict mode comes from the application's own `init_command`, as in production.

## Pointing the application at it

`config/settings.py` loads the nearest `.env` with `override=True`, searching upwards from `config/`. In a git
worktree below a checkout that has its own `.env`, that parent file would win over your shell variables — so put a
worktree-local `.env` (gitignored) in the worktree root with throwaway values:

```
DB_ENGINE=mysql
DB_HOST=127.0.0.1
DB_PORT=3307
DB_USER=root
DB_PASSWORD=dev-root
DB_NAME=clientst0r
SECRET_KEY=<random>
API_KEY_SECRET=<random>
APP_MASTER_KEY=<random urlsafe base64 of 32 bytes>
```

Check before running anything that writes: `python -c "import django,os; os.environ['DJANGO_SETTINGS_MODULE']='config.settings'; django.setup(); from django.conf import settings; print(settings.DATABASES['default'])"`.

Then, the same way `.github/workflows/tests-mariadb.yml` runs:

```bash
scripts/dev/local_mariadb.sh client -e "CREATE DATABASE clientst0r CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
python manage.py migrate --noinput
python manage.py test --noinput --parallel 1 $(python3 scripts/ci/test_shards.py --shards 8 --shard 0)
```

Shards can run side by side when each uses its own test database name. A small settings module outside the
repository is enough, for example `~/mdb/mdb_test_settings.py`:

```python
import os
from config.settings import *  # noqa
DATABASES['default'].setdefault('TEST', {})
DATABASES['default']['TEST'].update(NAME=os.environ.get('MDB_TEST_DB', 'test_clientst0r'),
                                    CHARSET='utf8mb4', COLLATION='utf8mb4_unicode_ci')
```

```bash
for i in 0 1 2 3 4 5 6 7; do
  PYTHONPATH=~/mdb DJANGO_SETTINGS_MODULE=mdb_test_settings MDB_TEST_DB=test_sh$i \
    python manage.py test --noinput --keepdb --parallel 1 $(python3 scripts/ci/test_shards.py --shards 8 --shard $i) \
    > shard$i.log 2>&1 &
done; wait
```

With `--keepdb`, a test database loaded from one migrated template (`mariadb-dump clientst0r > template.sql`, then
`mariadb test_shN < template.sql`) skips re-running every migration for every shard; `--keepdb` applies only the
migrations that are new since. Use `--parallel 1` per process: Django's MySQL clone for parallel workers is what failed
on the first CI run. A run that is killed in the middle of a `TransactionTestCase` can leave its database flushed
(seeded rows gone): reload that shard's database from the template before the next run.

## What differs from SQLite (and is handled in the code)

- **Conditional unique constraints** (`UniqueConstraint(condition=...)`, check `models.W036`): MariaDB has no partial
  indexes. `core/mysql_partial_unique.py` adds a virtual column and a unique index per constraint after every
  `migrate`; `manage.py check_conditional_unique` lists any that are not enforced (roadmap 51.159).
- **Connection collation**: computed strings (`CAST(id AS CHAR)`) take the connection's collation, so
  `core/db_session.py` sets it to the database's own collation on every connection.
- **Unsigned columns** (`PositiveIntegerField`): an expression that goes below zero is an error, not a negative number.
- **Deleting a parent** with nullable `CASCADE` keys: Django first sets such keys to NULL on MariaDB, which fails a
  CheckConstraint that needs them; keys named in a CheckConstraint use `core.deletion.CASCADE_CHECKED`.
- **Time zone tables**: Django converts datetimes to `TIME_ZONE` in SQL (`CONVERT_TZ`), which returns NULL while the
  server's time zone tables are empty (a fresh data directory). `local_mariadb.sh start` loads them on first start and
  `install.sh` does for native installs (the official Docker image loads them itself); system check `core.W051`
  (`manage.py check --database default`) warns when they are missing.
- **Lock contention** is a deadlock (1213) or lock wait timeout (1205) rather than "database is locked"
  (`core.db_session.is_lock_contention`).
- **DDL commits implicitly**, so tests that create or drop tables use a database of their own
  (`core/testing_scratch_db.py`).
