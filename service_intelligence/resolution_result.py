"""115.5 / 115.6: turn a model's answer into a fixed structure, treating it as
untrusted. Extends psa_ai.services.troubleshoot_result (same JSON extraction,
output filter, redaction, read-only command rules and installation command
allowlist) with the Resolution Intelligence fields.

Every claim (causes, findings, suspected cause) carries a `basis`:

  fact        stated in the ticket material; must cite at least one
              observation id that was sent, otherwise it is downgraded to
              an assumption (warning added)
  assumption  inferred, not confirmed
  hypothesis  a possibility to test

Anything else is treated as a hypothesis. Unknown keys are ignored; a
string field that is not a string is empty; a list is capped. References
are kept only as candidates here (`{type, id, why}`) — the caller resolves
them against records the requesting technician may see and drops the rest
(resolution.resolve_references). Commands are text for a person to read:
anything that would change a system, or is not on the installation's
allowlist when one is set, is dropped.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from psa_ai.services.analysis_result import InvalidResult, _json_object
from psa_ai.services.troubleshoot_result import (_MUTATING_TEXT, _clean, allowlisted, installation_allowlist,
                                                 is_read_only)

from .ai_safety import redact as si_redact

__all__ = ['InvalidResult', 'parse_suggestions', 'parse_note', 'BASES', 'COMPLEXITY', 'SKILL_LEVELS',
           'REFERENCE_TYPES']

BASES = ('fact', 'assumption', 'hypothesis')
LIKELIHOODS = ('low', 'medium', 'high')
COMPLEXITY = ('low', 'medium', 'high')
SKILL_LEVELS = ('tier1', 'tier2', 'tier3', 'specialist')
REFERENCE_TYPES = ('ticket', 'kb', 'asset')

SUGGESTION_LIMITS = {'likely_causes': 5, 'alternative_causes': 5, 'diagnostic_sequence': 10,
                     'questions_for_customer': 6, 'missing_information': 8, 'suggested_commands': 8,
                     'risks': 6, 'required_permissions': 6, 'rollback': 6, 'verification_steps': 6,
                     'references': 10}
NOTE_LIMITS = {'findings': 8, 'next_steps': 8, 'risks': 6, 'rollback': 6, 'verification': 6}


def _notes():
    return {'filtered': 0, 'not_read_only': 0, 'not_allowlisted': 0, 'downgraded_facts': 0}


def _text(value, max_chars, notes) -> str:
    # psa_ai's cleaning (sanitize, evidence redaction, output filter), then
    # the Service Intelligence redaction on top.
    out = _clean(value, max_chars, notes)
    return si_redact(out) if out else ''


def _strings(value, max_chars, notes, limit) -> List[str]:
    out = []
    for item in value if isinstance(value, list) else []:
        t = _text(item, max_chars, notes)
        if t:
            out.append(t)
    return out[:limit]


def _basis(value, evidence, observation_ids, notes) -> (str, List[str]):
    basis = str(value or '').strip().lower()
    if basis not in BASES:
        basis = 'hypothesis'
    refs = [r for r in (evidence if isinstance(evidence, list) else [])
            if isinstance(r, str) and r in observation_ids][:6]
    if basis == 'fact' and not refs:
        notes['downgraded_facts'] += 1
        basis = 'assumption'
    return basis, refs


def _claim(item, observation_ids, notes, max_chars=500, likelihood=True) -> Optional[dict]:
    if isinstance(item, str):
        item = {'text': item}
    if not isinstance(item, dict):
        return None
    t = _text(item.get('text'), max_chars, notes)
    if not t:
        return None
    basis, refs = _basis(item.get('basis'), item.get('evidence'), observation_ids, notes)
    out = {'text': t, 'basis': basis, 'evidence': refs}
    if likelihood:
        lk = str(item.get('likelihood') or '').lower()
        out['likelihood'] = lk if lk in LIKELIHOODS else 'low'
    return out


def _command_ok(raw, allowlist, notes) -> bool:
    if not raw.strip():
        return True
    if not is_read_only(raw):
        notes['not_read_only'] += 1
        return False
    if allowlist and not allowlisted(raw, allowlist):
        notes['not_allowlisted'] += 1
        return False
    return True


def _warnings(notes) -> List[str]:
    out = []
    if notes['filtered']:
        out.append(f'{notes["filtered"]} item(s) removed by the safety filter.')
    if notes['not_read_only']:
        out.append(f'{notes["not_read_only"]} step(s) or command(s) removed: they would change the system, '
                   'and only read-only checks are suggested.')
    if notes['not_allowlisted']:
        out.append(f'{notes["not_allowlisted"]} command(s) removed: not on this installation\'s read-only '
                   'command allowlist.')
    if notes['downgraded_facts']:
        out.append(f'{notes["downgraded_facts"]} claim(s) marked as assumptions: called facts without citing '
                   'the ticket material.')
    return out


def parse_suggestions(text: str, observation_ids: set, allowlist: Optional[List[str]] = None) -> Dict:
    """115.5 troubleshooting recommendations. Raises InvalidResult when the
    answer is not a JSON object or holds nothing usable."""
    data = _json_object(text)
    if allowlist is None:
        allowlist = installation_allowlist()
    notes = _notes()
    out = {'summary': _text(data.get('summary'), 1200, notes)}
    for key in ('likely_causes', 'alternative_causes'):
        items = []
        for c in data.get(key) if isinstance(data.get(key), list) else []:
            claim = _claim(c, observation_ids, notes)
            if claim:
                items.append(claim)
        out[key] = items[:SUGGESTION_LIMITS[key]]
    steps = []
    for s in data.get('diagnostic_sequence') if isinstance(data.get('diagnostic_sequence'), list) else []:
        if isinstance(s, str):
            s = {'step': s}
        if not isinstance(s, dict):
            continue
        t = _text(s.get('step') or s.get('text'), 400, notes)
        raw = s.get('command') if isinstance(s.get('command'), str) else ''
        if not t:
            continue
        if _MUTATING_TEXT.search(t):
            notes['not_read_only'] += 1
            continue
        if not _command_ok(raw, allowlist, notes):
            continue
        steps.append({'step': t, 'command': _text(raw, 300, notes)})
    out['diagnostic_sequence'] = steps[:SUGGESTION_LIMITS['diagnostic_sequence']]
    commands = []
    for c in data.get('suggested_commands') if isinstance(data.get('suggested_commands'), list) else []:
        if isinstance(c, str):
            c = {'command': c}
        if not isinstance(c, dict) or not isinstance(c.get('command'), str) or not c['command'].strip():
            continue
        if not _command_ok(c['command'], allowlist, notes):
            continue
        cmd = _text(c['command'], 300, notes)
        if cmd:
            commands.append({'command': cmd, 'purpose': _text(c.get('purpose'), 300, notes), 'read_only': True})
    out['suggested_commands'] = commands[:SUGGESTION_LIMITS['suggested_commands']]
    for key in ('questions_for_customer', 'missing_information', 'risks', 'required_permissions', 'rollback',
                'verification_steps'):
        out[key] = _strings(data.get(key), 400, notes, SUGGESTION_LIMITS[key])
    esc = data.get('escalation') if isinstance(data.get('escalation'), dict) else {}
    out['escalation'] = {'recommended': esc.get('recommended') is True,
                         'to': _text(esc.get('to'), 120, notes),
                         'reason': _text(esc.get('reason'), 400, notes)}
    cx = str(data.get('complexity') or '').lower()
    out['complexity'] = cx if cx in COMPLEXITY else 'medium'
    sk = str(data.get('skill_level') or '').lower()
    out['skill_level'] = sk if sk in SKILL_LEVELS else 'tier2'
    refs, seen = [], set()
    for r in data.get('references') if isinstance(data.get('references'), list) else []:
        if not isinstance(r, dict):
            continue
        kind = str(r.get('type') or '').lower()
        ref_id = r.get('id')
        if isinstance(ref_id, int) and not isinstance(ref_id, bool):
            ref_id = str(ref_id)
        if kind not in REFERENCE_TYPES or not isinstance(ref_id, str) or not ref_id.strip():
            continue
        key = (kind, ref_id.strip()[:64])
        if key in seen:
            continue
        seen.add(key)
        refs.append({'type': kind, 'id': key[1], 'why': _text(r.get('why'), 300, notes)})
    out['references'] = refs[:SUGGESTION_LIMITS['references']]
    out['warnings'] = _warnings(notes)
    if not (out['summary'] or out['likely_causes'] or out['diagnostic_sequence']):
        raise InvalidResult('The model returned nothing usable.')
    return out


def parse_note(text: str, observation_ids: set) -> Dict:
    """115.6 structured internal note."""
    data = _json_object(text)
    notes = _notes()
    out = {'summary': _text(data.get('summary'), 1200, notes)}
    findings = []
    for f in data.get('findings') if isinstance(data.get('findings'), list) else []:
        claim = _claim(f, observation_ids, notes, likelihood=False)
        if claim:
            findings.append(claim)
    out['findings'] = findings[:NOTE_LIMITS['findings']]
    out['suspected_cause'] = _claim(data.get('suspected_cause'), observation_ids, notes, likelihood=False) or {}
    out['proposed_resolution'] = _text(data.get('proposed_resolution'), 1200, notes)
    out['impact'] = _text(data.get('impact'), 500, notes)
    for key in ('next_steps', 'risks', 'rollback', 'verification'):
        out[key] = _strings(data.get(key), 400, notes, NOTE_LIMITS[key])
    out['warnings'] = _warnings(notes)
    if not (out['summary'] or out['findings'] or out['proposed_resolution']):
        raise InvalidResult('The model returned nothing usable.')
    return out
