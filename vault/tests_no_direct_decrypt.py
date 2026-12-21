"""151.9 guard: no code decrypts a vault secret outside the sanctioned paths.

Every plaintext read of a vault secret must go through the central policy:
``vault.disclosure.disclose(access=...)`` for people (the reader is passed as
``reveal=``), ``vault.server_use`` for unattended jobs. This test parses every
Python module of the project (not the virtualenv, migrations or tests) and
fails on any decrypting call or reference that is neither handed to one of
those sinks nor on the allowlist below. Each allowlist entry names the file,
the enclosing function (``*`` = the whole file) and why it is allowed.

What counts as decrypting: calling or referencing ``get_password``,
``get_otp_secret``, ``get_secure_notes``, ``get_license_key``,
``generate_otp``, ``get_content`` (My Vault), ``decrypt_password``,
``decrypt_totp_secret``, ``open_field``, ``open_value``; and reading the
auto-decrypted ``license_key`` attribute other than as a yes/no presence test
(``if x.license_key``, ``not x.license_key``, ``bool(x.license_key)``).
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

DECRYPT_NAMES = frozenset({
    'get_password', 'get_otp_secret', 'get_secure_notes', 'get_license_key', 'generate_otp', 'get_content',
    'decrypt_password', 'decrypt_totp_secret', 'open_field', 'open_value',
})
AUTO_DECRYPTED_ATTRS = frozenset({'license_key'})
# Audit 2026-12-15 (item 5): a stored ciphertext column handed straight to any
# decrypting call (``decrypt(p.encrypted_password)``, ``unseal_text(...)``)
# bypasses the model readers above, so it is caught as well.
RAW_SECRET_COLUMNS = frozenset({'encrypted_password', 'encrypted_notes', 'otp_secret', 'encrypted_content'})
RAW_DECRYPT_CALLS = frozenset({'unseal', 'unseal_text'})
# Calls that receive a reader and run it only after the policy decided and the
# audit row was written: disclose(reveal=...), server_disclose(cred, reader),
# ServerUse.read(cred, reader).
SANCTIONED_SINKS = frozenset({'disclose', 'server_disclose'})
SERVER_USE_RECEIVERS = frozenset({'use'})

# (path relative to the project root, enclosing function or '*', reason)
ALLOWLIST = (
    ('vault/models.py', '*', 'the model defines the readers and re-encrypts on move/rotation (ARCHITECTURE §1.4)'),
    ('vault/crypto/*', '*', 'envelope encryption implementation (§2)'),
    ('vault/disclosure.py', '*', 'the central disclosure service (runs the reader after decide() and the audit row)'),
    ('vault/server_use.py', '*', 'the central server-use service'),
    ('vault/views.py', '_read', 'reveal callable passed to disclose(reveal=) by password_reveal'),
    ('vault/views.py', '_otp_or_raise', 'TOTP reader passed to disclose(reveal=) by the web and extension TOTP views'),
    ('vault/views.py', '_qr_png', 'QR reader passed to disclose(reveal=) by password_qrcode'),
    ('vault/views.py', '_personal_disclose', 'My Vault reader: decide() + durable audit row in the same transaction first'),
    ('api/views.py', 'read', 'REST reader passed to disclose(reveal=) by PasswordViewSet._disclose_fields'),
    ('api/views.py', 'generate', 'REST TOTP reader passed to disclose(reveal=) by PasswordViewSet.otp'),
    ('vault/management/commands/vault_reencrypt_bitwarden_imports.py', '*',
     'migration command (151.6 data fix): re-encrypts imported notes, operator-run on the server'),
    ('vault/management/commands/vault_keys.py', '*', 'key rotation / migration command (WP-05b), operator-run'),
    ('vault/management/commands/vault_fix_plaintext_totp.py', '*',
     '151.17 data fix: encrypts legacy unencrypted otpauth:// seeds and reads them back; operator-run, audited'),
    ('core/upgrade/snapshot.py', '*', 'upgrade snapshot verifies that sample ciphertexts still decrypt; values discarded'),
    ('scripts/upgrade_rehearsal/*', '*', 'upgrade rehearsal verifies decryption on a scratch copy of synthetic data'),
    ('scripts/bench/restore_drill_django.py', '*',
     'restore drill (59.13): digests synthetic entries of a disposable install before backup and checks they decrypt after restore; values discarded'),
    ('core/securenotes_views.py', '*', 'core.SecureNote secure messages: a separate feature (get_content), not a vault entry'),
    ('psa/management/commands/psa_poll_email.py', '*',
     'EmailIngestionConfig.get_password: integration credential, not a vault entry'),
    ('core/models/base.py', 'get_content', 'core.SecureNote secure message body (unseal_text), not a vault entry'),
    ('psa/models.py', 'get_password', 'EmailIngestionConfig mailbox password (unseal_text), not a vault entry'),
)

EXCLUDED_DIRS = frozenset({'venv', '.venv', 'node_modules', 'migrations', 'static', 'staticfiles', 'media',
                           '__pycache__', 'mobile', 'mobile-app', 'clientst0r-extension', 'agit8or-connect-public'})


def _is_test_file(rel):
    name = os.path.basename(rel)
    return (name.startswith('test') or name == 'tests.py' or '/tests/' in f'/{rel}'
            or name in ('test_settings.py', 'test_settings_fast.py'))


def project_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and not d.startswith('.')]
        for name in filenames:
            if name.endswith('.py'):
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root).replace(os.sep, '/')
                if not _is_test_file(rel):
                    yield rel, path


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _func_name(call):
    f = call.func
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return None


def _enclosing_function(node, parents):
    while node in parents:
        node = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
    return '<module>'


def _handed_to_sink(node, parents):
    """`node` (a reference to a reader) is an argument of a sanctioned sink."""
    parent = parents.get(node)
    if isinstance(parent, ast.keyword):
        call = parents.get(parent)
        return (isinstance(call, ast.Call) and parent.arg == 'reveal'
                and _func_name(call) in SANCTIONED_SINKS)
    if isinstance(parent, ast.Call) and node in parent.args:
        if _func_name(parent) in SANCTIONED_SINKS:
            return True
        f = parent.func
        return (isinstance(f, ast.Attribute) and f.attr == 'read' and isinstance(f.value, ast.Name)
                and f.value.id in SERVER_USE_RECEIVERS)
    return False


def _presence_test(node, parents):
    parent = parents.get(node)
    while isinstance(parent, ast.BoolOp):
        node, parent = parent, parents.get(parent)
    if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not):
        return True
    if isinstance(parent, ast.Call) and _func_name(parent) == 'bool' and node in parent.args:
        return True
    if isinstance(parent, (ast.If, ast.IfExp, ast.While)) and parent.test is node:
        return True
    return False


def scan_source(source, rel='<memory>'):
    """[(rel, line, function, name)] of unsanctioned decrypting uses."""
    tree = ast.parse(source)
    parents = _parents(tree)
    hits = []
    for node in ast.walk(tree):
        name = None
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            if node.attr in DECRYPT_NAMES:
                call = parents.get(node)
                is_call = isinstance(call, ast.Call) and call.func is node
                if not is_call and _handed_to_sink(node, parents):
                    continue
                name = node.attr
            elif node.attr in AUTO_DECRYPTED_ATTRS:
                if _presence_test(node, parents):
                    continue
                name = node.attr
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in DECRYPT_NAMES:
            parent = parents.get(node)
            if isinstance(parent, ast.Call) and parent.func is node:
                name = node.id
        elif isinstance(node, ast.Call):
            fn = _func_name(node) or ''
            if 'decrypt' in fn.lower() or fn in RAW_DECRYPT_CALLS:
                for arg in list(node.args) + [k.value for k in node.keywords]:
                    if isinstance(arg, ast.Attribute) and arg.attr in RAW_SECRET_COLUMNS:
                        name = f'{fn}({arg.attr})'
                        break
        if name:
            hits.append((rel, node.lineno, _enclosing_function(node, parents), name))
    return hits


def _allowed(rel, function):
    for path, func, _reason in ALLOWLIST:
        matches_path = rel.startswith(path[:-1]) if path.endswith('*') else rel == path
        if matches_path and func in ('*', function):
            return (path, func)
    return None


def scan_project(root):
    """(violations, used allowlist keys)."""
    violations, used = [], set()
    for rel, path in project_files(root):
        try:
            with open(path, encoding='utf-8') as handle:
                source = handle.read()
            hits = scan_source(source, rel)
        except (SyntaxError, UnicodeDecodeError):
            continue
        for hit in hits:
            key = _allowed(rel, hit[2])
            if key is None:
                violations.append(hit)
            else:
                used.add(key)
    return violations, used


class NoDirectDecryptTests(SimpleTestCase):
    root = str(Path(settings.BASE_DIR))

    def test_no_decrypt_outside_the_policy(self):
        violations, _ = scan_project(self.root)
        self.assertEqual(violations, [], 'Vault secrets decrypted outside disclose()/server_use '
                                         '(route through vault.policy, or justify on the allowlist):\n'
                         + '\n'.join(f'  {r}:{line} in {fn}(): {name}' for r, line, fn, name in violations))

    def test_every_specific_allowlist_entry_is_still_needed(self):
        _, used = scan_project(self.root)
        stale = [(p, f) for p, f, _ in ALLOWLIST if f != '*' and (p, f) not in used]
        self.assertEqual(stale, [], 'allowlist entries that no longer match anything: remove them')

    def test_every_allowlist_entry_has_a_reason(self):
        for path, func, reason in ALLOWLIST:
            self.assertTrue(path and func and len(reason) > 15, path)

    def test_an_injected_direct_call_fails(self):
        source = ('def export(entry):\n'
                  '    return entry.get_password()\n'
                  'def lic(entry):\n'
                  '    return {"k": entry.license_key}\n'
                  'def otp(entry):\n'
                  '    return entry.generate_otp()\n')
        hits = scan_source(source, 'reports/injected.py')
        self.assertEqual([(h[2], h[3]) for h in hits],
                         [('export', 'get_password'), ('lic', 'license_key'), ('otp', 'generate_otp')])
        self.assertIsNone(_allowed('reports/injected.py', 'export'))
        # The same call in an allowlisted reader is allowed; a different function of that file is not.
        self.assertIsNotNone(_allowed('vault/views.py', '_read'))
        self.assertIsNone(_allowed('vault/views.py', 'password_list'))

    def test_sanctioned_forms_pass(self):
        source = ('def ok(request, entry, access, use):\n'
                  '    if not entry.license_key:\n'
                  '        return None\n'
                  '    has = bool(entry.license_key)\n'
                  '    disclose(request, entry, description="x", channel="web", reveal=entry.get_password,'
                  ' access=access)\n'
                  '    server_disclose(entry, entry.get_password, job="j", description="d")\n'
                  '    return use.read(entry, entry.get_password)\n')
        self.assertEqual(scan_source(source), [])

    def test_raw_ciphertext_column_decrypt_fails(self):
        source = ('def rotate(p, mgr):\n'
                  '    return mgr.decrypt(p.encrypted_password)\n'
                  'def seed(p, f):\n'
                  '    return f.unseal_text(p.otp_secret)\n'
                  'def fine(p):\n'
                  '    return bool(p.otp_secret)\n')
        hits = scan_source(source, 'core/injected.py')
        self.assertEqual([(h[2], h[3]) for h in hits],
                         [('rotate', 'decrypt(encrypted_password)'), ('seed', 'unseal_text(otp_secret)')])

    def test_a_reader_handed_elsewhere_fails(self):
        source = 'def leak(entry, send):\n    send(entry.get_password)\n'
        self.assertEqual(len(scan_source(source)), 1)
