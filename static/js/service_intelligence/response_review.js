/* Response review in the reply editor (roadmap 115.2).
 *
 * "Analyze response" posts the draft to the review endpoint and lists the
 * possible concerns; a concern with a replacement can be applied ("Apply")
 * or dismissed ("Ignore") one by one. With the OPTIONAL AI rewrite switch
 * on, rewrite buttons offer a full rewrite that the technician uses or
 * rejects. Nothing here sends a reply; the reply rules still run on post.
 * No inline handlers (CSP); every text is inserted with textContent.
 */
(function () {
    'use strict';

    function csrf(form) {
        var el = form ? form.querySelector('input[name="csrfmiddlewaretoken"]') : null;
        return el ? el.value : '';
    }

    function post(url, form, fields) {
        var data = new URLSearchParams();
        Object.keys(fields).forEach(function (k) { data.append(k, fields[k]); });
        return fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: {'X-CSRFToken': csrf(form), 'Content-Type': 'application/x-www-form-urlencoded',
                      'Accept': 'application/json'},
            body: data.toString()
        }).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (j) { j._status = r.status; return j; });
        });
    }

    function init() {
        var button = document.querySelector('[data-si-review]');
        if (!button) { return; }
        var form = button.closest('form');
        var body = document.getElementById('composerBody');
        var out = document.querySelector('[data-si-review-out]');
        var list = out.querySelector('[data-si-review-list]');
        var scoreEl = out.querySelector('[data-si-review-score]');
        var sourceEl = out.querySelector('[data-si-review-source]');
        var note = out.querySelector('[data-si-review-note]');
        var actions = out.querySelector('[data-si-rewrite-actions]');
        var rbox = out.querySelector('[data-si-rewrite-box]');
        var rtext = out.querySelector('[data-si-rewrite-text]');
        var rlabel = out.querySelector('[data-si-rewrite-label]');
        var reviewId = null;
        var pendingRewrite = null;
        var tally = {accepted: 0, rejected: 0};

        function feedback() {
            if (!reviewId || (!tally.accepted && !tally.rejected)) { return; }
            post(button.getAttribute('data-feedback-url'), form,
                 {review_id: reviewId, accepted: tally.accepted, rejected: tally.rejected});
            tally = {accepted: 0, rejected: 0};
        }

        function showNote(text) {
            note.textContent = text || '';
            note.hidden = !text;
        }

        function concernItem(c) {
            var li = document.createElement('li');
            li.className = 'mb-2';
            var badge = document.createElement('span');
            badge.className = 'badge bg-secondary me-1';
            badge.textContent = c.category_label + (c.source === 'AI' ? ' (AI)' : '');
            li.appendChild(badge);
            if (c.quote) {
                var q = document.createElement('mark');
                q.textContent = c.quote;
                li.appendChild(q);
                li.appendChild(document.createTextNode(' '));
            }
            li.appendChild(document.createTextNode(c.reason));
            if (c.suggestion) {
                var s = document.createElement('span');
                s.className = 'text-muted';
                s.textContent = ' Suggestion: ' + c.suggestion;
                li.appendChild(s);
            }
            if (c.replacement && c.quote) {
                var wrap = document.createElement('span');
                wrap.className = 'ms-1';
                var apply = document.createElement('button');
                apply.type = 'button';
                apply.className = 'btn btn-link btn-sm p-0 me-2';
                apply.textContent = 'Apply';
                var ignore = document.createElement('button');
                ignore.type = 'button';
                ignore.className = 'btn btn-link btn-sm p-0';
                ignore.textContent = 'Ignore';
                apply.addEventListener('click', function () {
                    var i = body.value.indexOf(c.quote);
                    if (i >= 0) {
                        body.value = body.value.slice(0, i) + c.replacement + body.value.slice(i + c.quote.length);
                        body.dispatchEvent(new Event('input', {bubbles: true}));
                    }
                    tally.accepted += 1;
                    wrap.textContent = i >= 0 ? 'Applied.' : 'The wording changed; not applied.';
                });
                ignore.addEventListener('click', function () {
                    tally.rejected += 1;
                    wrap.textContent = 'Ignored.';
                });
                wrap.appendChild(apply);
                wrap.appendChild(ignore);
                li.appendChild(wrap);
            }
            return li;
        }

        function render(data) {
            feedback();
            reviewId = data.review_id;
            while (list.firstChild) { list.removeChild(list.firstChild); }
            scoreEl.textContent = (data.score === null || data.score === undefined) ? '' : 'Score ' + data.score + ' / 100';
            sourceEl.textContent = data.score_source === 'AI' ? '(AI score)' : '(built-in checks)';
            if (!data.concerns || !data.concerns.length) {
                var li = document.createElement('li');
                li.textContent = 'No possible concerns found.';
                list.appendChild(li);
            }
            (data.concerns || []).forEach(function (c) { list.appendChild(concernItem(c)); });
            while (actions.firstChild) { actions.removeChild(actions.firstChild); }
            (data.rewrite_actions || []).forEach(function (a) {
                var b = document.createElement('button');
                b.type = 'button';
                b.className = 'btn btn-sm btn-outline-primary';
                b.textContent = a.label;
                b.addEventListener('click', function () { requestRewrite(a.key, b); });
                actions.appendChild(b);
            });
            actions.hidden = !(data.rewrite_actions && data.rewrite_actions.length);
            rbox.hidden = true;
            var ai = data.ai || {};
            showNote(ai.error ? 'AI review not available: ' + ai.error
                     : (ai.dropped ? ai.dropped + ' AI finding(s) dropped because they did not match your text.' : ''));
            out.hidden = false;
        }

        function requestRewrite(key, b) {
            b.disabled = true;
            post(button.getAttribute('data-rewrite-url'), form, {body: body.value, action: key}).then(function (j) {
                if (!j.ok) { showNote(j.message || 'The rewrite is not available right now.'); return; }
                pendingRewrite = j.text;
                rlabel.textContent = j.label;
                rtext.textContent = j.text;
                rbox.hidden = false;
                showNote('');
            }).catch(function () { showNote('The rewrite is not available right now.'); })
              .then(function () { b.disabled = false; });
        }

        out.querySelector('[data-si-rewrite-accept]').addEventListener('click', function () {
            if (pendingRewrite !== null) {
                body.value = pendingRewrite;
                body.dispatchEvent(new Event('input', {bubbles: true}));
                tally.accepted += 1;
            }
            pendingRewrite = null;
            rbox.hidden = true;
            showNote('Rewrite applied. Review it before posting; the reply rules run again when you post.');
        });
        out.querySelector('[data-si-rewrite-reject]').addEventListener('click', function () {
            if (pendingRewrite !== null) { tally.rejected += 1; }
            pendingRewrite = null;
            rbox.hidden = true;
        });

        button.addEventListener('click', function () {
            if (!body) { return; }
            button.disabled = true;
            post(button.getAttribute('data-review-url'), form, {body: body.value}).then(function (j) {
                if (j._status !== 200) { throw new Error('HTTP ' + j._status); }
                render(j);
            }).catch(function () {
                out.hidden = false;
                showNote('The reply could not be analyzed right now.');
            }).then(function () { button.disabled = false; });
        });
        if (form) { form.addEventListener('submit', feedback); }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
}());
