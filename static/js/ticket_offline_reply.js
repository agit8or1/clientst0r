/* Ticket replies and internal notes written offline (roadmap 21.1).
 *
 * With no connection, the ticket composer keeps the reply or note in the
 * Field Mode queue (static/js/field_mode.js, IndexedDB) instead of posting,
 * marks it "Queued" under the composer, and the queue posts it to
 * psa/offline_sync.py when the device reconnects (online event, page load,
 * service worker sync). Every normal check runs again on the server then;
 * a refusal (ticket closed, access lost, new activity, a communication rule
 * or supervisor hold) is shown here and on the Field Mode page with the
 * reason, never dropped. Online, the composer posts as usual.
 */
(function () {
  'use strict';
  var form = document.getElementById('composerForm');
  if (!form || !form.getAttribute('data-offline-url')) return;
  var ticket = form.getAttribute('data-offline-ticket') || '';
  var panel = document.querySelector('[data-offline-queue-panel]');
  var status = document.getElementById('draftStatus');

  function filled(id) {
    var el = document.getElementById(id);
    return !!(el && !el.disabled && el.value.trim());
  }

  form.addEventListener('submit', function (ev) {
    if (ev.defaultPrevented || navigator.onLine !== false) return;
    if (!window.FieldQueue) return;
    ev.preventDefault();
    var body = document.getElementById('composerBody');
    var text = body ? body.value.trim() : '';
    if (!text) return;
    if (filled('composerSecure')) {
      if (status) status.textContent = 'A secure message cannot be queued offline. Remove it, or send it when you are back online.';
      return;
    }
    var params = new URLSearchParams(new FormData(form));
    params.delete('csrfmiddlewaretoken');
    var internal = params.get('is_internal') === '1';
    var label = (internal ? 'Internal note' : 'Reply') + ' on ' + ticket;
    window.FieldQueue.submit(form.getAttribute('data-offline-url'), params, label, form, {
      kind: 'comment', ticket: ticket, ticketUrl: window.location.pathname, text: text,
      preview: text.length > 140 ? text.slice(0, 140) + '…' : text, queueOnly: true
    }).then(function (r) {
      if (r.queued) {
        if (body) body.value = '';
        if (status) status.textContent = 'Queued on this device — it is posted when you reconnect.';
      } else if (status) {
        status.textContent = (r.data && r.data.message) || 'This browser cannot keep the reply offline; nothing was lost — the text is still in the box.';
      }
      var btn = document.getElementById('composerSubmit');
      if (btn) btn.disabled = false;
    });
  });

  document.addEventListener('fieldqueue:change', function () {
    if (!panel || !window.FieldQueue) return;
    window.FieldQueue.list().then(function (items) {
      panel.hidden = !items.some(function (it) { return it.ticket === ticket && it.kind !== 'evidence'; });
    });
  });
  if (window.FieldQueue && window.FieldQueue.render) window.FieldQueue.render();
})();
