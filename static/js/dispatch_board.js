/* Phase 114 — dispatch console behaviour (templates/psa/dispatch_board.html).
 *
 * Drag and drop: a queue card or due marker onto a technician's day (or a
 * point on the Day view timeline) opens the scheduling dialog; an appointment
 * onto another technician or day opens it with the new values; an appointment
 * onto the queue returns it there; the Day view's right edge resizes. Every
 * card is focusable: Enter opens the quick view, whose buttons open the same
 * dialog, so nothing needs a mouse. Changes go to the psa.dispatch endpoints,
 * which check permissions, conflicts and concurrent changes on the server;
 * the result offers Undo. The board polls for changes by other dispatchers
 * and patches only the rows, days and queue parts that changed (never while a
 * dialog is open or a drag is on). All event handlers are delegated, so
 * replaced parts need no rebinding.
 */
(function () {
    'use strict';
    var root = document.getElementById('dispatchConsole');
    if (!root) { return; }
    var body = document.getElementById('dispatchBody');
    var data = {};
    var dragging = null;
    var lastUndo = null;
    var toastTimer = null;
    var busy = false;
    var HIDDEN_KEY = 'dispatch.hiddenTechs';
    var COLLAPSED_KEY = 'dispatch.collapsedTechs';

    function readData() {
        var el = document.getElementById('dispatch-data');
        try { data = el ? JSON.parse(el.textContent) : {}; } catch (e) { data = {}; }
        data.tickets = data.tickets || {};
        data.appointments = data.appointments || {};
    }
    readData();

    function csrf() {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
    }
    function store(key, fallback) {
        try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch (e) { return fallback; }
    }
    function save(key, value) {
        try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private mode */ }
    }
    function pad(n) { return (n < 10 ? '0' : '') + n; }
    function localDate(d) { return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
    function localTime(d) { return pad(d.getHours()) + ':' + pad(d.getMinutes()); }
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
        });
    }
    function urlFor(name, id) { return data.urls[name].replace('/0/', '/' + id + '/'); }
    function canAssign() { return !!data.can_assign; }

    // ---------------------------------------------------------------- toast
    var toast = document.getElementById('dispatch-toast');
    function notify(text, isError, undo) {
        if (!toast) { return; }
        toast.querySelector('[data-toast-text]').textContent = text;
        toast.classList.toggle('error', !!isError);
        var btn = toast.querySelector('[data-toast-undo]');
        lastUndo = undo || null;
        btn.hidden = !undo;
        toast.classList.add('show');
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { toast.classList.remove('show'); lastUndo = null; }, undo ? 9000 : 4500);
    }
    toast && toast.querySelector('[data-toast-undo]').addEventListener('click', function () {
        if (!lastUndo) { return; }
        var u = lastUndo;
        lastUndo = null;
        toast.classList.remove('show');
        post(urlFor('undo', u.appointment), u).then(function (res) {
            if (res.ok) { notify('Undone.'); reload(); }
            else { notify(res.data.message || 'Could not undo.', true); reload(); }
        });
    });

    // ---------------------------------------------------------------- server
    function post(url, payload) {
        busy = true;
        return fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest'},
            body: JSON.stringify(payload)
        }).then(function (r) {
            return r.json().catch(function () { return {message: 'The server did not answer (' + r.status + ').'}; })
                .then(function (d) { return {ok: r.ok && d.ok !== false, status: r.status, data: d}; });
        }).catch(function () {
            return {ok: false, status: 0, data: {message: 'No connection to the server.'}};
        }).finally(function () { busy = false; });
    }
    // ------------------------------------------------- refreshing (114.10)
    // A refresh re-reads the board body for the visible range, then replaces
    // only the parts whose server HTML changed: a technician's row, a month
    // day, an agenda day, the summary chips, the queue's head, tabs and list,
    // and the board data. Everything else stays in place, so scroll position,
    // focus, the queue search and hidden or collapsed rows are untouched, and
    // the cards that changed are marked for a moment. When the layout itself
    // differs (another view, technicians added or reordered) the whole body
    // is replaced as before.
    var REGIONS = ['.dispatch-summary', 'tr[data-tech-row]', 'td[data-month-cell]', 'section.da-day',
                   '.dq-head', '.dq-tabs', '.dq-list', '#dispatch-data', '.dispatch-hidden-note'];
    var serverCopy = body.cloneNode(true);  // the body as the server sent it, before local state

    function regionsOf(rootEl) {
        var out = {};
        REGIONS.forEach(function (sel) {
            rootEl.querySelectorAll(sel).forEach(function (el, i) {
                out[sel + '|' + (el.dataset.techRow || el.dataset.day || i)] = el;
            });
        });
        return out;
    }
    // Compared as the server sent them: whitespace collapsed (the page and the
    // partial indent differently), the CSRF token (new on every render) and
    // form_guard.js's _org_context field left out, and responsive_tables.js's
    // wrapper removed.
    function norm(html) {
        return html.replace(/<input[^>]*name="_org_context"[^>]*>/g, '')
            .replace(/(name="csrfmiddlewaretoken" value=")[^"]*"/g, '$1"')
            .replace(/\s+/g, ' ').trim();
    }
    function skeleton(rootEl) {
        var c = rootEl.cloneNode(true);
        c.querySelectorAll('.table-autowrap').forEach(function (w) {
            while (w.firstChild) { w.parentNode.insertBefore(w.firstChild, w); }
            w.remove();
        });
        var regs = regionsOf(c);
        Object.keys(regs).forEach(function (k) {
            var slot = document.createElement('i');
            slot.setAttribute('data-slot', k);
            regs[k].replaceWith(slot);
        });
        return norm(c.innerHTML);
    }
    function cardsOf(el) {
        var out = {};
        el.querySelectorAll('[data-appt]').forEach(function (c) { out['a' + c.dataset.appt] = norm(c.outerHTML); });
        el.querySelectorAll('.dispatch-ticket[data-ticket]').forEach(function (c) { out['t' + c.dataset.ticket] = norm(c.outerHTML); });
        return out;
    }
    function cardKey(c) { return c.dataset.appt ? 'a' + c.dataset.appt : 't' + c.dataset.ticket; }

    function patch(fresh) {
        // Returns the ticket numbers whose cards changed, or null after a full
        // replace (a ticket's appointment and queue card count once).
        if (skeleton(fresh) !== skeleton(serverCopy)) { return null; }
        var before = regionsOf(serverCopy);
        var after = regionsOf(fresh);
        var live = regionsOf(body);
        var oldCards = cardsOf(serverCopy);
        var changed = [];
        Object.keys(after).forEach(function (k) {
            if (!before[k] || !live[k] || norm(before[k].outerHTML) === norm(after[k].outerHTML)) { return; }
            var el = after[k].cloneNode(true);
            el.querySelectorAll('[data-appt], .dispatch-ticket[data-ticket]').forEach(function (c) {
                if (oldCards[cardKey(c)] !== norm(c.outerHTML)) {
                    c.classList.add('is-updated');
                    if (changed.indexOf(c.dataset.ticket) === -1) { changed.push(c.dataset.ticket); }
                }
            });
            live[k].replaceWith(el);
        });
        return changed;
    }

    function reload(fromOthers) {
        var url = window.location.pathname + window.location.search + (window.location.search ? '&' : '?') + 'partial=1';
        return fetch(url, {credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}})
            .then(function (r) { if (!r.ok) { throw new Error(); } return r.text(); })
            .then(function (html) {
                var focusKey = document.activeElement && document.activeElement.dataset
                    ? (document.activeElement.dataset.appt || document.activeElement.dataset.ticket) : null;
                var focusLost = function () { return !body.contains(document.activeElement); };
                var activeTab = (body.querySelector('.dq-list') || {dataset: {}}).dataset.activeTab;
                var fresh = document.createElement('div');
                fresh.innerHTML = html;
                var changed = patch(fresh);
                if (changed === null) {
                    var scroller = body.querySelector('.dispatch-scroll');
                    var top = scroller ? scroller.scrollTop : 0;
                    var left = scroller ? scroller.scrollLeft : 0;
                    var search = (body.querySelector('[data-queue-search]') || {}).value || '';
                    body.innerHTML = html;
                    var s2 = body.querySelector('.dispatch-scroll');
                    if (s2) { s2.scrollTop = top; s2.scrollLeft = left; }
                    var q = body.querySelector('[data-queue-search]');
                    if (q) { q.value = search; }
                }
                serverCopy = fresh;
                readData();
                var list = body.querySelector('.dq-list');
                if (list && activeTab) { list.dataset.activeTab = activeTab; }
                applyLocalState();
                if (focusKey && focusLost()) {
                    var el = body.querySelector('[data-appt="' + focusKey + '"], [data-ticket="' + focusKey + '"]');
                    if (el) { el.focus({preventScroll: true}); }
                }
                if (fromOthers === true && changed && changed.length && !lastUndo) {
                    notify(changed.length === 1 ? changed[0] + ' was changed by someone else.'
                        : changed.length + ' tickets were changed by someone else.');
                }
            })
            .catch(function () { notify('Could not refresh the board.', true); });
    }

    // ------------------------------------------------- local view state
    function applyLocalState() {
        var hidden = store(HIDDEN_KEY, []);
        var collapsed = store(COLLAPSED_KEY, []);
        var n = 0;
        body.querySelectorAll('[data-tech-row]').forEach(function (tr) {
            var id = parseInt(tr.dataset.techRow, 10);
            var hide = hidden.indexOf(id) !== -1;
            tr.hidden = hide;
            if (hide) { n += 1; }
            var col = collapsed.indexOf(id) !== -1;
            tr.classList.toggle('is-collapsed', col);
            var b = tr.querySelector('[data-collapse-row]');
            if (b) { b.setAttribute('aria-expanded', col ? 'false' : 'true'); }
        });
        var note = body.querySelector('.dispatch-hidden-note');
        if (note) {
            note.hidden = !n;
            note.querySelector('span').textContent = n + ' technician' + (n === 1 ? '' : 's') + ' hidden.';
        }
        var list = body.querySelector('.dq-list');
        if (list) { showTab(list.dataset.activeTab || 'unassigned'); }
        var resizer = body.querySelector('.dispatch-queue-resizer');
        if (resizer) { resizer.setAttribute('aria-valuenow', data.prefs ? data.prefs.queue_width : 340); }
        positionConsole();
    }
    function positionConsole() {
        var rect = root.getBoundingClientRect();
        root.style.setProperty('--dispatch-top', Math.max(0, Math.round(rect.top + window.scrollY)) + 8 + 'px');
    }
    window.addEventListener('resize', positionConsole);

    function showTab(key) {
        var list = body.querySelector('.dq-list');
        if (!list) { return; }
        list.dataset.activeTab = key;
        var q = (body.querySelector('[data-queue-search]') || {}).value || '';
        q = q.trim().toLowerCase();
        var shown = 0;
        list.querySelectorAll('.dispatch-ticket').forEach(function (card) {
            var inTab = (' ' + (card.dataset.tabs || '') + ' ').indexOf(' ' + key + ' ') !== -1;
            var match = !q || (card.dataset.search || '').indexOf(q) !== -1;
            card.hidden = !(inTab && match);
            if (!card.hidden) { shown += 1; }
        });
        var empty = list.querySelector('.dq-empty');
        if (empty) { empty.hidden = shown > 0; }
        list.querySelectorAll('[data-more-tab]').forEach(function (note) {
            note.hidden = note.dataset.moreTab !== key;
        });
        body.querySelectorAll('.dq-tab').forEach(function (t) {
            t.setAttribute('aria-selected', t.dataset.queueTab === key ? 'true' : 'false');
        });
    }
    function savePrefs(values) {
        var fd = new FormData();
        fd.append('csrfmiddlewaretoken', csrf());
        Object.keys(values).forEach(function (k) { fd.append(k, values[k]); });
        fetch(data.urls.prefs, {method: 'POST', body: fd, credentials: 'same-origin'}).catch(function () {});
        if (data.prefs) { Object.keys(values).forEach(function (k) { data.prefs[k] = values[k]; }); }
    }

    // ------------------------------------------------------------ clicks
    document.addEventListener('click', function (e) {
        var t;
        if ((t = e.target.closest('[data-queue-tab]'))) {
            var layout = body.querySelector('.dispatch-layout');
            if (layout && layout.classList.contains('queue-collapsed')) { toggleQueue(); }
            showTab(t.dataset.queueTab);
            savePrefs({queue: t.dataset.queueTab});
            return;
        }
        if ((t = e.target.closest('[data-toggle-queue]'))) { toggleQueue(); return; }
        if ((t = e.target.closest('[data-hide-tech]'))) {
            var hidden = store(HIDDEN_KEY, []);
            hidden.push(parseInt(t.dataset.hideTech, 10));
            save(HIDDEN_KEY, hidden);
            applyLocalState();
            return;
        }
        if (e.target.closest('[data-show-hidden]')) { save(HIDDEN_KEY, []); applyLocalState(); return; }
        if ((t = e.target.closest('[data-collapse-row]'))) {
            var id = parseInt(t.closest('[data-tech-row]').dataset.techRow, 10);
            var col = store(COLLAPSED_KEY, []);
            var i = col.indexOf(id);
            if (i === -1) { col.push(id); } else { col.splice(i, 1); }
            save(COLLAPSED_KEY, col);
            applyLocalState();
            return;
        }
        if ((t = e.target.closest('[data-collapse-group]'))) {
            var tbody = t.closest('tbody');
            var open = t.getAttribute('aria-expanded') !== 'false';
            t.setAttribute('aria-expanded', open ? 'false' : 'true');
            tbody.querySelectorAll('[data-tech-row]').forEach(function (tr) { tr.classList.toggle('is-collapsed', open); });
            return;
        }
        if (e.target.closest('[data-show-overbooked]')) {
            var first = body.querySelector('tr.is-overbooked');
            if (first) { first.scrollIntoView({block: 'center'}); var lbl = first.querySelector('th'); lbl && lbl.focus && lbl.focus(); }
            return;
        }
        if (e.target.closest('[data-refresh]')) { reload().then(function () { notify('Board refreshed.'); }); return; }
        if ((t = e.target.closest('[data-fullscreen]'))) { toggleFullscreen(t); return; }
        if (e.target.closest('a, button, select, input, form, .dispatch-resize')) { return; }
        var card = e.target.closest('.dispatch-card, .dispatch-due');
        if (card) { openDrawer(card); }
    });
    document.addEventListener('keydown', function (e) {
        var card = e.target.closest && e.target.closest('.dispatch-card, .dispatch-due');
        if (card && (e.key === 'Enter' || e.key === ' ') && e.target === card) {
            e.preventDefault();
            openDrawer(card);
            return;
        }
        if (e.target.closest && e.target.closest('input, textarea, select, [contenteditable]')) { return; }
        if (document.querySelector('.modal.show, .offcanvas.show')) { return; }
        // Alt+arrows are also the browser's Back / Forward: keep them on the board.
        if (e.altKey && e.key === 'ArrowLeft') { var p = root.querySelector('[data-nav-prev]'); if (p) { e.preventDefault(); window.location = p.href; } }
        else if (e.altKey && e.key === 'ArrowRight') { var n = root.querySelector('[data-nav-next]'); if (n) { e.preventDefault(); window.location = n.href; } }
        else if (!e.ctrlKey && !e.metaKey && !e.altKey && (e.key === 'r' || e.key === 'R')) { reload(); }
        else if (!e.ctrlKey && !e.metaKey && !e.altKey && (e.key === 'f' || e.key === 'F')) { toggleFullscreen(root.querySelector('[data-fullscreen]')); }
    });
    document.addEventListener('input', function (e) {
        if (e.target.matches('[data-queue-search]')) {
            var list = body.querySelector('.dq-list');
            showTab(list ? list.dataset.activeTab : 'unassigned');
        }
    });
    document.addEventListener('change', function (e) {
        var f = e.target.closest('form[data-autosubmit]');
        if (f && root.contains(f)) { f.submit(); }
    });
    var filterForm = root.querySelector('.dispatch-filters');
    if (filterForm) {
        filterForm.addEventListener('submit', function () {
            var picked = [];
            filterForm.querySelectorAll('[data-field-choice]:checked').forEach(function (c) { picked.push(c.value); });
            filterForm.querySelector('[data-fields-out]').value = picked.join(',');
        });
    }

    function toggleQueue() {
        var layout = body.querySelector('.dispatch-layout');
        if (!layout) { return; }
        var collapsed = layout.classList.toggle('queue-collapsed');
        var b = body.querySelector('[data-toggle-queue]');
        if (b) { b.setAttribute('aria-expanded', collapsed ? 'false' : 'true'); b.setAttribute('aria-label', collapsed ? 'Expand the queue' : 'Collapse the queue'); }
        savePrefs({queue_open: collapsed ? '0' : '1'});
    }
    function toggleFullscreen(btn) {
        var on = document.body.classList.toggle('dispatch-fullscreen');
        if (btn) { btn.setAttribute('aria-pressed', on ? 'true' : 'false'); }
        try {
            if (on && document.documentElement.requestFullscreen && !document.fullscreenElement) { document.documentElement.requestFullscreen().catch(function () {}); }
            if (!on && document.fullscreenElement) { document.exitFullscreen().catch(function () {}); }
        } catch (err) { /* not allowed: the layout change alone still applies */ }
        setTimeout(positionConsole, 50);
    }
    document.addEventListener('fullscreenchange', function () {
        if (!document.fullscreenElement && document.body.classList.contains('dispatch-fullscreen')) {
            document.body.classList.remove('dispatch-fullscreen');
            var b = root.querySelector('[data-fullscreen]');
            if (b) { b.setAttribute('aria-pressed', 'false'); }
            setTimeout(positionConsole, 50);
        }
    });

    // ---------------------------------------------------- queue resizing
    (function () {
        var start = null;
        document.addEventListener('pointerdown', function (e) {
            var r = e.target.closest('.dispatch-queue-resizer');
            if (!r) { return; }
            var layout = r.closest('.dispatch-layout');
            start = {x: e.clientX, w: parseInt(getComputedStyle(layout).getPropertyValue('--queue-width'), 10) || 340, layout: layout};
            r.setPointerCapture(e.pointerId);
            e.preventDefault();
        });
        document.addEventListener('pointermove', function (e) {
            if (!start) { return; }
            var w = Math.max(240, Math.min(640, start.w + (start.x - e.clientX)));
            start.layout.style.setProperty('--queue-width', w + 'px');
            start.now = w;
        });
        document.addEventListener('pointerup', function () {
            if (!start) { return; }
            if (start.now) { savePrefs({queue_width: start.now}); }
            start = null;
        });
        document.addEventListener('keydown', function (e) {
            var r = e.target.closest && e.target.closest('.dispatch-queue-resizer');
            if (!r || (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight')) { return; }
            e.preventDefault();
            var layout = r.closest('.dispatch-layout');
            var w = parseInt(getComputedStyle(layout).getPropertyValue('--queue-width'), 10) || 340;
            w = Math.max(240, Math.min(640, w + (e.key === 'ArrowLeft' ? 24 : -24)));
            layout.style.setProperty('--queue-width', w + 'px');
            r.setAttribute('aria-valuenow', w);
            savePrefs({queue_width: w});
        });
    })();

    // ------------------------------------------------------- drag & drop
    function dropTarget(el) {
        return el && el.closest ? el.closest('[data-tech][data-day], [data-queue-drop], [data-month-cell]') : null;
    }
    document.addEventListener('dragstart', function (e) {
        var card = e.target.closest && e.target.closest('.dispatch-card[draggable="true"], .dispatch-due[draggable="true"]');
        if (!card || !canAssign()) { return; }
        dragging = {appt: card.dataset.appt || null, ticket: card.dataset.ticket, el: card,
                    offsetX: e.clientX - card.getBoundingClientRect().left};
        card.classList.add('dragging');
        e.dataTransfer.effectAllowed = 'move';
        try { e.dataTransfer.setData('text/plain', card.dataset.ticket); } catch (err) { /* IE */ }
    });
    document.addEventListener('dragend', function () {
        if (dragging && dragging.el) { dragging.el.classList.remove('dragging'); }
        document.querySelectorAll('.drop-target').forEach(function (el) { el.classList.remove('drop-target'); });
        dragging = null;
    });
    document.addEventListener('dragover', function (e) {
        if (!dragging) { return; }
        var t = dropTarget(e.target);
        if (!t) { return; }
        if (t.hasAttribute('data-queue-drop') && !dragging.appt) { return; }
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        document.querySelectorAll('.drop-target').forEach(function (el) { if (el !== t) { el.classList.remove('drop-target'); } });
        t.classList.add('drop-target');
    });
    document.addEventListener('dragleave', function (e) {
        var t = dropTarget(e.target);
        if (t && !t.contains(e.relatedTarget)) { t.classList.remove('drop-target'); }
    });
    document.addEventListener('drop', function (e) {
        if (!dragging) { return; }
        var t = dropTarget(e.target);
        if (!t) { return; }
        e.preventDefault();
        t.classList.remove('drop-target');
        var d = dragging;
        dragging = null;
        if (t.hasAttribute('data-queue-drop')) {
            if (d.appt) { unschedule(data.appointments[d.appt]); }
            return;
        }
        var techId = t.dataset.tech ? parseInt(t.dataset.tech, 10) : null;
        var day = t.dataset.day;
        var start = null;
        if (t.hasAttribute('data-timeline')) {
            var line = t.querySelector('.dispatch-timeline');
            var rect = line.getBoundingClientRect();
            var x = e.clientX - rect.left - (d.appt ? d.offsetX : 0);
            var frac = Math.max(0, Math.min(1, x / rect.width));
            var mins = data.axis[0] * 60 + frac * (data.axis[1] - data.axis[0]) * 60;
            mins = Math.round(mins / 15) * 15;
            start = pad(Math.floor(mins / 60) % 24) + ':' + pad(mins % 60);
        }
        if (d.appt) {
            var a = data.appointments[d.appt];
            if (!a) { return; }
            openDialog({appt: a, ticket: a.ticket, tech: techId || a.technician, day: day, start: start});
        } else {
            openDialog({ticket: d.ticket, tech: techId, day: day, start: start});
        }
    });

    // Day view: resize an appointment by its right edge.
    (function () {
        var rs = null;
        document.addEventListener('pointerdown', function (e) {
            var h = e.target.closest('.dispatch-resize');
            if (!h || !canAssign()) { return; }
            var card = h.closest('[data-appt]');
            var line = h.closest('.dispatch-timeline');
            var block = h.closest('.dt-block');
            if (!card || !line || !block) { return; }
            e.preventDefault();
            e.stopPropagation();
            h.setPointerCapture(e.pointerId);
            rs = {appt: data.appointments[card.dataset.appt], line: line.getBoundingClientRect(), block: block,
                  startWidth: block.getBoundingClientRect().width, x: e.clientX};
            card.setAttribute('draggable', 'false');
        });
        document.addEventListener('pointermove', function (e) {
            if (!rs) { return; }
            var w = Math.max(6, rs.startWidth + (e.clientX - rs.x));
            rs.block.style.width = (w / rs.line.width * 100) + '%';
            rs.width = w;
        });
        document.addEventListener('pointerup', function () {
            if (!rs) { return; }
            var r = rs;
            rs = null;
            if (!r.width || !r.appt) { return; }
            var hours = data.axis[1] - data.axis[0];
            var minutes = Math.max(15, Math.round(r.width / r.line.width * hours * 60 / 15) * 15);
            var start = new Date(r.appt.start);
            var end = new Date(start.getTime() + minutes * 60000);
            update(r.appt, {end: localDate(end) + 'T' + localTime(end)});
        });
    })();

    // ---------------------------------------------------------- actions
    function afterChange(res, label) {
        if (res.ok) {
            var warn = res.data.warnings && res.data.warnings.length ? ' (' + res.data.warnings.length + ' conflict' + (res.data.warnings.length === 1 ? '' : 's') + ' accepted)' : '';
            notify(label + warn, false, res.data.undo);
            reload();
            return true;
        }
        if (res.data.error === 'stale') { notify(res.data.message, true); reload(); return false; }
        notify(res.data.message || 'That did not work.', true);
        return false;
    }
    function update(appt, fields, confirm) {
        var payload = Object.assign({version: appt.version}, fields);
        if (confirm) { payload.confirm = true; }
        post(urlFor('update', appt.id), payload).then(function (res) {
            if (!res.ok && res.data.error === 'conflict') {
                openDialog({appt: appt, ticket: appt.ticket, override: fields, warnings: res.data.warnings});
                return;
            }
            afterChange(res, 'Appointment updated.');
        });
    }
    function unschedule(appt) {
        if (!appt) { return; }
        post(urlFor('unschedule', appt.id), {version: appt.version}).then(function (res) {
            afterChange(res, appt.ticket + ' returned to the queue.');
        });
    }

    // ---------------------------------------------------------- dialog
    var modalEl = document.getElementById('dispatchDialog');
    var form = document.getElementById('dispatchForm');
    var modal = null;
    var current = null;
    function bsModal() {
        if (!modal && window.bootstrap) { modal = window.bootstrap.Modal.getOrCreateInstance(modalEl); }
        return modal;
    }
    function $(id) { return document.getElementById(id); }

    function firstFreeStart(techId, day) {
        // Earliest quarter hour on that day after the technician's other appointments
        // that begin at or after 08:00, else 09:00.
        var best = 9 * 60;
        var busyUntil = 8 * 60;
        Object.keys(data.appointments).forEach(function (k) {
            var a = data.appointments[k];
            if (a.technician !== techId || a.status !== 'scheduled') { return; }
            var s = new Date(a.start);
            var en = new Date(a.end);
            if (localDate(s) !== day) { return; }
            var endMin = en.getHours() * 60 + en.getMinutes();
            if (localDate(en) !== day) { endMin = 24 * 60 - 15; }
            busyUntil = Math.max(busyUntil, endMin);
        });
        if (busyUntil > 8 * 60) { best = Math.ceil(busyUntil / 15) * 15; }
        best = Math.min(best, 23 * 60);
        return pad(Math.floor(best / 60)) + ':' + pad(best % 60);
    }

    function visitDestination(path) {
        if (!path || path.charAt(0) !== '/' || path.charAt(1) === '/') return '';
        var url = new URL(window.location.origin + path);
        // Require a canonical local path. Normalization must not change its meaning.
        if (url.origin !== window.location.origin || url.pathname !== path) return '';
        if (!/\/service-intelligence\/t\/[^/]+\/visit\/(?:prepare\/)?[1-9][0-9]*\/$/.test(path)) return '';
        return window.location.origin + path;
    }

    function openDialog(opts) {
        if (!canAssign()) { notify('Scheduling needs the assign permission.', true); return; }
        var tk = data.tickets[opts.ticket] || {number: opts.ticket, subject: '', customer: '', suggest: []};
        var a = opts.appt || null;
        current = {appt: a, ticket: opts.ticket};
        $('dispatchDialogTitle').textContent = a ? 'Change appointment' : 'Schedule ticket';
        $('dfTicket').innerHTML = '<strong>' + esc(tk.number) + '</strong> ' + esc(tk.subject) +
            (tk.customer ? ' <span class="text-muted">· ' + esc(tk.customer) + '</span>' : '') +
            (tk.due ? '<br><span class="text-muted"><i class="fas fa-flag" aria-hidden="true"></i> Due ' + esc(new Date(tk.due).toLocaleString()) + ' (deadline)</span>' : '');
        // Technicians: suggestions first.
        var sel = $('dfTech');
        sel.innerHTML = '';
        var suggested = {};
        (tk.suggest || []).forEach(function (s) { suggested[s.id] = s; });
        var techs = (data.technicians || []).filter(function (t) { return t.is_tech; });
        techs.sort(function (x, y) {
            var sx = suggested[x.id] ? -suggested[x.id].score : 0;
            var sy = suggested[y.id] ? -suggested[y.id].score : 0;
            return sx - sy || x.name.localeCompare(y.name);
        });
        techs.forEach(function (t) {
            var o = document.createElement('option');
            o.value = t.id;
            o.textContent = t.name + (suggested[t.id] ? '  ★ suggested (' + suggested[t.id].score + ')' : '');
            sel.appendChild(o);
        });
        var o = opts.override || {};
        var techId = o.technician || opts.tech || (a ? a.technician : tk.assignee) || (techs[0] && techs[0].id);
        sel.value = String(techId || '');
        var sugg = (tk.suggest || []).slice(0, 3).map(function (s) { return esc(s.name) + (s.reasons.length ? ' — ' + esc(s.reasons.join(', ')) : ''); });
        $('dfSuggest').innerHTML = sugg.length ? 'Suggested (advisory): ' + sugg.join('; ') + (tk.nearest ? '<br>Nearest: ' + esc(tk.nearest) : '') : (tk.nearest ? 'Nearest: ' + esc(tk.nearest) : '');
        // Time.
        var start, minutes;
        if (a) {
            var s = new Date(o.start || a.start);
            var en = new Date(o.end || a.end);
            minutes = Math.round((en - s) / 60000);
            $('dfDate').value = opts.day || localDate(s);
            $('dfStart').value = opts.start || localTime(s);
        } else {
            minutes = 60;
            $('dfDate').value = opts.day || data.start;
            $('dfStart').value = opts.start || firstFreeStart(parseInt(techId, 10), opts.day || data.start);
        }
        $('dfDur').value = minutes;
        var mode = (a && a.mode) || (tk.site ? 'onsite' : 'remote');
        $('dfRemote').checked = mode === 'remote';
        $('dfOnsite').checked = mode === 'onsite';
        // Sites of the customer (and shared ones).
        var site = $('dfSite');
        site.innerHTML = '<option value="">No site</option>';
        var orgSites = ((data.sites || {})[tk.org] || []).concat((data.sites || {})['0'] || []);
        orgSites.forEach(function (sv) {
            var op = document.createElement('option');
            op.value = sv.id;
            op.textContent = sv.name;
            site.appendChild(op);
        });
        site.value = String((a && a.site) || tk.site || '');
        $('dfNotes').value = a ? (a.notes || '') : '';
        $('dfUnschedule').hidden = !a;
        $('dfAssignOnly').hidden = !!a;
        // 115.9: an onsite appointment's visit preparation (sheet when prepared).
        var visit = $('dfVisit');
        if (visit) {
            var vurl = '';
            if (a && a.prep && data.urls.visit_sheet) {
                vurl = data.urls.visit_sheet.replace('__T__', encodeURIComponent(opts.ticket)).replace('/0/', '/' + a.prep + '/');
                visit.textContent = 'Visit sheet';
            } else if (a && a.mode === 'onsite' && a.status === 'scheduled' && data.urls.visit_prepare) {
                vurl = data.urls.visit_prepare.replace('__T__', encodeURIComponent(opts.ticket)).replace('/0/', '/' + a.id + '/');
                visit.textContent = 'Prepare visit';
            }
            vurl = visitDestination(vurl);
            visit.hidden = !vurl;
            visit.setAttribute('href', vurl || '#');
        }
        showWarnings(opts.warnings || []);
        $('dfError').hidden = true;
        $('dfSave').textContent = opts.warnings && opts.warnings.length ? 'Schedule anyway' : (a ? 'Save' : 'Schedule');
        current.confirm = !!(opts.warnings && opts.warnings.length);
        siteVisibility();
        var m = bsModal();
        if (m) { m.show(); } else { modalEl.style.display = 'block'; }
    }
    function siteVisibility() { $('dfSiteWrap').hidden = !$('dfOnsite').checked; }
    form && form.addEventListener('change', function (e) { if (e.target.name === 'dfMode') { siteVisibility(); } });
    function showWarnings(list) {
        var box = $('dfWarnings');
        if (!list.length) { box.hidden = true; box.innerHTML = ''; return; }
        box.hidden = false;
        box.innerHTML = '<strong>The technician is not free:</strong><ul class="mb-0">' +
            list.map(function (w) { return '<li>' + esc(w) + '</li>'; }).join('') + '</ul>Save again to schedule anyway.';
    }
    function formValues() {
        var day = $('dfDate').value;
        var start = $('dfStart').value;
        var dur = parseInt($('dfDur').value, 10);
        if (!day || !start || !dur || dur < 5) { return null; }
        var s = new Date(day + 'T' + start);
        var en = new Date(s.getTime() + dur * 60000);
        return {
            technician: parseInt($('dfTech').value, 10),
            start: day + 'T' + start, end: localDate(en) + 'T' + localTime(en),
            mode: $('dfOnsite').checked ? 'onsite' : 'remote',
            site: $('dfOnsite').checked ? ($('dfSite').value || '') : '',
            notes: $('dfNotes').value
        };
    }
    form && form.addEventListener('submit', function (e) {
        e.preventDefault();
        var v = formValues();
        if (!v) { $('dfError').textContent = 'Fill in the date, start and duration.'; $('dfError').hidden = false; return; }
        var req;
        if (current.appt) {
            req = post(urlFor('update', current.appt.id), Object.assign({version: current.appt.version, confirm: current.confirm}, v));
        } else {
            req = post(data.urls.create, Object.assign({ticket: current.ticket, confirm: current.confirm}, v));
        }
        $('dfSave').disabled = true;
        req.then(function (res) {
            $('dfSave').disabled = false;
            if (!res.ok && res.data.error === 'conflict') {
                showWarnings(res.data.warnings || []);
                current.confirm = true;
                $('dfSave').textContent = 'Schedule anyway';
                return;
            }
            if (!res.ok && res.data.error !== 'stale') {
                $('dfError').textContent = res.data.message || 'That did not work.';
                $('dfError').hidden = false;
                return;
            }
            var m = bsModal();
            if (m) { m.hide(); }
            afterChange(res, current.appt ? 'Appointment updated.' : current.ticket + ' scheduled.');
        });
    });
    $('dfUnschedule') && $('dfUnschedule').addEventListener('click', function () {
        var a = current && current.appt;
        var m = bsModal();
        if (m) { m.hide(); }
        unschedule(a);
    });
    $('dfAssignOnly') && $('dfAssignOnly').addEventListener('click', function () {
        var fd = new FormData();
        fd.append('csrfmiddlewaretoken', csrf());
        fd.append('ticket_number', current.ticket);
        fd.append('assignee', $('dfTech').value);
        fetch(data.urls.assign, {method: 'POST', body: fd, credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}})
            .then(function (r) { return r.json().then(function (d) { return {ok: r.ok, d: d}; }); })
            .then(function (res) {
                var m = bsModal();
                if (m) { m.hide(); }
                if (res.ok && res.d.ok) {
                    notify(current.ticket + ' assigned to ' + res.d.assigned_to + (res.d.conflict_warnings && res.d.conflict_warnings.length ? ' (' + res.d.conflict_warnings.join('; ') + ')' : '') + '.');
                    reload();
                } else { notify((res.d && res.d.error) || 'Assignment failed.', true); }
            }).catch(function () { notify('Assignment failed.', true); });
    });

    // ---------------------------------------------------------- drawer
    var drawerEl = document.getElementById('dispatchDrawer');
    function openDrawer(card) {
        var tk = data.tickets[card.dataset.ticket];
        if (!tk || !drawerEl) { return; }
        var a = card.dataset.appt ? data.appointments[card.dataset.appt] : null;
        var techName = function (id) {
            var t = (data.technicians || []).filter(function (x) { return x.id === id; })[0];
            return t ? t.name : (id ? '#' + id : 'Unassigned');
        };
        $('dispatchDrawerTitle').textContent = tk.number + ' · ' + tk.subject;
        var rows = [
            ['Customer', tk.customer], ['Priority', tk.priority], ['Status', tk.status],
            ['Assigned to', techName(tk.assignee)],
            ['Due (deadline)', tk.due ? new Date(tk.due).toLocaleString() : 'No due date'],
            ['Site', tk.site_name || '—']
        ];
        if (a) {
            rows.push(['Appointment', new Date(a.start).toLocaleString() + ' – ' + new Date(a.end).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})]);
            rows.push(['Technician', techName(a.technician)]);
            rows.push(['Where', a.mode === 'onsite' ? 'Onsite' : 'Remote']);
            if (a.notes) { rows.push(['Dispatch notes', a.notes]); }
            // 115.9: checklist progress of the ticket (counted with the board's own query).
            if (a.steps && a.steps[1]) { rows.push(['Checklist', a.steps[0] + ' of ' + a.steps[1] + ' steps settled']); }
        }
        if (tk.nearest) { rows.push(['Nearest', tk.nearest]); }
        var html = '<dl>' + rows.map(function (r) { return '<dt>' + esc(r[0]) + '</dt><dd>' + esc(r[1]) + '</dd>'; }).join('') + '</dl>';
        // 114.6: status and priority from the quick view. The server checks the
        // same permissions and rules as the ticket page; closing stays there.
        var opts = function (list, sel, none) {
            return (none ? '<option value="">' + esc(none) + '</option>' : '') + (list || []).map(function (o) {
                return '<option value="' + esc(o.id) + '"' + (o.id === sel ? ' selected' : '') + '>' + esc(o.label) + '</option>';
            }).join('');
        };
        var statusKnown = (data.statuses || []).some(function (o) { return o.id === tk.status_id; });
        html += '<div class="dispatch-drawer-fields row g-2 mb-2">' +
            '<div class="col-6"><label class="form-label mb-0" for="dqPriority">Priority</label>' +
            '<select class="form-select form-select-sm" id="dqPriority" data-drawer-field="priority">' + opts(data.priorities, tk.priority_id, tk.priority_id ? '' : '—') + '</select></div>' +
            '<div class="col-6"><label class="form-label mb-0" for="dqStatus">Status</label>' +
            '<select class="form-select form-select-sm" id="dqStatus" data-drawer-field="status">' + opts(data.statuses, tk.status_id, statusKnown ? '' : (tk.status || '—')) + '</select></div>' +
            '<div class="col-12 form-text mt-0">Changing the priority moves the SLA deadlines. To resolve or close, open the ticket.</div></div>';
        if (tk.description) { html += '<p class="text-muted u-ws-pre-wrap">' + esc(tk.description) + '</p>'; }
        if (tk.suggest && tk.suggest.length) {
            html += '<p class="mb-1"><strong>Suggested technicians</strong> <span class="text-muted">(advisory)</span></p><ul>' +
                tk.suggest.map(function (s) { return '<li>' + esc(s.name) + ' <span class="badge text-bg-secondary">' + esc(s.score) + '</span> ' + esc(s.reasons.join(', ')) + '</li>'; }).join('') + '</ul>';
        }
        html += '<div class="d-flex flex-wrap gap-2 mt-2"><a class="btn btn-sm btn-outline-secondary" href="' + esc(tk.url) + '">Open ticket</a>';
        // 115.9: onsite visit preparation (the server checks the checklist permission).
        if (a && data.urls.visit_sheet && a.prep) {
            html += '<a class="btn btn-sm btn-outline-primary" href="' + esc(data.urls.visit_sheet.replace('__T__', encodeURIComponent(tk.number)).replace('/0/', '/' + a.prep + '/')) + '">Visit sheet</a>';
        } else if (a && data.urls.visit_prepare && a.mode === 'onsite' && a.status !== 'cancelled') {
            html += '<a class="btn btn-sm btn-outline-primary" href="' + esc(data.urls.visit_prepare.replace('__T__', encodeURIComponent(tk.number)).replace('/0/', '/' + a.id + '/')) + '">Prepare visit</a>';
        }
        if (canAssign()) {
            if (a && a.status === 'scheduled') {
                html += '<button type="button" class="btn btn-sm btn-primary" data-drawer-edit>Change appointment</button>' +
                        '<button type="button" class="btn btn-sm btn-outline-danger" data-drawer-unschedule>Return to queue</button>';
            }
            html += '<button type="button" class="btn btn-sm ' + (a ? 'btn-outline-primary' : 'btn-primary') + '" data-drawer-schedule>' + (a ? 'Add another appointment' : 'Schedule…') + '</button>';
        }
        html += '</div>';
        $('dispatchDrawerBody').innerHTML = html;
        var oc = window.bootstrap ? window.bootstrap.Offcanvas.getOrCreateInstance(drawerEl) : null;
        var hideThen = function (fn) { if (oc) { drawerEl.addEventListener('hidden.bs.offcanvas', fn, {once: true}); oc.hide(); } else { fn(); } };
        var body2 = $('dispatchDrawerBody');
        var b1 = body2.querySelector('[data-drawer-edit]');
        if (b1) { b1.addEventListener('click', function () { hideThen(function () { openDialog({appt: a, ticket: tk.number}); }); }); }
        var b2 = body2.querySelector('[data-drawer-unschedule]');
        if (b2) { b2.addEventListener('click', function () { hideThen(function () { unschedule(a); }); }); }
        var b3 = body2.querySelector('[data-drawer-schedule]');
        if (b3) { b3.addEventListener('click', function () { hideThen(function () { openDialog({ticket: tk.number, tech: tk.assignee || null}); }); }); }
        Array.prototype.forEach.call(body2.querySelectorAll('[data-drawer-field]'), function (sel) {
            sel.addEventListener('change', function () {
                if (!sel.value) { return; }
                var field = sel.dataset.drawerField;
                var fd = new FormData();
                fd.append('csrfmiddlewaretoken', csrf());
                fd.append('action', field === 'priority' ? 'set_priority' : 'set_status');
                fd.append(field, sel.value);
                sel.disabled = true;
                fetch(data.urls.action.replace('__T__', encodeURIComponent(tk.number)), {method: 'POST', body: fd,
                    credentials: 'same-origin', headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}})
                    .then(function (r) { return r.json().then(function (d) { return {ok: r.ok, d: d}; }); })
                    .then(function (res) {
                        sel.disabled = false;
                        if (res.ok && res.d.ok) {
                            notify(res.d.message || (tk.number + ' updated.'));
                            if (oc) { oc.hide(); }
                            reload();
                        } else {
                            sel.value = String(field === 'priority' ? tk.priority_id : tk.status_id);
                            notify((res.d && res.d.message) || 'Not changed.', true);
                            if (res.d && typeof res.d.url === 'string' && res.d.url.charAt(0) === '/' && res.d.url.charAt(1) !== '/') { window.location.href = res.d.url; }
                        }
                    }).catch(function () { sel.disabled = false; notify('Not changed.', true); });
            });
        });
        if (oc) { oc.show(); }
    }

    // ---------------------------------------------------------- polling
    function poll() {
        if (document.hidden || dragging || busy || document.querySelector('.modal.show, .offcanvas.show')) { return; }
        fetch(data.urls.changes + '?since=' + encodeURIComponent(data.stamp || ''), {credentials: 'same-origin'})
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { if (d && d.changed) { reload(true); } })
            .catch(function () {});
    }
    setInterval(poll, 30000);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) { poll(); } });

    applyLocalState();
})();
