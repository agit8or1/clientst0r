/*
 * 152.13 Dashboard integration status strip.
 *
 * Markup: templates/core/dashboard/_integration_strip.html (+ integrations/_status_strip_body.html).
 * Data: integrations:status_strip (GET, JSON {html, count, problems, refresh_seconds}); it reads stored
 * integration health only and never calls a provider. Preferences: integrations:status_strip_prefs (POST,
 * CSRF). Retry: integrations:health_retry (POST, CSRF, Accept: application/json).
 *
 * Module contract (core dashboard host): window.Clientst0rDashboard.register('integration_strip',
 * {mount, resize, refresh, destroy}). Without a host the strip mounts itself on DOMContentLoaded. Either way
 * it refreshes every data-refresh seconds (60), pauses while the tab is hidden, never runs two requests at
 * once, keeps an open popover open across a refresh, and binds its handlers once per element.
 */
(function () {
    'use strict';

    var KEY = 'integration_strip';
    var MIN_GAP = 15000;
    var states = new WeakMap();

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.getAttribute('content')) return meta.getAttribute('content');
        var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
        if (input && input.value) return input.value;
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function body(el) { return el.querySelector('[data-int-strip-body]'); }

    function openPopover(el) {
        var pop = el.querySelector('.int-pop:not([hidden])');
        return pop ? pop.id : '';
    }

    function closeAll(el, returnFocus) {
        var st = states.get(el);
        el.querySelectorAll('.int-pop').forEach(function (p) { p.hidden = true; });
        el.querySelectorAll('[aria-expanded="true"]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
        el.classList.remove('has-open-pop');
        if (returnFocus && st && st.trigger && document.body.contains(st.trigger)) st.trigger.focus();
        if (st) st.trigger = null;
    }

    function show(el, id, trigger) {
        var pop = document.getElementById('int-pop-' + id);
        if (!pop || !el.contains(pop)) return;
        var wasOpen = !pop.hidden;
        closeAll(el, false);
        if (wasOpen) return;
        pop.hidden = false;
        el.classList.add('has-open-pop');
        var st = states.get(el);
        if (st) st.trigger = trigger || null;
        el.querySelectorAll('[aria-controls="int-pop-' + id + '"]').forEach(function (b) {
            b.setAttribute('aria-expanded', 'true');
        });
        var first = pop.querySelector('a, button, input');
        if (first) first.focus();
    }

    function message(el, scope, text) {
        var box = (scope || el).querySelector('[data-int-msg]');
        if (box) box.textContent = text || '';
    }

    function swap(el, html) {
        var b = body(el);
        if (!b || typeof html !== 'string') return;
        var keep = openPopover(el);
        b.innerHTML = html;
        if (keep) {
            var pop = document.getElementById(keep);
            if (pop && el.contains(pop)) {
                pop.hidden = false;
                el.classList.add('has-open-pop');
                el.querySelectorAll('[aria-controls="' + keep + '"]').forEach(function (x) {
                    x.setAttribute('aria-expanded', 'true');
                });
            }
        }
        el.classList.remove('is-stale');
    }

    function refresh(el, force) {
        var st = states.get(el);
        if (!st || st.inflight) return;
        if (!force && Date.now() - st.last < MIN_GAP) return;
        if (document.hidden && !force) return;
        var url = el.getAttribute('data-json-url');
        if (!url) return;
        st.inflight = true;
        st.last = Date.now();
        fetch(url, {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
            .then(function (r) {
                if (r.status === 403) { st.stopped = true; return null; }
                if (!r.ok) throw new Error('HTTP ' + r.status);
                return r.json();
            })
            .then(function (data) {
                if (!data) return;
                if (!data.count) { el.hidden = true; return; }
                el.hidden = false;
                swap(el, data.html);
            })
            .catch(function () { el.classList.add('is-stale'); })
            .then(function () { st.inflight = false; });
    }

    function post(url, payload, json) {
        var headers = {'X-CSRFToken': csrfToken(), 'Accept': 'application/json'};
        var bodyData = null;
        if (json) {
            headers['Content-Type'] = 'application/json';
            bodyData = JSON.stringify(payload || {});
        }
        return fetch(url, {method: 'POST', credentials: 'same-origin', headers: headers, body: bodyData})
            .then(function (r) {
                return r.json().catch(function () { return {}; }).then(function (d) { d._status = r.status; return d; });
            });
    }

    function currentPrefs(el) {
        var rows = Array.prototype.slice.call(el.querySelectorAll('[data-int-order] > [data-int-key]'));
        var pinned = [], hidden = [], order = [];
        rows.forEach(function (r) {
            var k = r.getAttribute('data-int-key');
            order.push(k);
            if (r.getAttribute('data-pinned') === '1') pinned.push(k);
            if (r.getAttribute('data-hidden') === '1') hidden.push(k);
        });
        return {pinned: pinned, hidden: hidden, order: order};
    }

    function savePrefs(el, changes) {
        var url = el.getAttribute('data-prefs-url');
        if (!url) return;
        var st = states.get(el);
        post(url, changes, true).then(function (d) {
            if (d._status === 200 && d.html !== undefined) {
                swap(el, d.html);
                if (st) st.last = Date.now();
            } else {
                message(el, document.getElementById('int-pop-all'), d.error || 'Could not save.');
            }
        }).catch(function () {
            message(el, document.getElementById('int-pop-all'), 'Could not save. Check the connection and try again.');
        });
    }

    function onClick(ev) {
        var el = ev.currentTarget;
        var t = ev.target;
        var popBtn = t.closest('[data-int-pop]');
        if (popBtn && el.contains(popBtn)) {
            ev.preventDefault();
            show(el, popBtn.getAttribute('data-int-pop'), popBtn);
            return;
        }
        if (t.closest('[data-int-close]')) { closeAll(el, true); return; }
        var retry = t.closest('[data-int-retry]');
        if (retry) {
            var pop = retry.closest('.int-pop');
            retry.disabled = true;
            post(retry.getAttribute('data-int-retry'), null, false).then(function (d) {
                message(el, pop, d.message || (d.ok ? 'Retry queued.' : 'Retry refused.'));
                if (d.ok) setTimeout(function () { refresh(el, true); }, 1500);
                else retry.disabled = false;
            }).catch(function () { retry.disabled = false; message(el, pop, 'Could not reach the server.'); });
            return;
        }
        var showBtn = t.closest('button[data-int-pref]');
        if (showBtn) {
            var ch = {};
            ch[showBtn.getAttribute('data-int-pref')] = showBtn.getAttribute('data-int-value') === '1';
            savePrefs(el, ch);
            return;
        }
        var act = t.closest('[data-int-act]');
        if (act) {
            var row = act.closest('[data-int-key]');
            var kind = act.getAttribute('data-int-act');
            if (kind === 'pin') row.setAttribute('data-pinned', row.getAttribute('data-pinned') === '1' ? '0' : '1');
            if (kind === 'hide') row.setAttribute('data-hidden', row.getAttribute('data-hidden') === '1' ? '0' : '1');
            if (kind === 'up' && row.previousElementSibling) row.parentNode.insertBefore(row, row.previousElementSibling);
            if (kind === 'down' && row.nextElementSibling) row.parentNode.insertBefore(row.nextElementSibling, row);
            var prefs = currentPrefs(el);
            // Pinned keys follow the list order the user arranged.
            savePrefs(el, prefs);
            var again = el.querySelector('[data-int-key="' + row.getAttribute('data-int-key') + '"] [data-int-act="' + kind + '"]');
            if (again) again.focus();
        }
    }

    function onChange(ev) {
        var el = ev.currentTarget;
        var box = ev.target.closest('input[data-int-pref]');
        if (!box) return;
        var ch = {};
        ch[box.getAttribute('data-int-pref')] = !!box.checked;
        savePrefs(el, ch);
    }

    function onKey(ev) {
        if (ev.key === 'Escape') {
            var el = ev.currentTarget;
            if (el.classList.contains('has-open-pop')) { ev.stopPropagation(); closeAll(el, true); }
        }
    }

    function mount(el) {
        if (!el || states.has(el)) return;
        var st = {inflight: false, last: Date.now(), trigger: null, timer: null, stopped: false};
        states.set(el, st);
        el.addEventListener('click', onClick);
        el.addEventListener('change', onChange);
        el.addEventListener('keydown', onKey);
        st.outside = function (ev) {
            if (el.classList.contains('has-open-pop') && !el.contains(ev.target)) closeAll(el, false);
        };
        document.addEventListener('click', st.outside);
        st.visibility = function () { if (!document.hidden) refresh(el, false); };
        document.addEventListener('visibilitychange', st.visibility);
        var secs = parseInt(el.getAttribute('data-refresh'), 10) || 60;
        st.timer = window.setInterval(function () {
            if (!st.stopped && !document.hidden) refresh(el, true);
        }, secs * 1000);
    }

    function destroy(el) {
        var st = states.get(el);
        if (!st) return;
        window.clearInterval(st.timer);
        el.removeEventListener('click', onClick);
        el.removeEventListener('change', onChange);
        el.removeEventListener('keydown', onKey);
        document.removeEventListener('click', st.outside);
        document.removeEventListener('visibilitychange', st.visibility);
        states.delete(el);
    }

    function strips(root) {
        root = root || document;
        if (root.matches && root.matches('[data-integration-strip]')) return [root];
        return Array.prototype.slice.call(root.querySelectorAll('[data-integration-strip]'));
    }

    var api = {
        mount: function (el) { strips(el).forEach(mount); },
        resize: function () { /* the strip wraps by itself */ },
        refresh: function (el) { strips(el).forEach(function (s) { refresh(s, false); }); },
        destroy: function (el) { strips(el).forEach(destroy); }
    };
    window.Clientst0rIntegrationStrip = api;
    if (window.Clientst0rDashboard && typeof window.Clientst0rDashboard.register === 'function') {
        window.Clientst0rDashboard.register(KEY, api);
    }

    function init() { strips(document).forEach(mount); }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
