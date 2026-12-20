"""Leave one new migration half applied, the way a crash leaves it on
MySQL/MariaDB (issues #128, #129): run only the first SQL statement of a
migration the target revision adds, against the rehearsal database, without
recording the migration.

    python partial_migration.py NEW_CODE_DIR APP_DIR app/migrations/0077_x.py [...]

NEW_CODE_DIR is a checkout of the target revision (for `sqlmigrate` and its
migration graph), APP_DIR the install still running the old code. Only the
first unapplied migration of each app is a candidate, as the target
revision's MigrationLoader sees it against APP_DIR's database (the migration
the doctor examines): a squashed migration whose replaced migrations are all
recorded counts as applied, and when only some are recorded the squash is not
used and the first unrecorded replaced migration is the candidate. Of those,
the first new one whose first statement creates a table or adds a column is
used; its label is printed on the last line. Disposable rehearsal data only.
"""
import json
import os
import re
import subprocess
import sys

new_code, app_dir, candidates = sys.argv[1], sys.argv[2], sys.argv[3:]
py = sys.executable

# The first unapplied migration of each app, from the target revision's graph
# and the rehearsal database's django_migrations. A SQLite database lives in
# the install's directory, not in the checkout, so point the target code at it.
PENDING = (
    "import json, os, sys\n"
    "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
    "from django.conf import settings\n"
    "db = settings.DATABASES['default']\n"
    "if db['ENGINE'].endswith('sqlite3'):\n"
    "    name = os.path.join(sys.argv[1], 'db.sqlite3')\n"
    "    if not os.path.isfile(name):\n"
    "        sys.exit(f'no SQLite database at {name}')\n"
    "    db['NAME'] = name\n"
    "import django\n"
    "django.setup()\n"
    "from django.db import connection\n"
    "from django.db.migrations.loader import MigrationLoader\n"
    "from core.upgrade.doctor import first_pending_per_app\n"
    "loader = MigrationLoader(connection)\n"
    "out = []\n"
    "for app, name in first_pending_per_app(loader):\n"
    "    module = sys.modules[type(loader.graph.nodes[(app, name)]).__module__]\n"
    "    out.append([app, name, os.path.relpath(module.__file__)])\n"
    "print(json.dumps(out))\n"
)
r = subprocess.run([py, '-c', PENDING, os.path.abspath(app_dir)], cwd=new_code,
                   capture_output=True, text=True)
if r.returncode != 0:
    sys.exit(f'could not list the unapplied migrations: {(r.stderr or r.stdout)[-800:]}')
first_pending = json.loads(r.stdout.strip().splitlines()[-1])

# Only those the target revision adds: the old install cannot have applied them.
new_files = {os.path.normpath(path) for path in candidates}
picked = [(app, name) for app, name, path in first_pending if os.path.normpath(path) in new_files]

GOOD = re.compile(r'^(CREATE TABLE (?![`"]new__)|ALTER TABLE \S+ ADD (COLUMN )?)', re.I)

for app, name in picked:
    r = subprocess.run([py, 'manage.py', 'sqlmigrate', app, name], cwd=new_code,
                       capture_output=True, text=True)
    if r.returncode != 0:
        continue
    lines = [ln for ln in r.stdout.splitlines()
             if ln.strip() and not ln.startswith('--') and ln.strip() not in ('BEGIN;', 'COMMIT;')]
    statements = [s.strip() for s in '\n'.join(lines).split(';\n') if s.strip()]
    if len(statements) < 2 or not GOOD.match(statements[0]):
        continue
    stmt = statements[0].rstrip(';')
    code = ("import os, sys, django\n"
            "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
            "django.setup()\n"
            "from django.db import connection\n"
            "with connection.cursor() as c:\n"
            "    c.execute(sys.stdin.read())\n")
    r = subprocess.run([py, '-c', code], cwd=app_dir, input=stmt, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f'applying the first statement of {app}.{name} failed: {r.stderr[-800:]}')
    print(f'applied only: {stmt[:120]}')
    print(f'{app}.{name}')
    sys.exit(0)
sys.exit('no new migration starts with CREATE TABLE / ADD COLUMN and has more statements')
