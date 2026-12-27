"""
Inventory sections without a URL: GraphQL fields, background tasks and AI
workflows (117.5). Derived from code: the GraphQL schema module, the scheduler's
task table, the systemd units, and every module that calls an AI provider.
"""
from __future__ import annotations

import ast
import functools
import re
from pathlib import Path

from . import registry

ROOT = Path(__file__).resolve().parents[2]

SCOPE_NAMES = set(registry.ORG_MARKERS) | set(registry.PERM_HELPERS) | {
    'redact', 'minimize', 'scrub', 'tenant_rules', 'customer_ai_allowed', 'ai_allowed_for', 'psa_ai_enabled',
    'ai_features_enabled', 'guardrails', 'check_guardrails', 'is_psa_ai_enabled_for', 'redact_secrets'}
USER_OUTPUT = {'send_mail', 'send_mass_mail', 'EmailMessage', 'EmailMultiAlternatives', 'notify', 'send_notification',
               'deliver', 'send_email', 'create_notification', 'Notification'}
AI_IMPORTS = ('docs.services.llm_providers', 'psa_ai.services.gateway', 'anthropic', 'openai')


def _names(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            out.add(node.id)
        elif isinstance(node, ast.Attribute):
            out.add(node.attr)
        elif isinstance(node, (ast.ImportFrom, ast.Import)):
            for a in node.names:
                out.add(a.asname or a.name.split('.')[-1])
    return out


@functools.lru_cache(maxsize=None)
def _parse(path):
    try:
        return ast.parse(Path(path).read_text())
    except (OSError, SyntaxError, ValueError):
        return None


def _rel(path):
    return str(Path(path).resolve().relative_to(ROOT))


def _scope_facts(path):
    tree = _parse(path)
    if tree is None:
        return {'scoping_helpers': [], 'user_facing_output': False}
    names = _names(tree)
    return {
        'scoping_helpers': sorted(names & SCOPE_NAMES),
        'user_facing_output': bool(names & USER_OUTPUT),
    }


# --------------------------------------------------------------------------- GraphQL

def graphql_section():
    path = ROOT / 'api' / 'graphql' / 'schema.py'
    tree = _parse(path)
    out = []
    if tree is None:
        return out
    helpers = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    def reached(fn, depth=0, seen=None):
        seen = seen or set()
        names = set()
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Call):
                n = sub.func.id if isinstance(sub.func, ast.Name) else getattr(sub.func, 'attr', None)
                if n:
                    names.add(n)
                    if n in helpers and n not in seen and depth < 4:
                        seen.add(n)
                        names |= reached(helpers[n], depth + 1, seen)
        return names

    for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
        for fn in [n for n in cls.body if isinstance(n, ast.FunctionDef)]:
            if not (fn.name.startswith('resolve_') or fn.name == 'mutate'):
                continue
            decorators = [ast.unparse(d) for d in fn.decorator_list]
            names = reached(fn)
            scoping = sorted(n for n in names if n.startswith(('_scoped', '_visible', '_perm_org_ids', '_org_ids',
                                                               '_require_org_perm', '_require_record_perm',
                                                               'can_act_on_record', 'has_perm_for_org',
                                                               'user_has_org_perm', 'orgs_with_perm',
                                                               'visible_documents', 'body_source_for')))
            field = fn.name[len('resolve_'):] if fn.name.startswith('resolve_') else cls.name
            out.append({
                'type': cls.name,
                'field': field,
                'kind': 'mutation' if fn.name == 'mutate' else 'query',
                'authentication': 'session or JWT (graphql_jwt login_required)' if 'login_required' in decorators
                else 'none (field of an object already scoped by its parent resolver)'
                if cls.name not in ('Query', 'Mutation') and fn.name.startswith('resolve_') else 'none',
                'scoping': scoping or ['not detected'],
            })
    return out


# --------------------------------------------------------------------------- background tasks

def _command_paths():
    from django.core.management import get_commands
    import importlib.util
    out = {}
    for name, app in get_commands().items():
        if app.startswith('django') or app in ('rest_framework', 'axes', 'two_factor', 'django_otp',
                                               'graphene_django', 'otp_static', 'otp_totp'):
            continue
        spec = importlib.util.find_spec(f'{app}.management.commands.{name}')
        if spec and spec.origin and str(ROOT) in spec.origin:
            out[name] = spec.origin
    return out


def background_section():
    from core.management.commands.run_scheduler import COMMAND_TASKS, Command
    paths = _command_paths()
    tasks = {}
    for task_type, (command, args) in sorted(COMMAND_TASKS.items()):
        tasks.setdefault(command, {'entry': f'scheduler task {task_type}'})
    sched = paths.get('run_scheduler')
    tree = _parse(sched) if sched else None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, 'id', getattr(node.func, 'attr', '')) == \
                    'call_command' and node.args and isinstance(node.args[0], ast.Constant):
                tasks.setdefault(node.args[0].value, {'entry': 'scheduler built-in task'})
    for unit in sorted((ROOT / 'deploy').glob('*.service')) + sorted((ROOT / 'systemd').glob('*.service')):
        for m in re.finditer(r'manage\.py\s+([a-z0-9_]+)', unit.read_text()):
            tasks.setdefault(m.group(1), {'entry': f'systemd unit {unit.name}'})
    out = []
    for command, info in sorted(tasks.items()):
        path = paths.get(command)
        rec = {'command': command, 'entry': info['entry'],
               'source': _rel(path) if path else 'not found',
               'acts_as': 'system (no signed-in user)'}
        if path:
            rec.update(_scope_facts(path))
            if rec['user_facing_output'] and not rec['scoping_helpers']:
                rec['review'] = 'sends user-facing output; no scoping helper referenced in the command module'
        out.append(rec)
    del Command
    return {'tasks': out, 'ai': ai_section()}


# --------------------------------------------------------------------------- AI workflows

def ai_section():
    out = []
    skip = {'venv', 'node_modules', '.git', 'static', 'mobile', 'mobile-app'}
    for path in sorted(ROOT.rglob('*.py')):
        rel = path.relative_to(ROOT)
        if rel.parts[0] in skip or 'tests' in rel.parts or rel.name.startswith('test') or \
                'migrations' in rel.parts or rel.parts[0] in ('scripts', 'docs', 'sdk', 'config'):
            continue
        tree = _parse(path)
        if tree is None:
            continue
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
            elif isinstance(node, ast.Import):
                imports.update(a.name for a in node.names)
        hits = sorted(i for i in imports if i.startswith(AI_IMPORTS))
        if not hits:
            continue
        facts = _scope_facts(path)
        out.append({'module': str(rel), 'calls_provider_via': hits, **facts})
    return out
