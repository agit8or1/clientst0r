"""File import into the cryptographic inventory (158).

A file is read, shown as a preview and applied only on confirmation. CSV,
Excel and JSON files use the columns below; a CycloneDX file (1.4 to 1.7) is
read as a CBOM. Assets are matched by exact name within the customer; a name
that matches none or several is reported, never guessed. A file that holds
key material or passwords is refused as a whole.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from assets.models import Asset
from threat_exposure.connectors.files import (
    FileRefused,
    discard,
    load_staged,
    read_upload,
    stage,
)

from . import vocab
from .authorization import decide
from .engine import cbom
from .ingest import Fact, problem_with, store
from .models import ImportRun

INLINE_LIMIT = 200      # more than this is applied by the scheduler, not in the page request
SHOWN = 50
STUCK = timedelta(hours=1)
COLUMNS = ('asset', 'category', 'component', 'component_version', 'vendor', 'protocol', 'protocol_version',
           'algorithm', 'key_size', 'purpose', 'state', 'confidence', 'data_class', 'observed_at')
ALIASES = {'hostname': 'asset', 'device': 'asset', 'service': 'component', 'version': 'component_version',
           'cipher': 'algorithm', 'key_length': 'key_size', 'keysize': 'key_size', 'used_for': 'purpose',
           'last_seen': 'observed_at', 'date': 'observed_at'}
SECRET_COLUMN = re.compile(r'(private_?key|password|passphrase|passwd|secret|\bpsk\b|preshared|pre_shared|token|api_?key)')
SECRET_VALUE = re.compile(rb'-----BEGIN [A-Z0-9 ]*PRIVATE KEY|"kty"\s*:\s*"|openssh-key-v1|AGE-SECRET-KEY-')
PROBLEMS = {
    'no_algorithm': 'No algorithm named', 'unknown_category': 'Unknown category', 'unknown_asset': 'No asset has this name',
    'ambiguous_asset': 'Several assets have this name', 'bad_date': 'The date cannot be read',
    'unknown_value': 'Unknown purpose, state or confidence', 'not_authorized': 'No authorization covers it',
    'excluded': 'The asset is excluded', 'other_customer': 'The asset belongs to another customer',
}


@dataclass
class Parsed:
    facts: list = field(default_factory=list)            # (row number, Fact)
    problems: Counter = field(default_factory=Counter)
    warnings: list = field(default_factory=list)
    unused_columns: list = field(default_factory=list)
    is_cbom: bool = False


def _column(name):
    key = re.sub(r'[^a-z0-9]+', '_', str(name).strip().lower()).strip('_')
    return ALIASES.get(key, key)


def _choice(value, pairs, default):
    """The key for a key or a label; None when the value is not a choice."""
    text = str(value or '').strip().lower()
    if not text:
        return default
    return next((k for k, label in pairs if text in (k, label.lower(), k.replace('_', ' '))), None)


def _when(value):
    text = str(value or '').strip()
    if not text:
        return None
    try:
        moment = parse_datetime(text)
        day = None if moment else parse_date(text[:10])
    except ValueError:
        moment = day = None
    if moment is None and day is not None:
        moment = datetime(day.year, day.month, day.day)
    if moment is None:
        raise ValueError(text)
    return timezone.make_aware(moment) if timezone.is_naive(moment) else moment


class _Assets:
    def __init__(self, organization):
        self.names = {}
        for asset in Asset.objects.filter(organization=organization).only('pk', 'name', 'organization_id'):
            self.names.setdefault(asset.name.strip().lower(), []).append(asset)

    def find(self, name):
        """(asset, problem)"""
        name = str(name or '').strip().lower()
        if not name:
            return None, ''
        found = self.names.get(name, [])
        if len(found) == 1:
            return found[0], ''
        return None, 'ambiguous_asset' if found else 'unknown_asset'


def _algorithm(row):
    name, size = str(row.get('algorithm') or '').strip(), str(row.get('key_size') or '').strip()
    return f'{name}-{size}' if name and size.isdigit() and size not in name else name


def _row_fact(row, assets, number):
    asset, problem = assets.find(row.get('asset'))
    if problem:
        return problem
    algorithm = _algorithm(row)
    if not algorithm:
        return 'no_algorithm'
    category = _choice(row.get('category'), vocab.COLLECTION_CATEGORIES, None)
    if category is None:
        return 'unknown_category'
    chosen = [_choice(row.get(key), pairs, default) for key, pairs, default in (
        ('purpose', vocab.PURPOSES, 'unknown'), ('state', vocab.EVIDENCE_STATES, 'unknown'),
        ('confidence', vocab.CONFIDENCE, 'medium'), ('data_class', vocab.DATA_CLASSES, ''))]
    if None in chosen:
        return 'unknown_value'
    try:
        seen = _when(row.get('observed_at'))
    except ValueError:
        return 'bad_date'
    text = {key: str(row.get(key) or '').strip() for key in
            ('component', 'component_version', 'vendor', 'protocol', 'protocol_version')}
    return Fact(category=category, algorithm=algorithm, purpose=chosen[0], state=chosen[1], confidence=chosen[2],
                data_class=chosen[3], asset=asset, observed_at=seen, source_record=f'row {number}', **text)


def _read_table(filename, data, organization):
    table = read_upload(filename, data)
    names = {header: _column(header) for header in table.headers}
    if any(SECRET_COLUMN.search(name) for name in names.values()):
        raise FileRefused('A column looks like it holds passwords or keys. Remove it and try again.')
    if 'algorithm' not in names.values() or 'category' not in names.values():
        raise FileRefused('The file needs the columns "algorithm" and "category".')
    parsed = Parsed(warnings=list(table.warnings), unused_columns=[h for h, n in names.items() if n not in COLUMNS])
    _read_rows(parsed, table, names, organization)
    return parsed


def _read_rows(parsed, table, names, organization):
    assets = _Assets(organization)
    for number, raw in enumerate(table.rows, 2):
        fact = _row_fact({names[h]: v for h, v in raw.items() if h in names}, assets, number)
        if isinstance(fact, str):
            parsed.problems[fact] += 1
        else:
            parsed.facts.append((number, fact))


def _read_cbom(data, organization, options):
    try:
        bom = cbom.read(data)
    except cbom.BomRefused as exc:
        raise FileRefused(str(exc)) from exc
    asset = Asset.objects.filter(organization=organization, pk=options.get('asset') or 0).first()
    parsed = Parsed(warnings=list(bom.warnings), is_cbom=True)
    if bom.key_material_skipped:
        parsed.warnings.append(f'{bom.key_material_skipped} key material entries were skipped and not stored.')
    where = options.get('component', '')
    for number, item in enumerate(bom.components, 1):
        if not item.algorithm:
            continue
        parsed.facts.append((number, Fact(
            category=options.get('category') or 'software', algorithm=item.algorithm, purpose=item.purpose,
            state='supported', confidence='medium', asset=asset, component=where or item.name,
            component_version=item.version, vendor=item.vendor, protocol=item.protocol,
            protocol_version=item.protocol_version, source_record=item.ref)))
    if not parsed.facts:
        raise FileRefused('This file lists no cryptographic algorithms.')
    return parsed


def is_cbom(filename, data):
    return filename.lower().endswith('.json') and b'"bomFormat"' in data[:4096]


def _without_keys(parsed):
    """Looks again at what was read: inside a spreadsheet a key is compressed, so the raw file doesn't show it."""
    for _number, fact in parsed.facts:
        text = '\n'.join(value for value in vars(fact).values() if isinstance(value, str))
        if SECRET_VALUE.search(text.encode()):
            raise FileRefused('The file holds key material. Remove it and try again; nothing was stored.')
    return parsed


def parse(filename, data, organization, options=None):
    if SECRET_VALUE.search(data):
        raise FileRefused('The file holds key material. Remove it and try again; nothing was stored.')
    if is_cbom(filename, data):
        return _without_keys(_read_cbom(data, organization, options or {}))
    return _without_keys(_read_table(filename, data, organization))


def _allowed(organization, parsed, source):
    """Split the facts by the authorization registry, once per asset, category and class."""
    cache, now, good, refused = {}, timezone.now(), [], Counter()
    for number, fact in parsed.facts:
        key = (fact.asset.pk if fact.asset else None, fact.category, fact.data_class)
        if key not in cache:
            found = decide(organization.pk, source, fact.category, asset=fact.asset, data_class=fact.data_class)
            cache[key] = '' if found else found.reason
        reason = problem_with(fact, now) or cache[key]
        if reason:
            refused[reason] += 1
        else:
            good.append((number, fact))
    return good, refused


def preview(organization, parsed, source):
    good, refused = _allowed(organization, parsed, source)
    problems = parsed.problems + refused
    return {'ready': len(good), 'rows': [fact for _n, fact in good[:SHOWN]], 'warnings': parsed.warnings[:20],
            'unused': parsed.unused_columns[:20],
            'problems': [(PROBLEMS.get(k, k.replace('_', ' ').capitalize()), n) for k, n in problems.most_common()]}


def begin(organization, user, filename, data, options):
    """Read and stage a file; FileRefused when it cannot be used."""
    parsed = parse(filename, data, organization, options)
    source = 'cbom' if parsed.is_cbom else 'import'
    run = ImportRun.objects.create(organization=organization, source=source, filename=filename[-200:],
                                   sha256=hashlib.sha256(data).hexdigest(), options=options, created_by=user,
                                   stage_name=stage(data))
    return run


def reopen(run):
    """The parsed file of a waiting run, or None when it expired."""
    data = load_staged(run.stage_name)
    if data is None or hashlib.sha256(data).hexdigest() != run.sha256:
        return None
    return parse(run.filename, data, run.organization, run.options)


def drop(run, status, note=''):
    """End a file that still waits; False when someone is importing it, or it is done."""
    if not ImportRun.objects.filter(pk=run.pk, status=ImportRun.PREVIEW).update(status=status):
        run.refresh_from_db()
        return False
    finish(run, status, note=note)
    return True


def finish(run, status, counts=None, note=''):
    discard(run.stage_name)
    run.status, run.stage_name, run.note, run.finished_at = status, '', note[:300], timezone.now()
    run.counts = counts or {}
    run.save()
    return run


def apply(run):
    """Write the file's facts. Every fact is checked against the registry again."""
    try:
        parsed = reopen(run)
    except FileRefused as exc:
        return finish(run, ImportRun.FAILED, note=str(exc))
    if parsed is None:
        return finish(run, ImportRun.FAILED, note='The uploaded file has expired. Upload it again.')
    out = store(run.organization, [fact for _n, fact in parsed.facts], source=run.source)
    refused = parsed.problems + out.refused
    return finish(run, ImportRun.DONE, {'created': out.created, 'updated': out.updated, 'unchanged': out.unchanged,
                                        'refused': dict(refused)})


def take_rows(organization, rows, *, dry_run=False, source='import'):
    """Rows handed in through the API: the same columns, checks and authorization as a file.
    {'created', 'updated', 'unchanged', 'refused', 'problems'}; a dry run stores nothing."""
    if SECRET_VALUE.search(json.dumps(rows).encode()):
        raise FileRefused('The records hold key material. Nothing was stored.')
    parsed, assets = Parsed(), _Assets(organization)
    for number, row in enumerate(rows, 1):
        fact = _row_fact(row, assets, number)
        if isinstance(fact, str):
            parsed.problems[fact] += 1
        else:
            parsed.facts.append((number, fact))
    if dry_run:
        good, refused = _allowed(organization, parsed, source)
        counts, refused = {'ready': len(good)}, parsed.problems + refused
    else:
        out = store(organization, [fact for _n, fact in parsed.facts], source=source)
        counts = {'created': out.created, 'updated': out.updated, 'unchanged': out.unchanged}
        refused = parsed.problems + out.refused
    return {'dry_run': dry_run, **counts, 'refused': sum(refused.values()),
            'problems': [{'code': key, 'count': n, 'message': PROBLEMS.get(key, key)} for key, n in sorted(refused.items())]}


def confirm(run):
    """Apply a small file now; queue a large one for the scheduler. Only the
    first confirmation of a run counts."""
    parsed = reopen(run)
    if parsed is None:
        drop(run, ImportRun.FAILED, 'The uploaded file has expired. Upload it again.')
        return run
    small = len(parsed.facts) <= INLINE_LIMIT
    if _claim(run, ImportRun.PREVIEW, ImportRun.RUNNING if small else ImportRun.QUEUED) and small:
        return apply(run)
    return run


def _claim(run, before, after):
    """Move a run on; False when another request or worker was first."""
    claimed = ImportRun.objects.filter(pk=run.pk, status=before).update(status=after, started_at=timezone.now())
    run.refresh_from_db()
    return bool(claimed)


def run_queue(limit=5):
    # A worker that stopped halfway: applying the same file again changes nothing twice.
    ImportRun.objects.filter(status=ImportRun.RUNNING, started_at__lt=timezone.now() - STUCK).update(
        status=ImportRun.QUEUED)
    done = 0
    for run in ImportRun.objects.filter(status=ImportRun.QUEUED).select_related('organization').order_by('pk')[:limit]:
        if _claim(run, ImportRun.QUEUED, ImportRun.RUNNING):
            apply(run)
            done += 1
    return done


def template_csv():
    return ','.join(COLUMNS) + '\r\n'


def options_from(cleaned):
    return json.loads(json.dumps({'category': cleaned.get('category') or 'software',
                                  'asset': cleaned['asset'].pk if cleaned.get('asset') else None,
                                  'component': cleaned.get('component', '')}))


__all__ = ['FileRefused', 'apply', 'begin', 'confirm', 'options_from', 'preview', 'reopen', 'run_queue']
