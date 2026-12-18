"""Static inventory of the caches in production code (153.80, 117.146).

Used by core/tests/test_cache_boundaries.py. Standard library only; reads the
git-tracked Python files of the checkout, never imports them.

Three kinds of cache are found:

* shared-cache call sites: ``cache.get/set/add/...`` on the Django cache
  (``from django.core.cache import cache``, ``caches[...]``,
  ``core.proxy_headers.shared_counter_cache()``) and ``core.shared_counter``
  operations (``shared_counter.hit(key, ...)`` and the like), one entry per
  ``path::function`` that calls it, with the identifiers its key is built from
  (followed through local assignments, module constants and key-builder
  functions of the same module);
* module-level stores: a module-level name that looks like a cache
  (cache, store, memo, snapshots, state, seen) bound to a dict or OrderedDict;
* ``functools.lru_cache`` / ``functools.cache`` decorated functions and their
  parameters.
"""
from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CACHE_METHODS = {'get', 'set', 'add', 'get_or_set', 'incr', 'decr', 'delete', 'get_many', 'set_many',
                 'delete_many', 'touch', 'has_key'}
COUNTER_FACTORIES = {'shared_counter_cache', '_counters'}
# core.shared_counter (153.84): atomic operations on the shared counter cache,
# the key as first argument; each call is a shared-cache site of its caller.
SHARED_COUNTER_OPS = {'hit', 'add_amount', 'value', 'acquire', 'release'}
STORE_NAME = re.compile(r'(cache|store|memo|snapshots|seen)', re.I)


def production_files():
    out = subprocess.run(['git', 'ls-files', '*.py'], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout.split()
    keep = []
    for path in out:
        parts = path.split('/')
        name = parts[-1]
        if parts[0] in ('scripts', 'venv', 'deploy', 'mobile', 'mobile-app', 'local_apps') \
                or 'tests' in parts or 'migrations' in parts or name.startswith('test') \
                or name.endswith('_tests.py') or 'settings' in name or name in ('manage.py', 'conftest.py'):
            continue
        keep.append(path)
    return keep


class _Module:
    def __init__(self, path, tree):
        self.path = path
        self.tree = tree
        self.functions = {}     # name -> FunctionDef (module level and methods, by bare name)
        self.constants = {}     # module-level NAME -> value node
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions.setdefault(node.name, node)
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        self.constants[t.id] = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
                self.constants[node.target.id] = node.value


def _cache_aliases(tree):
    """Names bound to the Django cache by an import anywhere in the module."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'django.core.cache':
            for a in node.names:
                if a.name == 'cache':
                    names.add(a.asname or 'cache')
    return names


def _local_bindings(func):
    """Names a function binds itself (parameters, assignments) — they shadow
    a module-level ``cache``."""
    bound = {a.arg for a in func.args.args + func.args.kwonlyargs}
    for node in ast.walk(func):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    bound.add(t.id)
    return bound


def _is_cache_receiver(node, aliases, shadowed, counter_names):
    if isinstance(node, ast.Name):
        if node.id in counter_names:
            return True
        return node.id in aliases and node.id not in shadowed
    if isinstance(node, ast.Call):
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        return name in COUNTER_FACTORIES
    if isinstance(node, ast.Subscript):
        return isinstance(node.value, ast.Name) and node.value.id == 'caches'
    return False


def _tokens(node, module, func, depth=0, seen=None):
    """Identifiers, attribute names and literal text a key expression is
    built from, followed through local assignments, module constants and
    same-module functions it calls (their return expressions)."""
    seen = set() if seen is None else seen
    out = set()
    if node is None or depth > 6:
        return out
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            out.add(sub.id)
            if (sub.id, id(func)) in seen:
                continue
            seen.add((sub.id, id(func)))
            if func is not None:
                for a in ast.walk(func):
                    if isinstance(a, ast.Assign) and any(isinstance(t, ast.Name) and t.id == sub.id
                                                         for t in a.targets):
                        out |= _tokens(a.value, module, func, depth + 1, seen)
            if sub.id in module.constants:
                out |= _tokens(module.constants[sub.id], module, None, depth + 1, seen)
        elif isinstance(sub, ast.Attribute):
            out.add(sub.attr)
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            out.add(sub.value)
        if isinstance(sub, ast.Call):
            f = sub.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            target = module.functions.get(name)
            if target is not None and ('fn', name) not in seen:
                seen.add(('fn', name))
                for r in ast.walk(target):
                    if isinstance(r, ast.Return):
                        out |= _tokens(r.value, module, target, depth + 1, seen)
    return out


def _qualnames(tree):
    """{id(function node): 'Class.method' / 'function'} for every def."""
    names = {}

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = f'{prefix}{child.name}'
                if not isinstance(child, ast.ClassDef):
                    names[id(child)] = q
                visit(child, q + '.')
            else:
                visit(child, prefix)
    visit(tree, '')
    return names


def scan(files=None):
    """(shared_sites, stores, lru_functions).

    shared_sites: {'path::qualname': {'tokens': set, 'body': set}} — `tokens`
    are what the keys are built from, `body` every identifier the function
    reads (to spot customer or user context behind a key that omits it).
    stores: {'path::NAME'}; lru_functions: {'path::qualname': [parameters]}.
    """
    sites, stores, lrus = {}, set(), {}
    for path in files or production_files():
        try:
            source = (ROOT / path).read_text(encoding='utf-8')
            tree = ast.parse(source)
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        module = _Module(path, tree)
        aliases = _cache_aliases(tree)
        qual = _qualnames(tree)
        for node in tree.body:
            targets = []
            if isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                value = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                targets, value = [node.target.id], node.value
            for name in targets:
                is_dict = isinstance(value, ast.Dict) or (
                    isinstance(value, ast.Call) and isinstance(value.func, (ast.Name, ast.Attribute))
                    and (getattr(value.func, 'id', None) or getattr(value.func, 'attr', None))
                    in ('dict', 'OrderedDict', '_FlagCache'))
                if is_dict and STORE_NAME.search(name) and name.isidentifier() and not name.isupper() \
                        or (is_dict and name in ('_KEK_CACHE', '_CACHE', '_STATIC_SEEN')):
                    stores.add(f'{path}::{name}')
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in func.decorator_list:
                d = dec.func if isinstance(dec, ast.Call) else dec
                dname = d.attr if isinstance(d, ast.Attribute) else getattr(d, 'id', '')
                if dname in ('lru_cache', 'cache'):
                    lrus[f'{path}::{qual[id(func)]}'] = [a.arg for a in func.args.args + func.args.kwonlyargs]
            shadowed = _local_bindings(func)
            counter_names = set()
            for a in ast.walk(func):
                if isinstance(a, ast.Assign) and _is_cache_receiver(a.value, aliases, set(), set()) \
                        and isinstance(a.value, (ast.Call, ast.Subscript)):
                    counter_names |= {t.id for t in a.targets if isinstance(t, ast.Name)}
            for call in ast.walk(func):
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
                    continue
                counter_op = (call.func.attr in SHARED_COUNTER_OPS and isinstance(call.func.value, ast.Name)
                              and call.func.value.id == 'shared_counter')
                if not counter_op and not (call.func.attr in CACHE_METHODS and _is_cache_receiver(
                        call.func.value, aliases, shadowed, counter_names)):
                    continue
                # Only the innermost function owns the call.
                owner = func
                for inner in ast.walk(func):
                    if inner is not func and isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                            and any(c is call for c in ast.walk(inner)):
                        owner = inner
                if owner is not func:
                    continue
                key = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == 'key'),
                                                          None)
                site = sites.setdefault(f'{path}::{qual[id(func)]}', {'tokens': set(), 'body': set()})
                site['tokens'] |= _tokens(key, module, func)
                site['body'] |= {n.id for n in ast.walk(func) if isinstance(n, ast.Name)} | \
                    {n.attr for n in ast.walk(func) if isinstance(n, ast.Attribute)}
    return sites, stores, lrus
