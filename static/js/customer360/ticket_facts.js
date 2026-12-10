/* 116.40: load the ticket's Customer 360 card after the page (customer360:ticket_facts).
   The ticket page itself pays no query for it; a failure leaves the link to the full profile. */
(function () {
    'use strict';
    document.querySelectorAll('[data-c360-facts]').forEach(function (box) {
        var url = box.getAttribute('data-url');
        if (!url) { return; }
        fetch(url, {credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}})
            .then(function (r) { if (!r.ok) { throw new Error(String(r.status)); } return r.text(); })
            .then(function (html) { box.innerHTML = html; box.setAttribute('aria-busy', 'false'); })
            .catch(function () {
                var status = box.querySelector('[data-c360-facts-status]');
                if (status) { status.textContent = 'Could not load the Customer 360 summary. Open the full profile instead.'; }
                box.setAttribute('aria-busy', 'false');
            });
    });
})();
