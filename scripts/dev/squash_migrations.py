#!/usr/bin/env python3
"""Generate the squashed migrations that new installs apply (roadmap 51.158).

A fresh database used to apply all ~830 historical migrations one by one, and
with ~880 interrelated models Django re-renders nearly the whole migration
state after almost every operation: 49 minutes on MariaDB. This script writes,
per app, squashed migrations (`replaces = [...]`) that Django applies on a new
database instead; a database that already applied the originals keeps them and
Django records the squashed ones as applied; a database part way through a
squashed range continues with the originals. The original files are never
edited or deleted.

How the files are made:

* Ranges. Each app's migrations are cut into consecutive ranges so that the
  graph of ranges stays acyclic (Django requires that both for new and for
  part-way databases): a migration's stage is the longest chain of cross-app
  dependencies before it, ranges are (app, stage), and neighbouring ranges of
  an app are merged while the graph stays acyclic. A range of one migration
  is left alone unless it creates several models.
* Stretches. Inside a range the data steps (RunPython; SeparateDatabaseAndState
  and RunSQL too) stay exactly where they were, as the original operation
  objects imported from the original files. Between two data steps, the
  models created there are written as one `core.migration_ops.CreateModels`
  step with every field, index and constraint in its state at the end of that
  stretch (taken from the original migrations' state), so a data step sees the
  models as it did originally; operations on other models stay in order and go
  through Django's optimizer.
* Moving past data steps. An AddField (a default or nullable, or anything when
  no data step writes raw SQL INSERTs), an AddIndex, or an AlterField of
  form-only options (help_text, choices, blank, ..., a longer max_length) of
  a model created earlier in the same range joins its CreateModel, until any
  other change to that model; a data step then sees the column already there
  with the value the later AddField would have written.
* Deferred SQL. `core.migration_ops.FlushDeferredSQL` runs the schema
  editor's queued statements (indexes of new tables, MariaDB foreign keys)
  before every data step and before a step that changes something one of them
  creates, as the end of each original migration did.

Usage, from the repository root (Django settings configured as for manage.py):

    python scripts/dev/squash_migrations.py plan     # print the ranges
    python scripts/dev/squash_migrations.py write    # write the files

It refuses to run when squashed migrations exist. The result is checked by
core/tests/test_squashed_migrations.py (same models as the originals; graph
valid for new, up-to-date and part-way databases) and by migrating real
databases: see docs/ROADMAP.md 51.158 for the rehearsals.
"""
import collections
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.db import migrations  # noqa: E402
from django.db.migrations.loader import MigrationLoader  # noqa: E402
from django.db.migrations.migration import SwappableTuple  # noqa: E402
from django.db.migrations.optimizer import MigrationOptimizer  # noqa: E402
from django.db.migrations.writer import MigrationWriter, OperationWriter  # noqa: E402

BASE = str(settings.BASE_DIR)
L = MigrationLoader(None, ignore_no_migrations=True, replace_migrations=False)
G = L.graph
MIG = L.disk_migrations

proj = set()
for (app, name), m in MIG.items():
    mod = sys.modules[m.__module__]
    if os.path.abspath(mod.__file__).startswith(BASE + os.sep) and '/venv/' not in mod.__file__:
        proj.add(app)

if any(MIG[k].replaces for k in MIG if k[0] in proj):
    sys.exit('squashed migrations already present')

# Deterministic global topological order.
order, seen = [], set()
for leaf in sorted(G.leaf_nodes()):
    for n in G.forwards_plan(leaf):
        if n not in seen:
            seen.add(n)
            order.append(n)
pos = {n: i for i, n in enumerate(order)}
parents = {n: [p.key for p in G.node_map[n].parents] for n in order}

# Stage: longest path, cross-app edges weigh 1, same-app edges 0.
stage = {}
for n in order:
    s = 0
    for p in parents[n]:
        s = max(s, stage[p] + (0 if p[0] == n[0] else 1))
    stage[n] = s


# Initial groups: project apps by (app, stage); every other node alone.
gid = {}
for n in order:
    gid[n] = (n[0], stage[n]) if n[0] in proj else ('~' + n[0], n[1])


def _quotient_edges(gid):
    edges = collections.defaultdict(set)
    for n in order:
        for p in parents[n]:
            if gid[p] != gid[n]:
                edges[gid[p]].add(gid[n])
    return edges


def _in_degrees(edges):
    indeg = collections.Counter()
    for a in edges:
        for b in edges[a]:
            indeg[b] += 1
    return indeg


def acyclic(gid):
    edges = _quotient_edges(gid)
    indeg = _in_degrees(edges)
    nodes = set(gid.values())
    q = [x for x in nodes if indeg[x] == 0]
    cnt = 0
    while q:
        x = q.pop()
        cnt += 1
        for y in edges.get(x, ()):
            indeg[y] -= 1
            if indeg[y] == 0:
                q.append(y)
    return cnt == len(nodes)


assert acyclic(gid)

# Greedy merge of consecutive groups of the same app while the quotient stays acyclic.
changed = True
while changed:
    changed = False
    for app in sorted(proj):
        keys = sorted({g for n, g in gid.items() if n[0] == app and g[0] == app}, key=lambda g: g[1])
        for a, b in zip(keys, keys[1:]):
            trial = {n: (a if g == b else g) for n, g in gid.items()}
            if acyclic(trial):
                gid = trial
                changed = True
                break
        if changed:
            break

groups = collections.defaultdict(list)
for n in order:
    if n[0] in proj:
        groups[gid[n]].append(n)

# Ancestors for dependency reduction.
anc = {}
for n in order:
    s = set()
    for p in parents[n]:
        s.add(p)
        s |= anc[p]
    anc[n] = s

plan = []
for g, members in sorted(groups.items(), key=lambda kv: pos[kv[1][0]]):
    plan.append((g[0], members))


def reduce_deps(deps):
    deps = set(deps)
    return sorted(d for d in deps if not any(d in anc[o] for o in deps if o != d and o in anc))


# Where every original operation object lives, so a RunPython (functions, closures) is used as is.
OPREF = {}
for _k, _m in MIG.items():
    if _k[0] in proj:
        for _i, _op in enumerate(_m.operations):
            OPREF[id(_op)] = (_k[0], _k[1], _i)
_orig_serialize = OperationWriter.serialize


def _serialize(self):
    op = self.operation
    if type(op).__name__ == 'CreateModels':
        self.buff = []
        self.feed('core.migration_ops.CreateModels([')
        imports = {'import core.migration_ops'}
        for sub in op.operations:
            text, imp = OperationWriter(sub, indentation=self.indentation + 1).serialize()
            imports |= imp
            self.buff.append(text)
        self.feed(']),')
        return self.render(), imports
    ref = OPREF.get(id(op))
    try:
        if type(op).__name__ in ('RunPython', 'RunSQL', 'SeparateDatabaseAndState'):
            raise ValueError('reference')
        return _orig_serialize(self)
    except ValueError:
        if not ref:
            raise
        app, name, i = ref
        self.buff = []
        self.feed(f"_historical('{app}', '{name}').Migration.operations[{i}],  # {type(op).__name__}")
        self.needs_historical = True
        return self.render(), set()


OperationWriter.serialize = _serialize

MODREF = re.compile(r'\b([A-Za-z_][\w.]*)\.migrations\.(\d{4}\w*)\.([A-Za-z_]\w*)')

from django.db.migrations import operations as dj_ops  # noqa: E402
from django.db.migrations.state import ProjectState, _get_app_label_and_model_name  # noqa: E402
from core.migration_ops import CreateModels, FlushDeferredSQL  # noqa: E402

BARRIERS = ('RunPython', 'RunSQL', 'SeparateDatabaseAndState')
ABSORB = {'CreateModel', 'AddField', 'AlterField', 'RemoveField', 'RenameField', 'AddIndex', 'RemoveIndex',
          'RenameIndex', 'AddConstraint', 'RemoveConstraint', 'AlterUniqueTogether', 'AlterIndexTogether',
          'AlterModelOptions', 'AlterModelTable', 'AlterModelManagers', 'AlterModelTableComment', 'AlterConstraint'}
CONSUMERS = {'AlterField', 'RemoveField', 'RenameField', 'RenameIndex', 'RemoveIndex', 'RemoveConstraint',
             'AlterUniqueTogether', 'AlterIndexTogether', 'AddConstraint', 'AlterModelTable', 'AlterConstraint',
             'AddIndex'}


def op_model(op):
    if type(op).__name__ == 'CreateModel':
        return op.name_lower
    return getattr(op, 'model_name_lower', None)


def segments_of(members):
    """[(kind, [(node, idx, op), ...])] with kind 'ops' or 'barrier'."""
    segs, cur = [], []
    for n in members:
        for i, op in enumerate(MIG[n].operations):
            if type(op).__name__ in BARRIERS:
                if cur:
                    segs.append(('ops', cur))
                    cur = []
                segs.append(('barrier', [(n, i, op)]))
            else:
                cur.append((n, i, op))
    if cur:
        segs.append(('ops', cur))
    return segs


def worth_squashing(members):
    """Two or more migrations, or one that creates several models (one CreateModels step instead)."""
    if len(members) >= 2:
        return True
    return sum(type(op).__name__ == 'CreateModel' for op in MIG[members[0]].operations) >= 2


SEGS = {}
SNAP_AT = {}   # (node, idx) -> list of (gkey, segno, app, [model names])
for app, members in plan:
    if not worth_squashing(members):
        continue
    gkey = (app, members[0])
    SEGS[gkey] = segs = segments_of(members)
    for k, (kind, items) in enumerate(segs):
        if kind != 'ops':
            continue
        created = [op.name_lower for _, _, op in items if type(op).__name__ == 'CreateModel']
        if created:
            last = items[-1]
            SNAP_AT.setdefault((last[0], last[1]), []).append((gkey, k, app, created))

SNAP = {}
_state = ProjectState(real_apps=L.unmigrated_apps)
for n in order:
    m = G.nodes[n]
    for i, op in enumerate(m.operations):
        op.state_forwards(m.app_label, _state)
        for gkey, k, app, names in SNAP_AT.get((n, i), ()):
            SNAP[(gkey, k)] = {nm: _state.models[(app, nm)].clone() for nm in names}
del _state


def _created_models(items):
    created_pos = {}
    for pos, (_, _, op) in enumerate(items):
        if type(op).__name__ == 'CreateModel':
            created_pos[op.name_lower] = pos
    return set(created_pos)


def _not_absorbable(app, items, N):
    """Why the stretch cannot be regenerated (an operation outside ABSORB on or referring to a new model), or None."""
    for _, _, op in items:
        mdl = op_model(op)
        if mdl in N and type(op).__name__ not in ABSORB:
            return f'{type(op).__name__} on {mdl}'
        if type(op).__name__ not in ABSORB and mdl is None:
            if any(op.references_model(nm, app) for nm in N):
                return f'{type(op).__name__} references a new model'
    return None


def _create_from_state(ms):
    # Every field in its state at the end of this stretch: the CreateModel steps of a stretch
    # become one CreateModels step, so models may refer to each other in any order.
    fields = [(fname, f.clone()) for fname, f in ms.fields.items()]
    options = dict(ms.options)
    for key in ('indexes', 'constraints'):
        if key in options and not options[key]:
            del options[key]
    return dj_ops.CreateModel(name=ms.name, fields=fields, options=options, bases=ms.bases,
                              managers=list(ms.managers))


def regenerate(app, gkey, k, items):
    N = _created_models(items)
    reason = _not_absorbable(app, items, N)
    if reason is not None:
        return None, reason
    snap = SNAP.get((gkey, k), {})
    out, dirty_src, flushes = [], set(), 0

    def emit(op, src):
        out.append(op)
        dirty_src.add(src)

    for pos, (n, i, op) in enumerate(items):
        kind = type(op).__name__
        mdl = op_model(op)
        if kind == 'CreateModel':
            emit(_create_from_state(snap[mdl]), 'generated')
        elif mdl in N:
            pass   # absorbed into the CreateModel (final state of this stretch)
        else:
            if kind in CONSUMERS and dirty_src - {n}:
                out.append(FlushDeferredSQL())
                flushes += 1
                dirty_src.clear()
            emit(op, n)
    return out, flushes


import inspect  # noqa: E402

_RAW_INSERT = {}


def raw_insert(op):
    """Could this data step write rows with raw SQL (where a column it does not know must have a DB default)?"""
    funcs = [op.code, op.reverse_code]
    found = False
    for fn in funcs:
        if not callable(fn):
            continue
        mod = inspect.getmodule(fn)
        key = getattr(mod, '__name__', repr(fn))
        if key not in _RAW_INSERT:
            try:
                text = inspect.getsource(mod)
            except (OSError, TypeError):
                text = 'INSERT'
            _RAW_INSERT[key] = bool(re.search(r'insert\s', text, re.I))
        found = found or _RAW_INSERT[key]
    return found


# Field options a data step cannot observe in the rows it writes (or, for max_length, only a longer limit).
_HARMLESS = {'help_text', 'verbose_name', 'choices', 'blank', 'validators', 'editable', 'error_messages',
             'db_comment'}


def harmless_alter(old, new):
    """An AlterField whose change no data step can see: forms/validation options, or a longer max_length."""
    p1, a1, k1 = old.deconstruct()[1:]
    p2, a2, k2 = new.deconstruct()[1:]
    if p1 != p2 or a1 != a2:
        return False
    for key in set(k1) | set(k2):
        v1, v2 = k1.get(key), k2.get(key)
        if key == 'max_length':
            if v1 is None or v2 is None or v2 < v1:
                return False
        elif key in _HARMLESS:
            continue
        elif MigrationWriter.serialize(v1)[0] != MigrationWriter.serialize(v2)[0]:
            return False
    return True


def _relation_blocks(app, f, csi, seg_of_model):
    """A relation to (or through) a model of this app created in a later stretch than the CreateModel."""
    blocked = False
    targets = [f.remote_field.model, getattr(f.remote_field, 'through', None)]
    for t in targets:
        if not t or t == 'self':
            continue
        ta, tm = _get_app_label_and_model_name(t, app)
        if ta == app and tm.lower() in seg_of_model and seg_of_model[tm.lower()] > csi:
            blocked = True
    return blocked


def _hoist_add_field(app, op, cm, csi, raw_ok, seg_of_model):
    f = op.field
    # Without a DB default a raw INSERT of a data step would miss the column: nullable only then.
    ok = f.null or f.many_to_many or raw_ok
    if f.is_relation and _relation_blocks(app, f, csi, seg_of_model):
        ok = False
    if ok and op.name not in dict(cm.fields):
        return dj_ops.CreateModel(cm.name, list(cm.fields) + [(op.name, op.field)],
                                  options=cm.options, bases=cm.bases, managers=cm.managers)
    return None


def _hoist_alter_field(op, cm):
    if not (op.preserve_default and op.name in dict(cm.fields)):
        return None
    old = dict(cm.fields)[op.name]
    if not harmless_alter(old, op.field):
        return None
    return dj_ops.CreateModel(
        cm.name, [(n, op.field if n == op.name else f) for n, f in cm.fields],
        options=cm.options, bases=cm.bases, managers=cm.managers)


def _hoist_add_index(op, cm):
    idx = op.index
    names = {fn.lstrip('-') for fn in idx.fields}
    if idx.fields and not idx.expressions and names <= set(dict(cm.fields)):
        opts = dict(cm.options)
        opts['indexes'] = list(opts.get('indexes', [])) + [idx]
        return dj_ops.CreateModel(cm.name, list(cm.fields), options=opts, bases=cm.bases,
                                  managers=cm.managers)
    return None


def _hoisted_create(app, op, kind, cm, csi, raw_ok, seg_of_model):
    """The CreateModel `cm` with `op` folded in, or None when `op` cannot move into it."""
    if kind == 'AddField' and op.preserve_default:
        return _hoist_add_field(app, op, cm, csi, raw_ok, seg_of_model)
    if kind == 'AlterField':
        return _hoist_alter_field(op, cm)
    if kind == 'AddIndex':
        return _hoist_add_index(op, cm)
    return None


class _Hoister:
    def __init__(self, app):
        self.app = app
        self.where = {}        # model -> (list, CreateModel op, segment index)
        self.open_ = set()
        self.raw_seen = 0
        self.raw_at = {}
        self.seg_of_model = {}
        self.moved = 0

    def barrier(self, op):
        kind = type(op).__name__
        if kind != 'RunPython':
            self.open_.clear()
        elif raw_insert(op):
            self.raw_seen += 1

    def created(self, mdl, op, out, si):
        self.where[mdl] = (out, op, si)
        self.seg_of_model[mdl] = si
        self.open_.add(mdl)
        self.raw_at[mdl] = self.raw_seen
        out.append(op)

    def try_move(self, op, kind, mdl):
        """Fold `op` into its model's CreateModel; False (and the model closed) when it cannot move."""
        target_list, cm, csi = self.where[mdl]
        new_cm = _hoisted_create(self.app, op, kind, cm, csi, self.raw_at[mdl] == self.raw_seen,
                                 self.seg_of_model)
        if new_cm is None:
            self.open_.discard(mdl)
            return False
        pos = next(i for i, x in enumerate(target_list) if x is cm)
        target_list[pos] = new_cm
        self.where[mdl] = (target_list, new_cm, csi)
        self.moved += 1
        return True

    def segment(self, body, si):
        out = []
        for op in body:
            kind = type(op).__name__
            mdl = op_model(op)
            if kind == 'CreateModel':
                self.created(mdl, op, out, si)
                continue
            if mdl in self.open_ and self.where[mdl][2] < si:
                if self.try_move(op, kind, mdl):
                    continue
            elif mdl in self.open_:
                self.open_.discard(mdl)
            out.append(op)
        return out


def hoist(app, segs_out):
    """Move AddField / AddIndex of a model created earlier in this squash, across data steps, into its CreateModel.

    A data step then sees the model with those columns already present. That is the same data: each one is
    nullable or has a fixed (or dict/list) default that the later AddField would have written into every
    existing row, and nothing between changes that model in another way (the first other change stops it).
    """
    h = _Hoister(app)
    for si, seg in enumerate(segs_out):
        if seg[0] == 'barrier':
            h.barrier(seg[1])
            continue
        seg[1] = h.segment(seg[1], si)
    return h.moved


HOISTED = [0]


def _check_members(members):
    """(depends on the swappable user model, operation count); SystemExit on what squashing cannot keep."""
    swappable = False
    n_in = 0
    for n in members:
        m = MIG[n]
        n_in += len(m.operations)
        for d in m.dependencies:
            if isinstance(d, SwappableTuple):
                if d.setting == settings.AUTH_USER_MODEL:
                    swappable = True
                    continue
                raise SystemExit(f'unexpected swappable {d!r} in {n}')
        if m.run_before:
            raise SystemExit(f'run_before in {n}')
        if not m.atomic:
            raise SystemExit(f'atomic=False in {n}')
    return swappable, n_in


def _segments_out(app, gkey):
    """([kind, body] per segment, fallback notes, flushes added): stretches regenerated and optimized."""
    notes, flushes = [], 0
    segs_out = []
    for k, (kind, items) in enumerate(SEGS[gkey]):
        if kind == 'barrier':
            segs_out.append(['barrier', items[0][2]])
            continue
        seg_ops, info = regenerate(app, gkey, k, items)
        if seg_ops is None:
            notes.append(info)
            seg_ops = [op for _, _, op in items]
        else:
            flushes += info
        segs_out.append(['ops', MigrationOptimizer().optimize(seg_ops, app)])
    return segs_out, notes, flushes


def _merge_creates(seg_ops):
    """Several CreateModel steps become one CreateModels at the first one's place; trailing flushes dropped."""
    creates = [op for op in seg_ops if type(op).__name__ == 'CreateModel']
    if len(creates) > 1:
        first = seg_ops.index(creates[0])
        rest = [op for op in seg_ops if type(op).__name__ != 'CreateModel']
        seg_ops = rest[:first] + [CreateModels(creates)] + rest[first:]
    while seg_ops and type(seg_ops[-1]).__name__ == 'FlushDeferredSQL':
        seg_ops.pop()
    return seg_ops


def _assemble(segs_out):
    """(operations, flushes added): a FlushDeferredSQL before each data step that follows schema changes."""
    ops, pending_dirty, flushes = [], False, 0
    for kind, body in segs_out:
        if kind == 'barrier':
            if pending_dirty:
                ops.append(FlushDeferredSQL())
                flushes += 1
            ops.append(body)
            pending_dirty = False
            continue
        seg_ops = _merge_creates(body)
        ops.extend(seg_ops)
        pending_dirty = pending_dirty or bool(seg_ops)
    return ops, flushes


def _outside_deps(members, mset):
    real = set()
    for n in members:
        for p in parents[n]:
            if p not in mset:
                real.add(p)
    return real


def _render(mig, members):
    src = MigrationWriter(mig, include_header=False).as_string()
    if MODREF.search(src) or '_historical(' in src:
        src = MODREF.sub(lambda mo: f"_historical('{mo.group(1)}', '{mo.group(2)}').{mo.group(3)}", src)
        src = re.sub(r'# Functions from the following migrations need manual copying\.\n(#.*\n)+\n?', '', src)
        helper = ('from importlib import import_module\n\n\n'
                  'def _historical(app, name):\n'
                  '    """An original migration module: its data steps are used as they are."""\n'
                  "    return import_module(f'{app}.migrations.{name}')\n\n\n")
        src = src.replace('\n\nclass Migration(', '\n\n' + helper + 'class Migration(', 1)
    header = ('# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of\n'
              f'# the {len(members)} migrations in `replaces`; a database that has applied them keeps them and\n'
              '# records this one as applied. Models created here are written in their state at the end of\n'
              '# each stretch between data steps; data steps are the original operations, imported from the\n'
              '# original files, which stay and are never edited. Regenerate rather than hand-edit.\n')
    return header + src


def write(app, members):
    mset = set(members)
    gkey = (app, members[0])
    swappable, n_in = _check_members(members)
    segs_out, notes, flushes = _segments_out(app, gkey)
    hoisted = hoist(app, segs_out)
    HOISTED[0] += hoisted
    ops, more_flushes = _assemble(segs_out)
    flushes += more_flushes
    deps = reduce_deps(_outside_deps(members, mset))
    first, last = members[0][1], members[-1][1]
    name = f'{first}_squashed_{last}' if len(members) > 1 else f'{first}_squashed'
    attrs = {
        'dependencies': ([('__setting__', 'AUTH_USER_MODEL')] if swappable else []) + list(deps),
        'operations': ops,
        'replaces': list(members),
        'initial': any(MIG[n].initial for n in members),
    }
    mig = type('Migration', (migrations.Migration,), attrs)(name, app)
    src = _render(mig, members)
    path = os.path.join(os.path.dirname(sys.modules[MIG[members[0]].__module__].__file__), name + '.py')
    with open(path, 'w') as f:
        f.write(src)
    return name, n_in, len(ops), path, notes, flushes


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'plan'
    squashed = [(a, m) for a, m in plan if worth_squashing(m)]
    print('groups', len(plan), 'squashed', len(squashed),
          'kept as they are', sum(1 for _, m in plan if not worth_squashing(m)),
          'migrations replaced', sum(len(m) for _, m in squashed))
    per = collections.Counter(a for a, _ in plan)
    print(per.most_common(10))
    if cmd == 'write':
        out = []
        tot_in = tot_out = 0
        for app, members in squashed:
            name, a, b, path, notes, fl = write(app, members)
            tot_in += a
            tot_out += b
            if notes:
                print('  fallback', app, name, notes)
            out.append({'app': app, 'name': name, 'replaces': [n for _, n in members], 'ops_in': a, 'ops_out': b})
        print('ops', tot_in, '->', tot_out, 'hoisted', HOISTED[0])
        json.dump(out, open(os.environ.get('SQUASH_MANIFEST', '/dev/null'), 'w'), indent=1)
