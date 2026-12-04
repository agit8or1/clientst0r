/* Communication rules in the ticket reply composer (roadmap 115.1).
 *
 * "Check reply" posts the text to the JSON endpoint and lists the findings
 * inline. The server runs the same rules again when the reply is posted, so
 * this is a convenience: nothing here can let a reply past a rule.
 * No inline handlers (CSP); all text is inserted with textContent.
 */
(function () {
    'use strict';

    function csrfToken(form) {
        var el = form.querySelector('input[name="csrfmiddlewaretoken"]');
        return el ? el.value : '';
    }

    var SUMMARY = {
        clean: 'No concerns found by the reply rules.',
        sent: 'Possible concerns to consider before sending:',
        needs_ack: 'Possible concerns: tick the box below to confirm you reviewed them.',
        blocked: 'This reply needs a change before it can be sent.',
        held: 'This reply will be held for supervisor approval when you post it.'
    };

    function render(box, data) {
        var findings = box.querySelector('[data-si-findings]');
        var summary = box.querySelector('[data-si-summary]');
        var list = box.querySelector('[data-si-list]');
        var ack = box.querySelector('[data-si-ack]');
        var exc = box.querySelector('[data-si-exception]');
        while (list.firstChild) { list.removeChild(list.firstChild); }
        summary.textContent = SUMMARY[data.decision] || '';
        (data.findings || []).forEach(function (f) {
            var li = document.createElement('li');
            li.className = 'mb-1';
            var badge = document.createElement('span');
            badge.className = 'badge me-1 ' + (f.badge || 'bg-secondary');
            badge.textContent = f.level_label || f.level;
            li.appendChild(badge);
            li.appendChild(document.createTextNode(f.message + (f.guidance ? ' — ' + f.guidance : '')));
            if (f.source) {
                var src = document.createElement('span');
                src.className = 'text-muted';
                src.textContent = ' (' + f.source + ')';
                li.appendChild(src);
            }
            list.appendChild(li);
        });
        findings.hidden = false;
        if (ack) { ack.hidden = data.decision !== 'needs_ack'; }
        if (exc) { exc.hidden = ['blocked', 'held', 'needs_ack'].indexOf(data.decision) === -1; }
    }

    function init() {
        var box = document.querySelector('[data-si-comm]');
        if (!box) { return; }
        var form = box.closest('form');
        var button = box.querySelector('[data-si-check]');
        var internal = document.getElementById('composerIsInternal');
        var body = document.getElementById('composerBody');

        function syncMode() {
            var isInternal = internal && internal.value === '1';
            // Internal notes are never checked.
            box.hidden = isInternal;
        }
        syncMode();
        if (internal) {
            // The composer flips the hidden input; watch the radios too.
            document.querySelectorAll('input[name="composer_mode"]').forEach(function (r) {
                r.addEventListener('change', function () { window.setTimeout(syncMode, 0); });
            });
        }

        button.addEventListener('click', function () {
            if (!body) { return; }
            button.disabled = true;
            var data = new URLSearchParams();
            data.append('body', body.value);
            fetch(box.getAttribute('data-check-url'), {
                method: 'POST',
                credentials: 'same-origin',
                headers: {'X-CSRFToken': csrfToken(form), 'Content-Type': 'application/x-www-form-urlencoded'},
                body: data.toString()
            }).then(function (r) {
                if (!r.ok) { throw new Error('HTTP ' + r.status); }
                return r.json();
            }).then(function (json) {
                render(box, json);
            }).catch(function () {
                render(box, {decision: '', findings: [{level_label: 'Info', badge: 'bg-secondary',
                    message: 'The reply could not be checked right now. The rules still run when you post.'}]});
            }).then(function () { button.disabled = false; });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
}());
