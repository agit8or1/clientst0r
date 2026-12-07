/* Client workspace tab strip: keep the tabs on one row and move the ones that
   do not fit into a "More" dropdown (the active tab always stays visible).
   Without this script the row scrolls sideways inside itself. */
(function () {
    'use strict';

    function setup(list) {
        var more = list.querySelector('[data-cw-more]');
        var menu = list.querySelector('[data-cw-more-menu]');
        if (!more || !menu) return;
        var items = Array.prototype.slice.call(list.querySelectorAll('.cw-tabs__item:not([data-cw-more])'));
        list.classList.add('is-measured');

        function fits() {
            return list.scrollWidth <= list.clientWidth + 1;
        }

        // Rows the server put in the menu (tabs this user moved under More,
        // "Choose tabs") stay; only the overflow rows are rebuilt.
        var fixed = menu.querySelector('[data-cw-static]');
        var keepMore = !!fixed;

        function layout() {
            items.forEach(function (li) { li.hidden = false; });
            more.hidden = !keepMore;
            Array.prototype.slice.call(menu.querySelectorAll('[data-cw-overflow]')).forEach(function (row) {
                row.remove();
            });
            if (fits()) return;
            more.hidden = false;
            var hidden = [];
            for (var i = items.length - 1; i >= 0 && !fits(); i--) {
                if (items[i].hasAttribute('data-active')) continue;
                items[i].hidden = true;
                hidden.unshift(items[i]);
            }
            hidden.forEach(function (li) {
                var src = li.querySelector('a');
                var row = document.createElement('li');
                var a = document.createElement('a');
                a.className = 'dropdown-item';
                a.href = src.getAttribute('href');
                var icon = src.querySelector('i');
                if (icon) a.appendChild(icon.cloneNode(true));
                a.appendChild(document.createTextNode(' ' + (src.querySelector('span') || src).textContent.trim()));
                row.setAttribute('data-cw-overflow', '');
                row.appendChild(a);
                menu.insertBefore(row, fixed);
            });
        }

        var timer = null;
        window.addEventListener('resize', function () {
            clearTimeout(timer);
            timer = setTimeout(layout, 80);
        });
        layout();
        // Icon and web fonts change the tab widths once they arrive.
        window.addEventListener('load', layout);
        if (document.fonts && document.fonts.ready) document.fonts.ready.then(layout);
    }

    /* 116.27: every card in the workspace pane with a heading can be folded
       away; which ones are folded is remembered per tab in this browser
       (the same for every customer). Without this script all stay open. */
    var STORE = 'cw-collapsed:';

    function readFolded(tab) {
        try {
            var raw = window.localStorage.getItem(STORE + tab);
            var list = raw ? JSON.parse(raw) : [];
            return Array.isArray(list) ? list : [];
        } catch (e) { return []; }
    }

    function writeFolded(tab, list) {
        try { window.localStorage.setItem(STORE + tab, JSON.stringify(list)); } catch (e) { /* private mode */ }
    }

    var INTERACTIVE = 'a, button, details, summary, input, select, textarea, form, [tabindex]';

    function titleOf(heading) {
        var text = '';
        for (var n = heading.firstChild; n; n = n.nextSibling) {
            if (n.nodeType === 3) text += n.textContent;
            else if (n.nodeType === 1 && !n.matches(INTERACTIVE) && !n.querySelector(INTERACTIVE)) text += n.textContent;
            else break;
        }
        return text.replace(/\s+/g, ' ').trim() || 'this section';
    }

    function keyFor(card, heading) {
        if (card.id) return card.id;
        return (heading.textContent || '').replace(/\s+/g, ' ').trim().toLowerCase().slice(0, 60);
    }

    function setupFolding(pane) {
        var tab = (pane.id || '').replace(/^cw-pane-/, '') || 'overview';
        var folded = readFolded(tab);
        var seen = 0;
        pane.querySelectorAll('section.card').forEach(function (card) {
            var head = card.firstElementChild;
            if (!head || !head.classList.contains('card-header')) return;
            var heading = head.querySelector('h2, h3');
            if (!heading || heading.querySelector('[data-cw-fold]')) return;
            var key = keyFor(card, heading);
            if (!key) return;
            seen += 1;
            if (!card.id) card.id = 'cw-fold-' + tab + '-' + seen;
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'cw-fold';
            btn.setAttribute('data-cw-fold', key);
            btn.setAttribute('aria-controls', card.id);
            var chevron = document.createElement('i');
            chevron.className = 'fas fa-chevron-down cw-fold__icon';
            chevron.setAttribute('aria-hidden', 'true');
            if (heading.querySelector(INTERACTIVE)) {
                // Controls in the heading (verification badge, links) cannot
                // go inside a button: add a separate chevron button instead.
                btn.classList.add('cw-fold--icon');
                btn.setAttribute('aria-label', 'Show or hide ' + titleOf(heading));
                btn.appendChild(chevron);
                heading.insertBefore(btn, heading.firstChild);
            } else {
                while (heading.firstChild) btn.appendChild(heading.firstChild);
                btn.appendChild(chevron);
                heading.appendChild(btn);
            }

            function apply(isFolded) {
                card.classList.toggle('is-folded', isFolded);
                btn.setAttribute('aria-expanded', isFolded ? 'false' : 'true');
            }
            apply(folded.indexOf(key) !== -1);
            btn.addEventListener('click', function () {
                var now = !card.classList.contains('is-folded');
                apply(now);
                var list = readFolded(tab).filter(function (k) { return k !== key; });
                if (now) list.push(key);
                writeFolded(tab, list);
            });
        });
    }

    function init() {
        document.querySelectorAll('[data-cw-tabs]').forEach(setup);
        document.querySelectorAll('.cw-pane').forEach(setupFolding);
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
