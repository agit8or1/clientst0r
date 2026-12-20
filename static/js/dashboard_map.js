/*
 * 152.6 Client locations map (dashboard widget "map").
 *
 * Module contract: window.Clientst0rDashboard.register('map', {mount, resize,
 * refresh, destroy}). Without that host (older dashboard pages) the module
 * mounts itself on every [data-dashmap] element and refreshes on its own.
 *
 * Data: GET data-data-url (locations.dashboard_map.map_data, scoped and
 * re-checked by the server). Refresh updates only markers whose data changed
 * and keeps the user's position. The position the user leaves is saved per
 * user and per view (POST data-view-url). Leaflet and Leaflet.markercluster
 * are the vendored copies (same-origin URLs from the template only).
 * No inline styles: markers are SVG divIcons coloured by CSS classes.
 */
(function () {
    'use strict';

    var STATUSES = ['critical', 'warning', 'healthy', 'unknown'];
    var RANK = {unknown: 0, healthy: 1, warning: 2, critical: 3};
    var LABEL = {critical: 'Critical', warning: 'Warning', healthy: 'Healthy', unknown: 'Unknown'};
    var SELF_REFRESH_MS = 120000;
    var SAVE_DELAY_MS = 1200;
    var DIRECTIONS_PREFIX = 'https://www.openstreetmap.org/directions?';
    var active = new Set();
    var states = new WeakMap();

    function esc(value) {
        return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
            return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
        });
    }

    function safePath(u) {
        return (typeof u === 'string' && u.charAt(0) === '/' && u.charAt(1) !== '/' && u.charAt(1) !== '\\') ? u : '';
    }

    function sameOrigin(u) {
        try { return !!u && new URL(u, window.location.href).origin === window.location.origin; }
        catch (e) { return false; }
    }

    // Libraries and stylesheets load only from this origin's static files (/static/): never from uploaded
    // media or any other same-origin path, whatever the data attribute holds.
    function staticAsset(u) {
        if (!sameOrigin(u)) return '';
        var p = new URL(u, window.location.href);
        return /^\/static\/[A-Za-z0-9._\/-]+\.(js|css)$/.test(p.pathname) && p.pathname.indexOf('..') === -1 ? p.pathname : '';
    }

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) return meta.content;
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    // ------------------------------------------------------------------
    // Library loading (vendored, same-origin only, once per page)
    // ------------------------------------------------------------------
    var loads = {};
    function loadCss(src) {
        var url = staticAsset(src);
        if (!url || document.querySelector('link[data-dmap-css="' + url + '"]')) return;
        var link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = url;
        link.setAttribute('data-dmap-css', url);
        document.head.appendChild(link);
    }
    function loadJs(src, ready) {
        if (ready()) return Promise.resolve();
        var url = staticAsset(src);
        if (!url) return Promise.reject(new Error('library URL is not a static file of this site'));
        if (loads[url]) return loads[url];
        loads[url] = new Promise(function (resolve, reject) {
            var s = document.createElement('script');
            s.src = url;
            s.async = true;
            s.onload = function () { if (ready()) resolve(); else { loads[url] = null; reject(new Error('library did not load')); } };
            s.onerror = function () { loads[url] = null; reject(new Error('library did not load')); };
            document.head.appendChild(s);
        });
        return loads[url];
    }
    function loadLibs(root) {
        loadCss(root.getAttribute('data-leaflet-css'));
        loadCss(root.getAttribute('data-cluster-css'));
        if (!document.querySelector('link[href$="dashboard_map.css"]')) loadCss(root.getAttribute('data-map-css'));
        return loadJs(root.getAttribute('data-leaflet-js'), function () { return !!window.L; })
            .then(function () {
                return loadJs(root.getAttribute('data-cluster-js'),
                    function () { return !!(window.L && window.L.markerClusterGroup); });
            });
    }

    // ------------------------------------------------------------------
    // Markers
    // ------------------------------------------------------------------
    function status(site) { return STATUSES.indexOf(site.status) >= 0 ? site.status : 'unknown'; }

    function pinIcon(st, selected) {
        return L.divIcon({
            className: 'dmap-marker',
            html: '<svg class="dmap-pin dmap-pin--' + st + (selected ? ' is-selected' : '') +
                '" viewBox="0 0 28 40" width="28" height="40" aria-hidden="true" focusable="false">' +
                '<path class="dmap-pin__body" d="M14 1C6.8 1 1 6.8 1 14c0 9.6 11.2 22.6 12.2 23.7a1.1 1.1 0 0 0 1.6 0C15.8 36.6 27 23.6 27 14 27 6.8 21.2 1 14 1z"/>' +
                '<circle class="dmap-pin__centre" cx="14" cy="14" r="5.2"/></svg>',
            iconSize: [28, 40], iconAnchor: [14, 39], popupAnchor: [0, -34], tooltipAnchor: [0, -30]
        });
    }

    function clusterIcon(cluster) {
        var worst = 'unknown';
        cluster.getAllChildMarkers().forEach(function (m) {
            var st = m.options.dmapStatus || 'unknown';
            if (RANK[st] > RANK[worst]) worst = st;
        });
        var n = cluster.getChildCount();
        var size = n < 10 ? 34 : (n < 100 ? 40 : 46);
        return L.divIcon({
            className: 'dmap-cluster-wrap',
            html: '<div class="dmap-cluster dmap-cluster--' + worst + ' dmap-cluster--s' + size + '"><span>' + n + '</span></div>',
            iconSize: [size, size]
        });
    }

    function when(iso) {
        if (!iso) return '';
        var d = new Date(iso);
        return isNaN(d.getTime()) ? '' : d.toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
    }

    function tooltipHtml(s) {
        var st = status(s);
        return '<div class="dmap-tip"><strong>' + esc(s.name) + '</strong>' +
            '<span class="dmap-tip__org">' + esc(s.org_name) + '</span>' +
            '<span class="dmap-tip__status"><span class="dmap-key dmap-key--' + st + '" aria-hidden="true"></span>' +
            esc(LABEL[st]) + ' — ' + esc(s.reason || '') + '</span></div>';
    }

    function fact(label, value) {
        if (value === null || value === undefined || value === '') return '';
        return '<dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd>';
    }

    // 152.72: the map data names each site's links by key ("acts"); their
    // URLs come once per response as templates ("actions").
    function expandActions(site, templates) {
        if (site.actions || !site.acts) return;
        var byKey = {};
        (templates || []).forEach(function (t) { byKey[t.key] = t; });
        site.actions = site.acts.map(function (k) {
            var t = byKey[k];
            if (!t || typeof t.url !== 'string') return null;
            var url = t.url.split('{site}').join(encodeURIComponent(String(site.id)))
                .split('{org}').join(encodeURIComponent(String(site.org_id)));
            if (t.external) {
                url = url.split('{lat}').join(Number(site.lat).toFixed(6))
                    .split('{lng}').join(Number(site.lng).toFixed(6));
            }
            return {key: t.key, label: t.label, url: url, external: !!t.external};
        }).filter(Boolean);
    }

    function popupHtml(s) {
        var st = status(s);
        var problems = (s.problems || []).slice(0, 5).map(function (p) { return '<li>' + esc(p) + '</li>'; }).join('');
        var actions = (s.actions || []).map(function (a) {
            if (a.external) {
                if (typeof a.url !== 'string' || a.url.indexOf(DIRECTIONS_PREFIX) !== 0) return '';
                return '<a class="btn btn-sm btn-outline-secondary" href="' + esc(a.url) +
                    '" target="_blank" rel="noopener noreferrer">' + esc(a.label) +
                    ' <i class="fas fa-up-right-from-square" aria-hidden="true"></i></a>';
            }
            var u = safePath(a.url);
            if (!u) return '';
            var cls = a.key === 'c360' ? 'btn-primary' : 'btn-outline-secondary';
            return '<a class="btn btn-sm ' + cls + '" href="' + esc(u) + '">' + esc(a.label) + '</a>';
        }).join('');
        return '<div class="dmap-pop">' +
            '<div class="dmap-pop__head"><span class="dmap-badge dmap-badge--' + st + '">' + esc(LABEL[st]) + '</span>' +
            '<h3 class="dmap-pop__title">' + (s.primary ? '<i class="fas fa-star" aria-label="Primary site"></i> ' : '') + esc(s.name) + '</h3></div>' +
            '<div class="dmap-pop__org">' + esc(s.org_name) + '</div>' +
            '<div class="dmap-pop__addr">' + esc(s.address) + '</div>' +
            '<p class="dmap-pop__reason">' + esc(s.reason || '') + '</p>' +
            (problems && (s.problems || []).length > 1 ? '<ul class="dmap-pop__problems">' + problems + '</ul>' : '') +
            '<dl class="dmap-pop__facts">' +
            fact('Open tickets', s.open_tickets) +
            fact('Critical alerts', s.critical_alerts) +
            fact('Endpoints', s.endpoints) +
            (s.monitors ? fact('Website monitors', s.monitors) : '') +
            fact('Offline devices', s.offline) +
            fact('Next onsite visit', when(s.next_visit)) +
            fact('Last update', when(s.last_update) || 'No current monitoring data') +
            '</dl>' +
            '<div class="dmap-pop__actions">' + actions + '</div></div>';
    }

    // ------------------------------------------------------------------
    // Filters
    // ------------------------------------------------------------------
    function visible(state, s) {
        if (state.customer && String(s.org_id) !== state.customer) return false;
        switch (state.filter) {
            case 'critical': case 'warning': case 'healthy': case 'unknown': return status(s) === state.filter;
            case 'tickets': return (s.open_tickets || 0) > 0;
            case 'visits': return !!s.next_visit;
            default: return true;
        }
    }

    function applyFilter(state) {
        var add = [], remove = [];
        state.markers.forEach(function (entry) {
            var show = visible(state, entry.site);
            var has = state.cluster.hasLayer(entry.marker);
            if (show && !has) add.push(entry.marker);
            else if (!show && has) remove.push(entry.marker);
        });
        if (remove.length) state.cluster.removeLayers(remove);
        if (add.length) state.cluster.addLayers(add);
        updateCounts(state);
    }

    function updateCounts(state) {
        var root = state.root, n = {critical: 0, warning: 0, healthy: 0, unknown: 0}, shown = 0;
        state.markers.forEach(function (e) {
            if (state.customer && String(e.site.org_id) !== state.customer) return;
            n[status(e.site)] += 1;
            if (visible(state, e.site)) shown += 1;
        });
        STATUSES.forEach(function (k) {
            var el = root.querySelector('[data-dmap-n="' + k + '"]');
            if (el) el.textContent = '(' + n[k] + ')';
        });
        var data = state.data || {};
        var count = root.querySelector('[data-dmap-count]');
        if (count) {
            var total = data.mapped || 0;
            var txt = total === 1 ? '1 site mapped' : total + ' sites mapped';
            if (shown !== total) txt = shown + ' of ' + txt;
            if (data.truncated) txt += ' (first ' + total + ' shown)';
            count.textContent = txt;
        }
        var miss = root.querySelector('[data-dmap-missing]');
        if (miss) {
            var m = data.missing || 0;
            miss.hidden = !m || !safePath(miss.getAttribute('href'));
            miss.textContent = m === 1 ? '1 without coordinates' : m + ' without coordinates';
        }
        var src = root.querySelector('[data-dmap-sources]');
        if (src) {
            src.textContent = (data.sources && data.sources.length)
                ? 'Status from ' + data.sources.join(', ') + '.' : '';
        }
    }

    function syncCustomers(state) {
        var sel = state.root.querySelector('[data-dmap-customer]');
        if (!sel) return;
        var list = (state.data && state.data.customers) || [];
        var keep = state.customer;
        var opts = '<option value="">All customers</option>' + list.map(function (c) {
            return '<option value="' + esc(c.id) + '">' + esc(c.name) + '</option>';
        }).join('');
        if (sel.getAttribute('data-sig') !== opts) {
            sel.innerHTML = opts;
            sel.setAttribute('data-sig', opts);
        }
        if (keep && !list.some(function (c) { return String(c.id) === keep; })) keep = state.customer = '';
        sel.value = keep;
        sel.hidden = list.length < 2;
    }

    // ------------------------------------------------------------------
    // Map
    // ------------------------------------------------------------------
    function message(state, text, link) {
        var msg = state.root.querySelector('[data-dmap-msg]');
        if (!msg) return;
        msg.hidden = !text;
        if (text) msg.querySelector('span').textContent = text;
        var a = msg.querySelector('[data-dmap-msg-link]');
        if (a) a.hidden = !link;
    }

    function control(state) {
        var Ctl = L.Control.extend({
            options: {position: 'topright'},
            onAdd: function () {
                var box = L.DomUtil.create('div', 'leaflet-bar dmap-ctl');
                [['fit', 'fa-expand-arrows-alt', 'Fit all sites'],
                 ['reset', 'fa-rotate-left', 'Reset the saved view'],
                 ['full', 'fa-expand', 'Full screen']].forEach(function (b) {
                    var a = L.DomUtil.create('button', 'dmap-ctl__btn', box);
                    a.type = 'button';
                    a.title = b[2];
                    a.setAttribute('aria-label', b[2]);
                    a.setAttribute('data-dmap-ctl', b[0]);
                    a.innerHTML = '<i class="fas ' + b[1] + '" aria-hidden="true"></i>';
                });
                L.DomEvent.disableClickPropagation(box);
                L.DomEvent.on(box, 'click', function (e) {
                    var btn = e.target.closest('[data-dmap-ctl]');
                    if (!btn) return;
                    var what = btn.getAttribute('data-dmap-ctl');
                    if (what === 'fit') fitAll(state);
                    else if (what === 'reset') resetView(state);
                    else toggleFull(state);
                });
                return box;
            }
        });
        return new Ctl();
    }

    function auto(state, fn) {
        state.auto += 1;
        fn();
        // moveend may not fire when nothing moved.
        setTimeout(function () { state.auto = Math.max(0, state.auto - 1); }, 600);
    }

    function fitAll(state) {
        var layers = [];
        state.markers.forEach(function (e) { if (state.cluster.hasLayer(e.marker)) layers.push(e.marker); });
        if (!layers.length) state.markers.forEach(function (e) { layers.push(e.marker); });
        if (!layers.length) return;
        var b = L.featureGroup(layers).getBounds();
        auto(state, function () {
            if (layers.length === 1) state.map.setView(b.getCenter(), Math.max(state.zoom, 12));
            else state.map.fitBounds(b.pad(0.12), {maxZoom: 14, paddingTopLeft: [16, 40], paddingBottomRight: [16, 8]});  // room for the pins above their points
        });
    }

    function postView(state, body) {
        var url = safePath(state.root.getAttribute('data-view-url'));
        if (!url) return Promise.resolve();
        return fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfToken(),
                      'X-Requested-With': 'XMLHttpRequest'},
            body: JSON.stringify(body)
        }).catch(function () { /* the next move tries again */ });
    }

    function resetView(state) {
        clearTimeout(state.saveTimer);
        postView(state, {reset: true});
        fitAll(state);
    }

    function scheduleSave(state) {
        if (state.auto > 0) return;
        clearTimeout(state.saveTimer);
        state.saveTimer = setTimeout(function () {
            if (!state.map) return;
            var c = state.map.getCenter();
            postView(state, {lat: Math.round(c.lat * 1e6) / 1e6, lng: Math.round(L.Util.wrapNum(c.lng, [-180, 180], true) * 1e6) / 1e6,
                             zoom: Math.min(19, Math.max(1, Math.round(state.map.getZoom())))});
        }, SAVE_DELAY_MS);
    }

    function isFull(state) {
        return document.fullscreenElement === state.root || state.root.classList.contains('dmap--full');
    }

    function toggleFull(state) {
        var root = state.root;
        if (document.fullscreenElement === root) { document.exitFullscreen(); return; }
        if (root.classList.contains('dmap--full')) { root.classList.remove('dmap--full'); syncFull(state); return; }
        if (root.requestFullscreen) {
            root.requestFullscreen().catch(function () { root.classList.add('dmap--full'); syncFull(state); });
        } else {
            root.classList.add('dmap--full');
            syncFull(state);
        }
    }

    function syncFull(state) {
        var full = isFull(state);
        var b = state.root.querySelector('[data-dmap-ctl="full"]');
        if (b) {
            b.title = full ? 'Leave full screen' : 'Full screen';
            b.setAttribute('aria-label', b.title);
            b.setAttribute('aria-pressed', full ? 'true' : 'false');
            b.querySelector('i').className = 'fas ' + (full ? 'fa-compress' : 'fa-expand');
        }
        invalidate(state);
    }

    function invalidate(state) {
        if (!state.map) return;
        clearTimeout(state.sizeTimer);
        state.sizeTimer = setTimeout(function () {
            // A size change is not the user moving the map: not saved.
            if (state.map) auto(state, function () { state.map.invalidateSize({pan: false}); });
        }, 60);
    }

    function createMap(state) {
        var root = state.root;
        var canvas = root.querySelector('[data-dmap-canvas]');
        var map = state.map = L.map(canvas, {
            dragging: root.getAttribute('data-dragging') !== 'false',
            zoomControl: true, scrollWheelZoom: true, touchZoom: true, doubleClickZoom: true,
            boxZoom: true, keyboard: true, worldCopyJump: true, minZoom: 2, maxZoom: 18
        }).setView([20, 0], 2);
        // The tile provider already allowed by the CSP (settings.CSP_MAP_TILE_HOSTS);
        // the request carries only tile coordinates. Dark mode darkens it in CSS.
        var tiles = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors',
            maxZoom: 19, crossOrigin: false
        });
        var tileNote = root.querySelector('[data-dmap-tiles]');
        var errors = 0;
        tiles.on('tileerror', function () {
            errors += 1;
            if (tileNote && errors >= 3) tileNote.hidden = false;
        });
        tiles.on('tileload', function () {
            errors = 0;
            if (tileNote) tileNote.hidden = true;
        });
        tiles.addTo(map);
        control(state).addTo(map);
        state.cluster = L.markerClusterGroup({
            showCoverageOnHover: false, maxClusterRadius: 44, spiderfyOnMaxZoom: true,
            chunkedLoading: true, iconCreateFunction: clusterIcon
        });
        map.addLayer(state.cluster);
        map.on('moveend', function () {
            if (state.auto > 0) { state.auto -= 1; return; }
            scheduleSave(state);
        });
        state.onFull = function () { syncFull(state); };
        document.addEventListener('fullscreenchange', state.onFull);
        state.onKey = function (e) {
            if (e.key === 'Escape' && root.classList.contains('dmap--full')) {
                root.classList.remove('dmap--full');
                syncFull(state);
            }
        };
        document.addEventListener('keydown', state.onKey);
        if (window.ResizeObserver) {
            state.ro = new ResizeObserver(function () { invalidate(state); });
            state.ro.observe(canvas);
        }
    }

    function render(state, data, first) {
        state.data = data;
        var seen = new Set();
        var changed = false;
        (data.sites || []).forEach(function (s) {
            seen.add(s.id);
            expandActions(s, data.actions);
            var e = state.markers.get(s.id);
            var st = status(s);
            if (!e) {
                var m = L.marker([s.lat, s.lng], {
                    icon: pinIcon(st), title: s.name + ' — ' + LABEL[st], alt: s.name, keyboard: true,
                    riseOnHover: true, dmapStatus: st
                });
                // 152.72: tooltip and popup are built when shown, from the
                // site as last loaded (thousands of sites, few opened).
                var id = s.id;
                var current = function () { var x = state.markers.get(id); return x ? x.site : s; };
                m.bindTooltip(function () { return tooltipHtml(current()); },
                              {direction: 'top', className: 'dmap-tooltip', opacity: 1});
                m.bindPopup(function () { return popupHtml(current()); },
                            {className: 'dmap-popup', maxWidth: 320, minWidth: 240, autoPanPadding: [24, 24]});
                m.on('popupopen', function (ev) {
                    m.closeTooltip();
                    // Keep the popup inside a short widget: a popup taller than
                    // the map pans its marker out of view, and the cluster layer
                    // then drops the marker and closes the popup.
                    var room = Math.max(110, state.map.getSize().y - 70);
                    if (ev.popup.options.maxHeight !== room) {
                        ev.popup.options.maxHeight = room;
                        ev.popup.update();
                    }
                });
                state.markers.set(s.id, {marker: m, site: s, sig: s.sig});
                changed = true;
                return;
            }
            if (e.sig === s.sig) { e.site = s; return; }
            e.marker.options.dmapStatus = st;
            e.marker.setLatLng([s.lat, s.lng]);
            e.marker.setIcon(pinIcon(st));
            e.site = s;
            e.sig = s.sig;
            // Open ones show the new data now; the rest when next opened.
            if (e.marker.isTooltipOpen()) e.marker.getTooltip().update();
            if (e.marker.isPopupOpen()) e.marker.getPopup().update();
            changed = true;
        });
        var gone = [];
        state.markers.forEach(function (e, id) {
            if (!seen.has(id)) { gone.push(e.marker); state.markers.delete(id); }
        });
        if (gone.length) { state.cluster.removeLayers(gone); changed = true; }
        syncCustomers(state);
        applyFilter(state);
        if (changed) state.cluster.refreshClusters();

        if (!state.markers.size) {
            message(state, data.missing
                ? 'No site has map coordinates yet. Add an address to a location to place it on the map.'
                : 'No client locations yet.', true);
        } else {
            message(state, '');
        }
        if (first && state.markers.size) {
            var v = data.view;
            if (v && isFinite(v.lat) && isFinite(v.lng) && isFinite(v.zoom)) {
                auto(state, function () { state.map.setView([v.lat, v.lng], v.zoom); });
            } else {
                fitAll(state);
            }
        }
        state.root.setAttribute('data-dmap-ready', 'true');
    }

    function load(state, first) {
        var url = safePath(state.root.getAttribute('data-data-url'));
        if (!url) { message(state, 'The map is not available here.'); return Promise.resolve(); }
        if (state.inflight) return state.inflight;
        state.root.setAttribute('aria-busy', 'true');
        var headers = {'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'};
        // 152.74: unchanged data answers 304 (nothing to download or redraw).
        if (state.etag && state.data && !first) headers['If-None-Match'] = state.etag;
        state.inflight = fetch(url, {credentials: 'same-origin', cache: 'no-store', headers: headers})
            .then(function (r) {
                if (r.status === 403) throw new Error('forbidden');
                if (r.status === 304 && state.data) return null;
                if (!r.ok) throw new Error('HTTP ' + r.status);
                state.etag = r.headers.get('ETag') || '';
                return r.json();
            })
            .then(function (data) {
                if (state.destroyed) return;
                state.root.classList.remove('is-stale');
                if (data) render(state, data, first);
            })
            .catch(function (err) {
                if (state.destroyed) return;
                if (String(err && err.message) === 'forbidden') {
                    message(state, 'The client locations map is not available to you here.');
                } else if (state.markers.size) {
                    // Keep the last markers, marked as possibly out of date.
                    state.root.classList.add('is-stale');
                    var c = state.root.querySelector('[data-dmap-count]');
                    if (c) c.textContent = 'Could not refresh; showing the last data';
                } else {
                    message(state, 'The map data could not be loaded. It will be tried again.');
                }
            })
            .finally(function () {
                state.inflight = null;
                state.root.removeAttribute('aria-busy');
            });
        return state.inflight;
    }

    // ------------------------------------------------------------------
    // Module API
    // ------------------------------------------------------------------
    function rootOf(el) {
        if (!el) return null;
        if (el.matches && el.matches('[data-dashmap]')) return el;
        return el.querySelector ? el.querySelector('[data-dashmap]') : null;
    }

    function mount(el) {
        var root = rootOf(el);
        if (!root || states.has(root)) return;
        var state = {
            root: root, map: null, cluster: null, markers: new Map(), data: null,
            filter: root.getAttribute('data-filter') || 'all', customer: '',
            zoom: parseInt(root.getAttribute('data-zoom'), 10) || 4,
            auto: 0, saveTimer: null, sizeTimer: null, inflight: null, destroyed: false, ro: null
        };
        states.set(root, state);
        active.add(root);
        var fsel = root.querySelector('[data-dmap-filter]');
        if (fsel) {
            fsel.value = state.filter;
            if (fsel.value !== state.filter) { state.filter = 'all'; fsel.value = 'all'; }
            state.onFilter = function () { state.filter = fsel.value; if (state.cluster) applyFilter(state); };
            fsel.addEventListener('change', state.onFilter);
        }
        var csel = root.querySelector('[data-dmap-customer]');
        if (csel) {
            state.onCustomer = function () {
                state.customer = csel.value;
                if (state.cluster) { applyFilter(state); if (state.customer) fitAll(state); }
            };
            csel.addEventListener('change', state.onCustomer);
        }
        message(state, 'Loading map…');
        loadLibs(root).then(function () {
            if (state.destroyed) return;
            createMap(state);
            return load(state, true);
        }).catch(function () {
            if (!state.destroyed) message(state, 'The map could not be loaded. Reload the page to try again.');
        });
    }

    function resize(el) {
        var root = rootOf(el), state = root && states.get(root);
        if (state) invalidate(state);
    }

    function refresh(el) {
        var root = rootOf(el), state = root && states.get(root);
        if (!state || !state.map || document.hidden) return Promise.resolve();
        return load(state, false);
    }

    function destroy(el) {
        var root = rootOf(el), state = root && states.get(root);
        if (!state) return;
        state.destroyed = true;
        clearTimeout(state.saveTimer);
        clearTimeout(state.sizeTimer);
        if (state.ro) state.ro.disconnect();
        if (state.onFull) document.removeEventListener('fullscreenchange', state.onFull);
        if (state.onKey) document.removeEventListener('keydown', state.onKey);
        var fsel = root.querySelector('[data-dmap-filter]');
        if (fsel && state.onFilter) fsel.removeEventListener('change', state.onFilter);
        var csel = root.querySelector('[data-dmap-customer]');
        if (csel && state.onCustomer) csel.removeEventListener('change', state.onCustomer);
        if (document.fullscreenElement === root) document.exitFullscreen();
        if (state.map) {
            state.map.remove();
            // Leaflet leaves its classes on the container; a later mount
            // starts from the template's markup.
            var canvas = root.querySelector('[data-dmap-canvas]');
            if (canvas) {
                Array.from(canvas.classList).forEach(function (c) {
                    if (c.indexOf('leaflet-') === 0) canvas.classList.remove(c);
                });
                canvas.removeAttribute('tabindex');
            }
            state.map = null;
        }
        state.markers.clear();
        states.delete(root);
        active.delete(root);
    }

    var api = {mount: mount, resize: resize, refresh: refresh, destroy: destroy};
    window.Clientst0rDashboardMap = api;

    // Without the dashboard host: mount every map, drop maps whose element
    // left the page, refresh while the tab is visible.
    function selfHost() {
        function sweep() {
            active.forEach(function (root) { if (!document.body.contains(root)) destroy(root); });
            document.querySelectorAll('[data-dashmap]').forEach(mount);
        }
        sweep();
        document.addEventListener('dash:loaded', sweep);
        setInterval(function () {
            if (document.hidden) return;
            active.forEach(function (root) { refresh(root); });
        }, SELF_REFRESH_MS);
    }

    function start() {
        var host = window.Clientst0rDashboard;
        if (host && typeof host.register === 'function') host.register('map', api);
        else selfHost();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();
