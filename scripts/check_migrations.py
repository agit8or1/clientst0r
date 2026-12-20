#!/usr/bin/env python3
"""Release check: keep database migrations quick to apply (roadmap 51.152).

On SQLite every migration operation re-renders the project state and many
rebuild the whole table, while `migrate` holds the database's write lock.
v3.17.898 shipped threat_exposure 0012 with 262 operations -- mostly AddField
on tables created in the same release -- and applying it kept the site
answering "database is locked" for more than ten minutes. This check fails a
release that would do that again:

  too-many-operations   a new migration has more than --max-ops operations
                        (default 40)
  field-after-create    a migration adds or alters a field (AddField /
                        AlterField) of a model that a migration in the same
                        unreleased set creates: put the field in the
                        CreateModel instead

Which migrations are checked:

  (default)              migrations added since --base (default origin/main),
                         committed or not
  --since-last-release   migrations added since the newest release tag (v*)
                         before HEAD: exactly what the next release will ship
                         (what CI runs)
  --all                  every migration in the tree; field-after-create is
                         then checked within each file only (a later release
                         may of course add a field to a model released earlier)

Exemptions:

  * Released migrations are never edited (installs have applied them). The
    ones released up to v3.17.898 that break a rule are listed by file and
    rule in scripts/check_migrations_baseline.json. That list is frozen: it is
    never extended for new migrations.
  * Django's own pattern for circular relations: CreateModel followed by
    AddField of a ForeignKey / OneToOneField / ManyToManyField in the same
    file (the field cannot be in the CreateModel because the other model does
    not exist yet).
  * An operation whose first line carries `# check-migrations: allow <reason>`.
  * Squashed migrations (a `replaces = [...]` list, roadmap 51.158). An
    install that has applied the migrations they replace only records them as
    applied; they run on a new, empty database (where nothing waits for the
    write lock) or where none of the replaced migrations ran yet, which is
    the same work the replaced migrations would do there.

Fix hints: fold the fields into CreateModel (edit the unreleased migration,
or delete the unreleased migrations and run makemigrations again), or squash
the unreleased migrations before the release.

Exit status: 0 clean, 1 problems found, 2 usage / git error. Standard library
only.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = Path(__file__).resolve().parent / 'check_migrations_baseline.json'
DEFAULT_MAX_OPS = 40
RELATION_FIELDS = ('ForeignKey', 'OneToOneField', 'ManyToManyField', 'ParentalKey')
ALLOW_MARK = 'check-migrations: allow'
SKIP_DIRS = {'venv', '.venv', 'node_modules', 'site-packages', '.git'}


@dataclass
class Op:
    kind: str            # CreateModel, AddField, ...
    line: int
    model: str = ''      # lower-case model name
    field_name: str = ''
    field_type: str = ''
    allowed: bool = False


@dataclass
class MigrationFile:
    path: str            # repo-relative, posix
    app: str
    ops: list = field(default_factory=list)
    ops_line: int = 1
    error: str = ''
    squashed: bool = False


@dataclass
class Problem:
    path: str
    line: int
    rule: str
    message: str
    hint: str

    def format(self):
        return f'{self.path}:{self.line}: [{self.rule}] {self.message}\n    fix: {self.hint}'


# --- parsing ---------------------------------------------------------------

def _call_name(node):
    f = node.func if isinstance(node, ast.Call) else None
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return ''


def _kw(call, name, pos=None):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    if pos is not None and len(call.args) > pos:
        return call.args[pos]
    return None


def _str(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ''


def parse_migration(path: Path, rel: str) -> MigrationFile:
    parts = Path(rel).parts
    app = parts[parts.index('migrations') - 1] if 'migrations' in parts and parts.index('migrations') else ''
    mf = MigrationFile(path=rel, app=app)
    try:
        source = path.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=rel)
    except (OSError, SyntaxError, UnicodeDecodeError) as e:
        mf.error = f'cannot parse: {e}'
        return mf
    lines = source.splitlines()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ClassDef) and node.name == 'Migration'):
            continue
        for stmt in node.body:
            targets = []
            if isinstance(stmt, ast.Assign):
                targets = [t.id for t in stmt.targets if isinstance(t, ast.Name)]
                value = stmt.value
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                targets, value = [stmt.target.id], stmt.value
            if 'replaces' in targets and isinstance(value, (ast.List, ast.Tuple)) and value.elts:
                mf.squashed = True
            if 'operations' not in targets or not isinstance(value, (ast.List, ast.Tuple)):
                continue
            mf.ops_line = stmt.lineno
            for el in value.elts:
                kind = _call_name(el) or type(el).__name__
                op = Op(kind=kind, line=getattr(el, 'lineno', stmt.lineno))
                if isinstance(el, ast.Call):
                    if kind == 'CreateModel':
                        op.model = _str(_kw(el, 'name', 0)).lower()
                    elif kind in ('AddField', 'AlterField'):
                        op.model = _str(_kw(el, 'model_name', 0)).lower()
                        op.field_name = _str(_kw(el, 'name', 1))
                        fnode = _kw(el, 'field', 2)
                        op.field_type = _call_name(fnode) if isinstance(fnode, ast.Call) else ''
                src_line = lines[op.line - 1] if 0 < op.line <= len(lines) else ''
                op.allowed = ALLOW_MARK in src_line
                mf.ops.append(op)
    return mf


# --- rules -----------------------------------------------------------------

def check(files: list[MigrationFile], *, max_ops=DEFAULT_MAX_OPS, cross_file=True,
          baseline: dict | None = None) -> list[Problem]:
    baseline = baseline or {}
    problems = []
    created = {}   # (app, model) -> path that creates it
    for mf in files:
        if mf.squashed:
            continue
        for op in mf.ops:
            if op.kind == 'CreateModel' and op.model:
                created.setdefault((mf.app, op.model), mf.path)
    for mf in sorted(files, key=lambda m: m.path):
        exempt = set(baseline.get(mf.path, []))
        if mf.error:
            problems.append(Problem(mf.path, 1, 'unparsable', mf.error,
                                    'make the migration a plain Django migration module'))
            continue
        if mf.squashed:
            continue   # see "Exemptions": squashed migrations replace released ones
        if len(mf.ops) > max_ops and 'too-many-operations' not in exempt:
            problems.append(Problem(
                mf.path, mf.ops_line, 'too-many-operations',
                f'{len(mf.ops)} operations (limit {max_ops}); on SQLite each one re-renders the '
                'project state and may rebuild the table while the write lock is held',
                'fold AddField operations into their CreateModel, or squash the unreleased '
                'migrations into fewer, smaller ones before the release'))
        if 'field-after-create' in exempt:
            continue
        local = {op.model for op in mf.ops if op.kind == 'CreateModel' and op.model}
        for op in mf.ops:
            if op.kind not in ('AddField', 'AlterField') or not op.model or op.allowed:
                continue
            where = created.get((mf.app, op.model)) if cross_file else (
                mf.path if op.model in local else None)
            if not where:
                continue
            if where == mf.path and op.kind == 'AddField' and op.field_type in RELATION_FIELDS:
                continue   # circular relation: Django's own CreateModel + AddField pattern
            same = 'this migration' if where == mf.path else where
            problems.append(Problem(
                mf.path, op.line, 'field-after-create',
                f'{op.kind} {mf.app}.{op.model}.{op.field_name or "?"} changes a model created in '
                f'{same}, which is not released yet',
                f'put the field in that CreateModel instead (or squash the unreleased migrations '
                f'before the release); mark a deliberate exception with "# {ALLOW_MARK} <reason>"'))
    return problems


# --- selecting files ---------------------------------------------------------

def _git(*args, cwd=ROOT):
    r = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
    return r.stdout


def is_migration(rel: str) -> bool:
    p = Path(rel)
    return (p.suffix == '.py' and p.parent.name == 'migrations' and p.name[:1].isdigit()
            and not (SKIP_DIRS & set(p.parts)))


def all_migrations(root=ROOT) -> list[str]:
    out = _git('ls-files', '--cached', '--others', '--exclude-standard', '--', '*/migrations/*.py',
               cwd=root)
    return sorted(p for p in out.splitlines() if is_migration(p) and (Path(root) / p).is_file())


def new_migrations(base: str, root=ROOT) -> list[str]:
    added = _git('diff', '--name-only', '--diff-filter=A', base, '--', '*/migrations/*.py', cwd=root)
    untracked = _git('ls-files', '--others', '--exclude-standard', '--', '*/migrations/*.py', cwd=root)
    names = set(added.splitlines()) | set(untracked.splitlines())
    return sorted(p for p in names if is_migration(p) and (Path(root) / p).is_file())


def last_release_tag(root=ROOT) -> str:
    """The newest release tag before HEAD (HEAD itself may be the release commit)."""
    return _git('describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', 'HEAD^', cwd=root).strip()


def load_baseline(path=BASELINE) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    return {k: list(v) for k, v in (data.get('exempt') or {}).items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--base', default=None, help='git ref the new migrations are compared with '
                                                   '(default origin/main)')
    mode.add_argument('--since-last-release', action='store_true',
                      help='compare with the newest release tag before HEAD')
    mode.add_argument('--all', action='store_true', help='check every migration in the tree')
    ap.add_argument('--max-ops', type=int, default=DEFAULT_MAX_OPS)
    ap.add_argument('--root', default=str(ROOT), help=argparse.SUPPRESS)
    ap.add_argument('--baseline', default=str(BASELINE), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = Path(args.root)
    try:
        if args.all:
            rels, label = all_migrations(root), 'every migration'
        else:
            base = last_release_tag(root) if args.since_last_release else (args.base or 'origin/main')
            rels, label = new_migrations(base, root), f'migrations added since {base}'
    except RuntimeError as e:
        print(f'check_migrations: {e}', file=sys.stderr)
        return 2
    files = [parse_migration(root / r, r) for r in rels]
    problems = check(files, max_ops=args.max_ops, cross_file=not args.all,
                     baseline=load_baseline(args.baseline))
    print(f'check_migrations: {len(files)} file(s) checked ({label}), limit {args.max_ops} operations')
    for p in problems:
        print(p.format())
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            print(f'::error file={p.path},line={p.line}::[{p.rule}] {p.message}')
    if problems:
        print(f'check_migrations: {len(problems)} problem(s). Released migrations are never edited; '
              'fix the unreleased ones (see the hints).')
        return 1
    print('check_migrations: OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
