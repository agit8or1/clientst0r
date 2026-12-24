/* Photos and files captured offline on a ticket (roadmap 21.1, field evidence).
 *
 * Forms with data-offline-evidence-url (the ticket page's photo and file
 * forms, the offline field copy's photo form) keep what the technician picked
 * in the Field Mode queue (static/js/field_mode.js, IndexedDB) instead of
 * posting it, when offline access is on for this browser: each file becomes
 * one queued item with a random client_id (the idempotency key), the time it
 * was captured, the optional note and the internal flag, shown as "Queued"
 * under the form until it is sent. The queue sends it to
 * psa/offline_sync.py ticket_offline_attach as soon as the device is online,
 * retries with backoff, and keeps anything the server refuses with the
 * reason until the technician discards it. The server checks everything
 * again (access, size, type, binding); the checks here only spare the
 * technician a refusal later: the same size limit and type allow-list the
 * server sends in data-max-bytes / data-allowed-ext.
 *
 * Only the picked file and its note are stored, under the signed-in user's
 * key; offline_guard.js deletes them on sign-out, on an account switch and
 * after the retention period. With offline access off the form posts as a
 * normal upload.
 *
 * Also a CommonJS module (the rules only) for psa/tests_js/offline_evidence.test.js.
 */
(function (root) {
  'use strict';

  var MAX_QUEUED_ITEMS = 20;
  var MAX_QUEUED_BYTES = 200 * 1024 * 1024;
  var WINDOW_MS = 72 * 3600 * 1000;      // the server keeps captured_at within 72 h (psa.field_mode.occurred_at)
  var SKEW_MS = 2 * 60 * 1000;

  function extensionOf(name) {
    var base = String(name || '').replace(/\\/g, '/').split('/').pop().toLowerCase();
    var parts = base.split('.');
    return parts.length > 1 ? parts[parts.length - 1].trim() : '';
  }

  /* '' when `file` ({name, size}) fits the server's rules, else the reason. */
  function checkFile(file, limits) {
    if (!file) return 'No file selected.';
    var ext = extensionOf(file.name);
    var allowed = (limits && limits.allowed) || [];
    if (!ext) return 'Files without an extension are not allowed.';
    if (allowed.length && allowed.indexOf(ext) === -1) return 'File type ".' + ext + '" not allowed.';
    if (!(file.size > 0)) return 'The file is empty.';
    var max = (limits && limits.maxBytes) || 0;
    if (max && file.size > max) return 'File too large (max ' + Math.floor(max / (1024 * 1024)) + ' MB).';
    return '';
  }

  /* '' when the device queue has room for `file`, else the reason. */
  function queueRoom(items, file) {
    var mine = (items || []).filter(function (it) { return it && it.kind === 'evidence'; });
    if (mine.length >= MAX_QUEUED_ITEMS) {
      return MAX_QUEUED_ITEMS + ' files are already waiting on this device. Send or discard some first.';
    }
    var bytes = mine.reduce(function (n, it) { return n + (it.size || 0); }, 0);
    if (bytes + ((file && file.size) || 0) > MAX_QUEUED_BYTES) {
      return 'Not enough room for this file in the offline queue. Send or discard some first.';
    }
    return '';
  }

  /* When it was captured: the file's own time when plausible, else `now`. */
  function capturedAt(file, now) {
    var t = file && typeof file.lastModified === 'number' ? file.lastModified : NaN;
    var at = (t <= now + SKEW_MS && t >= now - WINDOW_MS) ? Math.min(t, now) : now;
    return new Date(at).toISOString();
  }

  function cleanNote(note) {
    return String(note || '').replace(/\u0000/g, '').trim().slice(0, 500);
  }

  function preview(name, size, note) {
    var kb = Math.max(1, Math.round((size || 0) / 1024));
    var text = String(name || 'file').slice(0, 80) + ' (' + (kb >= 1024 ? (kb / 1024).toFixed(1) + ' MB' : kb + ' KB') + ')';
    return note ? text + ' — ' + note.slice(0, 120) : text;
  }

  var Rules = { checkFile: checkFile, queueRoom: queueRoom, capturedAt: capturedAt, cleanNote: cleanNote,
                preview: preview, extensionOf: extensionOf, MAX_QUEUED_ITEMS: MAX_QUEUED_ITEMS,
                MAX_QUEUED_BYTES: MAX_QUEUED_BYTES };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = Rules;
    return;
  }
  root.OfflineEvidenceRules = Rules;

  /* ---------------- page wiring ---------------- */
  function limitsOf(form) {
    return { maxBytes: parseInt(form.getAttribute('data-max-bytes'), 10) || 0,
             allowed: (form.getAttribute('data-allowed-ext') || '').split(',').filter(Boolean) };
  }
  function statusOf(form) { return form.querySelector('[data-offline-evidence-status]'); }
  function say(form, text) { var el = statusOf(form); if (el) el.textContent = text; }

  function queueOne(form, file, note, internal, items) {
    var problem = checkFile(file, limitsOf(form)) || queueRoom(items, file);
    if (problem) return Promise.resolve({ ok: false, message: (file && file.name ? file.name + ': ' : '') + problem });
    var ticket = form.getAttribute('data-offline-ticket') || '';
    var params = new URLSearchParams();
    params.set('occurred_at', capturedAt(file, Date.now()));
    if (note) params.set('note', note);
    if (internal) params.set('is_internal', '1');
    return root.FieldQueue.submit(form.getAttribute('data-offline-evidence-url'), params,
      'Photo or file on ' + ticket, form, {
        kind: 'evidence', ticket: ticket, ticketUrl: root.location.pathname, blob: file,
        filename: String(file.name || 'photo.jpg').slice(0, 255), size: file.size,
        preview: preview(file.name, file.size, note), queueOnly: true
      }).then(function (r) {
        items.push({ kind: 'evidence', size: file.size });
        return { ok: !!r.queued, message: (r.data && r.data.message) || '' };
      });
  }

  function onSubmit(ev) {
    var form = ev.target;
    if (!form.matches || !form.matches('form[data-offline-evidence-url]') || ev.defaultPrevented) return;
    var FQ = root.FieldQueue;
    if (!FQ || !FQ.enabled || !FQ.enabled()) {
      if (navigator.onLine === false) {
        ev.preventDefault();
        say(form, 'You are offline and offline saving is not turned on for this browser, so nothing was kept.');
      }
      return;  // online: a normal upload
    }
    ev.preventDefault();
    var input = form.querySelector('input[type=file][name=file]');
    var files = input && input.files ? Array.prototype.slice.call(input.files) : [];
    if (!files.length) { say(form, 'No file selected.'); return; }
    var noteEl = form.querySelector('[name=note]');
    var internalEl = form.querySelector('[name=is_internal]');
    var note = cleanNote(noteEl ? noteEl.value : '');
    var internal = !!(internalEl && internalEl.checked);
    var button = form.querySelector('[type=submit]');
    if (button) button.disabled = true;
    FQ.list().then(function (items) {
      var results = [];
      var chain = Promise.resolve();
      files.forEach(function (file) {
        chain = chain.then(function () { return queueOne(form, file, note, internal, items); })
          .then(function (r) { results.push(r); });
      });
      return chain.then(function () { return results; });
    }).then(function (results) {
      var kept = results.filter(function (r) { return r.ok; }).length;
      var refused = results.filter(function (r) { return !r.ok; }).map(function (r) { return r.message; });
      var parts = [];
      if (kept) parts.push(kept + ' file' + (kept === 1 ? '' : 's') + ' queued on this device; ' +
                           (navigator.onLine === false ? 'sent when you reconnect.' : 'sending now.'));
      if (refused.length) parts.push(refused.join(' '));
      say(form, parts.join(' '));
      if (kept) {
        if (input) input.value = '';
        if (noteEl) noteEl.value = '';
        if (navigator.onLine !== false) FQ.flush();
      }
    }).catch(function () {
      say(form, 'This browser could not keep the file; nothing was sent. Try again.');
    }).then(function () { if (button) button.disabled = false; });
  }

  document.addEventListener('submit', onSubmit);
  document.addEventListener('fieldqueue:change', function () {
    if (!root.FieldQueue) return;
    root.FieldQueue.list().then(function (items) {
      document.querySelectorAll('[data-offline-evidence-panel]').forEach(function (panel) {
        var list = panel.querySelector('[data-field-queue-list]');
        var ticket = list ? list.getAttribute('data-field-queue-list') : '';
        panel.hidden = !items.some(function (it) { return it.kind === 'evidence' && it.ticket === ticket; });
      });
    });
  });
  if (root.FieldQueue && root.FieldQueue.render) root.FieldQueue.render();
}(typeof window !== 'undefined' ? window : this));
