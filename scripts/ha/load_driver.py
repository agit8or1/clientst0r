#!/usr/bin/env python3
"""Continuous signed-in traffic through the load balancer (roadmap 59.12 failover test).

    python load_driver.py --base http://127.0.0.1:8080 --state state.json \
        --events events.jsonl --stop-file /tmp/stop [--workers 6] [--max-seconds 900]

Each worker signs in as its own user (password, then a TOTP code: two-factor
sign-in, like a browser), then for one TOTP step (~30 s) keeps requesting pages
that read the database and the shared upload storage, then signs in again with
a fresh session. Every request is one JSON line in --events:
{t, worker, kind, path, status, ok, error}. A failure is a connection error, a
5xx, an unexpected status, or a signed-in request sent back to the login page
(a lost session). Only needs `requests`. Disposable data only.
"""
import argparse
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'upgrade_rehearsal'))
from http_smoke import Browser, served, totp  # noqa: E402

_lock = threading.Lock()


def record(out, **event):
    event['t'] = round(time.time(), 3)
    with _lock:
        out.write(json.dumps(event) + '\n')
        out.flush()


def timed(out, worker, kind, path, fn, expect):
    try:
        r = fn()
    except Exception as exc:  # connection refused/reset, timeout
        record(out, worker=worker, kind=kind, path=path, status=None, ok=False, error=type(exc).__name__)
        return None
    loc = r.headers.get('Location', '')
    ok, error = expect(r)
    if ok and ('/account/login' in loc or 'two_factor' in loc):
        ok, error = False, 'sent to login (session lost)'
    record(out, worker=worker, kind=kind, path=path, status=r.status_code, ok=ok, error=error)
    return r


def _status_in(*codes):
    return lambda r: (r.status_code in codes, None if r.status_code in codes else f'status {r.status_code}')


def sign_in(out, worker, browser, user, password, last_step):
    # One TOTP code per 30 s step per device: wait for a step this user has not used.
    while int(time.time() // 30) <= last_step or 30 - (time.time() % 30) < 3:
        time.sleep(0.5)
    step = int(time.time() // 30)
    t0 = time.time()
    try:
        browser.get('/account/login/')
        browser.post('/account/login/', {
            'csrfmiddlewaretoken': browser.csrf(), 'login_view-current_step': 'auth',
            'auth-username': user['username'], 'auth-password': password})
        browser.post('/account/login/', {
            'csrfmiddlewaretoken': browser.csrf(), 'login_view-current_step': 'token',
            'token-otp_token': totp(user['totp_key'], t=step * 30 + 1)})
        ok, r = browser.logged_in()
        record(out, worker=worker, kind='login', path='/account/login/', status=r.status_code, ok=ok,
               error=None if ok else f'not signed in ({r.status_code} {r.headers.get("Location", "")})',
               seconds=round(time.time() - t0, 3))
    except Exception as exc:
        ok = False
        record(out, worker=worker, kind='login', path='/account/login/', status=None, ok=False,
               error=type(exc).__name__, seconds=round(time.time() - t0, 3))
    return ok, step


def work(out, worker, args, state, stop):
    user = state['ha_users'][worker]
    att = next(a for a in state['attachments'] if a['org'] == 'a' and a['name'].endswith('.txt'))
    vault = next(v for v in state['vault'] if v['org'] == 'a')
    org_a = state['orgs']['a']['id']
    last_step = -1
    while not stop():
        b = Browser(args.base)
        ok, last_step = sign_in(out, worker, b, user, state['password'], last_step)
        if not ok:
            continue
        timed(out, worker, 'get', '/accounts/switch/',
              lambda: b.get(f'/accounts/switch/{org_a}/', allow_redirects=False), _status_in(200, 302))
        until = time.time() + 28
        while time.time() < until and not stop():
            timed(out, worker, 'get', '/core/dashboard/',
                  lambda: b.get('/core/dashboard/', allow_redirects=False), _status_in(200))
            timed(out, worker, 'get', '/files/serve/',
                  lambda: b.get(f"/files/serve/{att['id']}/", allow_redirects=False),
                  lambda r: (served(r, att), None if served(r, att) else f'file not served ({r.status_code})'))
            timed(out, worker, 'get', '/vault/<id>/',
                  lambda: b.get(f"/vault/{vault['id']}/", allow_redirects=False),
                  lambda r: (r.status_code == 200 and vault['title'] in r.text, f'status {r.status_code}'))
            time.sleep(args.pause)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True)
    ap.add_argument('--state', required=True)
    ap.add_argument('--events', required=True)
    ap.add_argument('--stop-file', required=True)
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--pause', type=float, default=0.2)
    ap.add_argument('--max-seconds', type=int, default=1800)
    args = ap.parse_args()
    with open(args.state) as f:
        state = json.load(f)
    if args.workers > len(state['ha_users']):
        sys.exit(f"{args.workers} workers but only {len(state['ha_users'])} HA users seeded")
    started = time.time()

    def stop():
        return os.path.exists(args.stop_file) or time.time() - started > args.max_seconds

    with open(args.events, 'a') as out:
        threads = [threading.Thread(target=work, args=(out, i, args, state, stop), daemon=True)
                   for i in range(args.workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    print(f'load driver stopped after {time.time() - started:.0f}s')


if __name__ == '__main__':
    main()
