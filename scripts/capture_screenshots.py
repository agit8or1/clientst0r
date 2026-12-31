#!/usr/bin/env python3
"""Capture the documentation screenshot set from a running Clientst0r instance.

Reads ``scripts/screenshot_manifest.json`` and drives a real browser over the
real application. It never touches production: it refuses to run unless the
settings module it is given points at a database other than the one in the
project's normal settings, and it is designed to be pointed at the isolated
demo instance created by ``scripts/demo/setup_demo.py``.

What it does per entry
----------------------
* switches theme through the application's own toggle (POST to
  ``accounts:toggle_theme``) and waits until ``<html data-theme>`` reflects it,
  rather than injecting CSS — so what is captured is the shipped theme;
* waits for network idle, fonts, and any Leaflet tiles;
* suppresses animations and transient toasts;
* crops to where the page's own content ends, so no capture carries a slab of
  empty background;
* writes an optimised PNG.

Entry options beyond route / theme / user / organization: ``width`` /
``height`` (the window; phone layouts use 390 x 844), ``selector`` (crop
to that element, full width; ``"tight": true`` crops to its width too),
``pad``, ``extend_up``, ``max_h``, ``actions`` (fill / check / select / click
/ press / type / hover / wait_for before capture — nothing is submitted),
``wait_for_text``, ``local_storage`` (per-viewer preferences set before the
page loads, e.g. ``{"appnav.rail": "1"}`` for the icon rail),
``keep_open`` (an action opened a menu on purpose: keep focus, allow it to
stay open) and ``viewport_only`` (photograph the window as is, no crop). ``"user": ""``
captures signed out. ``annotate`` draws numbered callouts on the capture: a list of
``{"selector": css, "note": text}`` (optionally ``"label"`` to override the
number, ``"pad"`` around the outline). The outline and badge are an overlay
added just before the screenshot; the page itself is not changed. The notes
are the legend the guide prints under the image. ``text_replace`` is ``[[regex, replacement], ...]`` applied to the page's
visible text before capture. ``"system_settings": {field: value}`` sets SystemSetting
fields for the entries that share it (one pass each) and restores the old
values afterwards.

Usage
-----
    DEMO_DIR=/path/to/demo \\
    DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:. \\
    python scripts/capture_screenshots.py --out docs/images/github

    # a subset while iterating
    python scripts/capture_screenshots.py --out /tmp/shots --only tickets-light

Authentication uses a server-side Django session created for the manifest's
``user``; no password is typed and no credential is written to disk.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

DEFAULT_MANIFEST = pathlib.Path(__file__).resolve().parent / 'screenshot_manifest.json'


def add_style(page, css):
    """Add capture-only CSS. The app's content security policy refuses an inline
    <style>, so this uses the browser's style interface and leaves the policy on."""
    page.evaluate("""css => {
        const sheet = new CSSStyleSheet();
        sheet.replaceSync(css);
        document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
    }""", css)


def _bootstrap_django() -> None:
    root = os.environ.get('DEMO_ROOT') or str(pathlib.Path(__file__).resolve().parent.parent)
    sys.path.insert(0, root)
    sys.path.insert(0, os.path.join(root, 'scripts', 'demo'))
    os.chdir(root)
    # The isolated demo settings by default; guard_not_production() still
    # refuses anything that is not a demo SQLite database.
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'demo_settings')
    import django
    django.setup()


_bootstrap_django()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from core.models import Organization  # noqa: E402

# Styles applied to every page before capture. Deliberately limited to hiding
# transient chrome and stopping motion — nothing here changes the design being
# photographed.
CAPTURE_CSS = """
  *, *::before, *::after {
      animation-duration: 0s !important;
      animation-delay: 0s !important;
      transition-duration: 0s !important;
      scroll-behavior: auto !important;
  }
  .toast, .toast-container, #djDebug, .debug-toolbar,
  #pwa-install-prompt, .pwa-install-banner { display: none !important; }
  a.skip-link, .skip-link, .visually-hidden-focusable {
      position: absolute !important; width: 1px !important; height: 1px !important;
      overflow: hidden !important; clip: rect(0 0 0 0) !important;
  }
"""

# The address the demo is served from (http://127.0.0.1:<port>) is an
# artefact of the capture, not of the product. Absolute links a page prints
# (a status page's share link, the portal's effective URL) are shown with the
# demo's documented host instead. Only text, input values and hrefs that
# contain the capture origin change; nothing else on the page is touched.
DISPLAY_ORIGIN = 'https://desk.beaconmanaged.example'
REPLACE_ORIGIN_JS = """(shown) => {
    const origin = location.origin;
    const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
        if (n.nodeValue.includes(origin)) n.nodeValue = n.nodeValue.split(origin).join(shown);
    }
    document.querySelectorAll('input, textarea').forEach(el => {
        if (el.value && el.value.includes(origin)) el.value = el.value.split(origin).join(shown);
    });
}"""

TEXT_REPLACE_JS = """(pairs) => {
    const res = pairs.map(([p, r]) => [new RegExp(p, 'g'), r]);
    const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const nodes = [];
    for (let n = walk.nextNode(); n; n = walk.nextNode()) nodes.push(n);
    nodes.forEach(n => { let v = n.nodeValue; res.forEach(([re, r]) => { v = v.replace(re, r); }); n.nodeValue = v; });
}"""

CONTENT_HEIGHT_JS = """() => {
    const root = document.querySelector('main')
              || document.querySelector('.container, .container-fluid')
              || document.body;
    let bottom = 0;
    root.querySelectorAll('*').forEach(el => {
        if (el.closest('footer')) return;
        const st = getComputedStyle(el);
        if (st.visibility === 'hidden' || st.display === 'none') return;
        const r = el.getBoundingClientRect();
        if (r.width < 2 || r.height < 2) return;
        bottom = Math.max(bottom, r.bottom + window.scrollY);
    });
    return bottom || document.body.scrollHeight;
}"""


def guard_not_production() -> None:
    """Refuse to run against the project's normal database."""
    name = str(settings.DATABASES['default'].get('NAME', ''))
    engine = settings.DATABASES['default'].get('ENGINE', '')
    if 'sqlite' in engine and name and 'demo' not in name.lower():
        raise SystemExit(
            f'Refusing to run: DATABASES.default.NAME is {name!r}, which does not look\n'
            'like a demo database. Point DJANGO_SETTINGS_MODULE at the isolated demo\n'
            'settings (see scripts/demo/README.md).'
        )
    if 'mysql' in engine:
        raise SystemExit(
            'Refusing to run against a MySQL/MariaDB database — that is the production\n'
            'engine for this project. Use the isolated SQLite demo instance.'
        )


def make_session(username: str, org_name: str | None) -> str:
    User = get_user_model()
    user = User.objects.get(username=username)
    store = SessionStore()
    store['_auth_user_id'] = str(user.pk)
    store['_auth_user_backend'] = 'django.contrib.auth.backends.ModelBackend'
    store['_auth_user_hash'] = user.get_session_auth_hash()
    if org_name == 'GLOBAL':
        store['global_view_mode'] = True
    elif org_name:
        org = Organization.objects.get(name=org_name)
        store['current_organization_id'] = org.pk
        store['organization_id'] = org.pk
    device = user.totpdevice_set.first()
    if device:
        store['otp_device_id'] = f'otp_totp.totpdevice/{device.pk}'
    store.create()
    return store.session_key


# The dark palettes (accounts.context_processors.DARK_THEMES). Professional
# Dark is the default; the toggle switches between it and Default Blue.
DARK_THEMES = ('professional', 'dark', 'dracula', 'monokai')


def current_theme(page) -> str:
    """'dark' or 'light', read from the attribute the app actually sets."""
    theme = page.evaluate("document.documentElement.getAttribute('data-theme') || ''")
    return 'dark' if theme in DARK_THEMES else 'light'


def ensure_theme(page, base: str, want: str) -> None:
    """Switch theme through the application's own control, then verify.

    The toggle (in the account menu) posts to accounts:toggle_theme and the
    page reloads itself once the profile is saved; wait for that reload
    rather than racing it."""
    for _ in range(2):
        if current_theme(page) == want:
            return
        try:
            with page.expect_navigation(wait_until='networkidle', timeout=30000):
                page.evaluate("""() => {
                    const btn = document.querySelector('[data-action="toggleTheme"], button[onclick^="toggleTheme"]');
                    if (btn) btn.click();
                }""")
        except Exception:
            page.reload(wait_until='networkidle')
    if current_theme(page) != want:
        raise RuntimeError(f'theme did not settle on {want!r}')


# What a correctly rendered page looks like before it is photographed. A
# stylesheet that failed to load (a CDN hiccup) leaves the navigation as a bare
# list with every dropdown expanded — that is how a broken image once reached
# the README — so a capture that fails these checks is retried, then refused.
PAGE_READY_JS = """() => {
    const problems = [];
    for (const l of document.querySelectorAll('link[rel="stylesheet"]')) {
        if (!l.sheet) problems.push('stylesheet not applied: ' + l.href);
    }
    const probe = document.querySelector('.navbar .dropdown-menu');
    if (probe && !probe.classList.contains('show') && getComputedStyle(probe).display !== 'none') {
        problems.push('navigation dropdowns are not styled (Bootstrap CSS missing)');
    }
    const open = document.querySelectorAll('.dropdown-menu.show').length;
    if (open) problems.push(open + ' dropdown menu(s) open');
    const over = document.documentElement.scrollWidth - window.innerWidth;
    if (over > 1) problems.push('page is ' + over + 'px wider than the viewport');
    return problems;
}"""


def load_ready(page, url: str, failed: list[str], attempts: int = 3) -> None:
    """Load `url` until its stylesheets and scripts are in and nothing is open."""
    problems: list[str] = []
    for attempt in range(1, attempts + 1):
        failed.clear()
        page.goto(url, wait_until='networkidle', timeout=60000)
        page.keyboard.press('Escape')  # close anything a previous page left open
        problems = failed + page.evaluate(PAGE_READY_JS)
        if not problems:
            return
        print(f'    ! attempt {attempt}: ' + '; '.join(problems[:4]))
    raise RuntimeError('page did not render correctly: ' + '; '.join(problems[:4]))


ANNOTATE_JS = r"""(boxes) => {
    const old = document.getElementById('cs-annotations');
    if (old) old.remove();
    const layer = document.createElement('div');
    layer.id = 'cs-annotations';
    layer.style.cssText = 'position:absolute;left:0;top:0;width:0;height:0;z-index:2147483647;pointer-events:none';
    boxes.forEach((b) => {
        const box = document.createElement('div');
        box.style.cssText = `position:absolute;left:${b.x}px;top:${b.y}px;width:${b.w}px;height:${b.h}px;` +
            'border:3px solid #e11d48;border-radius:8px;' +
            'box-shadow:0 0 0 2px rgba(255,255,255,.85),0 0 14px rgba(225,29,72,.45)';
        const badge = document.createElement('div');
        badge.textContent = b.label;
        const bx = Math.max(2, Math.min(b.x - 13, document.documentElement.scrollWidth - 32));
        const by = Math.max(2, b.y - 13);
        badge.style.cssText = `position:absolute;left:${bx}px;top:${by}px;min-width:26px;height:26px;` +
            'padding:0 6px;border-radius:13px;background:#e11d48;color:#fff;' +
            'font:700 15px/26px system-ui,sans-serif;text-align:center;' +
            'box-shadow:0 0 0 2px #fff,0 2px 6px rgba(0,0,0,.35)';
        layer.appendChild(box);
        layer.appendChild(badge);
    });
    document.body.appendChild(layer);
}"""


def annotate(page, entry, clip=None) -> None:
    """Draw the entry's numbered callouts; fail if a target is missing.

    Targets are Playwright selectors (CSS, ``:has-text()``, ``text=``), so a
    button without an id can still be pointed at.
    """
    items = entry.get('annotate') or []
    if not items:
        return
    scroll = page.evaluate('() => [window.scrollX, window.scrollY]')
    boxes, missing = [], []
    for i, it in enumerate(items):
        loc = page.locator(it['selector']).first
        try:
            r = loc.bounding_box(timeout=3000)
        except Exception:
            r = None
        if not r or r['width'] < 2 or r['height'] < 2:
            missing.append(it['selector'])
            continue
        pad = it.get('pad', 4)
        boxes.append({'x': r['x'] + scroll[0] - pad, 'y': r['y'] + scroll[1] - pad,
                      'w': r['width'] + 2 * pad, 'h': r['height'] + 2 * pad,
                      'label': str(it.get('label') or i + 1)})
    if missing:
        raise RuntimeError('annotation target(s) not found: ' + ', '.join(missing))
    if clip is not None:
        # A callout outside the captured area would leave a gap in the legend.
        outside = [b['label'] for b in boxes
                   if b['y'] + b['h'] > clip['y'] + clip['height'] + 8 or b['y'] < clip['y'] - 8
                   or b['x'] + b['w'] > clip['x'] + clip['width'] + 8]
        if outside:
            raise RuntimeError('annotation(s) outside the capture: ' + ', '.join(outside))
    page.evaluate(ANNOTATE_JS, boxes)
    page.wait_for_timeout(150)


def capture(entry, page, base, out_dir, failed=None, defaults=None) -> pathlib.Path:
    url = base + entry['route']
    failed = [] if failed is None else failed
    defaults = defaults or {}
    width = entry.get('width', defaults.get('width', 1440))
    # Every entry starts from its own window size: a previous entry's crop
    # (or a phone-width entry) must not leak into the next page's layout.
    page.set_viewport_size({'width': width,
                            'height': entry.get('height', defaults.get('height', 1000))})
    # Per-viewer preferences the page reads from localStorage on load, e.g.
    # {"appnav.rail": "1"} for the icon rail. Cleared for entries without it.
    storage = entry.get('local_storage') or {}
    page.goto(base + '/health/', wait_until='domcontentloaded')
    page.evaluate("""(kv) => { try {
        localStorage.removeItem('appnav.rail');
        for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, v);
    } catch (e) {} }""", storage)
    load_ready(page, url, failed)
    if current_theme(page) != entry.get('theme', 'light'):
        ensure_theme(page, base, entry.get('theme', 'light'))
        load_ready(page, url, failed)
    add_style(page, CAPTURE_CSS)

    # Optional form input or clicks before capture, e.g. to show a conditional
    # field or open a panel. Nothing is submitted.
    for action in entry.get('actions', []):
        if 'fill' in action:
            page.fill(action['fill'], action['value'])
        elif 'check' in action:
            page.check(action['check'])
        elif 'select' in action:
            page.select_option(action['select'], action['value'])
        elif 'click' in action:
            # e.g. open the port editor; still nothing is submitted.
            page.locator(action['click']).first.click()
            page.wait_for_timeout(action.get('wait_ms', 800))
        elif 'press' in action:
            # A keyboard shortcut, e.g. Control+K for the command palette.
            page.keyboard.press(action['press'])
            page.wait_for_timeout(action.get('wait_ms', 600))
        elif 'type' in action:
            # Typed into whatever has focus (the palette's input), key by key
            # so the page's own input handlers run.
            page.keyboard.type(action['type'], delay=40)
            page.wait_for_timeout(action.get('wait_ms', 1200))
        elif 'wait_for' in action:
            page.wait_for_selector(action['wait_for'], timeout=action.get('timeout_ms', 15000))
        elif 'hover' in action:
            page.locator(action['hover']).first.hover()
            page.wait_for_timeout(action.get('wait_ms', 400))
    if entry.get('actions') and not entry.get('keep_open'):
        page.evaluate('() => document.activeElement && document.activeElement.blur()')

    page.evaluate(REPLACE_ORIGIN_JS, DISPLAY_ORIGIN)
    if entry.get('text_replace'):
        # [[regex, replacement], ...] over visible text, e.g. to drop the
        # demo checkout's branch name from the version line.
        page.evaluate(TEXT_REPLACE_JS, entry['text_replace'])

    for text in entry.get('wait_for_text', []):
        try:
            page.wait_for_selector(f'text={text}', timeout=20000)
        except Exception:
            print(f'    ! waited in vain for {text!r}')

    try:
        page.wait_for_function('document.fonts ? document.fonts.status === "loaded" : true',
                               timeout=8000)
    except Exception:
        pass
    page.wait_for_timeout(entry.get('settle_ms', 1600))
    late = page.evaluate(PAGE_READY_JS)
    if entry.get('keep_open'):
        # The entry opened a menu on purpose (Favorites, Recent, a flyout).
        late = [p for p in late if 'dropdown menu(s) open' not in p]
    if failed or late:
        raise RuntimeError('page changed before capture: ' + '; '.join((failed + late)[:4]))

    path = out_dir / f"{entry['name']}.png"

    if entry.get('viewport_only'):
        # Exactly the window as a person sees it (an open menu, the palette,
        # a phone layout): no resize, which would close an open flyout.
        annotate(page, entry)
        page.screenshot(path=str(path))
        return path

    if entry.get('selector'):
        # Crop to one region of a long page (e.g. the reply composer), with the
        # full width kept so the shot still reads as the application.
        el = page.locator(entry['selector']).first
        el.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        box = el.bounding_box()
        scroll_y = page.evaluate('window.scrollY')
        pad = entry.get('pad', 24)
        top = max(0, box['y'] + scroll_y - pad - entry.get('extend_up', 0))
        height = min(box['height'] + 2 * pad + entry.get('extend_up', 0), entry.get('max_h', 1400))
        left, clip_w = 0, width
        if entry.get('tight'):
            # A narrow card (e.g. a side column): crop to it horizontally too.
            left = max(0, box['x'] - pad)
            clip_w = min(width - left, box['width'] + 2 * pad)
        annotate(page, entry, {'x': left, 'y': top, 'width': clip_w, 'height': height})
        page.screenshot(path=str(path), full_page=True,
                        clip={'x': left, 'y': top, 'width': clip_w, 'height': height})
        return path

    height = int(page.evaluate(CONTENT_HEIGHT_JS)) + 28
    height = max(entry.get('min_h', 640), min(height, entry.get('max_h', 1400)))
    page.set_viewport_size({'width': width, 'height': height})
    page.wait_for_timeout(600)
    annotate(page, entry, {'x': 0, 'y': 0, 'width': width, 'height': height})

    page.screenshot(path=str(path),
                    clip={'x': 0, 'y': 0, 'width': width, 'height': height})
    return path


def optimise(path: pathlib.Path, max_width: int | None = None) -> None:
    """Quantise to a 256-colour palette — flat UI survives it, and it roughly
    thirds the file size. No dithering, which would fuzz small text."""
    from PIL import Image
    im = Image.open(path).convert('RGB')
    if max_width and im.width > max_width:
        im = im.resize((max_width, round(im.height * max_width / im.width)), Image.LANCZOS)
    im.quantize(colors=256, dither=Image.NONE).save(path, optimize=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--manifest', type=pathlib.Path, default=DEFAULT_MANIFEST)
    ap.add_argument('--out', type=pathlib.Path, required=True)
    ap.add_argument('--base', default=os.environ.get('DEMO_BASE', 'http://127.0.0.1:8099'))
    ap.add_argument('--only', nargs='*', help='capture just these manifest names')
    ap.add_argument('--no-optimise', action='store_true')
    args = ap.parse_args()

    guard_not_production()

    manifest = json.loads(args.manifest.read_text())
    entries = manifest['screenshots']
    if args.only:
        entries = [e for e in entries if e['name'] in set(args.only)]
        if not entries:
            raise SystemExit('no manifest entries matched --only')

    args.out.mkdir(parents=True, exist_ok=True)
    defaults = manifest.get('defaults', {})

    # Entries that need a system setting changed for the capture (e.g. the
    # update badge) run in their own pass, with the setting restored after.
    passes: dict[str, list] = {}
    for e in entries:
        passes.setdefault(json.dumps(e.get('system_settings') or {}, sort_keys=True), []).append(e)

    failures = []
    for overrides_json, pass_entries in passes.items():
        overrides = json.loads(overrides_json)
        saved = apply_system_settings(overrides)
        try:
            run_pass(pass_entries, defaults, args, failures)
        finally:
            apply_system_settings(saved)

    print(f'\n{len(entries) - len([f for f in failures if "FAILED" in f])}/{len(entries)} captured '
          f'into {args.out}')
    if failures:
        print('\nIssues:')
        for f in failures:
            print(' -', f)
        return 1
    return 0


def apply_system_settings(values: dict) -> dict:
    """Set SystemSetting fields for one capture pass; returns the old values."""
    if not values:
        return {}
    from core.models import SystemSetting
    s = SystemSetting.get_settings()
    old = {k: getattr(s, k) for k in values}
    for k, v in values.items():
        setattr(s, k, v)
    s.save(update_fields=list(values))
    return old


def run_pass(entries, defaults, args, failures) -> None:
    # Sessions are minted up front: Django's ORM refuses to run inside the
    # greenlet Playwright's sync API drives the browser from. A user of ""
    # captures signed out (e.g. the page a secure-message recipient sees).
    groups: dict[tuple, list] = {}
    for e in entries:
        key = (e.get('user', defaults.get('user', 'demo.tech')),
               e.get('organization', defaults.get('organization')))
        groups.setdefault(key, []).append(e)
    sessions = {key: make_session(*key) for key in groups if key[0]}

    with sync_playwright() as p:
        browser = p.chromium.launch(args=['--force-color-profile=srgb',
                                          '--font-render-hinting=none',
                                          '--hide-scrollbars'])
        # One context per (user, organization) so the session cookie matches.
        for key, group in groups.items():
            username, org_name = key
            ctx = browser.new_context(
                viewport={'width': defaults.get('width', 1440),
                          'height': defaults.get('height', 1000)},
                device_scale_factor=defaults.get('scale', 2),
                color_scheme='light',
            )
            if username:
                ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                                  'value': sessions[key],
                                  'domain': '127.0.0.1', 'path': '/'}])
            page = ctx.new_page()
            bad: list[str] = []
            # Requests that never got a response (blocked, reset, timed out)
            # for anything that shapes the page.
            failed: list[str] = []
            page.on('requestfailed', lambda r: failed.append(f'{r.resource_type} failed: {r.url} ({r.failure})')
                    if r.resource_type in ('stylesheet', 'script', 'font', 'document') else None)
            page.on('response', lambda r: bad.append(f'HTTP {r.status} {r.url}')
                    if r.status >= 400 else None)
            # Script errors and console errors on the captured page: a capture
            # must show the page working, so they are reported as failures.
            page.on('pageerror', lambda exc: bad.append(f'page error: {exc}'))
            page.on('console', lambda m: bad.append(f'console error: {m.text}')
                    if m.type == 'error' else None)
            for entry in group:
                bad.clear()
                try:
                    path = capture(entry, page, args.base, args.out, failed, defaults)
                    if not args.no_optimise:
                        optimise(path, entry.get('optimise_width'))
                    size_kb = path.stat().st_size // 1024
                    print(f"  {entry['name']:<34} {entry.get('theme','light'):<5} {size_kb:>5} KB")
                    for b in dict.fromkeys(bad):
                        print(f'    ! {b}')
                        failures.append(f"{entry['name']}: {b}")
                except Exception as exc:  # keep going; report at the end
                    print(f"  {entry['name']:<34} FAILED: {type(exc).__name__}: {exc}")
                    failures.append(f"{entry['name']}: FAILED: {exc}")
            ctx.close()
        browser.close()


if __name__ == '__main__':
    raise SystemExit(main())
