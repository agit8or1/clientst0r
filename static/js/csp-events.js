/*
 * Event wiring without inline handlers, so the Content-Security-Policy can
 * block inline event-handler attributes (script-src-attr 'none'). Loaded once from every base template.
 * All listeners are delegated from `document`, so they also cover HTML that
 * scripts insert later.
 *
 *   data-confirm="Message"       click on a link/button, or submit of a <form>:
 *                                ask first; cancelling stops the action.
 *   data-autosubmit              change on a field submits its form.
 *   data-navigate                change on a <select> opens the chosen
 *                                option's value, if it is a local path.
 *   data-click="#id"             click forwards a click to that element.
 *   data-copy-from="#id"         click copies that field's value; with
 *                                data-copied-text="Copied!" the button's
 *                                text changes after copying.
 *   data-open-url="url"          click opens the URL in a new tab.
 *   data-check-all="selector"    click on a checkbox sets every matching
 *                                checkbox to its state.
 *   data-toggle-hidden="sel"     click toggles .d-none on matching elements.
 *   data-on-enter="fnName"       Enter key in a field calls window.fnName.
 *   data-print / data-reload     click prints / reloads the page.
 *   data-select-on-click         click selects the field's text.
 *   data-action="fnName"         click calls window.fnName(...args);
 *                                add data-prevent to also cancel the click
 *                                (like `fn(); return false;` inline).
 *   data-on-change="fnName"      same, on change.
 *   data-on-input="fnName"       same, on input.
 *   data-on-submit="fnName"      same, on submit of a <form>.
 *   data-on-keyup="fnName"       same, on keyup.
 *   data-on-keypress="fnName"    same, on keypress.
 *   data-on-dragover / data-on-drop="fnName"
 *
 * Arguments for the called function:
 *   data-args='["a", 1, true]'   a JSON array, or
 *   data-arg="text"              a single string.
 * Inside data-args the strings "$this", "$value", "$checked", "$files" and
 * "$event" become the element, its value, its checked state, its selected
 * files and the event.
 * The function runs with `this` set to the element. If it returns false the
 * event's default action is cancelled (like `return fn()` inline).
 *
 * Inline styles (roadmap 117.74): style="" attributes are blocked once the
 * policy drops 'unsafe-inline' from style-src, but styles set from a script
 * (element.style, the CSSOM) are not. As each element is parsed or inserted:
 *   class="js-hidden"            becomes element.style.display = 'none' (the
 *                                class hides it until then), so scripts that
 *                                show it with style.display = '' still work.
 *   data-ui-hidden               the same as class="js-hidden" (for a tag whose
 *                                hiding is conditional: {% if %}data-ui-hidden{% endif %});
 *                                data-ui-hidden="important" as js-hidden-important.
 *   class="js-hidden-important"  the same with priority important (was
 *                                style="display:none !important", for elements
 *                                with a d-flex or similar !important class).
 *   data-ui-width="40%"          sets that property: data-ui-width, -height,
 *   (and the others below)       -min-width, -max-width, -left, -top,
 *                                -margin-left, -padding-left (a length or
 *                                calc() of numbers), data-ui-flex ("2 0 0"),
 *                                data-ui-bg / -color / -border-color (a colour:
 *                                #hex, rgb(), hsl(), var(--name) or a word) and
 *                                data-ui-vars="--name: value; --other: value"
 *                                (custom properties; numbers, lengths, colours);
 *   data-ui-url-var="--stock" data-ui-url="/path"   sets that custom property
 *                                to url("/path"), for a same-origin path only;
 *   data-ui-bg-image="/path"     sets background-image to url("/path") (same rule).
 * Values that do not match are ignored, so data from the server cannot add any
 * other style (no url(), no expressions).
 */
(function () {
    'use strict';

    function resolveArgs(el, ev) {
        var raw = el.getAttribute('data-args');
        var args;
        if (raw !== null) {
            try {
                args = JSON.parse(raw);
            } catch (e) {
                console.error('csp-events: bad data-args on', el, e);
                return [];
            }
            if (!Array.isArray(args)) args = [args];
        } else if (el.hasAttribute('data-arg')) {
            args = [el.getAttribute('data-arg')];
        } else {
            args = [];
        }
        return args.map(function (a) {
            if (a === '$this') return el;
            if (a === '$value') return el.value;
            if (a === '$checked') return el.checked;
            if (a === '$files') return el.files;
            if (a === '$event') return ev;
            return a;
        });
    }

    // Names that must never be reachable from markup, whatever the page:
    // code evaluation and prototype walking.
    var REFUSED_NAMES = /(^|\.)(eval|Function|setTimeout|setInterval|execScript|constructor|__proto__|prototype|document|location|open|fetch|XMLHttpRequest|importScripts|postMessage)(\.|$)/;

    function callNamed(el, attr, ev) {
        var name = el.getAttribute(attr);
        if (name && REFUSED_NAMES.test(name)) {
            console.error('csp-events: refused "' + name + '" for', el);
            return;
        }
        var fn = name && name.split('.').reduce(function (o, k) {
            return o == null || !Object.prototype.hasOwnProperty.call(o, k) ? undefined : o[k];
        }, window);
        if (typeof fn !== 'function') {
            console.error('csp-events: no function "' + name + '" for', el);
            // A control that does nothing looks broken; say so instead.
            if (typeof window.appToast === 'function') {
                window.appToast('That action is not available on this page. Reload and try again.', 'error');
            }
            return;
        }
        var result = fn.apply(el, resolveArgs(el, ev));
        if (result === false) {
            ev.preventDefault();
        }
    }

    function closest(ev, selector) {
        var t = ev.target;
        if (t && t.nodeType !== 1) t = t.parentElement;
        return t && t.closest ? t.closest(selector) : null;
    }

    // Confirmations run in the capture phase, ahead of every other listener,
    // so cancelling one also stops data-action and page-level handlers.
    document.addEventListener('click', function (ev) {
        var el = closest(ev, '[data-confirm]');
        if (!el || el.tagName === 'FORM') return;
        if (!window.confirm(el.getAttribute('data-confirm'))) {
            ev.preventDefault();
            ev.stopImmediatePropagation();
        }
    }, true);

    document.addEventListener('submit', function (ev) {
        var form = ev.target;
        if (!form || form.tagName !== 'FORM') return;
        if (form.hasAttribute('data-confirm')
                && !window.confirm(form.getAttribute('data-confirm'))) {
            ev.preventDefault();
            ev.stopImmediatePropagation();
        }
    }, true);

    document.addEventListener('click', function (ev) {
        var el;
        if ((el = closest(ev, '[data-click]'))) {
            var target = document.querySelector(el.getAttribute('data-click'));
            if (target) target.click();
        }
        if ((el = closest(ev, '[data-copy-from]'))) {
            var src = document.querySelector(el.getAttribute('data-copy-from'));
            if (src && navigator.clipboard) {
                navigator.clipboard.writeText(src.value !== undefined ? src.value : src.textContent);
                if (el.hasAttribute('data-copied-text')) {
                    el.textContent = el.getAttribute('data-copied-text');
                }
            }
        }
        if ((el = closest(ev, '[data-open-url]'))) {
            ev.preventDefault();
            // http(s) or a same-origin path only: never javascript:/data: URLs.
            var openTo = new URL(el.getAttribute('data-open-url') || '', window.location.href);
            if (openTo.protocol === 'https:' || openTo.protocol === 'http:') {
                window.open(openTo.href, '_blank', 'noopener');
            }
        }
        if ((el = closest(ev, '[data-check-all]'))) {
            var on = el.checked;
            document.querySelectorAll(el.getAttribute('data-check-all')).forEach(function (cb) {
                cb.checked = on;
            });
        }
        if ((el = closest(ev, '[data-toggle-hidden]'))) {
            ev.preventDefault();
            document.querySelectorAll(el.getAttribute('data-toggle-hidden')).forEach(function (t) {
                t.classList.toggle('d-none');
            });
        }
        if (closest(ev, '[data-print]')) {
            ev.preventDefault();
            window.print();
        }
        if (closest(ev, '[data-reload]')) {
            ev.preventDefault();
            window.location.reload();
        }
        if ((el = closest(ev, '[data-select-on-click]')) && el.select) {
            el.select();
        }
        if ((el = closest(ev, '[data-action]'))) {
            if (el.hasAttribute('data-prevent')) ev.preventDefault();
            callNamed(el, 'data-action', ev);
        }
    });

    document.addEventListener('change', function (ev) {
        var el = ev.target;
        if (!el || el.nodeType !== 1) return;
        if (el.hasAttribute('data-autosubmit') && el.form) {
            el.form.submit();
        }
        if (el.hasAttribute('data-navigate')) {
            var to = el.value || '';
            // Path-absolute only: not //host, and not /\host, which browsers treat
            // as //host. Only the parsed path of a same-origin URL is followed
            // (the data-navigate selects offer plain page paths).
            if (/^\/(?![\/\\])/.test(to)) {
                var dest = new URL(to, window.location.origin);
                if (dest.origin === window.location.origin) {
                    window.location.assign(dest.pathname);
                }
            }
        }
        if (el.hasAttribute('data-on-change')) {
            callNamed(el, 'data-on-change', ev);
        }
    });

    // Events whose handler is on the element itself (or an ancestor).
    ['input', 'keyup', 'keypress', 'dragover', 'drop'].forEach(function (type) {
        var attr = 'data-on-' + type;
        document.addEventListener(type, function (ev) {
            var el = closest(ev, '[' + attr + ']');
            if (el) callNamed(el, attr, ev);
        });
    });

    document.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Enter') return;
        var el = closest(ev, '[data-on-enter]');
        if (el) {
            ev.preventDefault();
            callNamed(el, 'data-on-enter', ev);
        }
    });

    document.addEventListener('submit', function (ev) {
        var form = ev.target;
        if (form && form.tagName === 'FORM' && form.hasAttribute('data-on-submit')) {
            callNamed(form, 'data-on-submit', ev);
        }
    });
    // ---- Inline styles without style="" (117.74) ----
    var LENGTH = /^(-?(\d+(\.\d+)?|\.\d+)(%|px|r?em|vh|vw|ch|fr)?|auto|calc\([0-9.%a-z\s*\/+-]+\))$/i;
    var COLOUR = /^(#[0-9a-f]{3,8}|(rgb|rgba|hsl|hsla)\([0-9.,%\s\/a-z]+\)|var\(--[a-z0-9-]+\)|[a-z]+)$/i;
    var FLEX = /^[0-9.]+( [0-9.]+( [0-9.]+(%|px)?)?)?$/;
    var VALUE = /^[#0-9a-z.,%\s()\/*+-]*$/i;
    var UI_PROPS = {
        'data-ui-width': ['width', LENGTH], 'data-ui-height': ['height', LENGTH],
        'data-ui-min-width': ['min-width', LENGTH], 'data-ui-max-width': ['max-width', LENGTH],
        'data-ui-left': ['left', LENGTH], 'data-ui-top': ['top', LENGTH],
        'data-ui-margin-left': ['margin-left', LENGTH], 'data-ui-padding-left': ['padding-left', LENGTH],
        'data-ui-flex': ['flex', FLEX], 'data-ui-bg': ['background-color', COLOUR],
        'data-ui-color': ['color', COLOUR], 'data-ui-border-color': ['border-color', COLOUR]
    };
    var UI_NAMES = Object.keys(UI_PROPS);
    var UI_SELECTOR = '.js-hidden,.js-hidden-important,[data-ui-hidden],[data-ui-vars],[data-ui-url-var],[data-ui-bg-image],[' + UI_NAMES.join('],[') + ']';

    function applyUiStyle(el) {
        // A value a script already set on the element wins (the observer runs
        // after the inserting script, which may have changed it already).
        if (el.classList.contains('js-hidden')) {
            if (!el.style.display) el.style.display = 'none';
            el.classList.remove('js-hidden');
        }
        if (el.hasAttribute('data-ui-hidden')) {
            if (!el.style.display) el.style.setProperty('display', 'none', el.getAttribute('data-ui-hidden') === 'important' ? 'important' : '');
            el.removeAttribute('data-ui-hidden');
        }
        if (el.classList.contains('js-hidden-important')) {
            if (!el.style.display) el.style.setProperty('display', 'none', 'important');
            el.classList.remove('js-hidden-important');
        }
        for (var i = 0; i < UI_NAMES.length; i++) {
            var v = el.getAttribute(UI_NAMES[i]);
            if (v === null) continue;
            v = v.trim();
            var spec = UI_PROPS[UI_NAMES[i]];
            if (el.style.getPropertyValue(spec[0])) continue;
            if (spec[1].test(v) && !/url\s*\(|expression|javascript:/i.test(v)) el.style.setProperty(spec[0], v);
        }
        if (el.hasAttribute('data-ui-url-var')) applyUiUrl(el);
        var image = (el.getAttribute('data-ui-bg-image') || '').trim();
        if (image && LOCAL_PATH.test(image) && !el.style.backgroundImage) {
            el.style.backgroundImage = 'url("' + image + '")';
        }
        var vars = el.getAttribute('data-ui-vars');
        if (vars) {
            vars.split(';').forEach(function (decl) {
                var at = decl.indexOf(':');
                if (at < 0) return;
                var name = decl.slice(0, at).trim();
                var val = decl.slice(at + 1).trim();
                if (/^--[a-z0-9-]+$/i.test(name) && VALUE.test(val) && !/url\s*\(|expression/i.test(val)) {
                    el.style.setProperty(name, val);
                }
            });
        }
    }

    var LOCAL_PATH = /^\/(?![\/\\])[^\s"'()\\]*$/;

    function applyUiUrl(el) {
        var name = el.getAttribute('data-ui-url-var');
        var path = (el.getAttribute('data-ui-url') || '').trim();
        if (/^--[a-z0-9-]+$/i.test(name || '') && LOCAL_PATH.test(path)) {
            el.style.setProperty(name, 'url("' + path + '")');
        }
    }

    function applyUiStyles(root) {
        if (!root || root.nodeType !== 1) return;
        if (root.matches(UI_SELECTOR)) applyUiStyle(root);
        if (root.firstElementChild) {
            var list = root.querySelectorAll(UI_SELECTOR);
            for (var i = 0; i < list.length; i++) applyUiStyle(list[i]);
        }
    }
    window.applyUiStyles = applyUiStyles;

    // Parser-inserted elements are delivered before the next script runs (the
    // parser runs a microtask checkpoint before each script), and so are
    // elements that scripts insert later.
    if (window.MutationObserver) {
        new MutationObserver(function (records) {
            for (var r = 0; r < records.length; r++) {
                var added = records[r].addedNodes;
                for (var n = 0; n < added.length; n++) applyUiStyles(added[n]);
            }
        }).observe(document.documentElement, {childList: true, subtree: true});
    }
    applyUiStyles(document.documentElement);
    document.addEventListener('DOMContentLoaded', function () { applyUiStyles(document.documentElement); });
})();
