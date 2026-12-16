"""152.6 browser check of the dashboard client locations map (static/js/dashboard_map.js).

Drives headless Chromium against an isolated demo instance (scripts/demo/demo_settings.py, DEMO_DIR), never a
deployment. Renders core/dashboard/_w_map.html from locations.dashboard_map.build_map for the first active
superuser in Global View, mounts it on an ordinary signed-in page through the module's own self-hosting path,
and checks: every mapped site is drawn (markers + cluster counts == the endpoint's mapped count), no style
attributes outside Leaflet's panes, the status filter, hover tooltip, click popup with actions, refresh keeps
the view and the marker elements, full screen, the remembered view is saved after a pan and forgotten by
reset, destroy removes Leaflet, no page or console errors, no horizontal overflow at 390 px. Writes widget
screenshots (dark and light, popup, hover, full screen, phone) to the output directory.

    export DEMO_DIR=/path/to/demo PYTHONPATH=scripts/demo:.
    python manage.py runserver 127.0.0.1:8137 --settings=demo_settings --noreload &
    DJANGO_ALLOW_ASYNC_UNSAFE=true DJANGO_SETTINGS_MODULE=demo_settings \
        python scripts/ux/dashboard_map_acceptance.py OUT_DIR [--base http://127.0.0.1:8137]

DJANGO_ALLOW_ASYNC_UNSAFE: the session and theme are written through the ORM while Playwright's sync API
runs its event loop; this is a local test script against the demo database only.
"""
import os
import pathlib
import sys
import django
django.setup()
from django.conf import settings
if not str(settings.DATABASES['default']['NAME']).startswith(os.environ.get('DEMO_DIR') or '//'):
    sys.exit('Refusing to run: the database is not the demo database under DEMO_DIR.')
from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.contrib.sessions.backends.db import SessionStore
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from acceptance_lib import make_session, set_theme  # noqa: E402
from locations.dashboard_map import build_map, gate_map
from playwright.sync_api import sync_playwright

BASE = sys.argv[sys.argv.index('--base') + 1] if '--base' in sys.argv else 'http://127.0.0.1:8137'
OUT = pathlib.Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
su = get_user_model().objects.filter(is_superuser=True, is_active=True).order_by('pk').first()
key = make_session(su, global_view=True)
from locations.models import DashboardMapView
DashboardMapView.objects.filter(user=su).delete()
rf = RequestFactory().get('/core/dashboard/')
rf.user = su
rf.session = SessionStore(key)
if not gate_map(rf):
    sys.exit('gate_map is false for the superuser in Global View (global map switched off?)')
ctx = build_map(rf, None, {'w': 14, 'h': 8, 'rows': 8}, {})
html = render_to_string('core/dashboard/_w_map.html', {'w': ctx, 'widget': {'key': 'map'}})
if 'style=' in html or '<script' in html:
    sys.exit('the widget fragment carries an inline style or script')
fails = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for theme in ('professional', 'default'):
        set_theme(su, theme)
        c = b.new_context(viewport={'width': 1400, 'height': 900})
        c.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': key, 'url': BASE}])
        pg = c.new_page()
        errs = []
        pg.on('pageerror', lambda e: errs.append(f'pageerror {e}'))
        pg.on('console', lambda m: errs.append(f'console {m.text}') if m.type == 'error' and 'tile.openstreetmap' not in m.text else None)
        pg.goto(BASE + '/locations/', wait_until='networkidle')
        pg.evaluate("""(h) => {
            const main = document.querySelector('#main-content') || document.querySelector('main') || document.body;
            main.innerHTML = '<div id="dmap-test" class="card p-2" data-test-host>' + h + '</div>';
            const t = document.getElementById('dmap-test'); t.style.height = '560px'; t.style.width = '820px';
            const s = document.createElement('script'); s.src = '/static/js/dashboard_map.js'; document.head.appendChild(s);
        }""", html)
        pg.wait_for_selector('[data-dashmap][data-dmap-ready="true"]', timeout=20000)
        pg.wait_for_timeout(2500)
        data = pg.evaluate("() => fetch('/locations/dashboard-map/data/', {credentials:'same-origin'}).then(r => r.json())")
        n_icons = pg.evaluate("() => document.querySelectorAll('.dmap-marker').length")
        n_clusters = pg.evaluate("() => Array.from(document.querySelectorAll('.dmap-cluster span')).reduce((a,e)=>a+parseInt(e.textContent,10),0)")
        print(theme, 'mapped', data['mapped'], 'missing', data['missing'], 'markers', n_icons, 'in clusters', n_clusters,
              'statuses', sorted({s['status'] for s in data['sites']}), 'sources', data['sources'])
        if n_icons + n_clusters != data['mapped']:
            fails.append(f'{theme}: markers drawn {n_icons}+{n_clusters} != mapped {data["mapped"]}')
        inline = pg.evaluate("() => Array.from(document.querySelectorAll('[data-dashmap] [style]')).filter(e => !e.closest('.leaflet-pane, .leaflet-control-container')).length")
        if inline:
            fails.append(f'{theme}: {inline} style attributes outside Leaflet panes')
        legend = pg.inner_text('.dmap-legend')
        count = pg.inner_text('[data-dmap-count]')
        print(' count text:', count.strip(), '| legend:', ' '.join(legend.split()))
        if theme == 'professional':
            # refresh keeps view and marker elements
            before = pg.evaluate("""() => { const m = document.querySelector('.dmap-marker'); if (m) m.__keep = 1;
                const c = document.querySelector('.leaflet-map-pane').style.transform; return c; }""")
            pg.evaluate("() => window.Clientst0rDashboardMap.refresh(document.querySelector('[data-dashmap]'))")
            pg.wait_for_timeout(1500)
            after = pg.evaluate("() => [document.querySelector('.leaflet-map-pane').style.transform, !!(document.querySelector('.dmap-marker')||{}).__keep]")
            if after[0] != before or (n_icons and not after[1]):
                fails.append(f'refresh changed view or rebuilt markers: {before} -> {after}')
            # filter: critical only
            pg.select_option('[data-dmap-filter]', 'healthy')
            pg.wait_for_timeout(800)
            nh = pg.evaluate("() => document.querySelectorAll('.dmap-marker').length + Array.from(document.querySelectorAll('.dmap-cluster span')).reduce((a,e)=>a+parseInt(e.textContent,10),0)")
            exp = sum(1 for s in data['sites'] if s['status'] == 'healthy')
            print(' filter healthy ->', nh, 'expected', exp)
            if nh != exp:
                fails.append(f'filter healthy shows {nh}, expected {exp}')
            pg.select_option('[data-dmap-filter]', 'all')
            pg.wait_for_timeout(800)
            # hover + popup
            if n_icons:
                pg.hover('.dmap-marker >> nth=0'); pg.wait_for_timeout(400)
                if not pg.query_selector('.dmap-tooltip'):
                    fails.append('no hover tooltip')
                pg.locator('[data-dashmap]').screenshot(path=str(OUT / 'map-hover-dark.png'))
                pg.click('.dmap-marker >> nth=0'); pg.wait_for_timeout(600)
                pop = pg.query_selector('.dmap-popup')
                if not pop:
                    fails.append('no popup on click')
                else:
                    print(' popup:', ' '.join(pop.inner_text().split())[:300])
                pg.locator('[data-dashmap]').screenshot(path=str(OUT / 'map-popup-dark.png'))
                pg.keyboard.press('Escape'); pg.evaluate("() => document.querySelector('.leaflet-popup-close-button') && document.querySelector('.leaflet-popup-close-button').click()")
            # fit / fullscreen controls
            pg.click('[data-dmap-ctl="full"]'); pg.wait_for_timeout(800)
            pg.screenshot(path=str(OUT / 'map-fullscreen-dark.png'))
            pg.click('[data-dmap-ctl="full"]'); pg.wait_for_timeout(500)
            # remembered view: pan, wait for save, reload host data
            box = pg.locator('[data-dmap-canvas]').bounding_box()
            pg.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
            pg.mouse.down(); pg.mouse.move(box['x'] + box['width'] / 2 + 120, box['y'] + box['height'] / 2 + 40, steps=8); pg.mouse.up()
            pg.wait_for_timeout(2500)
            v = pg.evaluate("() => fetch('/locations/dashboard-map/data/', {credentials:'same-origin'}).then(r => r.json()).then(d => d.view)")
            print(' saved view after pan:', v)
            if not v:
                fails.append('view not saved after pan')
            pg.click('[data-dmap-ctl="reset"]'); pg.wait_for_timeout(1500)
            v2 = pg.evaluate("() => fetch('/locations/dashboard-map/data/', {credentials:'same-origin'}).then(r => r.json()).then(d => d.view)")
            print(' view after reset:', v2)
            if v2:
                fails.append('reset did not forget the view')
            # destroy cleans up
            pg.evaluate("() => window.Clientst0rDashboardMap.destroy(document.querySelector('[data-dashmap]'))")
            left = pg.evaluate("() => document.querySelectorAll('[data-dashmap] .leaflet-container, .dmap-marker').length")
            if left:
                fails.append(f'destroy left {left} Leaflet elements')
            pg.evaluate("() => window.Clientst0rDashboardMap.mount(document.querySelector('[data-dashmap]'))")
            pg.wait_for_selector('.dmap-marker, .dmap-cluster', timeout=10000)
            pg.wait_for_timeout(2000)
        pg.locator('#dmap-test').screenshot(path=str(OUT / f'map-widget-{"dark" if theme == "professional" else "light"}.png'))
        if errs:
            fails.append(f'{theme}: console/page errors: {errs}')
        c.close()
    # narrow (phone)
    c = b.new_context(viewport={'width': 390, 'height': 844})
    c.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': key, 'url': BASE}])
    pg = c.new_page()
    pg.goto(BASE + '/locations/', wait_until='networkidle')
    pg.evaluate("""(h) => { const main = document.querySelector('#main-content') || document.querySelector('main') || document.body;
        main.innerHTML = '<div id="dmap-test" class="card p-2">' + h + '</div>'; document.getElementById('dmap-test').style.height = '480px';
        const s = document.createElement('script'); s.src = '/static/js/dashboard_map.js'; document.head.appendChild(s); }""", html)
    pg.wait_for_selector('[data-dashmap][data-dmap-ready="true"]', timeout=20000)
    pg.wait_for_timeout(2000)
    ov = pg.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
    if ov:
        fails.append('horizontal overflow at 390px')
    pg.locator('#dmap-test').screenshot(path=str(OUT / 'map-widget-phone-light.png'))
    c.close()
    b.close()
print('FAILS:', fails)
sys.exit(1 if fails else 0)
