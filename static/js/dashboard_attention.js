/*
 * Needs attention panel (Batch 2): keyboard navigation, scope switch, ticket
 * preview, and keeping the scope, the selected ticket and the scroll position
 * across a preview and a round trip to the ticket page.
 *
 * Keys on the list: Up/Down (or k/j) move, Home/End jump, Enter opens the
 * ticket (it is a link), P or Space opens the preview. In the preview Esc
 * closes it and focus returns to the same row. The data always comes from
 * the server (the widget endpoint and psa:ticket_preview re-check access).
 *
 * Phase 152: also the compact widget menus ([data-dw-menu]) and widget
 * options ([data-dw-setting]) of the operational widgets (Needs attention,
 * Today's schedule), and the module registration with the dashboard host.
 */
(function () {
    'use strict';

    var STORE = 'dash-attention-state';
    var MAX_AGE = 30 * 60 * 1000;
    var drawer = null, lastRow = null, restored = false;

    function read() {
        try { return JSON.parse(window.sessionStorage.getItem(STORE) || 'null'); } catch (e) { return null; }
    }
    function write(state) {
        try { window.sessionStorage.setItem(STORE, JSON.stringify(state)); } catch (e) { /* private mode */ }
    }

    function panel(el) { return el ? el.closest('.dash-w[data-key$="attention"]') : null; }
    // Rows the page shows (dashboard.js hides the ones that don't fit).
    function rowsOf(list) { return Array.prototype.slice.call(list.querySelectorAll('li:not([hidden]):not(.dash-fit-hidden) > [data-att-row]')); }

    function select(row, focus) {
        var list = row.closest('[data-att-list]');
        rowsOf(list).forEach(function (r) {
            var on = r === row;
            r.setAttribute('tabindex', on ? '0' : '-1');
            r.classList.toggle('is-selected', on);
            if (on) r.setAttribute('aria-current', 'true'); else r.removeAttribute('aria-current');
        });
        if (focus) row.focus({preventScroll: false});
    }

    function remember(row) {
        var art = panel(row);
        if (!art) return;
        var att = art.querySelector('[data-att]');
        var body = art.querySelector('.dash-w-body');
        write({
            key: art.getAttribute('data-key'),
            scope: att ? att.getAttribute('data-att-scope') : '',
            ticket: row ? row.getAttribute('data-ticket') : '',
            panelScroll: body ? body.scrollTop : 0,
            pageScroll: window.scrollY,
            at: Date.now()
        });
    }

    // ---------------------------------------------------------------- preview
    function buildDrawer() {
        if (drawer) return drawer;
        drawer = document.createElement('aside');
        drawer.className = 'att-drawer';
        drawer.id = 'att-preview';
        drawer.setAttribute('role', 'dialog');
        drawer.setAttribute('aria-modal', 'true');
        drawer.setAttribute('aria-label', 'Ticket preview');
        drawer.hidden = true;
        drawer.innerHTML = '<div class="att-drawer-head"><span class="att-drawer-title">Ticket preview</span>' +
            '<button type="button" class="att-drawer-close" data-att-close aria-label="Close preview">' +
            '<i class="fas fa-xmark" aria-hidden="true"></i></button></div>' +
            '<div class="att-drawer-body" tabindex="-1"></div>';
        var back = document.createElement('div');
        back.className = 'att-drawer-backdrop';
        back.hidden = true;
        back.addEventListener('click', closePreview);
        drawer._backdrop = back;
        document.body.appendChild(back);
        document.body.appendChild(drawer);
        drawer.addEventListener('click', function (e) {
            if (e.target.closest('[data-att-close]')) closePreview();
        });
        drawer.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                e.stopPropagation();
                e.preventDefault();
                closePreview();
            } else if (e.key === 'Tab') {
                var f = drawer.querySelectorAll('a[href], button:not([disabled]), [tabindex="0"]');
                if (!f.length) return;
                var first = f[0], last = f[f.length - 1];
                if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
                else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
            }
        });
        return drawer;
    }

    function openPreview(row) {
        var d = buildDrawer();
        lastRow = row;
        select(row, false);
        remember(row);
        var body = d.querySelector('.att-drawer-body');
        body.innerHTML = '<p class="att-muted"><i class="fas fa-spinner fa-spin" aria-hidden="true"></i> Loading…</p>';
        d.hidden = false;
        d._backdrop.hidden = false;
        document.body.classList.add('att-has-preview');
        d.querySelector('[data-att-close]').focus();
        fetch(row.getAttribute('data-preview-url'), {
            credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.text();
        }).then(function (html) {
            body.innerHTML = html;
            var title = body.querySelector('#att-pv-title');
            if (title) d.setAttribute('aria-labelledby', 'att-pv-title');
            body.querySelectorAll('a[href]').forEach(function (a) {
                a.addEventListener('click', function () { remember(lastRow); });
            });
        }).catch(function () {
            body.innerHTML = '<p class="att-warn" role="alert">The preview could not be loaded. ' +
                'Press Esc and open the ticket instead.</p>';
        });
    }

    function closePreview() {
        if (!drawer || drawer.hidden) return;
        drawer.hidden = true;
        drawer._backdrop.hidden = true;
        document.body.classList.remove('att-has-preview');
        if (lastRow && document.body.contains(lastRow)) {
            select(lastRow, false);
            lastRow.focus({preventScroll: true});
        }
    }

    // ------------------------------------------------------------------ keys
    document.addEventListener('keydown', function (e) {
        var row = e.target.closest ? e.target.closest('[data-att-row]') : null;
        if (!row || e.altKey || e.ctrlKey || e.metaKey) return;
        var rows = rowsOf(row.closest('[data-att-list]'));
        var i = rows.indexOf(row), next = null;
        switch (e.key) {
            case 'ArrowDown': case 'j': next = rows[Math.min(i + 1, rows.length - 1)]; break;
            case 'ArrowUp': case 'k': next = rows[Math.max(i - 1, 0)]; break;
            case 'Home': next = rows[0]; break;
            case 'End': next = rows[rows.length - 1]; break;
            case 'p': case 'P': case ' ':
                e.preventDefault();
                openPreview(row);
                return;
            case 'Enter':
                remember(row);
                return;  // the link opens the ticket
            default: return;
        }
        e.preventDefault();
        if (next) select(next, true);
    });

    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-att-preview]');
        if (btn) {
            var row = btn.parentNode.querySelector('[data-att-row]');
            if (row) { e.preventDefault(); openPreview(row); }
            return;
        }
        var row2 = e.target.closest('[data-att-row]');
        if (row2) { select(row2, false); remember(row2); return; }
        var keep = e.target.closest('[data-att-keep]');
        if (keep) { remember(null); return; }
        var setting = e.target.closest('[data-dw-setting]');
        if (setting && !e.ctrlKey && !e.metaKey && !e.shiftKey && applySetting(setting)) {
            e.preventDefault();
            return;
        }
        var link = e.target.closest('[data-att-scope-link]');
        if (link && window.DashWidgets && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
            var art = panel(link);
            if (!art) return;
            e.preventDefault();
            var params = new URLSearchParams(window.location.search);
            params.set('ascope', link.getAttribute('data-att-scope-link'));
            history.replaceState(history.state, '', window.location.pathname + '?' + params.toString());
            write(null);
            window.DashWidgets.reload(art).then(function () {
                var cur = art.querySelector('[data-att-scope-link][aria-current="true"]');
                if (cur) cur.focus();
            });
        }
    });

    // ------------------------------------------------------ widget settings
    // Phase 152: a widget option chosen from the compact widget menu
    // ([data-dw-setting]: scope Mine / Team / All, schedule Mine / Everyone)
    // is handed to the dashboard host, which saves it in the user's layout
    // (server side) and re-fetches the widget. Without the host the
    // attention scope falls back to its ?ascope= link.
    function widgetOf(el) { return el.closest('.dash-w[data-key], [data-gs-id], .grid-stack-item'); }
    function applySetting(el) {
        var art = widgetOf(el);
        var key = el.getAttribute('data-dw-setting'), value = el.getAttribute('data-dw-value');
        var menu = el.closest('details');
        if (menu) menu.open = false;
        if (!art) return false;
        var api = window.Clientst0rDashboard;
        if (api && typeof api.setSetting === 'function') {
            write(null);
            api.setSetting(art, key, value);
            return true;
        }
        var ev = new CustomEvent('dash:widget-setting', {bubbles: true, cancelable: true,
            detail: {key: key, value: value}});
        // A host listener that handles it calls preventDefault().
        return !art.dispatchEvent(ev);
    }

    // Compact widget menus: one open at a time; Esc or a click outside closes.
    document.addEventListener('click', function (e) {
        document.querySelectorAll('details[data-dw-menu][open]').forEach(function (d) {
            if (!d.contains(e.target)) d.open = false;
        });
    });
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') return;
        var open = document.querySelector('details[data-dw-menu][open]');
        if (open) { open.open = false; var s = open.querySelector('summary'); if (s) s.focus(); }
    });

    // A row reached by Tab (or a click) becomes the selected row.
    document.addEventListener('focusin', function (e) {
        var row = e.target.closest ? e.target.closest('[data-att-row]') : null;
        if (row) select(row, false);
    });

    // --------------------------------------------------------------- restore
    // The other panels load after this one and change the page height, so
    // the page position is applied again until it holds or the user moves.
    function keepPageScroll(y) {
        var stop = false, tries = 0;
        function off() { stop = true; }
        ['wheel', 'touchstart', 'keydown', 'mousedown'].forEach(function (ev) {
            window.addEventListener(ev, off, {once: true, passive: true});
        });
        (function apply() {
            if (stop) return;
            if (Math.abs(window.scrollY - y) > 1) window.scrollTo(0, y);
            if (++tries < 12) setTimeout(apply, 150);
        }());
    }

    function restore(art) {
        if (restored) return;
        var st = read();
        var att = art.querySelector('[data-att]');
        if (!st || !att || st.key !== art.getAttribute('data-key') || (Date.now() - (st.at || 0)) > MAX_AGE) return;
        if (st.scope && st.scope !== att.getAttribute('data-att-scope')) return;
        restored = true;
        var body = art.querySelector('.dash-w-body');
        if (body) body.scrollTop = st.panelScroll || 0;
        if (typeof st.pageScroll === 'number') keepPageScroll(st.pageScroll);
        if (st.ticket) {
            var list = art.querySelector('[data-att-list]');
            var row = list ? list.querySelector('[data-att-row][data-ticket="' + CSS.escape(st.ticket) + '"]') : null;
            if (row) {
                select(row, false);
                row.focus({preventScroll: true});
            }
        }
    }

    // Phase 152 module registry (dashboard host, static/js/dashboard.js). The
    // handlers above are delegated on document and bound once, so mount and
    // refresh only restore the selection; nothing is bound per widget.
    function register() {
        var api = window.Clientst0rDashboard;
        if (!api || typeof api.register !== 'function') return false;
        api.register('attention', {
            mount: function (el) { restore(el); },
            refresh: function () {},  // never moves the focus on an automatic refresh
            resize: function () {},
            destroy: function () { closePreview(); }
        });
        return true;
    }
    if (!register()) document.addEventListener('DOMContentLoaded', register, {once: true});

    document.addEventListener('dash:loaded', function (e) {
        var art = e.target;
        if (art && art.matches && art.matches('.dash-w[data-key$="attention"]')) restore(art);
    });
    // Coming back from the ticket page through the browser's Back button
    // (page cache): the panel is still there, put the focus back.
    window.addEventListener('pageshow', function (e) {
        if (!e.persisted) return;
        restored = false;
        var art = document.querySelector('.dash-w[data-key$="attention"]');
        if (art) restore(art);
    });
}());
