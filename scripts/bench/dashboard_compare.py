"""Markdown tables from dashboard_bench.py JSON results (one or a before/after pair).

    python scripts/bench/dashboard_compare.py before.json [after.json]
"""
import json
import sys


def _load(p):
    with open(p) as f:
        return json.load(f)


def _rows(res):
    out = {}
    for v in res['views']:
        lab = v['label']
        p = v['page']
        out[(lab, 'page')] = p
        for w in v.get('widgets', []):
            out[(lab, 'widget:' + w['key'])] = w
        for k, e in v.get('endpoints', {}).items():
            if 'median_ms' in e:
                out[(lab, k)] = e
    return out


def _fmt(e):
    if e is None:
        return '-'
    s = f"{e.get('median_ms')} ms / {e.get('queries')} q / {e.get('sql_ms')} ms SQL / {e.get('peak_mb')} MB"
    if e.get('status') != 200:
        s += f" (HTTP {e.get('status')})"
    if 'cold_ms' in e:
        s += f" / cold {e['cold_ms']} ms {e.get('cold_queries')} q"
    if 'sites' in e:
        s += f" / {e['bytes']} B ({e.get('gzip_bytes')} B gz), {e['sites']} sites"
    return s


def main(argv):
    a = _load(argv[0])
    b = _load(argv[1]) if len(argv) > 1 else None
    ra, rb = _rows(a), (_rows(b) if b else {})
    m = a['meta']
    print(f"Dataset: {m['clients']} clients, {m['sites']} sites, {m['tickets']} tickets, {m['rmm_devices']} RMM "
          f"devices, {m['health_snapshots']} health snapshots, {m['size_mb']} MB; load {m['load_average']}\n")
    print('| view | measure | before | after |' if b else '| view | measure | result |')
    print('|---|---|---|---|' if b else '|---|---|---|')
    for key in ra:
        if b:
            print(f'| {key[0]} | {key[1]} | {_fmt(ra[key])} | {_fmt(rb.get(key))} |')
        else:
            print(f'| {key[0]} | {key[1]} | {_fmt(ra[key])} |')
    for v in (b or a)['views'][:1]:
        t = v.get('static', {}).get('totals', {})
        print(f"\nInitial static ({'after' if b else 'run'}): JS {t.get('js')}, CSS {t.get('css')}; "
              f"map lazy: {v.get('map_lazy_assets')}; refresh: {v.get('refresh')}")


if __name__ == '__main__':
    main(sys.argv[1:])
