"""
Authorization inventory of every HTTP endpoint (117.5), derived from code.

For each URL pattern the detector unwraps the view, identifies every
decorator by the code object of its wrapper (core.authz_inventory.registry),
reads DRF authentication / permission classes, and parses the view body (and
module-local helpers it calls, two levels deep) for in-view guards,
permission names, organization-boundary helpers and object-level checks.

Classification:
  protected        an authentication requirement was found
  public           the endpoint is in docs/security/authz-public-allowlist.json
                   (reviewed, with reason and owner), or is a fixed redirect
  UNKNOWN          neither: the CI gate fails until it is resolved

The organization-boundary and object-check fields are evidence found in the
code ("markers"), not proof; "not detected" on an endpoint with an object id
in its URL puts it on the review list.
"""
from __future__ import annotations

import ast
import collections
import functools
import inspect
import json
import re
import sys
from pathlib import Path

from . import registry

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST_PATH = ROOT / 'docs' / 'security' / 'authz-public-allowlist.json'
# 117.49: record lookups the detector flags ("customer-owned record looked up
# without a customer filter") that a person reviewed: the check that limits the
# record (file:line), who reviewed it and when. A flagged lookup without an entry
# stays a review item; an entry that no longer matches a flagged endpoint fails
# core.tests.security.test_authz_inventory.
OBJECT_REVIEW_PATH = ROOT / 'docs' / 'security' / 'authz-object-review.json'
INVENTORY_PATH = ROOT / 'docs' / 'security' / 'authz-inventory.json'

OBJECT_KWARG = re.compile(r'(^|_)(pk|id|uuid|slug|token|key|code|number|name|path|filename|ref)$')
PERM_LITERAL = re.compile(r'^[a-z][a-z0-9_]{2,}$')


# --------------------------------------------------------------------------- unwrapping

def _code_key(fn):
    code = getattr(fn, '__code__', None)
    if code is None:
        return None
    mod = (getattr(fn, '__globals__', None) or {}).get('__name__', '?')
    return f'{mod}:{code.co_qualname}'


def _closure(fn):
    out = {}
    code = getattr(fn, '__code__', None)
    if code is None or not getattr(fn, '__closure__', None):
        return out
    for name, cell in zip(code.co_freevars, fn.__closure__):
        try:
            out[name] = cell.cell_contents
        except ValueError:
            pass
    return out


def _next_inner(fn):
    nxt = getattr(fn, '__wrapped__', None)
    if nxt is not None:
        return nxt
    for value in _closure(fn).values():
        if inspect.isfunction(value) and value.__code__.co_varnames[:1] == ('request',):
            return value
    return None


def unwrap_chain(fn):
    chain, seen = [], set()
    while fn is not None and id(fn) not in seen and len(chain) < 30:
        seen.add(id(fn))
        chain.append(fn)
        if hasattr(fn, 'view_class') or hasattr(fn, 'cls'):
            break
        fn = _next_inner(fn)
    return chain


# --------------------------------------------------------------------------- AST analysis

@functools.lru_cache(maxsize=None)
def _module_ast(path):
    try:
        return ast.parse(Path(path).read_text())
    except (OSError, SyntaxError, ValueError):
        return None


def _func_node(fn):
    code = getattr(fn, '__code__', None)
    if code is None:
        return None
    try:
        path = inspect.getsourcefile(fn)
    except TypeError:
        return None
    if not path:
        return None
    tree = _module_ast(path)
    if tree is None:
        return None
    first = code.co_firstlineno
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == code.co_name:
            start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            if start == first or node.lineno == first:
                return node
    return None


def _call_name(func):
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return '.'.join(reversed(parts))
    return None


def _strings(node):
    out = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and PERM_LITERAL.match(sub.value):
            out.append(sub.value)
    return out


def _is_denial(stmts):
    """A block that refuses the request: raise, or return a 4xx / login redirect."""
    for st in stmts:
        for sub in ast.walk(st):
            if isinstance(sub, ast.Raise):
                return True
            if isinstance(sub, ast.Return) and sub.value is not None:
                text = ast.unparse(sub.value)
                if re.search(r'(status\s*=\s*4\d\d|Forbidden|NotFound|redirect_to_login|login|'
                             r'HttpResponseNotAllowed|PermissionDenied|_forbidden|_deny|denied|'
                             r'redirect\(|redirect_to_current_path\()', text):
                    return True
    return False


class BodyFacts:
    def __init__(self):
        self.guards = set()       # in-view authentication / role guards
        self.perms = set()
        self.org = set()
        self.objects = set()
        self.calls = set()
        self.unscoped = set()     # customer-owned models looked up without a customer / owner filter

    def merge(self, other):
        for attr in ('guards', 'perms', 'org', 'objects', 'calls', 'unscoped'):
            getattr(self, attr).update(getattr(other, attr))


def _guard_test(test):
    """Does an ``if`` test examine the user's identity or permissions?"""
    for sub in ast.walk(test):
        if isinstance(sub, ast.Attribute) and sub.attr in registry.AUTH_ATTRS:
            return sub.attr
        if isinstance(sub, ast.Call):
            name = _call_name(sub.func) or ''
            if name in registry.PERM_HELPERS or re.search(
                    r'(perm|staff|superuser|admin|^can_|_can_|allowed|is_owner|may_|has_|_access|authori)',
                    name, re.I):
                return name
    return None


def _resolution_namespace(fn):
    """The names a function body is resolved against: its module's globals. A module that became a package
    (registry.SPLIT_MODULES) keeps its former namespace on the package, so its submodules also resolve
    through the package, as the code did when it was one module (psa.views, roadmap 153.70)."""
    glb = getattr(fn, '__globals__', {}) or {}
    package = (glb.get('__name__') or '').rpartition('.')[0]
    if package not in registry.SPLIT_MODULES or package not in sys.modules:
        return glb
    return collections.ChainMap(glb, vars(sys.modules[package]))


def analyze_function(fn, depth=0, seen=None):
    facts = BodyFacts()
    seen = seen if seen is not None else set()
    if fn is None or id(fn) in seen:
        return facts
    seen.add(id(fn))
    node = _func_node(fn)
    if node is None:
        return facts
    glb = _resolution_namespace(fn)
    for sub in ast.walk(node):
        if isinstance(sub, ast.If):
            for cmp_ in [n for n in ast.walk(sub.test) if isinstance(n, ast.Compare)]:
                text = ast.unparse(cmp_)
                if re.search(r'request\.user\b|\buser\b', text) and re.search(
                        r'(sender|owner|user|author|created_by|requested_by|assigned_to|technician)(_id)?\b',
                        text.replace('request.user', '')):
                    facts.objects.add('owner comparison')
                if re.search(r'organization(_id)?\b|org(_id)?\b', text) and (
                        _is_denial(sub.body) or _is_denial(sub.orelse)):
                    facts.objects.add('organization comparison')
                    facts.org.add('record organization compared with the selected customer')
            name = _guard_test(sub.test)
            if name and (_is_denial(sub.body) or _is_denial(sub.orelse)):
                facts.guards.add(name)
        elif isinstance(sub, ast.Call):
            name = _call_name(sub.func)
            if not name:
                continue
            facts.calls.add(name)
            if name in registry.PERM_HELPERS:
                facts.perms.update(_strings(sub))
            if name in registry.ORG_MARKERS:
                facts.org.add(registry.ORG_MARKERS[name])
            if name in registry.OBJECT_MARKERS:
                facts.objects.add(name)
            if name in ('get_object_or_404', 'get', 'filter', 'get_list_or_404'):
                model = _lookup_model(sub, glb)
                if model is not None:
                    owned = _customer_owned(model)
                    if owned is False:
                        facts.objects.add(f'{model.__name__}: not customer-owned')
                    elif not any(kw.arg and re.search(r'organization|org|client|customer|user|owner|created_by|'
                                                      r'requested_by|recipient|token|membership|sender|author|'
                                                      r'uploaded_by|submitted_by|assigned_to|technician|requester',
                                                      kw.arg)
                                 for kw in sub.keywords):
                        facts.unscoped.add(model.__name__)
                for kw in sub.keywords:
                    if kw.arg and re.match(r'^(organization|org|client_org|client|customer|owner_org)(_id)?'
                                           r'(__in|__pk|__id)?$|__organization(_id)?(__in)?$|'
                                           r'^(user|owner|created_by|requested_by|personal_owner|recipient|sender|author|uploaded_by|submitted_by|assigned_to|technician|requester)s?(_id)?$',
                                           kw.arg):
                        facts.org.add('queryset filtered by organization or owner')
                        facts.objects.add(f'{name}({kw.arg}=...)')
            # Raise inside a guard helper is detected at its own level; here
            # follow module-local helpers (and helpers called with request).
            if depth < 2:
                target = None
                if isinstance(sub.func, ast.Name):
                    target = glb.get(sub.func.id)
                elif isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name):
                    base = glb.get(sub.func.value.id)
                    if inspect.ismodule(base) and (base.__name__.split('.')[0] in _project_packages()):
                        target = getattr(base, sub.func.attr, None)
                if inspect.isfunction(target) and target.__module__.split('.')[0] in _project_packages():
                    inner = analyze_function(target, depth + 1, seen)
                    facts.perms.update(inner.perms)
                    facts.org.update(inner.org)
                    facts.objects.update(inner.objects)
                    facts.unscoped.update(inner.unscoped)
                    # A helper that refuses the request counts as a guard when
                    # the view passes it the request or the user.
                    if inner.guards and any(
                            isinstance(a, (ast.Name, ast.Attribute)) and
                            (ast.unparse(a) in ('request', 'request.user', 'user', 'self.request',
                                                'self.request.user'))
                            for a in sub.args):
                        facts.guards.add(f'{target.__module__}.{target.__name__}')
        elif isinstance(sub, ast.Attribute) and sub.attr in registry.ORG_MARKERS:
            facts.org.add(registry.ORG_MARKERS[sub.attr])
            if sub.attr in registry.OBJECT_MARKERS:
                facts.objects.add(sub.attr)
    return facts


def _lookup_model(call, glb):
    """The model of ``get_object_or_404(Model, ...)`` / ``Model.objects.get(...)``, when resolvable."""
    from django.db import models as djm
    target = None
    if _call_name(call.func) in ('get_object_or_404', 'get_list_or_404') and call.args:
        target = call.args[0]
    elif isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Attribute) \
            and call.func.value.attr == 'objects':
        target = call.func.value.value
    if not isinstance(target, ast.Name):
        return None
    obj = glb.get(target.id)
    if inspect.isclass(obj) and issubclass(obj, djm.Model):
        return obj
    return None


@functools.lru_cache(maxsize=None)
def _customer_owned(model, depth=0):
    """True when the model (or a model it points to) belongs to a customer organization."""
    from core.models import Organization
    if model is Organization:
        return True
    for f in model._meta.get_fields():
        rel = getattr(f, 'related_model', None)
        if not getattr(f, 'many_to_one', False) and not getattr(f, 'one_to_one', False):
            continue
        if rel is None or not getattr(f, 'concrete', False):
            continue
        if rel is Organization:
            return True
        if depth == 0 and rel is not model and rel._meta.app_label not in ('auth', 'contenttypes'):
            if _customer_owned(rel, 1):
                return True
    return False


@functools.lru_cache(maxsize=None)
def _project_packages():
    pkgs = set()
    for p in ROOT.iterdir():
        if p.is_dir() and (p / '__init__.py').exists() and p.name not in ('venv',):
            pkgs.add(p.name)
    return frozenset(pkgs)


def _is_project(obj):
    mod = getattr(obj, '__module__', '') or ''
    return mod.split('.')[0] in _project_packages()


# --------------------------------------------------------------------------- per-wrapper semantics

def _perm_values(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if PERM_LITERAL.match(value) else []
    if isinstance(value, dict):
        out = []
        for v in value.values():
            out += _perm_values(v)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        out = []
        for v in value:
            out += _perm_values(v)
        return out
    return []


def _user_test_label(test):
    key = _code_key(test)
    if key and key.endswith('login_required.<locals>.<lambda>'):
        return registry.SESSION, None
    name = getattr(test, '__name__', 'test')
    try:
        src = inspect.getsource(test).strip()
    except (OSError, TypeError):
        src = name
    if 'superuser' in src:
        return registry.SESSION_SUPERUSER, f'user test {name}'
    if 'staff' in src:
        return registry.SESSION_STAFF, f'user test {name}'
    return registry.SESSION, f'user test {name}'


class Endpoint:
    def __init__(self, route, name, callback):
        self.route = route
        self.name = name
        self.callback = callback
        self.kind = 'function'
        self.view = None
        self.methods = set()
        self.auth = set()
        self.perms = set()
        self.perm_notes = set()
        self.boundary = set()
        self.objects = set()
        self.gates = set()
        self.unrecognized = []
        self.unscoped = set()
        self.notes = []

    def apply_wrapper(self, w):
        key = _code_key(w)
        if key is None:
            return
        spec = registry.DECORATORS.get(key)
        if spec is None:
            if '<locals>' in key:
                self.unrecognized.append(key)
            return
        special = spec.get('special')
        cl = _closure(w)
        if special == 'user_passes_test':
            auth, note = _user_test_label(cl.get('test_func'))
            self.auth.add(auth)
            if note:
                self.perm_notes.add(note)
        elif special == 'methods':
            self.methods |= {m.upper() for m in (cl.get('request_method_list') or [])}
        elif special == 'admin_view':
            self.auth.add('session (Django admin: staff + admin permission)')
            self.kind = 'admin'
        elif special == 'method_decorator':
            for dec in (cl.get('decorators') or []):
                try:
                    probe = dec(lambda request, *a, **k: None)
                except Exception:
                    self.unrecognized.append(f'method_decorator({dec!r})')
                    continue
                for pw in unwrap_chain(probe)[:-1]:
                    self.apply_wrapper(pw)
        if spec.get('auth'):
            self.auth.add(spec['auth'])
        if spec.get('perm'):
            self.perm_notes.add(spec['perm'])
        for var in spec.get('perm_vars', ()):
            factory = {}
            # Closure of the wrapper first, then of the enclosing factory.
            values = cl.get(var)
            if values is None:
                for v in cl.values():
                    if inspect.isfunction(v):
                        factory.update(_closure(v))
                values = factory.get(var)
            self.perms.update(_perm_values(values))
        if spec.get('boundary'):
            self.boundary.add(spec['boundary'])
        if spec.get('gate'):
            self.gates.add(spec['gate'])

    def apply_facts(self, facts):
        if facts.guards:
            self.auth.add('session (in-view check)')
            self.perm_notes.update(f'in-view check: {g}' for g in sorted(facts.guards))
        self.perms |= facts.perms
        self.boundary |= facts.org
        self.objects |= facts.objects
        self.unscoped |= facts.unscoped


# --------------------------------------------------------------------------- per-kind analysis

_DRF_HANDLERS = ('get', 'post', 'put', 'patch', 'delete', 'list', 'retrieve', 'create', 'update',
                 'partial_update', 'destroy', 'get_queryset', 'get_object', 'perform_create', 'perform_update',
                 'perform_destroy', 'initial', 'check_permissions', 'get_permissions', 'dispatch',
                 'filter_queryset', 'get_serializer_context')


def _class_methods(cls, names):
    out = []
    for klass in cls.__mro__:
        if not _is_project(klass):
            continue
        for n in names:
            fn = klass.__dict__.get(n)
            if inspect.isfunction(fn):
                out.append(fn)
    return out


def _analyze_drf(ep, cb):
    cls = cb.cls
    ep.kind = 'drf-viewset' if getattr(cb, 'actions', None) else 'drf'
    actions = dict(getattr(cb, 'actions', None) or {})
    # DRF adds 'head' to the shared actions dict on the first request
    # (ViewSetMixin.as_view); drop it so the inventory does not depend on
    # whether a request has been served in this process.
    if 'get' in actions and actions.get('head') == actions['get']:
        actions.pop('head')
    if actions:
        ep.methods |= {m.upper() for m in actions}
    else:
        ep.methods |= {m.upper() for m in getattr(cls, 'http_method_names', [])
                       if m != 'options' and hasattr(cls, m)}
    auth_labels = []
    for ac in getattr(cls, 'authentication_classes', []) or []:
        k = f'{ac.__module__}.{ac.__name__}'
        label = registry.DRF_AUTHENTICATION.get(k)
        if label is None:
            ep.unrecognized.append(f'DRF authentication {k}')
        else:
            auth_labels.append(label)
    requires_auth = False
    public = False
    for pc in getattr(cls, 'permission_classes', []) or []:
        k = f'{getattr(pc, "__module__", "?")}.{getattr(pc, "__name__", repr(pc))}'
        spec = registry.DRF_PERMISSIONS.get(k)
        if spec is None:
            ep.unrecognized.append(f'DRF permission {k}')
            continue
        needs, label = spec
        if needs:
            requires_auth = True
            ep.perm_notes.add(f'DRF {label}')
        else:
            public = True
    if requires_auth:
        ep.auth.update(f'{a}' for a in auth_labels)
    elif public:
        ep.notes.append('DRF AllowAny')
    if 'get_permissions' in _names_in_project(cls):
        ep.notes.append('DRF get_permissions overridden')
    handlers = []
    for n in set(actions.values()) | set(_DRF_HANDLERS) | {m.lower() for m in ep.methods}:
        handlers += _class_methods(cls, [n])
    # @api_view: the handler wraps the original function.
    for m in ('get', 'post', 'put', 'patch', 'delete'):
        h = cls.__dict__.get(m)
        if inspect.isfunction(h) and 'func' in _closure(h):
            func = _closure(h)['func']
            ep.view = f'{func.__module__}.{func.__qualname__}'
            for w in unwrap_chain(func)[:-1]:
                ep.apply_wrapper(w)
            handlers.append(unwrap_chain(func)[-1])
            break
    for h in handlers:
        ep.apply_facts(analyze_function(h))
    if ep.view is None:
        ep.view = f'{cls.__module__}.{cls.__qualname__}'


def _names_in_project(cls):
    out = set()
    for klass in cls.__mro__:
        if _is_project(klass):
            out |= set(klass.__dict__)
    return out


def _analyze_cbv(ep, cb):
    cls = cb.view_class
    ep.kind = 'class'
    ep.view = f'{cls.__module__}.{cls.__qualname__}'
    ep.methods |= {m.upper() for m in cls.http_method_names if m != 'options' and hasattr(cls, m)}
    mro_names = {f'{k.__module__}.{k.__name__}' for k in cls.__mro__}
    if 'django.contrib.auth.mixins.LoginRequiredMixin' in mro_names:
        ep.auth.add(registry.SESSION)
    if 'django.contrib.auth.mixins.UserPassesTestMixin' in mro_names:
        ep.auth.add(registry.SESSION)
        ep.perm_notes.add('UserPassesTestMixin')
    if 'django.contrib.auth.mixins.PermissionRequiredMixin' in mro_names:
        ep.auth.add(registry.SESSION)
        ep.perms.update(_perm_values(getattr(cls, 'permission_required', None)))
    if cls.__module__ == 'graphene_django.views':
        ep.kind = 'graphql'
    spec = registry.VIEW_CLASSES.get(ep.view)
    if spec:
        ep.auth.add(spec['auth'])
    for klass in cls.__mro__:
        d = klass.__dict__.get('dispatch')
        if d is not None and inspect.isfunction(d):
            for w in unwrap_chain(d)[:-1]:
                ep.apply_wrapper(w)
    for fn in _class_methods(cls, ['dispatch', 'get', 'post', 'put', 'patch', 'delete', 'get_queryset',
                                   'get_object', 'get_context_data', 'form_valid', 'test_func',
                                   'get_redirect_url', 'done']):
        ep.apply_facts(analyze_function(fn))


def _analyze(ep):
    cb = ep.callback
    chain = unwrap_chain(cb)
    inner = chain[-1]
    for w in chain[:-1]:
        ep.apply_wrapper(w)
    if hasattr(inner, 'cls'):
        _analyze_drf(ep, inner)
    elif hasattr(inner, 'view_class'):
        _analyze_cbv(ep, inner)
    else:
        ep.view = f'{getattr(inner, "__module__", "?")}.{getattr(inner, "__qualname__", repr(inner))}'
        if ep.kind == 'admin' or ep.view.startswith('django.contrib.admin'):
            ep.kind = 'admin'
        ep.apply_facts(analyze_function(inner))
    # Section gate by URL prefix (accounts.middleware.SectionPermissionMiddleware).
    from accounts.middleware import SectionPermissionMiddleware as S
    path = '/' + ep.route
    if not any(path.startswith(p) for p in S.EXEMPT_PREFIXES):
        for prefix, flag in S.SECTIONS:
            if path.startswith(prefix):
                ep.perms.add(flag)
                ep.boundary.add(f'section permission {flag} at the selected customer (middleware)')
    if path.startswith(S.STAFF_ONLY_PREFIXES) and not path.startswith(S.STAFF_ONLY_EXEMPT):
        ep.perm_notes.add('MSP staff only (section middleware)')
    for prefix, read_flag, write_flag in S.STAFF_FLAG_SECTIONS:
        if path.startswith(prefix):
            ep.perms.update((read_flag, write_flag))
            ep.perm_notes.add(f'{read_flag} / {write_flag} for every customer (section middleware)')


# --------------------------------------------------------------------------- URL walk

def _route_text(pattern):
    text = str(pattern)
    return text[1:] if text.startswith('^') else text


def iter_patterns(resolver=None, prefix='', ns=()):
    from django.urls import URLPattern, URLResolver, get_resolver
    resolver = resolver or get_resolver()
    for p in resolver.url_patterns:
        if isinstance(p, URLResolver):
            sub_ns = ns + ((p.namespace,) if p.namespace else ())
            yield from iter_patterns(p, prefix + _route_text(p.pattern), sub_ns)
        elif isinstance(p, URLPattern):
            name = ':'.join(ns + (p.name,)) if p.name else None
            yield prefix + _route_text(p.pattern), name, p.callback


def _two_factor(ep):
    from accounts.middleware import Enforce2FAMiddleware as E
    session = any(a.startswith('session') for a in ep.auth)
    if not session:
        return 'n/a'
    path = '/' + ep.route
    if any(path.startswith(p) for p in E.ALLOWED_PATHS):
        return 'exempt path (sign-in flow)'
    return 'enforced by Enforce2FAMiddleware per security policy'


def _object_kwargs(route):
    names = re.findall(r'<(?:[^:>]+:)?([^>]+)>', route) + re.findall(r'\(\?P<([^>]+)>', route)
    return [n for n in names if OBJECT_KWARG.search(n) and n not in ('org_id', 'organization_id')
            or n.endswith('_id') and n not in ('org_id', 'organization_id')]


def load_object_review():
    """{(route, view): entry} from docs/security/authz-object-review.json."""
    if not OBJECT_REVIEW_PATH.exists():
        return {}
    data = json.loads(OBJECT_REVIEW_PATH.read_text())
    return {(e['route'], e['view']): e for e in data.get('entries', [])}


def load_allowlist():
    data = json.loads(ALLOWLIST_PATH.read_text()) if ALLOWLIST_PATH.exists() else {'entries': []}
    return data


def _allow_match(entry, ep):
    m = entry.get('match', {})
    if 'view' in m and m['view'] != ep.view:
        return False
    if 'name' in m and m['name'] != ep.name:
        return False
    if 'route' in m and m['route'] != ep.route:
        return False
    if 'route_prefix' in m and not ep.route.startswith(m['route_prefix']):
        return False
    if 'view_prefix' in m and not (ep.view or '').startswith(m['view_prefix']):
        return False
    return bool(m)


def build_endpoints():
    allow = load_allowlist()['entries']
    out = []
    for route, name, cb in iter_patterns():
        ep = Endpoint(route, name, cb)
        _analyze(ep)
        # A plain RedirectView sends a fixed URL and serves no data.
        if (ep.kind == 'class' and ep.view == 'django.views.generic.base.RedirectView'):
            ep.notes.append('fixed redirect (RedirectView)')
        matches = [i for i, e in enumerate(allow) if _allow_match(e, ep)]
        ep.allow_index = matches[0] if matches else None
        out.append(ep)
    return out


def classify(ep, allow):
    if ep.allow_index is not None:
        return 'public', allow[ep.allow_index]
    if ep.unrecognized:
        return 'UNKNOWN', None
    if ep.auth:
        return 'protected', None
    if 'fixed redirect (RedirectView)' in ep.notes:
        return 'public', {'reason': 'Fixed redirect to another URL; serves no data.', 'owner': 'platform',
                          'mechanism': 'none'}
    return 'UNKNOWN', None


def endpoint_record(ep, allow, reviews=None):
    cls, entry = classify(ep, allow)
    obj_kwargs = _object_kwargs(ep.route)
    if ep.kind == 'admin':
        object_check = ['Django admin model permissions (platform-wide by design)']
    elif obj_kwargs and 'fixed redirect (RedirectView)' in ep.notes:
        # 117.49: e.g. the admin's "<object_id>/" -> "<object_id>/change/"
        # redirect: it reads no record, the target URL applies its own checks.
        object_check = ['n/a (fixed redirect, reads no record; the target applies its own checks)']
    elif obj_kwargs:
        object_check = sorted(ep.objects) or ['not detected']
    else:
        object_check = ['n/a (no record id in URL)']
    rec = {
        'route': '/' + ep.route,
        'name': ep.name,
        'view': ep.view,
        'kind': ep.kind,
        'methods': sorted(ep.methods) or ['ANY'],
        'authentication': sorted(ep.auth) or (['public: ' + entry.get('mechanism', 'none')] if entry else []),
        'two_factor': _two_factor(ep),
        'permissions': sorted(ep.perms),
        'permission_notes': sorted(ep.perm_notes),
        'organization_boundary': sorted(ep.boundary) or ['not detected'],
        'object_check': object_check,
        'gates': sorted(ep.gates),
        'classification': cls,
    }
    if entry:
        rec['public_reason'] = entry.get('reason')
        rec['public_owner'] = entry.get('owner')
    if object_check == ['not detected']:
        # 117.49: a record check the detector does not recognise, reviewed by a
        # person (docs/security/authz-object-review.json): the check, who, when.
        reviewed = (reviews or {}).get(('/' + ep.route, ep.view))
        if reviewed:
            rec['object_check'] = ['reviewed: ' + reviewed['check']]
        elif ep.unscoped:
            rec['review'] = ('customer-owned record looked up without a customer filter: '
                             + ', '.join(sorted(ep.unscoped)))
    if ep.unrecognized:
        rec['unrecognized'] = sorted(set(ep.unrecognized))
    if ep.notes:
        rec['notes'] = sorted(set(ep.notes))
    return rec


def build_inventory():
    allow = load_allowlist()['entries']
    endpoints = build_endpoints()
    reviews = load_object_review()
    records = [endpoint_record(ep, allow, reviews) for ep in endpoints]
    records.sort(key=lambda r: (r['route'], r['name'] or '', r['view'] or ''))
    from .background import background_section, graphql_section
    used = sorted({ep.allow_index for ep in endpoints if ep.allow_index is not None})
    summary = {
        'endpoints': len(records),
        'protected': sum(r['classification'] == 'protected' for r in records),
        'public': sum(r['classification'] == 'public' for r in records),
        'unknown': sum(r['classification'] == 'UNKNOWN' for r in records),
        'object_check_not_detected': sum(r['object_check'] == ['not detected'] for r in records),
        'review_unscoped_lookup': sum('review' in r for r in records),
        'object_check_reviewed': sum(r['object_check'][0].startswith('reviewed: ') for r in records),
        'organization_boundary_not_detected': sum(
            r['organization_boundary'] == ['not detected'] and r['classification'] == 'protected'
            for r in records),
    }
    return {
        'schema': 1,
        'generator': 'scripts/security/authz_inventory.py',
        'legend': {
            'authentication': 'what a request must present before the view runs; "public: ..." = reviewed '
                              'public endpoint (docs/security/authz-public-allowlist.json)',
            'two_factor': 'session endpoints: second factor enforced by Enforce2FAMiddleware per policy',
            'permissions': 'permission names checked by decorators, the section middleware or the view body',
            'organization_boundary': 'how the code limits the request to customers (evidence found in code)',
            'object_check': 'record-level check found for URLs that carry a record id; "not detected" = review',
            'classification': 'protected / public (reviewed) / UNKNOWN (fails CI)',
        },
        'summary': summary,
        'unused_allowlist_entries': [i for i in range(len(allow)) if i not in used],
        'endpoints': records,
        'graphql': graphql_section(),
        'background_tasks': background_section()['tasks'],
        'ai_workflows': background_section()['ai'],
    }


def render(inventory):
    """JSON with one list element per line, so a diff shows one endpoint per changed line."""
    out = ['{']
    keys = list(inventory)
    for i, key in enumerate(keys):
        value = inventory[key]
        sep = ',' if i < len(keys) - 1 else ''
        if isinstance(value, list) and value and isinstance(value[0], dict):
            out.append(f' {json.dumps(key)}: [')
            for j, row in enumerate(value):
                out.append('  ' + json.dumps(row, default=str) + (',' if j < len(value) - 1 else ''))
            out.append(' ]' + sep)
        else:
            out.append(f' {json.dumps(key)}: {json.dumps(value, default=str)}{sep}')
    out.append('}')
    return '\n'.join(out) + '\n'
