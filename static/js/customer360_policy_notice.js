// 116.11 New-ticket form: reload the picked customer's support policy notice
// (critical instructions, who may request work) when the client changes.
// The fragment is rendered and escaped by the server (customer360 view).
(function () {
    'use strict';
    document.addEventListener('DOMContentLoaded', function () {
        var box = document.getElementById('c360-policy-notice');
        var client = document.querySelector('select[name="client"]');
        if (!box || !client) return;
        var url = box.getAttribute('data-url');
        client.addEventListener('change', function () {
            box.innerHTML = '';
            if (!client.value) return;
            fetch(url + '?client=' + encodeURIComponent(client.value), {credentials: 'same-origin'})
                .then(function (r) { return r.ok ? r.text() : ''; })
                .then(function (html) { box.innerHTML = html; })
                .catch(function () { box.innerHTML = ''; });
        });
    });
})();
