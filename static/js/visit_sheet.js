/* 115.9 — the onsite visit sheet (templates/service_intelligence/field/sheet.html).
 *
 * Step changes post to the sheet's step endpoint (service_intelligence
 * visit_step), which applies the same permission and step rules as the
 * checklist page. Without a connection a change is kept in this browser
 * (localStorage, per visit) and sent later to that same endpoint, in the order
 * made; a banner shows how many are waiting. Every change carries the step
 * version the phone saw ("expected"); the server refuses a change to a step
 * that someone else changed since, and the sheet says so instead of
 * overwriting. Nothing is decided here: the server's answer is what counts.
 * Photos are uploaded through the ticket's own attachment form and need a
 * connection. CSP: no inline handlers; everything is bound here.
 */
(function () {
    'use strict';
    var root = document.getElementById('visitSheet');
    if (!root) { return; }
    var KEY = root.dataset.queueKey || 'si.visit';
    var banner = document.getElementById('vsSync');
    var problems = document.getElementById('vsProblems');
    var syncing = false;

    function load() {
        try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch (e) { return []; }
    }
    function save(q) {
        try {
            if (q.length) { localStorage.setItem(KEY, JSON.stringify(q)); } else { localStorage.removeItem(KEY); }
            return true;
        } catch (e) { return false; }
    }
    function stepEl(id) { return document.getElementById('step-' + id); }

    function showBanner() {
        var n = load().length;
        if (!banner) { return; }
        banner.hidden = n === 0;
        var text = banner.querySelector('[data-sync-text]');
        if (text) {
            text.textContent = n === 1 ? '1 change waiting to sync.' : n + ' changes waiting to sync.';
            if (!navigator.onLine) { text.textContent += ' You are offline; they are sent when the connection is back.'; }
        }
    }
    function report(msg) {
        if (!problems || !msg) { return; }
        var p = document.createElement('p');
        p.className = 'mb-1';
        p.textContent = msg;
        problems.appendChild(p);
        problems.hidden = false;
    }
    function setStatus(id, status, label, extraClass) {
        var el = stepEl(id);
        if (!el) { return; }
        el.className = el.className.replace(/\bis-[a-z_]+\b/g, '').trim() + ' is-' + status + (extraClass ? ' ' + extraClass : '');
        var b = el.querySelector('[data-status-badge]');
        if (b) { b.textContent = label; }
    }
    function setToken(id, token) {
        var el = stepEl(id);
        var t = el && el.querySelector('[data-token]');
        if (t) { t.value = token; }
    }
    function setProgress(p) {
        if (!p) { return; }
        var t = root.querySelector('[data-progress-text]');
        if (t) { t.innerHTML = ''; var s = document.createElement('strong'); s.textContent = p.done + ' of ' + p.total; t.appendChild(s); t.appendChild(document.createTextNode(' settled')); }
        var bar = root.querySelector('[data-progress-bar]');
        if (bar) {
            bar.setAttribute('aria-valuenow', p.percent);
            var inner = bar.querySelector('.progress-bar');
            if (inner) { inner.style.width = p.percent + '%'; }
        }
    }

    function fieldsOf(form, submitter) {
        var out = {};
        Array.prototype.forEach.call(form.elements, function (el) {
            if (!el.name || el.disabled || el.type === 'submit' || el.type === 'button' || el.type === 'file') { return; }
            if ((el.type === 'checkbox' || el.type === 'radio') && !el.checked) { return; }
            out[el.name] = el.value;
        });
        if (submitter && submitter.name) { out[submitter.name] = submitter.value; }
        return out;
    }
    function send(url, fields) {
        var fd = new FormData();
        Object.keys(fields).forEach(function (k) { fd.append(k, fields[k]); });
        // The CSRF token in the page is the current one (a queued token may be stale after a new sign-in).
        var tok = document.querySelector('[name=csrfmiddlewaretoken]');
        if (tok) { fd.set('csrfmiddlewaretoken', tok.value); }
        return fetch(url, {
            method: 'POST', body: fd, credentials: 'same-origin',
            headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest',
                      'X-CSRFToken': tok ? tok.value : ''}
        }).then(function (r) {
            return r.json().then(function (d) { return {status: r.status, data: d}; },
                function () { return {status: r.status, data: {ok: false, message: 'The server refused the change (' + r.status + ').'}}; });
        });
        // A rejected promise (no connection) propagates to the caller.
    }
    function applyAnswer(res) {
        var d = res.data || {};
        if (d.tokens) { Object.keys(d.tokens).forEach(function (id) { setToken(id, d.tokens[id]); }); }
        if (d.statuses) { Object.keys(d.statuses).forEach(function (id) { setStatus(id, d.statuses[id][0], d.statuses[id][1]); }); }
        setProgress(d.progress);
        return d;
    }
    // Steps the server just changed because of our own earlier queued change
    // (branches) carry new versions; later queued changes to them use those.
    function rebase(q, tokens) {
        if (!tokens) { return; }
        q.forEach(function (e) { if (tokens[e.item]) { e.fields.expected = tokens[e.item]; } });
    }

    function enqueue(form, fields) {
        var q = load();
        var id = form.closest('[data-item]').dataset.item;
        q.push({url: form.action, item: id, label: form.dataset.label || '', fields: fields, at: Date.now()});
        if (!save(q)) {
            report('This browser cannot keep changes offline (storage is full or blocked). Try again with a connection.');
            return false;
        }
        setStatus(id, 'queued', 'Waiting to sync', '');
        showBanner();
        return true;
    }

    function syncQueue() {
        if (syncing || !navigator.onLine) { showBanner(); return Promise.resolve(); }
        var q = load();
        if (!q.length) { showBanner(); return Promise.resolve(); }
        syncing = true;
        var next = q[0];
        return send(next.url, next.fields).then(function (res) {
            var d = applyAnswer(res);
            q = load();
            q.shift();
            if (!(res.status >= 200 && res.status < 300 && d.ok)) {
                report((next.label ? next.label + ': ' : '') + (d.message || 'Not applied.') +
                       (res.status === 409 ? ' (offline change not applied)' : ''));
                if (d.item) { setStatus(d.item.id, d.item.status, d.item.status_label); setToken(d.item.id, d.item.token); }
            } else {
                rebase(q, d.tokens);
            }
            save(q);
            syncing = false;
            showBanner();
            return syncQueue();
        }, function () {
            syncing = false;   // still offline (or the server is unreachable): keep everything
            showBanner();
        });
    }

    root.addEventListener('submit', function (e) {
        var form = e.target;
        if (form.matches('[data-photo-form]')) {
            if (!navigator.onLine) {
                e.preventDefault();
                report(root.dataset.onlineOnlyMsg);
            }
            return;   // a normal upload through the ticket's attachment form
        }
        if (!form.matches('[data-step-form]')) { return; }
        e.preventDefault();
        var fields = fieldsOf(form, e.submitter || form.querySelector('[name=action]'));
        var id = form.closest('[data-item]').dataset.item;
        var pendingForStep = load().some(function (x) { return x.item === id; });
        if (!navigator.onLine || pendingForStep) {
            // Keep the order: once a step has a queued change, later ones queue behind it.
            if (enqueue(form, fields) && navigator.onLine) { syncQueue(); }
            return;
        }
        var buttons = form.querySelectorAll('button');
        Array.prototype.forEach.call(buttons, function (b) { b.disabled = true; });
        send(form.action, fields).then(function (res) {
            var d = applyAnswer(res);
            if (res.status >= 200 && res.status < 300 && d.ok) {
                // Re-render this step's controls from the server (status-specific buttons).
                window.location.reload();
                return;
            }
            Array.prototype.forEach.call(buttons, function (b) { b.disabled = false; });
            report(d.message || 'Not applied.');
            if (d.item) { setToken(d.item.id, d.item.token); }
        }, function () {
            Array.prototype.forEach.call(buttons, function (b) { b.disabled = false; });
            enqueue(form, fields);
        });
    });

    if (banner) {
        var btn = banner.querySelector('[data-sync-now]');
        if (btn) { btn.addEventListener('click', function () { syncQueue(); }); }
    }
    window.addEventListener('online', function () { syncQueue(); });
    window.addEventListener('offline', showBanner);
    // Steps with changes still waiting show it after a reload.
    load().forEach(function (e) { setStatus(e.item, 'queued', 'Waiting to sync'); });
    syncQueue();
})();
