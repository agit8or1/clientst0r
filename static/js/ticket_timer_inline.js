/* 113.9 inline ticket timer. The server is the source of truth: every
   start/stop response and every focus refresh replaces local state. */
(function () {
  'use strict';
  var root = document.querySelector('[data-ticket-timer]');
  if (!root || !window.fetch) return;  // Keep the server-rendered POST without fetch.
  var form = root.querySelector('[data-timer-form]');
  var btn = root.querySelector('[data-timer-button]');
  var icon = root.querySelector('[data-timer-icon]');
  var label = root.querySelector('[data-timer-label]');
  var clock = root.querySelector('[data-timer-elapsed]');
  var status = root.querySelector('[data-timer-status]');
  var live = root.querySelector('[data-timer-live]');
  var base = 0;       // elapsed seconds at syncedAt
  var syncedAt = Date.now();
  var running = root.getAttribute('data-running') === '1';
  var tick = null;
  var busy = false;

  // Bind every operation to the ticket in the initial Django form action.
  // The form remains the non-JS fallback. Never read a second URL from the DOM.
  var action = form.getAttribute('action') || '';
  if (!/\/psa\/t\/[^/]+\/timer\/(?:start|stop)\/$/.test(action) || action.charAt(0) !== '/' ||
      action.charAt(1) === '/' || new URL(window.location.origin + action).pathname !== action) {
    form.addEventListener('submit', function (e) { e.preventDefault(); });
    btn.disabled = true;
    status.textContent = 'Timer unavailable. Reload the ticket.';
    return;
  }
  var timer = window.location.origin + action.replace(/(?:start|stop)\/$/, '');

  function csrf() {
    var i = form.querySelector('input[name=csrfmiddlewaretoken]');
    return i ? i.value : '';
  }
  function fmt(s) {
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return h + ':' + (m < 10 ? '0' : '') + m + ':' + (x < 10 ? '0' : '') + x;
  }
  function paint() {
    var s = running ? base + Math.floor((Date.now() - syncedAt) / 1000) : 0;
    clock.textContent = fmt(Math.max(0, s));
  }
  function render(data, announce) {
    running = !!data.running;
    base = data.elapsed_seconds || 0;
    syncedAt = Date.now();
    root.setAttribute('data-running', running ? '1' : '0');
    btn.setAttribute('aria-pressed', running ? 'true' : 'false');
    btn.className = 'btn btn-sm ' + (running ? 'btn-success' : 'btn-outline-primary');
    icon.className = 'fas me-1 ' + (running ? 'fa-stop' : 'fa-play');
    label.textContent = running ? 'Stop & log' : 'Start timer';
    status.textContent = running ? 'Timer running' : 'No timer running';
    if (announce && data.message) live.textContent = data.message;
    paint();
    if (tick) { clearInterval(tick); tick = null; }
    if (running) tick = setInterval(paint, 1000);
    // The Time & Charges card's own Start / Stop controls follow the same state.
    var cs = document.querySelector('[data-card-timer-stop]');
    var cb = document.querySelector('[data-card-timer-start]');
    if (cs) { cs.hidden = !running; if (running) cs.style.removeProperty('display'); else cs.style.setProperty('display', 'none', 'important'); }  // d-flex !important beats [hidden]
    if (cb) cb.hidden = running;
  }
  function request(url, opts) {
    opts = opts || {};
    opts.credentials = 'same-origin';
    opts.mode = 'same-origin';
    opts.headers = Object.assign({ 'Accept': 'application/json', 'X-Requested-With': 'fetch' }, opts.headers || {});
    return fetch(url, opts).then(function (r) {
      if (!r.ok) throw new Error(r.status === 403 ? 'You are not allowed to time this ticket.' : 'The timer could not be changed (' + r.status + ').');
      return r.json();
    });
  }
  function refresh() {
    if (busy) return;
    request(timer + 'state/').then(function (d) { render(d, false); }).catch(function () {});
  }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (busy) return;
    var destination = timer + (running ? 'stop/' : 'start/');
    busy = true; btn.disabled = true;
    var body = new URLSearchParams(new FormData(form));
    // Field Mode (static/js/field_mode.js, on the ticket page): attach the
    // opted-in location (21.6) and keep the action on the device when
    // offline, synced on reconnect (21.1).
    if (window.FieldQueue && window.FieldGeo) {
      var wasRunning = running;
      body.delete('csrfmiddlewaretoken');
      window.FieldGeo.capture().then(function (fix) {
        window.FieldGeo.addTo(body, fix);
        return window.FieldQueue.submit(destination, body, wasRunning ? 'Timer stop' : 'Timer start', form);
      }).then(function (r) {
        var d = r.data || {};
        if (r.queued) {
          d = { running: !wasRunning, elapsed_seconds: 0, message: d.message };
        } else if (!r.ok) {
          throw new Error(r.status === 403 ? 'You are not allowed to time this ticket.' : (d.message || 'The timer could not be changed (' + r.status + ').'));
        }
        render(d, true);
        if (r.queued) status.textContent = d.message;
      }).catch(function (err) { live.textContent = err.message; status.textContent = err.message; })
        .then(function () { busy = false; btn.disabled = false; });
      return;
    }
    request(destination, { method: 'POST', body: body, headers: { 'X-CSRFToken': csrf(), 'Content-Type': 'application/x-www-form-urlencoded' } })
      .then(function (d) { render(d, true); })
      .catch(function (err) { live.textContent = err.message; status.textContent = err.message; })
      .then(function () { busy = false; btn.disabled = false; });
  });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) refresh(); });
  window.addEventListener('focus', refresh);
  refresh();   // also corrects the elapsed time for clock skew
})();
