/*
 * Ticket page time entry draft (113.21). The manual time form
 * (#timeEntryForm[data-time-draft="<user>:<ticket>"]) is kept in this
 * browser while it is being filled in, and survives a reload, a refused
 * submit or leaving the page. It is cleared only once the page comes back
 * saying the time was logged ("Logged Nm."). Storage failures are ignored:
 * the form then simply works as before.
 */
(function () {
    'use strict';
    var form = document.querySelector('form[data-time-draft]');
    if (!form) return;
    var key = 'desk-time-page:' + form.getAttribute('data-time-draft');
    var FIELDS = ['minutes', 'notes', 'classification', 'work_type', 'role_code', 'contract_id'];

    function read() { try { return JSON.parse(window.localStorage.getItem(key) || 'null'); } catch (e) { return null; } }
    function write(v) {
        try { if (v) window.localStorage.setItem(key, JSON.stringify(v)); else window.localStorage.removeItem(key); }
        catch (e) { /* private mode */ }
    }
    function snapshot(pending) {
        var data = {at: Date.now(), pending: !!pending}, any = false;
        FIELDS.forEach(function (n) {
            var f = form.elements[n];
            if (f && f.value && (n === 'minutes' || n === 'notes')) any = true;
            if (f) data[n] = f.value;
        });
        return any ? data : null;
    }

    var saved = read();
    if (saved) {
        var logged = saved.pending && saved.minutes &&
            document.body.textContent.indexOf('Logged ' + saved.minutes + 'm.') !== -1;
        if (logged) {
            write(null);
        } else {
            FIELDS.forEach(function (n) {
                var f = form.elements[n];
                if (f && saved[n] && !f.value) f.value = saved[n];
            });
            if (saved.pending) write(Object.assign(saved, {pending: false}));
            var note = document.createElement('div');
            note.className = 'col-12 small text-muted';
            note.setAttribute('role', 'status');
            note.textContent = 'Your unsaved time entry was restored.';
            form.appendChild(note);
        }
    }
    form.addEventListener('input', function () { write(snapshot(false)); });
    form.addEventListener('change', function () { write(snapshot(false)); });
    form.addEventListener('submit', function (e) {
        // The timer start button posts elsewhere and does not log the minutes.
        var viaTimer = e.submitter && e.submitter.hasAttribute('data-card-timer-start');
        if (!viaTimer) write(snapshot(true));
    });
}());
