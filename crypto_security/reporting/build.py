"""A report as plain data (158), and the files made from it."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from core.csv_safe import safe_row
from core.xlsx_safe import workbook_bytes

from ..models import ReportTemplate
from .base import DATASETS, MAX_ROWS, make_table
from .catalog import REPORTS, Block

INTERNAL_COLUMNS = frozenset({'Assigned to', 'Note', 'Person', 'Before', 'After', 'Vendor support', 'Approved by'})
MONEY = frozenset({'Price', 'Per month', 'Other one-time costs', 'One-time', 'New monthly costs', 'Known price', 'Short by',
                   'Budget', 'Planned costs', 'Actual costs', 'Difference in costs', 'Total', 'Known price in a year'})
METHOD = ('Every record is compared with the policy named above by fixed rules. The class of a finding says how urgent the '
          'work is under that policy; it is not the probability of an attack. Nothing was tested or scanned for this report: '
          'it rests on evidence that was collected or imported with an authorization.')
UNKNOWN = ('What is unknown is listed as unknown and never counted as meeting the policy. Missing evidence does not mean that '
           'there is no problem.')


@dataclass
class Plan:
    """What to build: a report of the catalog or a saved template."""
    key: str
    title: str
    blocks: tuple
    about: str = ''
    intro: str = ''
    disclaimer: str = ''
    needs: frozenset = field(default_factory=frozenset)


def _templates(organization):
    shared = ReportTemplate.objects.filter(organization=None)
    return shared if organization is None else shared | ReportTemplate.objects.filter(organization=organization)


def plan_for(key, organization=None):
    """The Plan of a catalog key ('r12') or a template ('t3'), or None. A template is shared, or this customer's own."""
    if key in REPORTS:
        report = REPORTS[key]
        return Plan(key, report.title, report.blocks, report.about, needs=report.needs)
    row = _templates(organization).filter(pk=int(key[1:])).first() if key[:1] == 't' and key[1:].isdecimal() else None
    if row is None:
        return None
    blocks = tuple(Block(b['dataset'], b.get('title', ''), tuple(b.get('columns', ())), (), b.get('limit') or 0)
                   for b in row.blocks if b.get('dataset') in DATASETS)
    needs = frozenset().union(*(DATASETS[b.dataset].needs for b in blocks))
    return Plan(key, row.name, blocks, intro=row.intro, disclaimer=row.disclaimer, needs=needs)


def _for_customer(block):
    """The block without columns for the own team; None when nothing is left of it."""
    names = block.columns or DATASETS[block.dataset].columns
    kept = tuple(name for name in names if name not in INTERNAL_COLUMNS and name != 'Customer')
    return replace(block, columns=kept) if kept else None


def _section(block, scope):
    table = make_table(block.dataset, scope, columns=block.columns, limit=block.limit or MAX_ROWS, **block.options())
    return {'title': block.title or DATASETS[block.dataset].title, 'intro': table.text,
            'tables': [{'header': table.header, 'rows': table.rows, 'empty': table.empty}]}


def _facts(scope):
    """Coverage and freshness of the evidence the report rests on."""
    records = [record for record, _result in scope.judged]
    days = [record.current.last_seen_at for record in records if record.current]
    expired = sum(record.current.fresh_until <= scope.now for record in records if record.current)
    return {'records': len(records), 'expired': expired,
            'newest': timezone.localtime(max(days)).strftime('%Y-%m-%d') if days else '',
            'oldest': timezone.localtime(min(days)).strftime('%Y-%m-%d') if days else ''}


def _evidence_text(facts):
    if not facts['records']:
        return 'There is no evidence at all, so this report can\'t say anything about the cryptography in use.'
    text = f'{facts["records"]} records, seen between {facts["oldest"]} and {facts["newest"]}.'
    return f'{text} The evidence of {facts["expired"]} has expired.' if facts['expired'] else text


def _period(scope):
    end = scope.end or scope.today
    return f'{scope.start} to {end}' if scope.start else f'Up to {end}'


def _head(plan, scope, meta):
    policies = sorted({f'{p.title}, {p.version}' for p in scope.profiles.values()})
    rows = [('Customer', meta['customer']), ('Site', meta['site']), ('Period', meta['period']),
            ('Made on', meta['generated_at']), ('Prepared by', meta['prepared_by']), ('Policy', '; '.join(policies)),
            ('Evidence', _evidence_text(_facts(scope))), ('Confidentiality', meta['notice'])]
    return {'title': 'About this report', 'kv': [[k, v] for k, v in rows if v],
            'paragraphs': [text for text in (plan.about, plan.intro) if text]}


NOTICES = {'internal': 'Internal. Not for distribution.', 'customer': 'Confidential. For the named customer only.'}


def build(plan, scope, *, audience='internal', site='', prepared_by=''):
    """The report as JSON-ready data."""
    now = timezone.localtime(scope.now)
    meta = {'title': plan.title, 'customer': scope.single.name if scope.single else f'{len(scope.orgs)} customers',
            'site': site, 'period_start': str(scope.start or ''), 'period_end': str(scope.end or scope.today),
            'period': _period(scope),
            'generated_at': f'{now:%Y-%m-%d %H:%M} {now.tzname()}', 'prepared_by': prepared_by, 'audience': audience,
            'notice': NOTICES[audience], 'direction_note': NOTICES[audience]}
    blocks = [_for_customer(block) for block in plan.blocks] if audience == 'customer' else plan.blocks
    sections = [_head(plan, scope, meta), *(_section(block, scope) for block in blocks if block)]
    sections.append({'title': 'Method and limits', 'paragraphs': [METHOD, UNKNOWN, *([plan.disclaimer] if plan.disclaimer else [])]})
    return {'meta': meta, 'sections': sections}


def digest(content):
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


# --- files -------------------------------------------------------------------------

def _tables(content):
    for section in content['sections']:
        for table in section.get('tables', ()):
            yield section['title'], table['header'], table['rows']


def _head_rows(content):
    return content['sections'][0]['kv']


def to_csv(content):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(safe_row([content['meta']['title']]))
    writer.writerows(safe_row(row) for row in _head_rows(content))
    for title, header, rows in _tables(content):
        writer.writerow([])
        writer.writerow(safe_row([title]))
        writer.writerow(safe_row(header))
        writer.writerows(safe_row(row) for row in rows)
    return out.getvalue().encode('utf-8-sig')


def _amount(value):
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return value


def to_xlsx(content):
    sheets = [('About', ['Report', content['meta']['title']], _head_rows(content))]
    for title, header, rows in _tables(content):
        money = {n for n, name in enumerate(header) if name in MONEY}
        sheets.append((title, header, [[_amount(v) if n in money else v for n, v in enumerate(row)] for row in rows]))
    return workbook_bytes(sheets)


def to_json(content):
    return json.dumps(content, indent=2, ensure_ascii=False).encode()


FORMATS = {'csv': ('text/csv; charset=utf-8', to_csv), 'json': ('application/json', to_json),
           'xlsx': ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', to_xlsx)}
