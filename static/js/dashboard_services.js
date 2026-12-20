/*
 * 152.17 Connected services widget (templates/core/dashboard/_w_services.html).
 *
 * The data is server-rendered from stored integration health (integrations/dashboard_services.py); the host
 * (static/js/dashboard.js) fetches and refreshes the fragment. This module only
 *   - drops the tiles that do not fit the cell (whole tiles, never clipped) and counts them in "+N more",
 *   - posts "Retry sync" (integrations:health_retry, CSRF, JSON; the server checks the permission again),
 *   - shows the hovered or focused tile's details in the one-line detail area (152.80; text only, from the
 *     server-escaped data-svc-detail attribute, never as HTML),
 *   - hides the header integration strip while the widget is on the page (same data, shown once).
 * Handlers are bound once per body element (mount may run again on a new body).
 */
(function () {
    'use strict';

    var bound = new WeakSet();
    var hiddenSlots = 0;

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.getAttribute('content')) return meta.getAttribute('content');
        var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
        if (input && input.value) return input.value;
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function stripSlot() { return document.querySelector('.dash-strip-slot'); }

    function fit(el) {
        var box = el && el.querySelector('[data-dw-services]');
        if (!box) return;
        var list = box.querySelector('[data-svc-tiles]');
        var more = box.querySelector('[data-svc-more]');
        var serverMore = more ? parseInt(more.getAttribute('data-more'), 10) || 0 : 0;
        var hidden = 0;
        if (list) {
            var tiles = Array.prototype.slice.call(list.querySelectorAll('[data-svc-tile]'));
            tiles.forEach(function (t) { t.hidden = false; });
            // Every layout (the stacked phone view too: its cells have a fixed
            // height), except full screen, which has room for all of them.
            var article = el.closest('.dash-w');
            var expanded = article && article.classList.contains('is-expanded');
            if (!expanded) {
                var shown = tiles.length;
                while (shown > 1 && list.scrollHeight > list.clientHeight + 1) {
                    shown -= 1;
                    tiles[shown].hidden = true;
                    hidden += 1;
                }
            }
        }
        if (more) {
            var n = serverMore + hidden;
            var count = more.querySelector('[data-svc-more-n]');
            if (count) count.textContent = String(n);
            more.hidden = n < 1;
        }
    }

    function later(el) {
        window.requestAnimationFrame(function () { fit(el); });
    }

    function onClick(e) {
        var btn = e.target.closest && e.target.closest('[data-svc-retry]');
        if (!btn) return;
        e.preventDefault();
        var el = e.currentTarget;
        var msg = el.querySelector('[data-svc-msg]');
        var url = btn.getAttribute('data-svc-retry') || '';
        if (url.charAt(0) !== '/' || url.charAt(1) === '/') return;
        btn.disabled = true;
        fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {'Accept': 'application/json', 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) {
            return r.json().catch(function () { return {ok: false, message: 'Retry was not accepted.'}; });
        }).then(function (d) {
            if (msg) msg.textContent = (d && d.message) || '';
            if (d && d.ok) {
                var article = el.closest('.dash-w');
                setTimeout(function () {
                    if (article && window.Clientst0rDashboard && window.Clientst0rDashboard.reload) {
                        window.Clientst0rDashboard.reload(article);
                    }
                }, 3000);
            } else {
                btn.disabled = false;
            }
        }).catch(function () {
            btn.disabled = false;
            if (msg) msg.textContent = 'Could not reach the server.';
        });
    }

    function onShow(e) {
        var link = e.target.closest && e.target.closest('[data-svc-detail]');
        var out = e.currentTarget.querySelector('[data-svc-detail-out]');
        if (!out) return;
        out.textContent = link ? (link.getAttribute('data-svc-detail') || '') : '';
    }

    function onHide(e) {
        var out = e.currentTarget.querySelector('[data-svc-detail-out]');
        if (!out) return;
        var still = e.relatedTarget && e.currentTarget.contains(e.relatedTarget) &&
            e.relatedTarget.closest && e.relatedTarget.closest('[data-svc-detail]');
        if (!still) out.textContent = '';
    }

    var mod = {
        mount: function (el) {
            if (!el) return;
            if (!bound.has(el)) {
                bound.add(el);
                el.addEventListener('click', onClick);
                el.addEventListener('mouseover', onShow);
                el.addEventListener('focusin', onShow);
                el.addEventListener('mouseout', onHide);
                el.addEventListener('focusout', onHide);
            }
            var slot = stripSlot();
            if (slot && !slot.hidden) { slot.hidden = true; hiddenSlots += 1; }
            later(el);
        },
        resize: function (el) { later(el); },
        destroy: function (el) {
            if (el && bound.has(el)) {
                el.removeEventListener('click', onClick);
                el.removeEventListener('mouseover', onShow);
                el.removeEventListener('focusin', onShow);
                el.removeEventListener('mouseout', onHide);
                el.removeEventListener('focusout', onHide);
                bound.delete(el);
            }
            var slot = stripSlot();
            if (slot && hiddenSlots > 0) { hiddenSlots -= 1; if (!hiddenSlots) slot.hidden = false; }
        }
    };

    if (window.Clientst0rDashboard && window.Clientst0rDashboard.register) {
        window.Clientst0rDashboard.register('services', mod);
    }
})();
