/* Phone system screen pop and click-to-call (roadmap 99.4 / 99.5).
 * Polls the user's own active calls while the tab is visible. Shows the state
 * the server reports: a call is "Connected" only when the provider said so.
 * Click-to-call buttons ([data-telephony-call]) post the number; the server
 * rings the user's own extension. No inline script (CSP). */
(function () {
  'use strict';
  var box = document.getElementById('telephony-popup');
  if (!box) { return; }
  var pollUrl = box.getAttribute('data-poll-url');
  var callUrl = box.getAttribute('data-call-url');
  var csrf = box.getAttribute('data-csrf');
  var delay = 5000, timer = null, dismissed = {};

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text !== undefined) { n.textContent = text; }
    return n;
  }

  function render(calls) {
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var shown = calls.filter(function (c) { return !dismissed[c.id + ':' + c.state]; });
    shown.forEach(function (c) {
      var row = el('div', 'tp-call');
      var head = el('div', 'd-flex justify-content-between align-items-start');
      head.appendChild(el('strong', '', (c.direction === 'inbound' ? 'Incoming: ' : 'Call: ') + c.number));
      var close = el('button', 'btn-close btn-sm');
      close.type = 'button'; close.setAttribute('aria-label', 'Dismiss');
      close.addEventListener('click', function () { dismissed[c.id + ':' + c.state] = true; render(calls); });
      head.appendChild(close);
      row.appendChild(head);
      row.appendChild(el('div', 'small', c.match));
      row.appendChild(el('div', 'small text-muted', c.state_label + (c.error ? ' — ' + c.error : '')));
      row.appendChild(el('span', 'badge text-bg-warning', 'Unverified caller'));
      var open = el('a', 'small ms-2', 'Open call');
      open.href = c.url;
      row.appendChild(open);
      box.appendChild(row);
    });
    box.hidden = shown.length === 0;
  }

  function poll() {
    if (document.hidden) { schedule(); return; }
    fetch(pollUrl, {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || !data.enabled) { box.hidden = true; return; }
        if (data.poll_seconds) { delay = Math.max(3, data.poll_seconds) * 1000; }
        render(data.calls || []);
        schedule();
      })
      .catch(function () { schedule(); });
  }

  function schedule() { clearTimeout(timer); timer = setTimeout(poll, delay); }

  function startCall(button) {
    var body = new FormData();
    body.append('number', button.getAttribute('data-telephony-call'));
    button.disabled = true;
    fetch(callUrl, {method: 'POST', credentials: 'same-origin', body: body, headers: {'X-CSRFToken': csrf}})
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (data) {
        if (data.call) { render([data.call]); } else { render([{id: 0, state: 'failed', direction: 'outbound',
          number: button.getAttribute('data-telephony-call'), match: '', state_label: 'Not placed',
          error: data.message || 'The request failed.', url: '#'}]); }
        poll();
      })
      .catch(function () { /* network error: nothing is shown as connected */ })
      .then(function () { button.disabled = false; });
  }

  document.addEventListener('click', function (ev) {
    var button = ev.target.closest('[data-telephony-call]');
    if (button) { ev.preventDefault(); startCall(button); }
  });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { poll(); } });
  poll();
}());
