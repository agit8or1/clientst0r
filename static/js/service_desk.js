/*
 * Split workspace on the ticket list (113.20 - 113.22).
 *
 * Split view: the list stays on the left with its filters and scroll
 * position; the selected ticket opens on the right (psa:ticket_pane). Only
 * on wide screens (>= 992px); on a phone the list works as before and a row
 * opens the full ticket page.
 *
 * Keys (outside text fields): j / ArrowDown next ticket, k / ArrowUp
 * previous, o / Enter open the full ticket, r write a reply, t log time,
 * Esc back to the list.
 *
 * Drafts (113.21): the reply is autosaved to the server (the ticket page's
 * own draft, psa:ticket_draft) and mirrored in this browser; the time entry
 * is kept in this browser per user and ticket. Both survive switching
 * tickets and reloading, and are cleared only after the server accepted the
 * submit.
 *
 * Concurrent updates (113.22): every submit carries when the pane was shown.
 * When others changed the ticket since, the server answers 409 with who
 * changed what and when; the draft stays, and the user picks Send anyway,
 * Review (reload the ticket, draft kept) or Keep editing.
 */
(function () {
    'use strict';

    var root = document.querySelector('[data-desk-split]');
    var wrap = document.querySelector('[data-desk-pane-wrap]');
    var body = document.querySelector('[data-desk-pane-body]');
    var toggle = document.querySelector('[data-desk-split-toggle]');
    if (!root || !wrap || !body || !toggle) return;

    var WIDE = window.matchMedia('(min-width: 992px)');
    var KEY = 'desk-split';
    var current = null, loading = null, saveTimer = null, pollTimer = null;

    function store(k, v) {
        try {
            if (v === null) window.localStorage.removeItem(k);
            else window.localStorage.setItem(k, JSON.stringify(v));
        } catch (e) { /* private mode, blocked storage: drafts stay server-side only */ }
    }
    function load(k) {
        try { return JSON.parse(window.localStorage.getItem(k) || 'null'); } catch (e) { return null; }
    }
    function csrf(form) {
        var i = form && form.querySelector('input[name=csrfmiddlewaretoken]');
        return i ? i.value : '';
    }
    function rows() { return Array.prototype.slice.call(root.querySelectorAll('tr[data-pane-url]')); }
    function on() { return root.classList.contains('is-split'); }

    // ------------------------------------------------------------ split on/off
    function setSplit(enabled, persist) {
        enabled = enabled && WIDE.matches;
        root.classList.toggle('is-split', enabled);
        wrap.hidden = !enabled;
        toggle.setAttribute('aria-pressed', enabled ? 'true' : 'false');
        toggle.disabled = !WIDE.matches;
        toggle.title = WIDE.matches ? toggle.title : 'Split view needs a wider screen';
        if (persist) store(KEY, enabled ? 1 : 0);
        rows().forEach(function (r) { r.setAttribute('tabindex', enabled ? '-1' : ''); if (!enabled) r.removeAttribute('tabindex'); });
        if (enabled) {
            var want = new URLSearchParams(window.location.search).get('t');
            var row = want && root.querySelector('tr[data-ticket="' + CSS.escape(want) + '"]');
            row = row || rows()[0];
            if (row) select(row, false);
        } else {
            setUrlTicket(null);
        }
    }
    toggle.addEventListener('click', function () { setSplit(!on(), true); });
    WIDE.addEventListener('change', function () { setSplit(WIDE.matches && load(KEY) === 1, false); });

    function setUrlTicket(number) {
        try {
            var p = new URLSearchParams(window.location.search);
            if (number) p.set('t', number); else p.delete('t');
            var q = p.toString();
            history.replaceState(history.state, '', window.location.pathname + (q ? '?' + q : ''));
        } catch (e) { /* ignore */ }
    }

    // ---------------------------------------------------------------- select
    function select(row, focus) {
        rows().forEach(function (r) {
            var isOn = r === row;
            r.classList.toggle('is-selected', isOn);
            r.setAttribute('tabindex', isOn ? '0' : '-1');
            if (isOn) r.setAttribute('aria-current', 'true'); else r.removeAttribute('aria-current');
        });
        if (focus) row.focus({preventScroll: false});
        row.scrollIntoView({block: 'nearest'});
        setUrlTicket(row.getAttribute('data-ticket'));
        openPane(row);
    }

    function move(delta) {
        var list = rows();
        var i = list.indexOf(root.querySelector('tr.is-selected'));
        var next = list[Math.max(0, Math.min(list.length - 1, i + delta))];
        if (next) select(next, true);
    }

    // ------------------------------------------------------------------ pane
    function flushDraft() {
        if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; saveDraft(true); }
    }

    function openPane(row) {
        var number = row.getAttribute('data-ticket');
        if (current === number && body.querySelector('[data-desk-pane]')) return;
        flushDraft();
        stopPoll();
        current = number;
        // The ticket number is set as text, never as markup (117.83).
        var wait = document.createElement('p');
        wait.className = 'text-muted small m-3';
        var spin = document.createElement('i');
        spin.className = 'fas fa-spinner fa-spin';
        spin.setAttribute('aria-hidden', 'true');
        wait.appendChild(spin);
        wait.appendChild(document.createTextNode(' Loading ' + number + '…'));
        body.replaceChildren(wait);
        var req = loading = fetch(row.getAttribute('data-pane-url'), {
            credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.text();
        }).then(function (html) {
            if (req !== loading) return;  // the user moved on
            body.innerHTML = html;
            bindPane();
        }).catch(function () {
            if (req !== loading) return;
            body.innerHTML = '<p class="text-danger small m-3" role="alert">This ticket could not be loaded. Press o to open it on its own page.</p>';
        });
    }

    function pane() { return body.querySelector('[data-desk-pane]'); }
    function draftKey(kind) {
        var p = pane();
        return p ? 'desk-' + kind + ':' + p.getAttribute('data-user') + ':' + p.getAttribute('data-desk-pane') : '';
    }

    // ---------------------------------------------------------------- drafts
    function saveDraft(beacon) {
        var p = pane();
        var form = p && p.querySelector('[data-desk-reply]');
        if (!form) return;
        var text = form.querySelector('[data-desk-body]').value;
        var internal = form.querySelector('[data-desk-internal]');
        store(draftKey('reply'), text.trim() ? {body: text, internal: !!(internal && internal.checked), at: Date.now()} : null);
        var fd = new FormData();
        fd.append('csrfmiddlewaretoken', csrf(form));
        fd.append('body', text);
        fd.append('is_internal', internal && internal.checked ? '1' : '0');
        fd.append('action', text.trim() ? 'save' : 'discard');
        var state = p.querySelector('[data-desk-draft-state]');
        fetch(p.getAttribute('data-draft-url'), {method: 'POST', body: fd, credentials: 'same-origin', keepalive: !!beacon})
            .then(function (r) { if (state) state.textContent = r.ok ? (text.trim() ? 'Draft saved' : '') : 'Draft kept in this browser'; })
            .catch(function () { if (state) state.textContent = 'Draft kept in this browser'; });
    }

    function saveTime() {
        var p = pane();
        var form = p && p.querySelector('[data-desk-time]');
        if (!form) return;
        var data = {}, any = false;
        form.querySelectorAll('[data-time-field]').forEach(function (f) { data[f.name] = f.value; if (f.value) any = true; });
        data.at = Date.now();
        store(draftKey('time'), any ? data : null);
        var state = form.querySelector('[data-desk-time-state]');
        if (state) state.textContent = any ? 'Time entry kept as a draft' : '';
    }

    function restore() {
        var p = pane();
        var reply = p.querySelector('[data-desk-reply]');
        if (reply) {
            var ta = reply.querySelector('[data-desk-body]');
            var local = load(draftKey('reply'));
            if (!ta.value.trim() && local && local.body) {
                ta.value = local.body;
                var internal = reply.querySelector('[data-desk-internal]');
                if (internal) internal.checked = !!local.internal;
                var st = p.querySelector('[data-desk-draft-state]');
                if (st) st.textContent = 'Draft restored from this browser';
            }
        }
        var time = p.querySelector('[data-desk-time]');
        var t = load(draftKey('time'));
        if (time && t) {
            time.querySelectorAll('[data-time-field]').forEach(function (f) { if (t[f.name]) f.value = t[f.name]; });
            var ts = time.querySelector('[data-desk-time-state]');
            if (ts) ts.textContent = 'Time entry draft restored';
        }
    }

    // ------------------------------------------------------------- conflicts
    function esc(s) {
        var d = document.createElement('div');
        d.textContent = s == null ? '' : String(s);
        return d.innerHTML;
    }

    function showChanges(changes, opts) {
        var box = pane() && pane().querySelector('[data-desk-changes]');
        if (!box) return;
        var items = (changes || []).map(function (c) {
            return '<li><strong>' + esc(c.who) + '</strong> <time datetime="' + esc(c.when) + '">' + esc(c.when_label) +
                '</time>: ' + esc(c.what) + '</li>';
        }).join('');
        var buttons = '';
        if (opts.blocking) {
            buttons = '<div class="d-flex flex-wrap gap-2 mt-2">' +
                '<button type="button" class="btn btn-sm btn-primary" data-desk-choice="send">' + esc(opts.sendLabel || 'Send anyway') + '</button>' +
                '<button type="button" class="btn btn-sm btn-outline-secondary" data-desk-choice="review">Review the ticket</button>' +
                '<button type="button" class="btn btn-sm btn-outline-secondary" data-desk-choice="edit">' + esc(opts.editLabel || 'Keep editing') + '</button></div>';
        } else {
            buttons = '<div class="mt-2"><button type="button" class="btn btn-sm btn-outline-secondary" data-desk-choice="review">Review the ticket</button></div>';
        }
        box.innerHTML = '<p class="mb-1"><i class="fas fa-triangle-exclamation" aria-hidden="true"></i> ' +
            esc(opts.title) + '</p><ul class="mb-0">' + items + '</ul>' + buttons;
        box.hidden = false;
        box._choice = opts.onChoice || null;
        var first = box.querySelector('button');
        if (first && opts.blocking) first.focus();
    }

    function applyMarkers(markers) {
        if (!markers) return;
        var p = pane();
        if (markers.rev) { p.setAttribute('data-rev', markers.rev); p.querySelectorAll('input[name=seen_rev]').forEach(function (i) { i.value = markers.rev; }); }
        if (markers.last_comment_id != null) {
            p.setAttribute('data-last-seen', markers.last_comment_id);
            p.querySelectorAll('input[name=last_seen_comment_id]').forEach(function (i) { i.value = markers.last_comment_id; });
        }
    }

    function reloadPane() {
        var row = root.querySelector('tr.is-selected');
        flushDraft();
        current = null;
        if (row) openPane(row);
    }

    function post(form, extra) {
        var fd = new FormData(form);
        Object.keys(extra || {}).forEach(function (k) { fd.set(k, extra[k]); });
        return fetch(form.getAttribute('action'), {
            method: 'POST', body: fd, credentials: 'same-origin',
            headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) {
            return r.json().catch(function () { return {ok: false, message: 'Unexpected answer (' + r.status + ').'}; })
                .then(function (d) { d.status = r.status; return d; });
        });
    }

    function sendReply(form, confirmed) {
        var state = pane().querySelector('[data-desk-draft-state]');
        var ta = form.querySelector('[data-desk-body]');
        if (!ta.value.trim()) { ta.focus(); return; }
        if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; }
        if (state) state.textContent = 'Sending…';
        post(form, confirmed ? {confirm_stale: '1'} : {}).then(function (d) {
            if (d.conflict) {
                if (state) state.textContent = 'Not sent: your draft is kept';
                showChanges(d.changes, {
                    blocking: true, title: 'Not sent yet. While you were writing, others changed this ticket:',
                    onChoice: function (c) {
                        if (c === 'send') sendReply(form, true);
                        else if (c === 'review') reloadPane();
                        else { applyMarkers(d.markers); ta.focus(); }
                    }
                });
                return;
            }
            if (!d.ok) {
                if (state) state.textContent = (d.message || 'Not sent.') + ' Your draft is kept.';
                if (d.url) { var a = document.createElement('a'); a.href = d.url; a.textContent = ' Finish on the ticket page'; state.appendChild(a); }
                return;
            }
            store(draftKey('reply'), null);
            ta.value = '';
            if (state) state.textContent = d.message || 'Sent';
            reloadPane();
        }).catch(function () {
            if (state) state.textContent = 'Could not reach the server. Your draft is kept.';
        });
    }

    function sendTime(form) {
        var state = form.querySelector('[data-desk-time-state]');
        saveTime();
        if (state) state.textContent = 'Logging…';
        post(form).then(function (d) {
            if (!d.ok) { if (state) state.textContent = (d.message || 'Not logged.') + ' The entry is kept.'; return; }
            store(draftKey('time'), null);
            form.querySelectorAll('[data-time-field]').forEach(function (f) { f.value = ''; });
            if (state) state.textContent = d.message || 'Logged';
        }).catch(function () { if (state) state.textContent = 'Could not reach the server. The entry is kept.'; });
    }

    function sendAction(form, select, confirmed) {
        var state = form.querySelector('[data-desk-action-state]');
        var fd = {action: select.getAttribute('data-desk-set')};
        fd[select.getAttribute('data-desk-field')] = select.value;
        if (confirmed) fd.confirm_stale = '1';
        var before = select.getAttribute('data-was');
        if (state) state.textContent = 'Saving…';
        post(form, fd).then(function (d) {
            if (d.conflict) {
                if (state) state.textContent = 'Not changed yet.';
                showChanges(d.changes, {
                    blocking: true, sendLabel: 'Apply anyway', editLabel: 'Cancel',
                    title: 'Not changed yet. Others changed this ticket since you opened it:',
                    onChoice: function (c) {
                        if (c === 'send') sendAction(form, select, true);
                        else if (c === 'review') reloadPane();
                        else { select.value = before; applyMarkers(d.markers); }
                    }
                });
                return;
            }
            if (!d.ok) { select.value = before; if (state) state.textContent = d.message || 'Not changed.'; return; }
            if (state) state.textContent = d.message || 'Saved';
            reloadPane();
        }).catch(function () { select.value = before; if (state) state.textContent = 'Could not reach the server.'; });
    }

    // Live: while a reply is being written, tell the technician when others
    // change the ticket (no decision needed until they send).
    function stopPoll() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }
    function startPoll() {
        stopPoll();
        pollTimer = setInterval(function () {
            var p = pane();
            if (!p || document.hidden) return;
            var ta = p.querySelector('[data-desk-body]');
            if (!ta || !ta.value.trim()) return;
            var box = p.querySelector('[data-desk-changes]');
            if (box && !box.hidden) return;
            var url = p.getAttribute('data-changes-url') + '?last_seen_comment_id=' +
                encodeURIComponent(p.getAttribute('data-last-seen')) + '&seen_rev=' + encodeURIComponent(p.getAttribute('data-rev'));
            fetch(url, {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
                if (d && d.changes && d.changes.length) {
                    showChanges(d.changes, {blocking: false, title: 'Others changed this ticket while you are writing. Your draft is safe; you will be asked before it is sent.'});
                }
            }).catch(function () { /* next round */ });
        }, 30000);
    }

    function bindPane() {
        var p = pane();
        if (!p) return;
        restore();
        startPoll();
        var reply = p.querySelector('[data-desk-reply]');
        if (reply) {
            reply.addEventListener('input', function () {
                if (saveTimer) clearTimeout(saveTimer);
                var st = p.querySelector('[data-desk-draft-state]');
                if (st) st.textContent = 'Editing…';
                saveTimer = setTimeout(function () { saveTimer = null; saveDraft(false); }, 800);
            });
            reply.addEventListener('submit', function (e) { e.preventDefault(); sendReply(reply, false); });
        }
        var time = p.querySelector('[data-desk-time]');
        if (time) {
            time.addEventListener('input', saveTime);
            time.addEventListener('submit', function (e) { e.preventDefault(); sendTime(time); });
        }
        var action = p.querySelector('[data-desk-action]');
        if (action) {
            action.querySelectorAll('[data-desk-set]').forEach(function (s) {
                s.setAttribute('data-was', s.value);
                s.addEventListener('change', function () { sendAction(action, s, false); });
            });
            action.addEventListener('submit', function (e) { e.preventDefault(); });
        }
        p.addEventListener('click', function (e) {
            var b = e.target.closest('[data-desk-choice]');
            if (!b) return;
            var box = p.querySelector('[data-desk-changes]');
            var fn = box && box._choice;
            box.hidden = true;
            if (b.getAttribute('data-desk-choice') === 'review') { reloadPane(); return; }
            if (fn) fn(b.getAttribute('data-desk-choice'));
        });
    }

    window.addEventListener('pagehide', flushDraft);

    // ----------------------------------------------------------- list events
    root.addEventListener('click', function (e) {
        if (!on()) return;
        var row = e.target.closest('tr[data-pane-url]');
        if (!row || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
        if (e.target.closest('input, select, button, form, label')) return;
        var link = e.target.closest('a');
        if (link && !link.classList.contains('ui-primary-cell')) return;
        e.preventDefault();
        select(row, true);
    });

    document.addEventListener('keydown', function (e) {
        if (!on() || e.altKey || e.ctrlKey || e.metaKey) return;
        var typing = e.target.closest && e.target.closest('input, textarea, select, [contenteditable]');
        if (e.key === 'Escape') {
            if (body.contains(e.target)) {
                var sel = root.querySelector('tr.is-selected');
                if (sel) { e.preventDefault(); sel.focus(); }
            }
            return;
        }
        if (typing) return;
        var sel2 = root.querySelector('tr.is-selected');
        switch (e.key) {
            case 'j': case 'ArrowDown': e.preventDefault(); move(1); break;
            case 'k': case 'ArrowUp': e.preventDefault(); move(-1); break;
            case 'o': case 'Enter':
                if (sel2 && (e.key === 'o' || e.target === sel2)) {
                    e.preventDefault();
                    flushDraft();
                    window.location.href = sel2.querySelector('a.ui-primary-cell').href;
                }
                break;
            case 'r': {
                var ta = body.querySelector('[data-desk-body]');
                if (ta) { e.preventDefault(); ta.focus(); }
                break;
            }
            case 't': {
                var m = body.querySelector('[data-desk-time] [name=minutes]');
                if (m) { e.preventDefault(); m.focus(); }
                break;
            }
            default: break;
        }
    });

    setSplit(load(KEY) === 1, false);
}());
