"""
Rem0te catalog actions Clientst0r can propose from a ticket, data-driven
from what the peer advertises.

Clientst0r keeps its own definition of every action it knows (label, risk,
approvals, whether it needs a scheduling window, whether Clientst0r itself
requires a second approver before proposing it, and its parameter schema).
An action is offered only when all of these hold:

  * Clientst0r defines it here (an action Rem0te lists that Clientst0r does
    not know is never offered: there is no free-form action or command);
  * Rem0te advertises it in `features.actions` of its last compatible check;
  * for actions with parameters (contract revision 4, proposed, inactive —
    revision4.py): revision 4 is active for the connection and Rem0te's
    `action_catalog` lists the action with the SHA-256 of the same parameter
    schema (a different or unknown schema = not offered).

`windows.service.start@1` is the revision-1 action with fixed parameters
(pairing.KNOWN_ACTIONS), offered exactly as before. Approval and execution
always happen in Rem0te; a Clientst0r second approver is an additional
gate before the proposal is sent, never a substitute.
"""
from __future__ import annotations

from . import revision4, schema

# key -> Clientst0r's definition. `params` (fixed) or `schema` from the
# proposed revision-4 action catalog; never both.
DEFINITIONS = {
    'windows.service.start@1': {
        'id': 'windows.service.start', 'version': 1, 'label': 'Start the Print Spooler service', 'risk': 'low',
        'approvals_required': 1, 'second_approver': False, 'needs_window': False,
        'params': {'service': 'Spooler'}, 'min_revision': 1},
    'windows.service.restart@1': {
        'id': 'windows.service.restart', 'version': 1, 'label': 'Restart a Windows service', 'risk': 'low',
        'approvals_required': 1, 'second_approver': False, 'needs_window': False, 'min_revision': 4},
    'windows.disk.cleanup@1': {
        'id': 'windows.disk.cleanup', 'version': 1, 'label': 'Disk cleanup', 'risk': 'low',
        'approvals_required': 1, 'second_approver': False, 'needs_window': False, 'min_revision': 4},
    'health.diagnostics.collect@1': {
        'id': 'health.diagnostics.collect', 'version': 1, 'label': 'Collect health diagnostics', 'risk': 'low',
        'approvals_required': 1, 'second_approver': False, 'needs_window': False, 'min_revision': 4},
    'windows.reboot.scheduled@1': {
        'id': 'windows.reboot.scheduled', 'version': 1, 'label': 'Scheduled restart', 'risk': 'high',
        'approvals_required': 2, 'second_approver': True, 'needs_window': True, 'min_revision': 4},
    'windows.updates.install@1': {
        'id': 'windows.updates.install', 'version': 1, 'label': 'Install updates', 'risk': 'high',
        'approvals_required': 2, 'second_approver': True, 'needs_window': True, 'min_revision': 4},
}

# Scheduling window bounds (the contract's starts_in_minutes 0–1440 and
# window_hours 1–24). Reboot and update install must state both.
MAX_START_MINUTES = 1440
MAX_WINDOW_HOURS = 24


class InvalidRequest(ValueError):
    pass


def params_schema(key) -> dict | None:
    """The parameter schema of a revision-4 action (proposed catalog)."""
    return revision4.definition('action-catalog', key)


def _peer_entry(connection, key) -> dict | None:
    for e in revision4.additions(connection).get('action_catalog') or []:
        if isinstance(e, dict) and e.get('action') == key:
            return e
    return None


def _usable(connection, key, defn) -> bool:
    if defn['min_revision'] <= 1:
        return True
    entry = _peer_entry(connection, key)
    ours = params_schema(key)
    return bool(entry and ours is not None and entry.get('params_schema_sha256') == revision4.digest(ours))


def offered(connection) -> list[dict]:
    """The catalog actions this connection's Rem0te advertises that Clientst0r
    defines (with a matching schema where they take parameters), each with
    its key, definition and parameter schema."""
    from . import pairing
    feats = pairing.last_check(connection).get('features') or {}
    out = []
    for key in feats.get('actions') or []:
        defn = DEFINITIONS.get(key) if isinstance(key, str) else None
        if defn is None or not _usable(connection, key, defn):
            continue
        row = dict(defn, key=key)
        row['params'] = dict(defn.get('params') or {})
        row['schema'] = params_schema(key) if defn['min_revision'] > 1 else None
        row['fields'] = form_fields(row['schema'])
        out.append(row)
    return out


def form_fields(params_doc) -> list[dict]:
    """Simple form fields for a parameter schema (enum → choice, boolean,
    short text). The server validates the submitted values again."""
    if not params_doc:
        return []
    out = []
    for name, prop in (params_doc.get('properties') or {}).items():
        kind = 'choice' if prop.get('enum') else ('bool' if prop.get('type') == 'boolean' else 'text')
        out.append({'name': name, 'kind': kind, 'choices': list(prop.get('enum') or []),
                    'max_length': prop.get('maxLength') or 64,
                    'required': name in (params_doc.get('required') or [])})
    return out


def coerce_params(action, raw: dict) -> dict:
    """Parameters for `action` (an offered() row) from submitted text: fixed
    parameters as defined, otherwise only the schema's own fields, typed.
    Raises InvalidRequest."""
    if action.get('schema') is None:
        return dict(action['params'])
    out = {}
    for f in action['fields']:
        value = (raw or {}).get(f['name'])
        if f['kind'] == 'bool':
            out[f['name']] = str(value).lower() in ('1', 'true', 'on', 'yes')
        elif value not in (None, ''):
            out[f['name']] = str(value).strip()[:200]
    errs = schema.errors_for(action['schema'], out)
    if errs:
        raise InvalidRequest('The action parameters are not valid: ' + '; '.join(errs[:3]))
    return out


def schedule(action, starts_in_minutes=None, window_hours=None) -> tuple[int, int]:
    """(starts_in_minutes, window_hours). Actions that need a window must
    state both; others default to now and four hours. Raises InvalidRequest."""
    def num(v, lo, hi, what):
        try:
            n = int(str(v).strip())
        except (TypeError, ValueError):
            raise InvalidRequest(f'Give the {what} as a whole number.')
        if not lo <= n <= hi:
            raise InvalidRequest(f'The {what} must be between {lo} and {hi}.')
        return n
    if action.get('needs_window') and (starts_in_minutes in (None, '') or window_hours in (None, '')):
        raise InvalidRequest('This action needs a scheduling window: when it may start and how long it may take.')
    start = num(starts_in_minutes, 0, MAX_START_MINUTES, 'start delay (minutes)') \
        if starts_in_minutes not in (None, '') else 0
    hours = num(window_hours, 1, MAX_WINDOW_HOURS, 'window (hours)') if window_hours not in (None, '') else 4
    return start, hours
