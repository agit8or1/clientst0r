/*
 * Dashboard host (Phase 152): the 24-column widget grid (GridStack,
 * static/vendor/gridstack), edit mode, the refresh scheduler, the figures
 * row and the widget module registry.
 *
 * Every widget body is an HTML fragment from /core/dashboard/widget/<key>/
 * (?w=&h= the cell's size in grid units, ?settings= its options), which
 * re-runs the widget's permission check on the server; nothing here decides
 * what a user may see.
 *
 * Widget modules (scripts of their own, loaded after this one):
 *
 *   window.Clientst0rDashboard.register(key, {
 *       mount(el, ctx),    // after the body is inserted (el = .dash-w-body)
 *       resize(el, size),  // after a resize, move, full screen or sidebar change
 *       refresh(el, ctx),  // on the refresh schedule; when absent the host
 *                          // fetches the fragment again (destroy, swap, mount)
 *       destroy(el)        // before the body is replaced or the widget removed
 *   })
 *
 * ctx = {key, article, size: {w, h}, settings, reload(), saveSettings(obj)}.
 * Modules must be idempotent: mount may run again on a new body.
 *
 * Refresh: each widget's data-refresh (seconds) and the figures row (one
 * request for every figure and the daily summary) are refreshed while the
 * tab is visible; nothing runs while it is hidden, in edit mode, while a
 * widget's menu is open, or while a request for it is still running. A
 * failed refresh keeps the last content and says since when it is stale.
 *
 * Layout: positions and sizes are edited only on the 24-column grid (a
 * window at least 1024px wide); smaller windows show the same layout in 12
 * columns or one column and never save it. The grid's row height follows the
 * window so the default layout fits the screen; a taller layout scrolls.
 */
(function () {
    'use strict';

    var root = document.getElementById('dash');
    if (!root) return;

    var COLS = parseInt(root.getAttribute('data-columns'), 10) || 24;
    var widgetUrl = root.getAttribute('data-widget-url');
    var settingsUrl = root.getAttribute('data-settings-url');
    var kpisUrl = root.getAttribute('data-kpis-url');
    var saveUrl = root.getAttribute('data-save-url');
    var roleUrl = root.getAttribute('data-role-url');
    var kpiRefresh = (parseInt(root.getAttribute('data-kpi-refresh'), 10) || 0) * 1000;
    var gridEl = document.getElementById('dash-grid');
    var layoutDoc = {};
    try {
        var src = document.getElementById('dash-layout');
        layoutDoc = JSON.parse(src ? src.textContent : '{}') || {};
    } catch (e) { layoutDoc = {}; }

    var modules = {};
    var states = new WeakMap();
    var editing = false;
    var grid = null;

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) return meta.content;
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function esc(value) {
        return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
            return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
        });
    }

    function safeUrl(u) {
        // Links built here point only to paths on this site.
        return (typeof u === 'string' && u.charAt(0) === '/' && u.charAt(1) !== '/') ? u : '#';
    }

    function hhmm(d) {
        return d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
    }

    function stateOf(article) {
        var s = states.get(article);
        if (!s) {
            s = {inflight: null, last: 0, mounted: false, failedSince: 0};
            states.set(article, s);
        }
        return s;
    }

    function articles() {
        return Array.prototype.slice.call(root.querySelectorAll('#dash-grid .dash-w[data-key]'));
    }

    function itemOf(article) { return article ? article.closest('.grid-stack-item') : null; }

    function settingsOf(article) {
        try { return JSON.parse(article.getAttribute('data-settings') || '{}') || {}; } catch (e) { return {}; }
    }

    function sizeOf(article) {
        if (article.classList.contains('is-expanded')) return {w: COLS, h: 16};
        var item = itemOf(article);
        var n = item && item.gridstackNode;
        if (n && grid && grid.getColumn() === COLS) return {w: n.w, h: n.h};
        return {
            w: parseInt(item && item.getAttribute('gs-w'), 10) || 8,
            h: parseInt(item && item.getAttribute('gs-h'), 10) || 5
        };
    }

    function urlFor(key, article) {
        var u = widgetUrl.replace('WIDGET_KEY', encodeURIComponent(key));
        var q = new URLSearchParams();
        if (article) {
            var size = sizeOf(article);
            q.set('w', size.w);
            q.set('h', size.h);
            var s = article.getAttribute('data-settings');
            if (s && s !== '{}') q.set('settings', s);
            // Page parameters a widget reads (the Needs attention scope),
            // carried over from the address bar; the server validates them.
            var pass = article.getAttribute('data-dash-pass') || '';
            if (pass) {
                var here = new URLSearchParams(window.location.search);
                pass.split(/\s+/).forEach(function (name) {
                    if (name && here.get(name)) q.set(name, here.get(name));
                });
            }
        }
        var qs = q.toString();
        return qs ? u + '?' + qs : u;
    }

    function post(url, payload) {
        return fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken(),
                'X-Requested-With': 'XMLHttpRequest',
                'Accept': 'application/json'
            },
            body: JSON.stringify(payload)
        }).then(function (resp) {
            return resp.json().catch(function () { return {}; }).then(function (data) {
                if (!resp.ok || !data.ok) {
                    var msg = (data.errors && data.errors.join(' ')) || data.error ||
                        ('The server refused the change (HTTP ' + resp.status + ').');
                    throw new Error(msg);
                }
                return data;
            });
        });
    }

    // ------------------------------------------------------------------
    // Module registry
    // ------------------------------------------------------------------
    function ctxFor(article) {
        return {
            key: article.getAttribute('data-key'),
            article: article,
            size: sizeOf(article),
            settings: settingsOf(article),
            view: root.getAttribute('data-dash-view'),
            reload: function () { return loadBody(article, true); },
            saveSettings: function (obj) { return saveSettings(article, obj); }
        };
    }

    function call(article, name, arg) {
        var mod = modules[article.getAttribute('data-key')];
        var body = article.querySelector('.dash-w-body');
        if (!mod || typeof mod[name] !== 'function' || !body) return undefined;
        try {
            return mod[name](body, arg === undefined ? ctxFor(article) : arg);
        } catch (err) {
            if (window.console) console.error('dashboard widget ' + name + ' failed', err);
            return undefined;
        }
    }

    function mount(article) {
        var st = stateOf(article);
        if (st.mounted) call(article, 'destroy', null);
        st.mounted = true;
        call(article, 'mount');
    }

    function destroy(article) {
        var st = stateOf(article);
        if (st.mounted) call(article, 'destroy', null);
        st.mounted = false;
    }

    function resizeOne(article) {
        call(article, 'resize', sizeOf(article));
    }

    function resizeAll() { articles().forEach(resizeOne); invalidateMaps(); }

    // ------------------------------------------------------------------
    // Widget bodies
    // ------------------------------------------------------------------
    function setStatus(article, text, stale) {
        var el = article.querySelector('[data-dash-status]');
        if (!el) return;
        el.textContent = text || '';
        el.classList.toggle('is-stale', !!stale);
    }

    function loadBody(article, manual) {
        var key = article.getAttribute('data-key');
        var body = article.querySelector('.dash-w-body');
        if (!key || !body) return Promise.resolve();
        var st = stateOf(article);
        if (st.inflight) return st.inflight;   // no duplicate requests
        var first = !st.last;
        body.setAttribute('aria-busy', 'true');
        article.classList.add('is-refreshing');
        st.inflight = fetch(urlFor(key, article), {
            credentials: 'same-origin',
            headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (resp) {
            if (resp.status === 404) {
                // The server's check refused it (or there is nothing to show).
                removeArticle(article);
                return null;
            }
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            return resp.text();
        }).then(function (html) {
            if (html == null) return;
            destroy(article);
            destroyMaps(body);
            var scroll = body.scrollTop;
            body.innerHTML = html;
            body.scrollTop = scroll;
            moveHeadx(article);
            st.last = Date.now();
            st.failedSince = 0;
            article.classList.remove('is-stale');
            setStatus(article, '', false);
            article.setAttribute('data-updated', hhmm(new Date()));
            article.title = '';
            mount(article);
            article.dispatchEvent(new CustomEvent('dash:loaded', {bubbles: true}));
        }).catch(function () {
            if (first || manual === 'force') {
                body.innerHTML = '<div class="dash-w-state"><i class="fas fa-triangle-exclamation text-danger" aria-hidden="true"></i> ' +
                    'This widget could not be loaded. <button type="button" class="btn btn-link btn-sm p-0" data-dash-retry>Try again</button></div>';
            } else {
                // Keep what is shown; say it is not current.
                if (!st.failedSince) st.failedSince = st.last || Date.now();
                article.classList.add('is-stale');
                setStatus(article, 'Not updated since ' + hhmm(new Date(st.failedSince)), true);
            }
            st.last = Date.now();
        }).finally(function () {
            body.removeAttribute('aria-busy');
            article.classList.remove('is-refreshing');
            st.inflight = null;
        });
        return st.inflight;
    }

    function refreshWidget(article, manual) {
        var mod = modules[article.getAttribute('data-key')];
        var st = stateOf(article);
        if (mod && typeof mod.refresh === 'function' && st.mounted) {
            st.last = Date.now();
            return Promise.resolve(call(article, 'refresh'));
        }
        return loadBody(article, manual);
    }

    // The Needs attention panel's scope switch and counts go into its header.
    function moveHeadx(article) {
        var slot = article.querySelector('[data-dash-headx]');
        var src = article.querySelector('.dash-w-body [data-dash-headx-src]');
        if (!slot) return;
        if (src) slot.replaceChildren(src);
        else slot.replaceChildren();
    }

    function removeArticle(article) {
        destroy(article);
        var item = itemOf(article);
        if (grid && item) grid.removeWidget(item, true);
        else if (item) item.remove();
        syncEmpty();
    }

    function syncEmpty() {
        var empty = root.querySelector('[data-dash-empty]');
        if (empty) empty.hidden = articles().length > 0;
    }

    // Other dashboard scripts (Needs attention) reload a panel through the
    // same checked endpoint.
    window.DashWidgets = {reload: function (a) { return loadBody(a, true); }};

    document.addEventListener('click', function (e) {
        var retry = e.target.closest('[data-dash-retry]');
        if (retry) {
            var art = retry.closest('.dash-w');
            if (art) loadBody(art, 'force');
        }
    });

    // ------------------------------------------------------------------
    // Widget options (the menu's selects). Outside edit mode they are saved
    // at once (core:dashboard_widget_settings); in edit mode with Save.
    // ------------------------------------------------------------------
    function saveSettings(article, obj) {
        var merged = Object.assign(settingsOf(article), obj || {});
        Object.keys(merged).forEach(function (k) { if (merged[k] === '' || merged[k] == null) delete merged[k]; });
        article.setAttribute('data-settings', JSON.stringify(merged));
        if (editing) { markDirty(); return Promise.resolve(merged); }
        var url = settingsUrl.replace('WIDGET_KEY', encodeURIComponent(article.getAttribute('data-key')));
        return post(url, {settings: obj || {}}).then(function (data) {
            article.setAttribute('data-settings', JSON.stringify(data.settings || {}));
            return data.settings;
        });
    }

    document.addEventListener('change', function (e) {
        var sel = e.target.closest('[data-dash-setting]');
        if (!sel) return;
        var art = sel.closest('.dash-w');
        if (!art) return;
        var obj = {};
        obj[sel.getAttribute('data-dash-setting')] = sel.value;
        var p = saveSettings(art, obj);
        p.then(function () { loadBody(art, true); }, function () {
            setStatus(art, 'The option could not be saved', true);
        });
    });

    // ------------------------------------------------------------------
    // Refresh scheduler
    // ------------------------------------------------------------------
    var kpiLast = Date.now();
    var kpiInflight = null;

    function menuOpen(article) {
        return !!article.querySelector('.dropdown-menu.show');
    }

    function tick() {
        if (document.hidden || editing) return;
        var now = Date.now();
        articles().forEach(function (a) {
            var secs = parseInt(a.getAttribute('data-refresh'), 10) || 0;
            var st = stateOf(a);
            if (!secs || st.inflight || !st.last || menuOpen(a)) return;
            if (now - st.last >= secs * 1000) refreshWidget(a);
        });
        if (kpiRefresh && now - kpiLast >= kpiRefresh) refreshKpis();
    }
    setInterval(tick, 5000);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) tick(); });

    // ------------------------------------------------------------------
    // Figures row and daily summary
    // ------------------------------------------------------------------
    function kpiSection() { return root.querySelector('[data-dash-kpis]'); }

    function loadKpi(card) {
        var key = card.getAttribute('data-kpi');
        return fetch(urlFor(key), {
            credentials: 'same-origin',
            headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (resp) {
            if (resp.status === 404) { card.remove(); return null; }
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            return resp.text();
        }).then(function (html) {
            if (html == null) return;
            var tmp = document.createElement('div');
            tmp.innerHTML = html.trim();
            if (tmp.firstElementChild) card.replaceWith(tmp.firstElementChild);
        }).catch(function () { /* keep the old figure */ });
    }

    function loadLazyKpis(scope) {
        var jobs = [];
        (scope || root).querySelectorAll('[data-kpi][data-dash-lazy]').forEach(function (card) {
            jobs.push(loadKpi(card));
        });
        return Promise.all(jobs);
    }

    function refreshKpis() {
        var sec = kpiSection();
        if (kpiInflight) return kpiInflight;
        kpiLast = Date.now();
        kpiInflight = fetch(kpisUrl, {
            credentials: 'same-origin',
            headers: {'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'}
        }).then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
        }).then(function (data) {
            if (sec && typeof data.kpis_html === 'string') {
                sec.innerHTML = data.kpis_html;
                sec.setAttribute('data-ui-vars', '--dash-kpi-count: ' + sec.children.length);
                sec.style.setProperty('--dash-kpi-count', String(sec.children.length));
                sec.classList.remove('is-stale');
                loadLazyKpis(sec);
            }
            var sum = root.querySelector('[data-dash-summary]');
            if (sum && typeof data.summary === 'string') {
                sum.textContent = data.summary;
                sum.classList.toggle('is-urgent', !!data.urgent);
            }
        }).catch(function () {
            if (sec) sec.classList.add('is-stale');
        }).finally(function () { kpiInflight = null; });
        return kpiInflight;
    }

    function refreshAll(btn) {
        var icon = btn ? btn.querySelector('i') : null;
        if (icon) icon.classList.add('fa-spin');
        if (btn) btn.disabled = true;
        var jobs = articles().map(function (a) { return refreshWidget(a, true); });
        jobs.push(refreshKpis());
        return Promise.all(jobs).finally(function () {
            if (icon) icon.classList.remove('fa-spin');
            if (btn) btn.disabled = false;
        });
    }

    document.addEventListener('click', function (e) {
        var all = e.target.closest('[data-dash-refresh-all]');
        if (all) { refreshAll(all); return; }
        var one = e.target.closest('[data-dash-refresh-one]');
        if (one) {
            var art = one.closest('.dash-w');
            if (art) refreshWidget(art, true);
        }
    });

    // The customer context button opens the top bar's client switcher.
    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-dash-context]');
        if (!btn) return;
        var toggle = document.getElementById('orgDropdown');
        if (toggle && window.bootstrap && window.bootstrap.Dropdown) {
            e.preventDefault();
            e.stopPropagation();
            window.bootstrap.Dropdown.getOrCreateInstance(toggle).show();
            var input = document.querySelector('.client-switcher-menu input');
            if (input) input.focus();
            return;
        }
        var fb = root.querySelector('.dash-context-fallback');
        if (fb) window.location.href = safeUrl(fb.getAttribute('href'));
    });

    // ------------------------------------------------------------------
    // Grid
    // ------------------------------------------------------------------
    var CELL_MIN = 40, CELL_MAX = 120, CELL_NARROW = 64;

    function rowsUsed() {
        var max = 0;
        root.querySelectorAll('#dash-grid > .grid-stack-item').forEach(function (it) {
            var n = it.gridstackNode;
            if (n) max = Math.max(max, n.y + n.h);
        });
        return max || parseInt(gridEl.getAttribute('data-rows'), 10) || 12;
    }

    function fitCells() {
        if (!grid || editing) return;
        if (grid.getColumn() !== COLS) {
            grid.cellHeight(CELL_NARROW);
            root.setAttribute('data-dash-layout', 'stacked');
            return;
        }
        var rows = rowsUsed();
        var top = gridEl.getBoundingClientRect().top + window.scrollY;
        var footer = document.querySelector('.app-main > footer');
        var footerH = footer ? footer.getBoundingClientRect().height : 0;
        var avail = window.innerHeight - top - footerH - 16;
        var cell = Math.floor(avail / Math.max(rows, 1));
        var fits = cell >= CELL_MIN;
        cell = Math.max(CELL_MIN, Math.min(CELL_MAX, cell));
        if (Math.abs(grid.getCellHeight(true) - cell) >= 1) grid.cellHeight(cell);
        root.setAttribute('data-dash-layout', fits ? 'fit' : 'scroll');
    }

    var fitTimer = null;
    function scheduleFit() {
        clearTimeout(fitTimer);
        fitTimer = setTimeout(function () { fitCells(); resizeAll(); }, 100);
    }

    function initGrid() {
        if (!window.GridStack || !gridEl) return;
        grid = window.GridStack.init({
            column: COLS,
            cellHeight: CELL_NARROW,
            margin: 6,
            float: false,
            animate: false,
            staticGrid: true,
            handle: '.dash-w-drag',
            alwaysShowResizeHandle: 'mobile',
            resizable: {handles: 'se,e,s'},
            columnOpts: {
                breakpointForWindow: true,
                columnMax: COLS,
                breakpoints: [{w: 1023, c: 12}, {w: 767, c: 1}],
                layout: 'moveScale'
            }
        }, gridEl);
        grid.on('resizestop', function (e, el) {
            var art = el.querySelector('.dash-w');
            if (art) { markDirty(); loadBody(art, true); }
        });
        grid.on('dragstop', function (e, el) {
            var art = el.querySelector('.dash-w');
            if (art) { markDirty(); resizeOne(art); }
        });
        grid.on('change', function () { if (editing) markDirty(); });
        fitCells();
        window.addEventListener('resize', scheduleFit);
        // The sidebar collapsed or expanded (static/js/app_nav.js, Phase 152.12).
        window.addEventListener('clientst0r:sidebar-toggled', scheduleFit);
        if (window.ResizeObserver) {
            // The sidebar (expanded / collapsed) changes the width without a
            // window resize.
            var lastW = 0;
            new ResizeObserver(function (entries) {
                var w = Math.round(entries[0].contentRect.width);
                if (w !== lastW) { lastW = w; scheduleFit(); }
            }).observe(gridEl);
        }
    }

    // ------------------------------------------------------------------
    // Full screen (expanded overlay; Esc or the backdrop closes it)
    // ------------------------------------------------------------------
    var backdrop = document.getElementById('dash-backdrop');
    if (backdrop) document.body.appendChild(backdrop);
    var customizePanel = document.getElementById('dash-customize');
    if (customizePanel) document.body.appendChild(customizePanel);
    var expanded = null, placeholder = null;

    function setExpandButton(art, on) {
        art.querySelectorAll('[data-dash-expand]').forEach(function (btn) {
            btn.setAttribute('aria-expanded', on ? 'true' : 'false');
            var label = btn.querySelector('span');
            if (label) label.textContent = on ? 'Leave full screen' : 'Full screen';
        });
    }

    function collapse() {
        if (!expanded) return;
        var art = expanded;
        art.classList.remove('is-expanded');
        art.removeAttribute('role');
        art.removeAttribute('aria-modal');
        if (placeholder && placeholder.parentNode) placeholder.parentNode.replaceChild(art, placeholder);
        placeholder = null;
        expanded = null;
        setExpandButton(art, false);
        if (backdrop) backdrop.hidden = true;
        document.body.classList.remove('dash-has-expanded');
        var opener = art.querySelector('.dash-w-tools [data-bs-toggle="dropdown"]');
        if (opener) opener.focus();
        loadBody(art, true).then(function () { resizeOne(art); });
    }

    function expand(art) {
        if (expanded) collapse();
        expanded = art;
        placeholder = document.createElement('div');
        placeholder.className = 'dash-w dash-w-placeholder';
        placeholder.setAttribute('aria-hidden', 'true');
        art.parentNode.replaceChild(placeholder, art);
        document.body.appendChild(art);
        art.classList.add('is-expanded');
        art.setAttribute('role', 'dialog');
        art.setAttribute('aria-modal', 'true');
        setExpandButton(art, true);
        if (backdrop) backdrop.hidden = false;
        document.body.classList.add('dash-has-expanded');
        var title = art.querySelector('.dash-w-title');
        if (title) { title.setAttribute('tabindex', '-1'); title.focus(); }
        // The larger view: as many rows as fit the screen.
        loadBody(art, true).then(function () { resizeOne(art); });
    }

    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-dash-expand]');
        if (!btn) return;
        var art = btn.closest('.dash-w');
        if (!art) return;
        if (art === expanded) collapse(); else expand(art);
    });
    if (backdrop) backdrop.addEventListener('click', collapse);
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && expanded) collapse();
    });

    // ------------------------------------------------------------------
    // Built-in location map (until a 'map' module is registered by
    // static/js/dashboard_map.js, Phase 152.6). Leaflet (vendored) loads
    // the first time a map is shown.
    // ------------------------------------------------------------------
    var maps = new WeakMap();

    function destroyMaps(scope) {
        scope.querySelectorAll('[data-dash-map]').forEach(function (el) {
            var m = maps.get(el);
            if (m && m.map) m.map.remove();
            maps.delete(el);
        });
    }

    function invalidateMaps() {
        document.querySelectorAll('[data-dash-map]').forEach(function (el) {
            var m = maps.get(el);
            if (m && m.map) setTimeout(function () { m.map.invalidateSize(); }, 60);
        });
    }

    var leafletLoading = null;
    function loadLeaflet() {
        if (window.L) return Promise.resolve(window.L);
        if (leafletLoading) return leafletLoading;
        function sameOrigin(u) {
            try { return !!u && new URL(u, window.location.href).origin === window.location.origin; }
            catch (e) { return false; }
        }
        var jsUrl = root.getAttribute('data-leaflet-js');
        if (!sameOrigin(jsUrl)) return Promise.reject(new Error('Leaflet URL is not same-origin'));
        leafletLoading = new Promise(function (resolve, reject) {
            var css = root.getAttribute('data-leaflet-css');
            if (sameOrigin(css) && !document.querySelector('link[data-leaflet]')) {
                var link = document.createElement('link');
                link.rel = 'stylesheet';
                link.href = css;
                link.setAttribute('data-leaflet', '');
                document.head.appendChild(link);
            }
            var script = document.createElement('script');
            script.src = jsUrl;
            script.async = true;
            script.onload = function () {
                if (window.L) resolve(window.L); else reject(new Error('Leaflet did not load'));
            };
            script.onerror = function () { leafletLoading = null; reject(new Error('Leaflet did not load')); };
            document.head.appendChild(script);
        });
        return leafletLoading;
    }
    window.Clientst0rDashboardLeaflet = loadLeaflet;

    function locationColor(status, primary) {
        if (primary) return 'primary';
        return {active: 'active', inactive: 'inactive', planned: 'planned', closed: 'closed'}[status] || 'other';
    }

    function locationIcon(kind) {
        return L.divIcon({
            className: 'custom-map-marker',
            html: '<div class="dash-map-pin dash-map-pin--' + kind + '"><div class="dash-map-pin__inner"><i class="fas fa-building"></i></div></div>',
            iconSize: [25, 41], iconAnchor: [12, 41], popupAnchor: [1, -34]
        });
    }

    function deviceIcon(online) {
        return L.divIcon({
            className: 'custom-map-marker-device',
            html: '<div class="dash-map-dot dash-map-dot--' + (online ? 'on' : 'off') + '"><i class="fas fa-laptop"></i></div>',
            iconSize: [20, 20], iconAnchor: [10, 10], popupAnchor: [0, -10]
        });
    }

    function initMap(el) {
        if (maps.has(el)) return;
        maps.set(el, {map: null, deviceMarkers: [], pending: true});
        var msg = el.querySelector('[data-map-message]');
        if (msg) msg.hidden = false;
        loadLeaflet().then(function () {
            if (msg) msg.hidden = true;
            maps.delete(el);
            if (document.body.contains(el)) buildMap(el);
        }, function () {
            maps.delete(el);
            if (msg) {
                msg.hidden = false;
                msg.querySelector('span').textContent = 'The map could not be loaded. Reload the page to try again.';
            }
        });
    }

    function buildMap(el) {
        if (maps.has(el) || typeof L === 'undefined') return;
        var canvas = el.querySelector('[data-map-canvas]');
        var message = el.querySelector('[data-map-message]');
        var devBtn = el.querySelector('[data-map-devices]');
        var dragBtn = el.querySelector('[data-map-drag]');
        var zoom = parseInt(el.getAttribute('data-zoom'), 10) || 4;
        var state = {map: null, deviceMarkers: []};
        maps.set(el, state);

        function showMessage(text) {
            canvas.hidden = true;
            var tools = el.querySelector('.dash-map-tools');
            if (tools) tools.hidden = true;
            message.hidden = false;
            message.querySelector('span').textContent = text;
        }

        fetch(el.getAttribute('data-locations-url'), {credentials: 'same-origin'})
            .then(function (r) {
                if (!r.ok) throw new Error(String(r.status));
                return r.json();
            })
            .then(function (data) {
                if (!data.features || !data.features.length) {
                    showMessage('No locations with coordinates yet. Locations with an address appear here once they have coordinates.');
                    return;
                }
                var map = state.map = L.map(canvas, {
                    dragging: el.getAttribute('data-dragging') === 'true',
                    scrollWheelZoom: true, touchZoom: true, doubleClickZoom: true,
                    boxZoom: true, zoomControl: true
                });
                L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
                    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
                    maxZoom: 19
                }).addTo(map);
                var markers = [];
                data.features.forEach(function (f) {
                    var c = f.geometry.coordinates, p = f.properties || {};
                    var mk = L.marker([c[1], c[0]], {icon: locationIcon(locationColor(p.status, p.is_primary))}).addTo(map);
                    mk.bindPopup(
                        '<div class="dash-popup"><h6 class="mb-1"><strong>' + esc(p.name) + '</strong></h6>' +
                        '<p class="mb-1 small">' + esc(p.address) + '</p>' +
                        '<p class="mb-1"><span class="badge bg-secondary">' + esc(p.location_type) + '</span> ' +
                        '<span class="badge bg-secondary">' + esc(p.status) + '</span></p>' +
                        '<a href="' + esc(safeUrl(p.url)) + '" class="btn btn-sm btn-primary text-white">View details</a></div>');
                    markers.push(mk);
                });
                var bounds = L.featureGroup(markers).getBounds();
                if (markers.length === 1) map.setView(bounds.getCenter(), zoom);
                else map.fitBounds(bounds.pad(0.1));
                setTimeout(function () { map.invalidateSize(); }, 50);
                if (dragBtn) {
                    dragBtn.hidden = false;
                    var syncDrag = function () {
                        var on = map.dragging.enabled();
                        dragBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
                        dragBtn.querySelector('span').textContent = on ? 'Dragging enabled' : 'Dragging disabled';
                    };
                    syncDrag();
                    dragBtn.addEventListener('click', function () {
                        if (map.dragging.enabled()) map.dragging.disable(); else map.dragging.enable();
                        syncDrag();
                    });
                }
                if (devBtn) {
                    var showing = false;
                    devBtn.addEventListener('click', function () {
                        showing = !showing;
                        devBtn.setAttribute('aria-pressed', showing ? 'true' : 'false');
                        devBtn.querySelector('span').textContent = showing ? 'Hide devices' : 'Show devices';
                        state.deviceMarkers.forEach(function (m) { map.removeLayer(m); });
                        state.deviceMarkers = [];
                        if (!showing) return;
                        fetch(el.getAttribute('data-devices-url'), {credentials: 'same-origin'})
                            .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
                            .then(function (d) {
                                (d.features || []).forEach(function (f) {
                                    var c = f.geometry.coordinates, p = f.properties || {};
                                    var mk = L.marker([c[1], c[0]], {icon: deviceIcon(p.is_online)}).addTo(map);
                                    mk.bindPopup('<div class="dash-popup"><strong>' + esc(p.name) + '</strong><br>' +
                                        (p.is_online ? 'Online' : 'Offline') + '<br><a href="' + esc(safeUrl(p.url)) + '">View device</a></div>');
                                    state.deviceMarkers.push(mk);
                                });
                            })
                            .catch(function () {
                                if (window.appToast) window.appToast('RMM devices could not be loaded for the map.', 'error');
                            });
                    });
                }
            })
            .catch(function (err) {
                showMessage(String(err && err.message) === '400'
                    ? 'Select a customer to see its locations.'
                    : 'The locations could not be loaded.');
            });
    }

    // The built-in 'map' module (replaced when dashboard_map.js registers).
    modules.map = {
        mount: function (el) { el.querySelectorAll('[data-dash-map]').forEach(initMap); },
        resize: function () { invalidateMaps(); },
        destroy: function (el) { destroyMaps(el); }
    };

    // The client locations map in a dialog (Active clients figure).
    var mapDialog = null, mapOpener = null;
    function openMapDialog(btn) {
        mapOpener = btn;
        if (!mapDialog) {
            mapDialog = document.createElement('dialog');
            mapDialog.className = 'dash-mapdlg';
            mapDialog.setAttribute('aria-labelledby', 'dash-mapdlg-title');
            mapDialog.innerHTML =
                '<div class="dash-mapdlg-head">' +
                '<h2 class="dash-mapdlg-title" id="dash-mapdlg-title"><i class="fas fa-map-marked-alt" aria-hidden="true"></i> Client locations</h2>' +
                '<a class="btn btn-sm btn-outline-secondary" href="' + esc(safeUrl(btn.getAttribute('data-more-url'))) + '">All locations</a>' +
                '<button type="button" class="btn btn-sm btn-outline-secondary" data-mapdlg-close title="Close" aria-label="Close map"><i class="fas fa-xmark" aria-hidden="true"></i></button>' +
                '</div><div class="dash-mapdlg-body">' +
                '<div class="dash-map" data-dash-map data-locations-url="' + esc(safeUrl(btn.getAttribute('data-locations-url'))) + '"' +
                ' data-zoom="' + esc(btn.getAttribute('data-zoom')) + '" data-dragging="' + esc(btn.getAttribute('data-dragging')) + '">' +
                '<div class="dash-map-canvas" data-map-canvas></div>' +
                '<div class="dash-w-state" data-map-message hidden><i class="fas fa-map-marker-alt" aria-hidden="true"></i> <span>Loading map…</span></div>' +
                '</div></div>';
            document.body.appendChild(mapDialog);
            mapDialog.addEventListener('click', function (e) {
                if (e.target === mapDialog || e.target.closest('[data-mapdlg-close]')) mapDialog.close();
            });
            mapDialog.addEventListener('close', function () {
                if (mapOpener && document.body.contains(mapOpener)) mapOpener.focus();
            });
        }
        mapDialog.showModal();
        var el = mapDialog.querySelector('[data-dash-map]');
        if (maps.has(el)) invalidateMaps(); else initMap(el);
    }
    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-dash-map-open]');
        if (btn) { e.preventDefault(); openMapDialog(btn); }
    });

    // ------------------------------------------------------------------
    // Edit mode
    // ------------------------------------------------------------------
    var editbar = root.querySelector('[data-dash-editbar]');
    var editMsg = root.querySelector('[data-dash-editmsg]');
    var dirty = false;
    var removed = {};          // key -> detached grid item removed in edit mode
    var kpiSortable = null;

    function say(text, error) {
        if (!editMsg) return;
        editMsg.textContent = text || '';
        editMsg.classList.toggle('is-error', !!error);
    }

    function markDirty() { if (editing) dirty = true; }

    function geometryEditable() { return grid && grid.getColumn() === COLS; }

    function setEditButtons(on) {
        document.querySelectorAll('[data-dash-edit]').forEach(function (b) {
            b.setAttribute('aria-pressed', on ? 'true' : 'false');
            b.classList.toggle('active', on);
        });
    }

    function enterEdit() {
        if (editing || !grid) return;
        if (expanded) collapse();
        editing = true;
        dirty = false;
        removed = {};
        root.classList.add('is-editing');
        if (editbar) editbar.hidden = false;
        setEditButtons(true);
        if (geometryEditable()) {
            grid.setStatic(false);
            say('');
        } else {
            say('Moving and resizing needs a wider window; here you can add, remove and set up widgets.');
        }
        enableKpiSort();
        var first = root.querySelector('.dash-w-drag');
        if (first && geometryEditable()) first.focus();
    }

    function exitEdit() {
        editing = false;
        root.classList.remove('is-editing');
        if (editbar) editbar.hidden = true;
        setEditButtons(false);
        if (grid) grid.setStatic(true);
        if (kpiSortable) { kpiSortable.option('disabled', true); }
        removed = {};
        fitCells();
        resizeAll();
    }

    function nudge(item, dir) {
        if (!geometryEditable() || !item || !item.gridstackNode) return;
        var n = item.gridstackNode, o = {};
        var minW = n.minW || 1, minH = n.minH || 1;
        switch (dir) {
        case 'left': o.x = Math.max(0, n.x - 1); break;
        case 'right': o.x = Math.min(COLS - n.w, n.x + 1); break;
        case 'up': o.y = Math.max(0, n.y - 1); break;
        case 'down': o.y = n.y + 1; break;
        case 'wider': o.w = Math.min(COLS - n.x, n.w + 1); break;
        case 'narrower': o.w = Math.max(minW, n.w - 1); break;
        case 'taller': o.h = n.h + 1; break;
        case 'shorter': o.h = Math.max(minH, n.h - 1); break;
        default: return;
        }
        grid.update(item, o);
        markDirty();
        var art = item.querySelector('.dash-w');
        var label = art ? art.querySelector('.dash-w-title span').textContent : '';
        say(label + ': column ' + (n.x + 1) + ', row ' + (n.y + 1) + ', ' + n.w + ' wide, ' + n.h + ' high.');
        if (o.w !== undefined || o.h !== undefined) {
            clearTimeout(item._dashResize);
            item._dashResize = setTimeout(function () { if (art) loadBody(art, true); }, 400);
        } else if (art) {
            resizeOne(art);
        }
    }

    document.addEventListener('keydown', function (e) {
        var grip = e.target.closest && e.target.closest('[data-dash-drag]');
        if (!grip || !editing) return;
        var map = {ArrowLeft: ['left', 'narrower'], ArrowRight: ['right', 'wider'],
                   ArrowUp: ['up', 'shorter'], ArrowDown: ['down', 'taller']}[e.key];
        if (!map) return;
        e.preventDefault();
        nudge(grip.closest('.grid-stack-item'), map[e.shiftKey ? 1 : 0]);
        grip.focus();
    });

    function libraryRow(key) {
        return document.querySelector('[data-dash-library] [data-key="' + key + '"]');
    }

    function syncLibrary() {
        var lib = document.querySelector('[data-dash-library]');
        if (!lib) return;
        var shown = {};
        articles().forEach(function (a) { shown[a.getAttribute('data-key')] = true; });
        var any = false;
        lib.querySelectorAll('[data-key]').forEach(function (row) {
            row.hidden = !!shown[row.getAttribute('data-key')];
            if (!row.hidden) any = true;
        });
        var empty = document.querySelector('[data-dash-library-empty]');
        if (empty) empty.hidden = any;
    }

    function hideWidget(art) {
        var item = itemOf(art);
        if (!item || !grid) return;
        var key = art.getAttribute('data-key');
        destroy(art);
        grid.removeWidget(item, false);
        item.remove();
        removed[key] = item;
        markDirty();
        syncLibrary();
        syncEmpty();
        say(art.querySelector('.dash-w-title span').textContent + ' removed. Add it again from Widgets and figures.');
    }

    function addWidget(key) {
        if (!grid) return;
        var item = removed[key];
        delete removed[key];
        if (!item) {
            var tpl = root.querySelector('template[data-dash-tpl="' + key + '"]');
            if (!tpl) return;
            item = tpl.content.firstElementChild.cloneNode(true);
        }
        ['gs-x', 'gs-y'].forEach(function (a) { item.removeAttribute(a); });
        item.setAttribute('gs-auto-position', 'true');
        gridEl.appendChild(item);
        grid.makeWidget(item);
        var art = item.querySelector('.dash-w');
        markDirty();
        syncLibrary();
        syncEmpty();
        if (art) {
            stateOf(art).last = 0;
            loadBody(art, 'force');
            item.scrollIntoView({block: 'nearest'});
            var grip = art.querySelector('.dash-w-drag');
            if (grip) grip.focus();
        }
    }

    document.addEventListener('click', function (e) {
        if (e.target.closest('[data-dash-edit]')) {
            if (editing) cancelEdit(); else enterEdit();
            return;
        }
        var add = e.target.closest('[data-dash-add]');
        if (add) {
            if (!editing) enterEdit();
            addWidget(add.getAttribute('data-dash-add'));
            return;
        }
        var hide = e.target.closest('[data-dash-hide]');
        if (hide) { hideWidget(hide.closest('.dash-w')); return; }
        var nb = e.target.closest('[data-dash-nudge]');
        if (nb) { nudge(nb.closest('.grid-stack-item'), nb.getAttribute('data-dash-nudge')); return; }
        if (e.target.closest('[data-dash-compact]') && grid && geometryEditable()) {
            grid.compact('list');
            markDirty();
            return;
        }
        if (e.target.closest('[data-dash-cancel]')) { cancelEdit(); return; }
        if (e.target.closest('[data-dash-save]')) { saveLayout(); return; }
        var reset = e.target.closest('[data-dash-reset]');
        if (reset) { resetLayout(reset); return; }
        var keep = e.target.closest('[data-dash-keep]');
        if (keep) { keepLayout(keep); }
    });

    function cancelEdit() {
        if (dirty) {
            // Back to the saved layout exactly as stored.
            window.location.reload();
            return;
        }
        exitEdit();
    }

    // ------------------------------------------------------------------
    // Figures (drawer list and drag in the row while editing)
    // ------------------------------------------------------------------
    var panel = document.getElementById('dash-customize');

    function listRows(name) {
        var list = panel ? panel.querySelector('[data-dash-list="' + name + '"]') : null;
        return list ? Array.prototype.slice.call(list.querySelectorAll('.dash-c-row')) : [];
    }

    function applyKpiList() {
        var sec = kpiSection();
        if (!sec) return;
        listRows('kpi').forEach(function (row) {
            var key = row.getAttribute('data-key');
            var card = sec.querySelector('[data-kpi="' + key + '"]');
            var on = row.querySelector('[data-dash-show]').checked;
            if (card) { card.hidden = !on; sec.appendChild(card); }
        });
        markDirty();
    }

    function enableKpiSort() {
        var sec = kpiSection();
        if (!sec) return;
        if (kpiSortable) { kpiSortable.option('disabled', false); return; }
        var url = root.getAttribute('data-sortable-js');
        var start = function () {
            if (!window.Sortable || kpiSortable) return;
            kpiSortable = window.Sortable.create(sec, {
                animation: 0, draggable: '.dash-kpi',
                onEnd: function () {
                    // The drawer list follows the row.
                    var list = panel && panel.querySelector('[data-dash-list="kpi"]');
                    if (!list) return;
                    sec.querySelectorAll('.dash-kpi[data-kpi]').forEach(function (card) {
                        var row = list.querySelector('[data-key="' + card.getAttribute('data-kpi') + '"]');
                        if (row) list.appendChild(row);
                    });
                    Array.prototype.slice.call(list.children).forEach(function (row) {
                        if (!row.querySelector('[data-dash-show]').checked) list.appendChild(row);
                    });
                    markDirty();
                }
            });
        };
        if (window.Sortable) { start(); return; }
        if (url && url.charAt(0) === '/') {
            var s = document.createElement('script');
            s.src = url;
            s.onload = start;
            document.head.appendChild(s);
        }
    }

    if (panel) {
        var dragged = null;
        panel.querySelectorAll('[data-dash-list]').forEach(function (list) {
            list.addEventListener('dragstart', function (e) {
                var row = e.target.closest('.dash-c-row');
                if (!row || row.parentNode !== list) return;
                dragged = row;
                row.classList.add('is-dragging');
                e.dataTransfer.effectAllowed = 'move';
                try { e.dataTransfer.setData('text/plain', row.getAttribute('data-key')); } catch (x) { /* old browsers */ }
            });
            list.addEventListener('dragover', function (e) {
                if (!dragged || dragged.parentNode !== list) return;
                e.preventDefault();
                var over = e.target.closest('.dash-c-row');
                if (!over || over === dragged || over.parentNode !== list) return;
                var r = over.getBoundingClientRect();
                list.insertBefore(dragged, (e.clientY - r.top) > r.height / 2 ? over.nextSibling : over);
            });
            list.addEventListener('drop', function (e) { e.preventDefault(); });
            list.addEventListener('dragend', function () {
                if (dragged) dragged.classList.remove('is-dragging');
                dragged = null;
                if (list.getAttribute('data-dash-list') === 'kpi') applyKpiList(); else markDirty();
            });
            list.addEventListener('click', function (e) {
                var up = e.target.closest('[data-dash-up]');
                var down = e.target.closest('[data-dash-down]');
                if (!up && !down) return;
                var row = e.target.closest('.dash-c-row');
                if (up && row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
                else if (down && row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
                (up || down).focus();
                if (list.getAttribute('data-dash-list') === 'kpi') applyKpiList(); else markDirty();
            });
            list.addEventListener('change', function (e) {
                if (!e.target.closest('[data-dash-show]')) return;
                if (list.getAttribute('data-dash-list') === 'kpi') applyKpiList(); else markDirty();
            });
        });
        panel.querySelectorAll('input[name="dash-density"]').forEach(function (r) {
            r.addEventListener('change', function () {
                root.setAttribute('data-dash-density', r.value);
                document.documentElement.setAttribute('data-density', r.value);
                markDirty();
                scheduleFit();
            });
        });
        // Opening the drawer starts edit mode: what it changes is saved with Save.
        panel.addEventListener('show.bs.offcanvas', function () { if (!editing) enterEdit(); });
    }

    function checkedKeys(name, on) {
        return listRows(name).filter(function (row) {
            var box = row.querySelector('[data-dash-show]');
            return box && box.checked === on;
        }).map(function (row) { return row.getAttribute('data-key'); });
    }

    function collectLayout() {
        var widgets = [], seen = {};
        if (grid) {
            grid.save(false, false, undefined, COLS).forEach(function (n) {
                var item = (grid.getGridItems() || []).filter(function (el) { return el.gridstackNode && el.gridstackNode.id === n.id; })[0];
                var art = item ? item.querySelector('.dash-w') : null;
                var key = n.id || (art && art.getAttribute('data-key'));
                if (!key || seen[key]) return;
                seen[key] = true;
                widgets.push({key: key, x: n.x || 0, y: n.y || 0, w: n.w || 1, h: n.h || 1, visible: true,
                              settings: art ? settingsOf(art) : {}});
            });
        }
        // Widgets that are not on the grid keep their last place, hidden.
        (layoutDoc.widgets || []).forEach(function (w) {
            if (seen[w.key]) return;
            seen[w.key] = true;
            widgets.push({key: w.key, x: w.x, y: w.y, w: w.w, h: w.h, visible: false, settings: w.settings || {}});
        });
        var doc = {version: 2, widgets: widgets, responsive: layoutDoc.responsive || {}};
        if (listRows('kpi').length) {
            doc.kpis = checkedKeys('kpi', true);
            doc.hidden_kpis = checkedKeys('kpi', false);
        } else {
            doc.kpis = layoutDoc.kpis || [];
            doc.hidden_kpis = layoutDoc.hidden_kpis || [];
        }
        doc.toolbar = listRows('toolbar').length ? checkedKeys('toolbar', true) : (layoutDoc.toolbar || []);
        return doc;
    }

    function density() {
        var r = panel ? panel.querySelector('input[name="dash-density"]:checked') : null;
        return r ? r.value : 'compact';
    }

    function sameList(a, b) { return JSON.stringify(a || []) === JSON.stringify(b || []); }

    function saveLayout() {
        var btn = root.querySelector('[data-dash-save]');
        if (btn) btn.disabled = true;
        var doc = collectLayout();
        var payload = {layout: doc, density: density()};
        if (panel && panel.querySelector('[data-dash-list="qa"]')) {
            payload.quick_actions = checkedKeys('qa', true);
        }
        var reloadAfter = !sameList(doc.toolbar, layoutDoc.toolbar) || payload.quick_actions !== undefined && dirtyQa;
        post(saveUrl, payload).then(function (data) {
            var kpisChanged = !sameList(doc.kpis, layoutDoc.kpis);
            layoutDoc = data.layout || doc;
            dirty = false;
            say('Saved.');
            if (reloadAfter) { window.location.reload(); return; }
            exitEdit();
            if (kpisChanged) refreshKpis();
            var up = root.querySelector('[data-dash-upgrade]');
            if (up) up.remove();
        }).catch(function (err) {
            say('Not saved: ' + err.message, true);
        }).finally(function () { if (btn) btn.disabled = false; });
    }

    var dirtyQa = false;
    if (panel) {
        var qa = panel.querySelector('[data-dash-list="qa"]');
        if (qa) {
            ['change', 'click', 'dragend'].forEach(function (ev) {
                qa.addEventListener(ev, function () { dirtyQa = true; });
            });
        }
    }

    function resetLayout(btn) {
        btn.disabled = true;
        post(saveUrl, {action: 'reset'}).then(function () {
            window.location.reload();
        }).catch(function (err) {
            say('Not reset: ' + err.message, true);
            btn.disabled = false;
        });
    }

    function keepLayout(btn) {
        btn.disabled = true;
        post(saveUrl, {layout: collectLayout()}).then(function (data) {
            layoutDoc = data.layout || layoutDoc;
            var up = root.querySelector('[data-dash-upgrade]');
            if (up) up.remove();
        }).catch(function () { btn.disabled = false; });
    }

    var presetSel = document.getElementById('dash-c-preset');
    var roleSave = document.getElementById('dash-c-role-save');
    var roleClear = document.getElementById('dash-c-role-clear');
    var okBox = document.getElementById('dash-c-ok');
    var errBox = document.getElementById('dash-c-error');
    function drawerSay(box, text) {
        [okBox, errBox].forEach(function (b) { if (b) b.hidden = true; });
        if (box) { box.textContent = text; box.hidden = false; }
    }
    if (roleUrl && roleSave) roleSave.addEventListener('click', function () {
        var label = presetSel.options[presetSel.selectedIndex].text;
        post(roleUrl, {preset: presetSel.value, layout: collectLayout()}).then(function () {
            drawerSay(okBox, 'Saved as the default for ' + label + '.');
        }).catch(function (err) { drawerSay(errBox, 'Not saved: ' + err.message); });
    });
    if (roleUrl && roleClear) roleClear.addEventListener('click', function () {
        var label = presetSel.options[presetSel.selectedIndex].text;
        post(roleUrl, {preset: presetSel.value, action: 'clear'}).then(function () {
            drawerSay(okBox, 'Default for ' + label + ' cleared; the recommended layout applies.');
        }).catch(function (err) { drawerSay(errBox, 'Not cleared: ' + err.message); });
    });

    window.addEventListener('beforeunload', function (e) {
        if (editing && dirty) { e.preventDefault(); e.returnValue = ''; }
    });

    // ------------------------------------------------------------------
    // Public API and start
    // ------------------------------------------------------------------
    window.Clientst0rDashboard = {
        register: function (key, mod) {
            if (typeof key !== 'string' || !mod) return;
            var had = modules[key];
            modules[key] = mod;
            if (!started) return;
            root.querySelectorAll('.dash-w[data-key="' + key + '"]').forEach(function (a) {
                var st = stateOf(a);
                if (st.mounted && had && typeof had.destroy === 'function') {
                    try { had.destroy(a.querySelector('.dash-w-body')); } catch (e) { /* ignore */ }
                    st.mounted = false;
                }
                if (st.last) mount(a);
            });
        },
        refresh: function (key) {
            var jobs = [];
            root.querySelectorAll('.dash-w[data-key="' + key + '"]').forEach(function (a) { jobs.push(refreshWidget(a, true)); });
            return Promise.all(jobs);
        },
        reload: function (article) { return loadBody(article, true); },
        saveSettings: function (key, obj) {
            var a = root.querySelector('.dash-w[data-key="' + key + '"]');
            return a ? saveSettings(a, obj) : Promise.reject(new Error('No such widget'));
        },
        size: function (article) { return sizeOf(article); },
        isEditing: function () { return editing; },
        refreshFigures: refreshKpis
    };

    var started = false;
    function start() {
        if (started) return;
        started = true;
        initGrid();
        articles().forEach(function (a) { loadBody(a); });
        loadLazyKpis();
        syncLibrary();
        if (document.fonts && document.fonts.ready) document.fonts.ready.then(scheduleFit);
        window.addEventListener('load', scheduleFit);
    }
    // Module scripts load after this file; start once they have registered.
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else setTimeout(start, 0);
})();
