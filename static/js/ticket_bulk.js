/*
 * Ticket list bulk toolbar (113.23): selection count, select all, and only the
 * fields the chosen action needs. The form always goes to a preview page
 * first (psa/bulk_tickets.py); nothing here changes a ticket.
 */
(function () {
    'use strict';
    var form = document.getElementById('bulkForm');
    if (!form) return;
    var count = form.querySelector('[data-bulk-count]');
    var actionSel = form.querySelector('[data-bulk-action]');

    function picks() { return Array.prototype.slice.call(document.querySelectorAll('[data-bulk-pick]')); }
    function selected() { return picks().filter(function (c) { return c.checked; }); }

    function refresh() {
        var n = selected().length;
        if (count) count.textContent = n + ' selected';
        var all = document.querySelector('[data-bulk-all]');
        if (all) {
            var total = picks().length;
            all.checked = n > 0 && n === total;
            all.indeterminate = n > 0 && n < total;
        }
        var action = actionSel ? actionSel.value : '';
        form.querySelectorAll('[data-bulk-for]').forEach(function (el) {
            var on = el.getAttribute('data-bulk-for').split(' ').indexOf(action) !== -1;
            el.hidden = !on;
            el.querySelectorAll('input, select').forEach(function (f) { f.disabled = !on; });
        });
    }

    document.addEventListener('change', function (e) {
        if (e.target.matches('[data-bulk-all]')) {
            picks().forEach(function (c) { c.checked = e.target.checked; });
        }
        if (e.target.matches('[data-bulk-all], [data-bulk-pick], [data-bulk-action]')) refresh();
    });
    form.addEventListener('submit', function (e) {
        if (!selected().length || !actionSel.value) {
            e.preventDefault();
            if (count) count.textContent = !selected().length ? 'Select tickets first' : 'Pick an action';
        }
    });
    refresh();
}());
