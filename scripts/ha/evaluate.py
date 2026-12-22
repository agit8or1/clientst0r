#!/usr/bin/env python3
"""Verdict of the HA failover test (roadmap 59.12): reads what the run recorded,
writes a Markdown report and exits 1 when a check fails.

    python evaluate.py --dir RUN_DIR [--report report.md]

RUN_DIR holds: events.jsonl (load_driver.py), timeline.json (epoch seconds:
start, web_kill, web_restart, stuck_claimed, runner_kill, end), access-a.log /
access-b.log (gunicorn access logs of the two hosts), sched-a.log, sched-b.log,
stuck.log (scheduler output, each line prefixed with an epoch timestamp),
db.json (lease and task rows after the run), state.json (seed state),
params.json (lease_seconds, loop_seconds, workers).

Web tolerance (stated in docs/HIGH_AVAILABILITY.md): at most one failed request
per load worker (a request in flight on the host when it was killed), and no
failure outside the window [web_kill - 2 s, web_kill + 15 s].
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime

checks = []


def check(cond, what, detail=''):
    checks.append((bool(cond), what, detail))
    return cond


def load_lines(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path) as f:
        for line in f:
            ts, _, text = line.rstrip('\n').partition(' ')
            try:
                out.append((float(ts), text))
            except ValueError:
                continue
    return out


ACCESS = re.compile(r'\[(\d{2}/\w{3}/\d{4}:\d{2}:\d{2}:\d{2} [+-]\d{4})\]')


def access_times(path):
    times = []
    if not os.path.exists(path):
        return times
    with open(path) as f:
        for line in f:
            m = ACCESS.search(line)
            if m:
                times.append(datetime.strptime(m.group(1), '%d/%b/%Y:%H:%M:%S %z').timestamp())
    return times


def count_between(times, lo, hi):
    return sum(1 for t in times if lo <= t < hi)


def web_checks(d, tl, params):
    events = [json.loads(l) for l in open(os.path.join(d, 'events.jsonl')) if l.strip()]
    a, b = access_times(os.path.join(d, 'access-a.log')), access_times(os.path.join(d, 'access-b.log'))
    kill, restart, end = tl['web_kill'], tl['web_restart'], tl['end']
    fails = [e for e in events if not e['ok']]
    logins = [e for e in events if e['kind'] == 'login']
    window = (kill - 2, kill + 15)
    outside = [e for e in fails if not (window[0] <= e['t'] <= window[1])]
    check(len(events) > 200, 'load ran', f'{len(events)} requests, {len(logins)} two-factor sign-ins')
    check(count_between(a, tl['start'], kill) > 0 and count_between(b, tl['start'], kill) > 0,
          'both hosts served traffic before the kill',
          f'host A {count_between(a, tl["start"], kill)}, host B {count_between(b, tl["start"], kill)}')
    check(count_between(a, kill + 1, restart) == 0, 'killed host A served nothing while down',
          f'{count_between(a, kill + 1, restart)} requests logged')
    after = [e for e in events if kill + 15 < e['t'] < restart]
    check(after and all(e['ok'] for e in after), 'every request succeeded on the surviving host',
          f'{len(after)} requests between kill+15 s and restart')
    check(count_between(a, restart + 5, end) > 0, 'host A rejoined after restart',
          f'{count_between(a, restart + 5, end)} requests')
    check(len(fails) <= params['workers'], f'failed requests within tolerance (<= {params["workers"]})',
          f'{len(fails)} failed: ' + '; '.join(f"{e['kind']} {e['path']} {e.get('status')} {e.get('error')}"
                                               for e in fails[:10]))
    check(not outside, 'no failure outside the kill window', f'{len(outside)} outside')
    login_fails = [e for e in logins if not e['ok']]
    check(len([e for e in login_fails if not (window[0] <= e['t'] <= window[1])]) == 0,
          'no failed sign-in outside the kill window', f'{len(login_fails)} failed sign-ins in total')
    lost = [e for e in events if e.get('error') == 'sent to login (session lost)']
    check(not lost, 'no session lost (sessions shared through the database)', f'{len(lost)}')
    return {'requests': len(events), 'logins': len(logins), 'failed': len(fails), 'failed_logins': len(login_fails),
            'host_a_before': count_between(a, tl['start'], kill), 'host_b_before': count_between(b, tl['start'], kill),
            'host_b_while_a_down': count_between(b, kill, restart),
            'host_a_after_restart': count_between(a, restart, end)}


def _runs(lines, names):
    """(time, task_type) for every 'Running: <display>' line."""
    rev = {v: k for k, v in names.items()}
    out = []
    for t, text in lines:
        m = re.search(r'Running: (.+)$', text)
        if m and m.group(1).strip() in rev:
            out.append((t, rev[m.group(1).strip()]))
    return out


def scheduler_checks(d, tl, params, state, db):
    names = state['ha_tasks']
    a, b = load_lines(os.path.join(d, 'sched-a.log')), load_lines(os.path.join(d, 'sched-b.log'))
    stuck = load_lines(os.path.join(d, 'stuck.log'))
    claimed_line = next((text for _, text in stuck if text.startswith('STUCK-IN ')), '')
    claimed = claimed_line.split(' ', 1)[1] if claimed_line else None
    holder_line = next((text for _, text in reversed(stuck) if "Lease 'scheduler' held by" in text), '')
    stuck_holder = holder_line.rsplit(' ', 1)[-1] if holder_line else None
    held_from, kill = tl['stuck_claimed'], tl['runner_kill']
    ttl, loop = params['lease_seconds'], params['loop_seconds']

    check(claimed and stuck_holder, 'runner A took the lease and hung in a task',
          f'claimed {claimed}, holder {stuck_holder}')
    b_during = [(t, x) for t, x in b if held_from + 2 <= t <= kill]
    b_ran_during = [x for _, x in b_during if "Lease 'scheduler' held by" in x]
    check(any('Standby' in x for _, x in b_during) and not b_ran_during,
          'runner B stood by while the hung runner renewed its lease',
          f'{kill - held_from:.0f} s held (lease {ttl} s), B standby lines {sum("Standby" in x for _, x in b_during)}, '
          f'B runs {len(b_ran_during)}')
    takeover = next((t for t, x in b if t > kill and "Lease 'scheduler' held by" in x), None)
    delay = (takeover - kill) if takeover else None
    check(takeover is not None and delay <= ttl + loop + 30,
          f'runner B took over after the lease expired (<= {ttl + loop + 30} s)',
          f'{delay:.1f} s after SIGKILL' if delay is not None else 'no takeover')
    lease = next((row for row in db['leases'] if row['name'] == 'scheduler'), {})
    check(lease.get('takeovers', 0) >= 1 and lease.get('taken_over_from') == stuck_holder,
          'lease row records the takeover from the killed runner',
          f"takeovers {lease.get('takeovers')}, taken over from {lease.get('taken_over_from')} "
          f"at {lease.get('taken_over_at')}")
    after_claim = [(t, x) for t, x in _runs(a + b, names) if t > held_from]
    handover = None
    if claimed in names:
        task = db['tasks'].get(claimed, {})
        # 59.17: the claimed task is handed over once the killed runner's lease
        # expired and its claim was not renewed for one lease lifetime: never
        # while it was alive (before the kill), exactly once after it.
        before_kill = [x for t, x in after_claim if x == claimed and t <= kill]
        reruns = sorted(t for t, x in after_claim if x == claimed and t > kill)
        handover = round(reruns[0] - kill, 1) if reruns else None
        check(not before_kill and reruns and handover <= 2 * ttl + loop + 30
              and task.get('claimed_by') != stuck_holder,
              'the task the killed runner claimed was handed over after its lease expired, never before',
              f"{claimed}: runs while the runner lived {len(before_kill)}, runs after the kill {len(reruns)}, "
              f"first {handover} s after SIGKILL (limit {2 * ttl + loop + 30} s); claimed by "
              f"{task.get('claimed_by') or '-'} now, status {task.get('last_status')} "
              f"(the stale-run window would have been {db.get('stale_run_minutes')} min)")
    runs = _runs(a + b, names)
    gaps = {}
    for task_type in names:
        ts = sorted(t for t, x in runs if x == task_type)
        gaps[task_type] = (len(ts), min((y - x for x, y in zip(ts, ts[1:])), default=None))
    too_close = {k: v for k, v in gaps.items() if v[1] is not None and v[1] < 50}
    check(not too_close and sum(v[0] for v in gaps.values()) > 3,
          'no task ran twice: every 1-minute task at least 50 s apart across both runners',
          ', '.join(f'{k}: {n} runs, min gap {g:.0f} s' if g is not None else f'{k}: {n} runs'
                    for k, (n, g) in gaps.items()))
    runners = {'A': sum("Lease 'scheduler' held by" in x for _, x in a),
               'B': sum("Lease 'scheduler' held by" in x for _, x in b)}
    check(runners['A'] > 0 and runners['B'] > 0, 'both runners held the lease at some point', str(runners))
    return {'claimed_task': claimed, 'takeover_seconds': round(delay, 1) if delay is not None else None,
            'handover_seconds': handover,
            'lease_seconds': ttl, 'runs_per_task': {k: v[0] for k, v in gaps.items()}, 'lease_runs': runners}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', required=True)
    ap.add_argument('--report')
    args = ap.parse_args()
    d = args.dir
    load = lambda name: json.load(open(os.path.join(d, name)))  # noqa: E731
    tl, params, state, db = load('timeline.json'), load('params.json'), load('state.json'), load('db.json')
    web = web_checks(d, tl, params)
    sched = scheduler_checks(d, tl, params, state, db)
    failed = [c for c in checks if not c[0]]
    lines = ['## HA failover test (roadmap 59.12)', '',
             f"Result: **{'PASS' if not failed else 'FAIL'}** ({len(checks) - len(failed)}/{len(checks)} checks)", '',
             '| Check | Result | Detail |', '|---|---|---|']
    lines += [f"| {w} | {'ok' if ok else 'FAIL'} | {det} |" for ok, w, det in checks]
    lines += ['', '```json', json.dumps({'web': web, 'scheduler': sched, 'params': params}, indent=2), '```']
    report = '\n'.join(lines) + '\n'
    print(report)
    if args.report:
        with open(args.report, 'w') as f:
            f.write(report)
    with open(os.path.join(d, 'result.json'), 'w') as f:
        json.dump({'pass': not failed, 'web': web, 'scheduler': sched,
                   'checks': [{'ok': ok, 'check': w, 'detail': det} for ok, w, det in checks]}, f, indent=2)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
