#!/usr/bin/env python3
"""Code metrics baseline: size, complexity, import cycles and duplication (roadmap 153.1, 153.2).

    python3 scripts/quality/code_metrics.py [--root .] [--json docs/optimization/baseline-metrics.json]
        [--markdown docs/optimization/baseline-metrics.md] [--no-commit] [--quiet]

Standard library only. Reads the files git tracks (`git ls-files`), never the working tree's untracked files, and
writes a deterministic JSON report (sorted, no timestamps; the commit SHA is recorded unless --no-commit) plus an
optional Markdown summary. The runtime is printed, not stored, so two runs on one tree give identical files.

Rules (the numbers are only comparable when these stay the same; RULES_VERSION changes when they do):

Categories (first matching rule wins, see categorize()):
  vendored    static/vendor/**, any */vendor/** path, *.min.js, *.min.css
  generated   docs/dev-status.json|svg, requirements*-lock.txt, scripts/ci/*-requirements.txt, *.mo,
              docs/security/authz-inventory.json, package-lock.json
  migration   */migrations/*.py
  test        tests.py, tests_*.py, test_*.py, *_tests.py, anything under a tests/ or tests_js/ directory,
              core/tests/_*.py helpers
  seed_data   */fixtures/**, data/**, core/demo_samples/**, management commands named seed_*.py (data written as
              code, e.g. the 14,000-line vendor catalogue), docs/**/test-vectors/**, docs/**/examples/**, *.csv
  docs        *.md, *.rst, and other non-code files under docs/ and user-guide/ (docs/ is also the documents
              app: its .py, .html, .js and .css files fall through to the code categories)
  tooling     scripts/** (development, CI and benchmark tooling; not shipped application code)
  python      every other *.py (production Python)
  template    *.html
  js          *.js, *.mjs, *.ts
  css         *.css
  static_asset images, fonts, source maps (counted in files and bytes; no lines)
  other       everything else (workflows, shell, systemd units, configuration)

Lines: physical lines; blank = whitespace only; comment = a line holding only a comment (Python: tokenize COMMENT
tokens on lines with no code; shell/yaml/toml: '#'; JS/CSS: '//', '/*', '*', '*/' line starts; HTML: '<!--', '{#'
line starts, and lines inside a multi-line HTML or block comment). Docstrings are code, not comments.

Python (production Python unless stated): statements = ast.stmt nodes excluding docstring expressions (a def or
class counts as one statement, like coverage.py). Functions include methods and nested functions; a function's
lines run from its `def` line to its last line (decorators excluded).

Cyclomatic complexity (McCabe, per function, nested functions and classes measured separately): 1, plus one for each
if / elif, conditional expression, for / async for, while, except handler, match case, comprehension `for` and
each comprehension `if`, assert, and (number of operands - 1) of each `and` / `or` chain. `with`, `try`, `else` and
`finally` add nothing. This is the rule of the mccabe/radon tools apart from asserts.

Import graph: nodes are production Python modules (dotted path from the repository root; a package's __init__.py is
the package). Edges: module-level `import` / `from ... import` (relative imports resolved) to another production
module; `from pkg import name` points at pkg.name when that is a module, else at pkg. Imports inside functions or
under `if TYPE_CHECKING:` are deferred, so they are excluded from the import-time graph (counted separately as
`deferred_edges`). Cycles = strongly connected components with more than one module (Tarjan); self-edges are ignored.
The app-level graph (first path component) is reported the same way.

Exact duplication: over production Python, templates, JS and CSS (not tests, migrations, tooling, vendored or
generated files). Each line is normalised (stripped, inner whitespace collapsed); blank lines, Python comment-only
lines and trivial lines (fewer than 4 letters or digits, or a closing template tag such as {% endif %} / </div>)
are dropped. Every window of WINDOW (6) consecutive normalised lines of a file is hashed (BLAKE2b); a window that
occurs at least twice anywhere marks all its lines, in every occurrence, as duplicated. Duplication % =
duplicated significant lines / significant lines, per language and combined. Groups are maximal runs of windows
that repeat together, reported with file:first-last physical line.

Structural duplication: production Python functions of at least MIN_STRUCT_STMTS (5) statements whose AST is
identical after abstraction: variable names, argument names and constant values replaced by placeholders, the
function's own name and docstring removed; attribute names, operators and control flow kept. Groups of two or more.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import subprocess
import sys
import time
import tokenize
from collections import defaultdict
from pathlib import Path

RULES_VERSION = 1
WINDOW = 6
MIN_STRUCT_STMTS = 5
TOP = 25
DUP_LANGS = ('python', 'template', 'js', 'css')
COMPLEXITY_THRESHOLDS = (10, 20)
FUNCTION_LINE_THRESHOLDS = (75, 150)
MODULE_LINE_THRESHOLDS = (1000, 2000)

BINARY_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.ico', '.webp', '.bmp', '.woff', '.woff2', '.ttf', '.eot', '.otf',
              '.map', '.pdf', '.zip', '.gz', '.mo', '.sqlite3', '.jar', '.keystore', '.mp4', '.webm', '.svgz'}
ASSET_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.ico', '.webp', '.bmp', '.svg', '.woff', '.woff2', '.ttf', '.eot',
             '.otf', '.map', '.mp4', '.webm'}
CODE_EXT = {'.py', '.html', '.js', '.mjs', '.ts', '.css'}
GENERATED = {'docs/dev-status.json', 'docs/dev-status.svg', 'docs/security/authz-inventory.json'}
TEST_FILE = re.compile(r'(^|/)(tests?|tests_[^/]*|test_[^/]*|[^/]*_tests)\.py$')
TRIVIAL_TAG = re.compile(r'^(\{%-?\s*(end\w*|else|empty|endblock)\b[^%]*%\}|</[a-zA-Z0-9]+>|\{\{\s*block\.super\s*\}\})$')


# ---------------------------------------------------------------------------
# files and categories
# ---------------------------------------------------------------------------

def categorize(path: str) -> str:
    p = path
    name = p.rsplit('/', 1)[-1]
    ext = ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''
    parts = p.split('/')
    if p.startswith('static/vendor/') or 'vendor' in parts[:-1] or name.endswith(('.min.js', '.min.css')):
        return 'vendored'
    if (p in GENERATED or re.match(r'requirements[^/]*-lock\.txt$', p) or name == 'package-lock.json'
            or re.match(r'scripts/ci/[^/]*requirements\.txt$', p) or ext == '.mo'):
        return 'generated'
    if ext == '.py' and len(parts) > 1 and parts[-2] == 'migrations':
        return 'migration'
    if ('tests' in parts[:-1] or 'tests_js' in parts[:-1] or (ext == '.py' and TEST_FILE.search(p))):
        return 'test'
    if ('fixtures' in parts[:-1] or parts[0] == 'data' or p.startswith('core/demo_samples/')
            or (len(parts) > 2 and parts[-2] == 'commands' and name.startswith('seed_'))
            or (parts[0] == 'docs' and ('test-vectors' in parts or 'examples' in parts)) or ext == '.csv'):
        return 'seed_data'
    if ext in ASSET_EXT:
        return 'static_asset'
    if ext in ('.md', '.rst') or (parts[0] in ('docs', 'user-guide') and ext not in CODE_EXT):
        return 'docs'  # docs/ is also a Django app: its code and templates count as code
    if parts[0] == 'scripts':
        return 'tooling'
    if ext == '.py':
        return 'python'
    if ext == '.html':
        return 'template'
    if ext in ('.js', '.mjs', '.ts'):
        return 'js'
    if ext == '.css':
        return 'css'
    return 'other'


def lang_of(path: str) -> str:
    ext = path.rsplit('.', 1)[-1].lower() if '.' in path.rsplit('/', 1)[-1] else ''
    return {'py': 'python', 'html': 'template', 'js': 'js', 'mjs': 'js', 'ts': 'js', 'css': 'css'}.get(ext, 'text')


def git_files(root: Path):
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=root, check=True, capture_output=True).stdout
    return sorted(f for f in out.decode('utf-8', 'surrogateescape').split('\0') if f)


def git_commit(root: Path):
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, check=True, capture_output=True,
                              text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


# ---------------------------------------------------------------------------
# lines
# ---------------------------------------------------------------------------

def python_comment_lines(text: str):
    """Line numbers (1-based) holding only a comment."""
    code, comments = set(), set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                comments.add(tok.start[0])
            elif tok.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
                                  tokenize.ENDMARKER, tokenize.ENCODING):
                for ln in range(tok.start[0], tok.end[0] + 1):
                    code.add(ln)
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return {i for i, ln in enumerate(text.splitlines(), 1) if ln.strip().startswith('#')}
    return comments - code


def other_comment_lines(lines, lang: str, path: str):
    out = set()
    in_block = None
    for i, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s:
            continue
        if in_block:
            out.add(i)
            if in_block in s:
                in_block = None
            continue
        if lang in ('js', 'css'):
            if s.startswith('//') or s.startswith('*'):
                out.add(i)
            elif s.startswith('/*'):
                out.add(i)
                if '*/' not in s:
                    in_block = '*/'
        elif lang == 'template':
            if s.startswith('<!--'):
                out.add(i)
                if '-->' not in s:
                    in_block = '-->'
            elif s.startswith('{#'):
                out.add(i)
            elif s.startswith('{% comment'):
                out.add(i)
                if '{% endcomment' not in s:
                    in_block = '{% endcomment'
        elif path.endswith(('.sh', '.yml', '.yaml', '.toml', '.cfg', '.ini', '.conf', '.service', '.timer',
                            '.txt', '.in')) or '.' not in path.rsplit('/', 1)[-1]:
            if s.startswith('#'):
                out.add(i)
    return out


# ---------------------------------------------------------------------------
# Python analysis
# ---------------------------------------------------------------------------

def _docstring_expr(node):
    return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str))


class _Complexity(ast.NodeVisitor):
    """Complexity of one function body, not descending into nested defs/classes."""

    def __init__(self):
        self.score = 1

    def generic_visit(self, node):
        super().generic_visit(node)

    def visit_FunctionDef(self, node):  # nested: measured on its own
        return

    visit_AsyncFunctionDef = visit_FunctionDef
    visit_ClassDef = visit_FunctionDef

    def _inc(self, node, n=1):
        self.score += n
        self.generic_visit(node)

    def visit_If(self, node):
        self._inc(node)

    visit_IfExp = visit_If
    visit_For = visit_If
    visit_AsyncFor = visit_If
    visit_While = visit_If
    visit_ExceptHandler = visit_If
    visit_Assert = visit_If

    def visit_match_case(self, node):
        self._inc(node)

    def visit_BoolOp(self, node):
        self._inc(node, len(node.values) - 1)

    def visit_comprehension(self, node):
        self._inc(node, 1 + len(node.ifs))


def complexity(func) -> int:
    v = _Complexity()
    for stmt in func.body:
        v.visit(stmt)
    for d in func.decorator_list:
        v.visit(d)
    for d in func.args.defaults + [d for d in func.args.kw_defaults if d is not None]:
        v.visit(d)
    return v.score


def iter_functions(tree):
    """(qualified name, node) for every function, methods and nested functions included."""
    stack = [('', tree)]
    while stack:
        prefix, node = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = f'{prefix}{child.name}'
                yield q, child
                stack.append((q + '.', child))
            elif isinstance(child, ast.ClassDef):
                stack.append((f'{prefix}{child.name}.', child))
            else:
                stack.append((prefix, child))


def _signature(node, out):
    """Append the abstracted shape of `node` to `out`: node types, attribute and keyword names, operators and
    the types of constants; variable names, argument names and constant values left out."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            out.append(f'[{len(n)}')
            stack.extend(reversed(n))
            continue
        if not isinstance(n, ast.AST):
            continue
        t = type(n).__name__
        if isinstance(n, ast.Constant):
            out.append(f'C:{type(n.value).__name__}')
            continue
        if isinstance(n, ast.Name):
            out.append('N')
            continue
        if isinstance(n, ast.Attribute):
            out.append(f'A:{n.attr}')
        elif isinstance(n, ast.keyword):
            out.append(f'K:{n.arg}')
        elif isinstance(n, ast.alias):
            out.append(f'I:{n.name}')
        else:
            out.append(t)
        kids = []
        for f in n._fields:
            if f in ('id', 'arg', 'name', 'attr', 'asname', 'type_comment', 'ctx', 'kind'):
                continue
            v = getattr(n, f, None)
            if isinstance(v, (ast.AST, list)):
                kids.append(v)
        stack.extend(reversed(kids))


def structure_key(func):
    """Digest of the function's abstracted AST (None for functions below MIN_STRUCT_STMTS statements)."""
    body = func.body[1:] if func.body and _docstring_expr(func.body[0]) else func.body
    if sum(1 for b in body for n in ast.walk(b) if isinstance(n, ast.stmt)) < MIN_STRUCT_STMTS:
        return None
    out = []
    _signature([func.args, func.returns, func.decorator_list, body], out)
    return hashlib.blake2b('\x1f'.join(out).encode(), digest_size=16).hexdigest()


def module_name(path: str):
    p = path[:-3]
    if p.endswith('/__init__'):
        p = p[:-9]
    return p.replace('/', '.')


def _module_imports(tree, mod: str, is_pkg: bool):
    """[(target dotted name, candidate submodule name or None, deferred)]."""
    out = []

    def walk(node, deferred):
        for child in ast.iter_child_nodes(node):
            d = deferred
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                d = True
            if isinstance(child, ast.If):
                t = child.test
                name = t.id if isinstance(t, ast.Name) else (t.attr if isinstance(t, ast.Attribute) else '')
                if name == 'TYPE_CHECKING':
                    for b in child.body:
                        walk_stmt(b, True)
                    for b in child.orelse:
                        walk_stmt(b, d)
                    continue
            walk_stmt(child, d)

    def walk_stmt(child, d):
        if isinstance(child, ast.Import):
            for a in child.names:
                out.append((a.name, None, d))
        elif isinstance(child, ast.ImportFrom):
            if child.level:
                base = mod.split('.') if is_pkg else mod.split('.')[:-1]
                up = child.level - 1
                base = base[:len(base) - up] if up else base
                target = '.'.join(base + ([child.module] if child.module else []))
            else:
                target = child.module or ''
            for a in child.names:
                out.append((target, f'{target}.{a.name}' if a.name != '*' else None, d))
        else:
            walk(child, d)

    walk(tree, False)
    return out


def tarjan(graph):
    """Strongly connected components (iterative Tarjan), each sorted, list sorted."""
    index, low, on, stack, comps = {}, {}, set(), [], []
    counter = [0]
    for start in sorted(graph):
        if start in index:
            continue
        work = [(start, iter(sorted(graph.get(start, ()))))]
        index[start] = low[start] = counter[0]
        counter[0] += 1
        stack.append(start)
        on.add(start)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(graph.get(w, ())))))
                    advanced = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                comps.append(sorted(comp))
    return sorted(comps)


def cycles_of(graph):
    """Import cycles: strongly connected components of more than one node."""
    return [c for c in tarjan(graph) if len(c) > 1]


# ---------------------------------------------------------------------------
# duplication
# ---------------------------------------------------------------------------

def significant_lines(text: str, lang: str, comment=None):
    """[(physical line number, normalised text)] of the lines the duplication scan compares."""
    out = []
    if comment is None:
        comment = python_comment_lines(text) if lang == 'python' else set()
    for i, raw in enumerate(text.splitlines(), 1):
        s = ' '.join(raw.split())
        if not s or i in comment:
            continue
        if sum(ch.isalnum() for ch in s) < 4 or TRIVIAL_TAG.match(s):
            continue
        out.append((i, s))
    return out


def find_duplicates(files, window=WINDOW):
    """files: {path: (lang, [(line, text)])}. Returns (per-path set of duplicated line numbers, groups)."""
    occ = defaultdict(list)       # digest -> [(path, idx)]
    keys = {}                     # (path, idx) -> digest
    for path in sorted(files):
        _lang, lines = files[path]
        texts = [t for _, t in lines]
        for i in range(len(texts) - window + 1):
            d = hashlib.blake2b('\n'.join(texts[i:i + window]).encode(), digest_size=12).digest()
            occ[d].append((path, i))
            keys[(path, i)] = d
    dup_lines = defaultdict(set)
    dup_digests = {d: o for d, o in occ.items() if len(o) > 1}
    for d, o in dup_digests.items():
        for path, i in o:
            lines = files[path][1]
            for j in range(i, i + window):
                dup_lines[path].add(lines[j][0])

    def shifted(o, k):
        return sorted((p, i + k) for p, i in o)

    def successor(d):
        o = dup_digests[d]
        nxt = {keys.get((p, i + 1)) for p, i in o}
        if len(nxt) != 1:
            return None
        n = nxt.pop()
        if n is None or n not in dup_digests or n == d:
            return None
        return n if sorted(dup_digests[n]) == shifted(o, 1) else None

    succ = {d: successor(d) for d in dup_digests}
    has_pred = {s for s in succ.values() if s}
    groups = []
    for d in dup_digests:
        if d in has_pred:
            continue
        length, cur, seen = 1, d, {d}
        while succ.get(cur) and succ[cur] not in seen:
            cur = succ[cur]
            seen.add(cur)
            length += 1
        o = sorted(dup_digests[d])
        members = []
        for path, i in o:
            lines = files[path][1]
            members.append({'file': path, 'start': lines[i][0], 'end': lines[i + window - 1 + length - 1][0]})
        n_lines = window + length - 1
        groups.append({'lang': files[o[0][0]][0], 'lines': n_lines, 'occurrences': len(o),
                       'score': n_lines * (len(o) - 1), 'members': members})
    groups.sort(key=lambda g: (-g['score'], -g['lines'], g['members'][0]['file'], g['members'][0]['start']))
    return dup_lines, groups


# ---------------------------------------------------------------------------
# main analysis
# ---------------------------------------------------------------------------

def file_facts(root: Path, path: str):
    """Everything the report needs from one file (picklable, so files are analysed in parallel)."""
    try:
        data = (root / path).read_bytes()
    except OSError:
        return None  # deleted in the working tree but still in the index
    cat = categorize(path)
    f = {'path': path, 'cat': cat, 'bytes': len(data), 'text': False}
    ext = ('.' + path.rsplit('.', 1)[-1].lower()) if '.' in path.rsplit('/', 1)[-1] else ''
    if ext in BINARY_EXT or (ext in ASSET_EXT and ext != '.svg') or b'\0' in data[:4096]:
        return f
    text = data.decode('utf-8', 'replace')
    lines = text.splitlines()
    lang = lang_of(path)
    comments = python_comment_lines(text) if lang == 'python' else other_comment_lines(lines, lang, path)
    f.update(text=True, lang=lang, lines=len(lines), blank=sum(1 for ln in lines if not ln.strip()),
             comment=len(comments))
    if lang == 'python':
        try:
            tree = ast.parse(text, filename=path)
        except (SyntaxError, ValueError):
            f['parse_error'] = True
            tree = None
        if tree is not None:
            stmts = classes = 0
            for n in ast.walk(tree):
                if isinstance(n, ast.stmt):
                    stmts += 1
                    if isinstance(n, ast.ClassDef):
                        classes += 1
                body = getattr(n, 'body', None)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and body \
                        and _docstring_expr(body[0]):
                    stmts -= 1
            f.update(statements=stmts, classes=classes, functions=[])
            for q, fn in iter_functions(tree):
                if cat != 'python':
                    f['functions'].append(None)
                    continue
                f['functions'].append((q, fn.lineno, fn.end_lineno - fn.lineno + 1, complexity(fn),
                                       structure_key(fn)))
            if cat == 'python':
                f['imports'] = _module_imports(tree, module_name(path), path.endswith('__init__.py'))
    if cat in ('python', 'template', 'js', 'css') and lang in DUP_LANGS:
        f['significant'] = significant_lines(text, lang, comments if lang == 'python' else None)
    return f


def _facts_star(args):
    return file_facts(*args)


def analyse(root: Path, files=None, jobs=None):
    root = Path(root)
    files = git_files(root) if files is None else sorted(files)
    cats = defaultdict(lambda: {'files': 0, 'lines': 0, 'blank': 0, 'comment': 0, 'bytes': 0})
    py_cats = defaultdict(lambda: {'statements': 0, 'functions': 0, 'classes': 0, 'parse_errors': 0})
    largest_files = []
    functions = []
    module_lines = {}
    struct = defaultdict(list)
    dup_input = {}
    imports_of = {}
    parse_errors = []
    work = [(root, p) for p in files]
    if jobs == 1 or len(work) < 200:
        facts = map(_facts_star, work)
    else:
        import concurrent.futures
        ex = concurrent.futures.ProcessPoolExecutor(max_workers=jobs)
        facts = ex.map(_facts_star, work, chunksize=32)   # results come back in input order
    for f in facts:
        if f is None:
            continue
        path, cat = f['path'], f['cat']
        c = cats[cat]
        c['files'] += 1
        c['bytes'] += f['bytes']
        if not f['text']:
            continue
        c['lines'] += f['lines']
        c['blank'] += f['blank']
        c['comment'] += f['comment']
        if cat not in ('vendored', 'generated', 'static_asset'):
            largest_files.append((f['lines'], path, cat))
        if f.get('parse_error'):
            py_cats[cat]['parse_errors'] += 1
            parse_errors.append(path)
        if 'statements' in f:
            pc = py_cats[cat]
            pc['statements'] += f['statements']
            pc['classes'] += f['classes']
            pc['functions'] += len(f['functions'])
            if cat == 'python':
                for q, line, n_lines, cx, key in f['functions']:
                    functions.append({'file': path, 'name': q, 'line': line, 'lines': n_lines, 'complexity': cx})
                    if key:
                        struct[key].append((path, q, line, n_lines))
                imports_of[path] = f['imports']
                module_lines[path] = f['lines']
        if 'significant' in f:
            dup_input[path] = (f['lang'], f['significant'])
    if jobs != 1 and len(work) >= 200:
        ex.shutdown()

    # -- complexity and size -------------------------------------------------
    cx = [f['complexity'] for f in functions]
    fl = [f['lines'] for f in functions]
    complexity_summary = {
        'functions': len(functions),
        'average': round(sum(cx) / len(cx), 2) if cx else 0,
        'max': max(cx) if cx else 0,
        **{f'over_{t}': sum(1 for x in cx if x > t) for t in COMPLEXITY_THRESHOLDS},
    }
    function_size = {
        'average_lines': round(sum(fl) / len(fl), 1) if fl else 0,
        'max_lines': max(fl) if fl else 0,
        **{f'over_{t}_lines': sum(1 for x in fl if x > t) for t in FUNCTION_LINE_THRESHOLDS},
    }
    module_size = {f'over_{t}_lines': sum(1 for x in module_lines.values() if x > t) for t in MODULE_LINE_THRESHOLDS}
    module_size['modules'] = len(module_lines)
    by_cx = sorted(functions, key=lambda f: (-f['complexity'], f['file'], f['line']))[:TOP]
    by_len = sorted(functions, key=lambda f: (-f['lines'], f['file'], f['line']))[:TOP]
    largest_files.sort(key=lambda x: (-x[0], x[1]))
    largest_modules = sorted(((n, p) for p, n in module_lines.items()), key=lambda x: (-x[0], x[1]))

    # -- import graph ---------------------------------------------------------
    mods = {module_name(p): p for p in imports_of}
    graph = {m: set() for m in mods}
    deferred_edges = 0
    for m, p in mods.items():
        for target, sub, deferred in imports_of[p]:
            dest = sub if sub in mods else (target if target in mods else None)
            if dest is None:
                # `import a.b.c` where only a.b is a module: longest known prefix
                parts = target.split('.')
                for k in range(len(parts) - 1, 0, -1):
                    if '.'.join(parts[:k]) in mods:
                        dest = '.'.join(parts[:k])
                        break
            if dest is None or dest == m:
                continue  # outside the production modules, or a package importing a name from itself
            if deferred:
                deferred_edges += 1
                continue
            graph[m].add(dest)
    sccs = cycles_of(graph)
    apps = defaultdict(set)
    for m, es in graph.items():
        for e in es:
            a, b = m.split('.')[0], e.split('.')[0]
            if a != b:
                apps[a].add(b)
        apps.setdefault(m.split('.')[0], set())
    app_sccs = cycles_of(dict(apps))
    imports = {
        'modules': len(graph), 'edges': sum(len(v) for v in graph.values()), 'deferred_edges': deferred_edges,
        'cycles': len(sccs), 'modules_in_cycles': sum(len(c) for c in sccs),
        'largest_cycle': max((len(c) for c in sccs), default=0),
        'cycle_components': [{'size': len(c), 'modules': c if len(c) <= 40 else c[:40] + [f'... {len(c) - 40} more']}
                             for c in sorted(sccs, key=lambda c: (-len(c), c))],
        'apps': len(apps), 'app_cycles': len(app_sccs),
        'app_cycle_components': [{'size': len(c), 'apps': c} for c in sorted(app_sccs, key=lambda c: (-len(c), c))],
    }

    # -- duplication ------------------------------------------------------------
    dup_lines, groups = find_duplicates(dup_input)
    per_lang = {}
    for lang in DUP_LANGS:
        paths = [p for p, (lg, _) in dup_input.items() if lg == lang]
        total = sum(len(dup_input[p][1]) for p in paths)
        dup = sum(len(dup_lines.get(p, ())) for p in paths)
        per_lang[lang] = {'files': len(paths), 'significant_lines': total, 'duplicated_lines': dup,
                          'percent': round(100 * dup / total, 2) if total else 0.0,
                          'groups': sum(1 for g in groups if g['lang'] == lang)}
    tot = sum(v['significant_lines'] for v in per_lang.values())
    dup = sum(v['duplicated_lines'] for v in per_lang.values())
    worst_files = sorted(((len(dup_lines[p]), p) for p in dup_lines), key=lambda x: (-x[0], x[1]))[:TOP]
    duplication = {
        'window': WINDOW, 'languages': per_lang,
        'combined': {'significant_lines': tot, 'duplicated_lines': dup,
                     'percent': round(100 * dup / tot, 2) if tot else 0.0, 'groups': len(groups)},
        'top_groups': groups[:TOP],
        'files_with_most_duplicated_lines': [{'file': p, 'duplicated_lines': n} for n, p in worst_files],
    }
    sgroups = [sorted(v) for v in struct.values() if len(v) > 1]
    sgroups.sort(key=lambda g: (-(g[0][3] * (len(g) - 1)), g[0][0], g[0][2]))
    structural = {
        'min_statements': MIN_STRUCT_STMTS, 'groups': len(sgroups),
        'functions_in_groups': sum(len(g) for g in sgroups),
        'duplicated_function_lines': sum(m[3] for g in sgroups for m in g[1:]),
        'top_groups': [{'functions': len(g), 'lines': g[0][3],
                        'members': [{'file': f, 'name': n, 'line': ln} for f, n, ln, _ in g]}
                       for g in sgroups[:TOP]],
    }

    totals = {k: dict(v) for k, v in sorted(cats.items())}
    for k, v in py_cats.items():
        totals.setdefault(k, {}).update(v)
    return {
        'rules_version': RULES_VERSION,
        'files_total': sum(v['files'] for v in cats.values()),
        'categories': totals,
        'python': {'complexity': complexity_summary, 'function_size': function_size, 'module_size': module_size,
                   'most_complex_functions': by_cx, 'longest_functions': by_len,
                   'largest_modules': [{'file': p, 'lines': n} for n, p in largest_modules[:TOP]],
                   'parse_errors': parse_errors},
        'largest_files': [{'file': p, 'lines': n, 'category': c} for n, p, c in largest_files[:TOP]],
        'imports': imports,
        'duplication': duplication,
        'structural_duplication': structural,
    }


def ratchet_summary(report):
    """The figures the quality ratchet (scripts/quality/quality_ratchet.py) compares."""
    py, dup, imp = report['python'], report['duplication'], report['imports']
    return {
        'duplication_percent': dup['combined']['percent'],
        'duplication_percent_python': dup['languages']['python']['percent'],
        'duplication_percent_template': dup['languages']['template']['percent'],
        'duplication_percent_js': dup['languages']['js']['percent'],
        'duplication_percent_css': dup['languages']['css']['percent'],
        'structural_groups': report['structural_duplication']['groups'],
        'complexity_max': py['complexity']['max'],
        'complexity_average': py['complexity']['average'],
        'complexity_over_10': py['complexity']['over_10'],
        'complexity_over_20': py['complexity']['over_20'],
        'functions_over_150_lines': py['function_size']['over_150_lines'],
        'modules_over_2000_lines': py['module_size']['over_2000_lines'],
        'import_cycles': imp['cycles'],
        'modules_in_import_cycles': imp['modules_in_cycles'],
    }


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------

LABELS = [('python', 'Production Python'), ('test', 'Tests'), ('migration', 'Migrations'),
          ('template', 'Templates'), ('js', 'JavaScript'), ('css', 'CSS'), ('docs', 'Documentation'),
          ('tooling', 'Tooling scripts'), ('seed_data', 'Seed data and fixtures'), ('vendored', 'Vendored third-party'),
          ('generated', 'Generated'), ('static_asset', 'Static assets (binary/SVG)'), ('other', 'Other')]


def markdown(report, commit=None):
    r = report
    out = ['# Code metrics baseline', '',
           f'Generated by `scripts/quality/code_metrics.py` (rules version {r["rules_version"]})'
           + (f' on commit `{commit[:12]}`' if commit else '') + '. Method: see the module docstring. '
           'Every figure is measured; nothing is estimated.', '',
           '## Files and lines by category', '',
           '| Category | Files | Lines | Blank | Comment | Statements | Functions | Classes |',
           '|---|---:|---:|---:|---:|---:|---:|---:|']
    for key, label in LABELS:
        c = r['categories'].get(key)
        if not c:
            continue
        py = key in ('python', 'test', 'migration', 'tooling', 'seed_data')
        out.append(f'| {label} | {c["files"]:,} | {c["lines"]:,} | {c["blank"]:,} | {c["comment"]:,} | '
                   + (f'{c.get("statements", 0):,} | {c.get("functions", 0):,} | {c.get("classes", 0):,} |'
                      if py else '– | – | – |'))
    out.append(f'| **Total** | {r["files_total"]:,} | {sum(c["lines"] for c in r["categories"].values()):,} | | | | | |')
    p = r['python']
    out += ['', '## Production Python: complexity and size', '',
            f'- Functions: {p["complexity"]["functions"]:,}; cyclomatic complexity average '
            f'{p["complexity"]["average"]}, max {p["complexity"]["max"]}; above 10: {p["complexity"]["over_10"]:,}, '
            f'above 20: {p["complexity"]["over_20"]:,}',
            f'- Function length: average {p["function_size"]["average_lines"]} lines, max '
            f'{p["function_size"]["max_lines"]}; over 75 lines: {p["function_size"]["over_75_lines"]:,}, '
            f'over 150: {p["function_size"]["over_150_lines"]:,}',
            f'- Modules: {p["module_size"]["modules"]:,}; over 1,000 lines: {p["module_size"]["over_1000_lines"]}, '
            f'over 2,000: {p["module_size"]["over_2000_lines"]}', '',
            '### Most complex functions', '', '| Complexity | Lines | Function |', '|---:|---:|---|']
    for f in p['most_complex_functions'][:15]:
        out.append(f'| {f["complexity"]} | {f["lines"]} | `{f["file"]}:{f["line"]}` {f["name"]} |')
    out += ['', '### Longest functions', '', '| Lines | Complexity | Function |', '|---:|---:|---|']
    for f in p['longest_functions'][:15]:
        out.append(f'| {f["lines"]} | {f["complexity"]} | `{f["file"]}:{f["line"]}` {f["name"]} |')
    out += ['', '### Largest modules', '', '| Lines | Module |', '|---:|---|']
    for m in p['largest_modules'][:15]:
        out.append(f'| {m["lines"]:,} | `{m["file"]}` |')
    i = r['imports']
    out += ['', '## Import graph (production Python, import time)', '',
            f'{i["modules"]:,} modules, {i["edges"]:,} module-level edges ({i["deferred_edges"]:,} deferred imports '
            f'inside functions or TYPE_CHECKING excluded). Cycles: **{i["cycles"]}** '
            f'({i["modules_in_cycles"]} modules; largest {i["largest_cycle"]}). App-level cycles: {i["app_cycles"]} '
            f'across {i["apps"]} top-level packages.', '']
    for c in i['cycle_components'][:10]:
        out.append(f'- {c["size"]} modules: ' + ', '.join(f'`{m}`' for m in c['modules'][:12])
                   + (' …' if c['size'] > 12 else ''))
    d = r['duplication']
    out += ['', f'## Exact duplication ({d["window"]}-line normalised windows)', '',
            '| Language | Files | Significant lines | Duplicated | % | Groups |', '|---|---:|---:|---:|---:|---:|']
    for lang, v in d['languages'].items():
        out.append(f'| {lang} | {v["files"]:,} | {v["significant_lines"]:,} | {v["duplicated_lines"]:,} | '
                   f'{v["percent"]} | {v["groups"]:,} |')
    cm = d['combined']
    out.append(f'| **combined** | | {cm["significant_lines"]:,} | {cm["duplicated_lines"]:,} | **{cm["percent"]}** | '
               f'{cm["groups"]:,} |')
    out += ['', '### Largest duplicate groups', '']
    for g in d['top_groups'][:15]:
        mem = '; '.join(f'`{m["file"]}:{m["start"]}-{m["end"]}`' for m in g['members'][:4])
        more = f' (+{g["occurrences"] - 4} more)' if g['occurrences'] > 4 else ''
        out.append(f'- {g["lang"]}, {g["lines"]} lines × {g["occurrences"]}: {mem}{more}')
    s = r['structural_duplication']
    out += ['', '## Structural duplication (functions with the same abstracted AST)', '',
            f'{s["groups"]} groups, {s["functions_in_groups"]} functions, {s["duplicated_function_lines"]:,} lines in '
            f'the copies beyond the first (functions of at least {s["min_statements"]} statements).', '']
    for g in s['top_groups'][:15]:
        mem = '; '.join(f'`{m["file"]}:{m["line"]}` {m["name"]}' for m in g['members'][:4])
        out.append(f'- {g["functions"]} × {g["lines"]} lines: {mem}' + (' …' if g['functions'] > 4 else ''))
    return '\n'.join(out) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    ap.add_argument('--json', type=Path, help='write the full report here')
    ap.add_argument('--markdown', type=Path, help='write the Markdown summary here')
    ap.add_argument('--no-commit', action='store_true', help='do not record the commit SHA')
    ap.add_argument('--quiet', action='store_true')
    ap.add_argument('--jobs', type=int, default=None, help='worker processes (default: CPU count; 1 = serial)')
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    report = analyse(a.root, jobs=a.jobs)
    commit = None if a.no_commit else git_commit(a.root)
    doc = {'commit': commit, **report, 'ratchet': ratchet_summary(report)}
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(doc, indent=1, sort_keys=False) + '\n', encoding='utf-8')
    if a.markdown:
        a.markdown.parent.mkdir(parents=True, exist_ok=True)
        a.markdown.write_text(markdown(report, commit), encoding='utf-8')
    if not a.quiet:
        print(json.dumps(doc['ratchet'], indent=1))
    print(f'code_metrics: {report["files_total"]} files in {time.perf_counter() - t0:.1f}s', file=sys.stderr)
    return doc


if __name__ == '__main__':
    main()
