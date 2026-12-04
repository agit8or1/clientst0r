// Service Intelligence ticket panel (115.15): the sections load the first
// time the panel is opened, so the ticket page itself stays fast.
(function () {
  'use strict';
  function load(body) {
    if (body.dataset.loaded) { return; }
    body.dataset.loaded = '1';
    fetch(body.dataset.url, {credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}})
      .then(function (r) {
        if (!r.ok) { throw new Error('HTTP ' + r.status); }
        return r.text();
      })
      .then(function (html) {
        body.innerHTML = html;
        var hash = window.location.hash || '';
        if (hash.indexOf('#si-section-') === 0) {
          var target = document.getElementById(hash.slice(1));
          if (target) { target.scrollIntoView({block: 'start'}); }
        }
      })
      .catch(function () {
        delete body.dataset.loaded;
        var status = body.querySelector('[data-si-panel-status]');
        if (status) { status.textContent = 'Could not load this panel. Close and open it again to retry.'; }
      });
  }
  document.addEventListener('DOMContentLoaded', function () {
    var body = document.querySelector('[data-si-panel-body]');
    if (!body) { return; }
    var collapse = document.getElementById('serviceIntelligenceBody');
    if (!collapse) { return; }
    collapse.addEventListener('show.bs.collapse', function () { load(body); });
    // A link back to one of the sections (after Generate / Accept / Dismiss) opens the panel.
    if ((window.location.hash || '').indexOf('#si-section-') === 0 && !collapse.classList.contains('show')) {
      collapse.classList.add('show');
      var toggle = document.querySelector('[data-bs-target="#serviceIntelligenceBody"]');
      if (toggle) { toggle.classList.remove('collapsed'); toggle.setAttribute('aria-expanded', 'true'); }
    }
    if (collapse.classList.contains('show')) { load(body); }
  });
})();
