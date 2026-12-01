"""Feature bullets in docs/ROADMAP.md and docs/ROADMAP_HISTORY.md (standard library only).

A feature is a top-level list item ("- " at column 0) inside a phase section that carries a status annotation
such as *(shipped vX.Y.Z)*, *(partial — …)* or *(planned)*, or a "### Sub-phase N.M" heading. Its id is the bold
"**N.M" at the start of the item, the sub-phase number, or an inline marker <!-- f:N.M --> (invisible when
rendered) for items written without a number. `assign_ids()` adds the marker to items that have none.
"""
from __future__ import annotations

import re

PHASE_RE = re.compile(r'^(?:##|###)\s+Phase\s+(\d+)\b', re.M)
STATUS_RE = re.compile(r'\*\((?:\d+(?:\.\d+)?[a-z]?\s*[—–-]\s*)?'
                       r'(shipped|partial|planned|in progress|blocked|deferred|dropped|moved|re-scoped|verify)\b',
                       re.I)
BOLD_ID_RE = re.compile(r'^- \*\*(\d+\.\d+[a-z]?)\s')
MARK_RE = re.compile(r'<!-- f:(\d+\.\d+[a-z]?) -->')
SUBPHASE_RE = re.compile(r'^#{3,4}\s+Sub-phase\s+(\d+\.\d+[a-z]?)\b(.*)$')


def _phase_spans(text: str):
    """[(phase number, start, end)] for each phase section; a section ends at the next phase header or at a
    level-2 heading that is not a phase."""
    heads = [(m.start(), m.group(1)) for m in PHASE_RE.finditer(text)]
    stops = sorted({m.start() for m in re.finditer(r'^## (?!#)', text, re.M)})
    spans = []
    for i, (pos, num) in enumerate(heads):
        nxt = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        later = [s for s in stops if pos < s < nxt]
        spans.append((num, pos, later[0] if later else nxt))
    return spans


def _items(section: str, base: int):
    """Top-level list items: (start offset, end offset, text) with absolute offsets."""
    out = []
    lines = section.split('\n')
    pos = 0
    cur = None
    for line in lines:
        start = pos
        pos += len(line) + 1
        if line.startswith('- '):
            if cur:
                out.append(cur)
            cur = [base + start, base + start + len(line), line]
        elif cur and line.startswith((' ', '\t')) and line.strip():
            cur[1] = base + start + len(line)
            cur[2] += '\n' + line
        else:
            if cur:
                out.append(cur)
            cur = None
    if cur:
        out.append(cur)
    return out


def _title(item: str) -> str:
    first = item.split('\n')[0][2:]
    first = MARK_RE.sub('', first)
    m = re.match(r'\*\*(?:\d+\.\d+[a-z]?\s+)?(.+?)\*\*', first)
    t = m.group(1) if m else re.split(r'\s*\*\(', first)[0]
    return re.sub(r'\s+', ' ', t.replace('`', '')).strip(' —:-')[:160]


def _status(item: str) -> str:
    kinds = [k.lower() for k in STATUS_RE.findall(item)]
    if not kinds:
        return ''
    if all(k == 'shipped' for k in kinds):
        return 'shipped'
    for k in ('dropped', 'moved', 're-scoped', 'deferred', 'blocked'):
        if kinds[0] == k:
            return k
    if 'shipped' in kinds or 'partial' in kinds or 'in progress' in kinds:
        return 'partial'
    return kinds[0]


def features(text: str, source: str) -> list[dict]:
    """Every feature in one file: {id, phase, title, status, source, explicit} (explicit: the id is in the text)."""
    out = []
    for num, a, b in _phase_spans(text):
        section = text[a:b]
        for s, e, item in _items(section, a):
            if not STATUS_RE.search(item):
                continue
            m = BOLD_ID_RE.match(item) or MARK_RE.search(item.split('\n')[0])
            out.append({'id': m.group(1) if m else None, 'phase': num, 'title': _title(item),
                        'status': _status(item), 'source': source, 'offset': s, 'line_end': text.find('\n', s)})
        for m in re.finditer(r'^#{3,4}\s+Sub-phase\s+(\d+\.\d+[a-z]?)\b(.*)$', section, re.M):
            out.append({'id': m.group(1), 'phase': num, 'title': re.sub(r'\*\(.*', '', m.group(2)).strip(' —'),
                        'status': _status(m.group(2)) or 'shipped', 'source': source, 'offset': a + m.start(),
                        'line_end': None})
    return out


def _key(fid: str):
    major, minor = fid.split('.', 1)
    n = re.match(r'(\d+)(.*)', minor)
    return (int(major), int(n.group(1)), n.group(2))


def assign_ids(roadmap: str, history: str) -> tuple[str, str, int]:
    """Give every feature without an id the next free number in its phase (across both files), as an inline
    <!-- f:N.M --> marker at the end of the item's first line. Returns the new texts and how many were added."""
    feats = features(roadmap, 'roadmap') + features(history, 'history')
    used = {}
    for f in feats:
        if f['id']:
            used.setdefault(f['phase'], set()).add(f['id'])
    nxt = {}
    for ph, ids in used.items():
        nxt[ph] = max((_key(i)[1] for i in ids if i.split('.')[0] == ph), default=0)
    texts = {'roadmap': roadmap, 'history': history}
    added = 0
    for src in ('roadmap', 'history'):
        missing = [f for f in features(texts[src], src) if not f['id']]
        for f in sorted(missing, key=lambda x: x['offset'], reverse=True):
            pass
        # Number in document order, insert from the end so offsets stay valid.
        order = sorted(missing, key=lambda x: x['offset'])
        ids = {}
        for f in order:
            nxt[f['phase']] = nxt.get(f['phase'], 0) + 1
            ids[f['offset']] = f"{f['phase']}.{nxt[f['phase']]}"
        t = texts[src]
        for f in sorted(order, key=lambda x: x['offset'], reverse=True):
            end = f['line_end'] if f['line_end'] not in (None, -1) else len(t)
            t = t[:end] + f' <!-- f:{ids[f["offset"]]} -->' + t[end:]
            added += 1
        texts[src] = t
    return texts['roadmap'], texts['history'], added


def all_features(roadmap: str, history: str) -> list[dict]:
    """Every feature, the roadmap file winning over the history file for the same id; ids must be unique per file."""
    seen = {}
    for f in features(history, 'history') + features(roadmap, 'roadmap'):
        seen[f['id']] = f
    return sorted(seen.values(), key=lambda f: _key(f['id']) if f['id'] else (0, 0, ''))


def main() -> int:
    """Give unnumbered roadmap items an id (<!-- f:N.M -->) and list features the inventory does not cover yet."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    rp, hp = root / 'docs' / 'ROADMAP.md', root / 'docs' / 'ROADMAP_HISTORY.md'
    roadmap, history, added = assign_ids(rp.read_text(encoding='utf-8'), hp.read_text(encoding='utf-8'))
    if added:
        rp.write_text(roadmap, encoding='utf-8')
        hp.write_text(history, encoding='utf-8')
        print(f'{added} feature id(s) added')
    inv_path = root / 'docs' / 'feature-inventory.json'
    have = set(json.loads(inv_path.read_text(encoding='utf-8')).get('features', {})) if inv_path.exists() else set()
    missing = [f for f in all_features(roadmap, history) if f['id'] not in have]
    for f in missing:
        print(f'needs an inventory entry: {f["id"]} ({f["status"]}) {f["title"]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
