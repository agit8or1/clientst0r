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
  // 115.19: "Applies to this ticket" loads right after the page.
  function loadApplies() {
    var wrap = document.querySelector('[data-si-policies]');
    if (!wrap) { return; }
    var target = wrap.querySelector('[data-si-policies-target]');
    // Phones: start closed so the conversation and reply box stay near the top.
    if (window.matchMedia && window.matchMedia('(max-width: 767.98px)').matches) { wrap.open = false; }
    fetch(wrap.dataset.url, {credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}})
      .then(function (r) {
        if (!r.ok) { throw new Error('HTTP ' + r.status); }
        return r.text();
      })
      .then(function (html) { target.innerHTML = html; })
      .catch(function () { target.textContent = 'Could not load what applies to this ticket. Reload the page to retry.'; });
  }
  function openSection(link) {
    var collapse = document.getElementById('serviceIntelligenceBody');
    var body = document.querySelector('[data-si-panel-body]');
    if (!collapse || !body) { return; }
    var hash = link.getAttribute('href');
    if (window.bootstrap && window.bootstrap.Collapse) {
      window.bootstrap.Collapse.getOrCreateInstance(collapse, {toggle: false}).show();
    } else {
      collapse.classList.add('show');
    }
    load(body);
    if (history.replaceState) { history.replaceState(null, '', hash); }
    var tries = 0;
    (function wait() {
      var el = document.getElementById(hash.slice(1));
      if (el) { el.scrollIntoView({block: 'start'}); return; }
      if (++tries < 40) { setTimeout(wait, 100); }
    })();
  }
  document.addEventListener('click', function (e) {
    var link = e.target.closest ? e.target.closest('[data-si-open-section]') : null;
    if (link) { e.preventDefault(); openSection(link); return; }
    var quick = e.target.closest ? e.target.closest('[data-si-quick="analyze"]') : null;
    if (quick) {
      var box = document.getElementById('composerBody');
      if (box) { e.preventDefault(); box.scrollIntoView({block: 'center'}); box.focus(); }
    }
  });
  document.addEventListener('DOMContentLoaded', function () {
    loadApplies();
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
