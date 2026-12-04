/* 115.5 / 115.6 Resolution Intelligence (static, no inline handlers — CSP).
 * - Opens the Service Intelligence panel when the URL points at one of its
 *   sections (after Generate / Accept / Dismiss redirects back).
 * - Disables a form's button while it submits, so a double click cannot send
 *   a second AI request. */
(function () {
    'use strict';
    if (window.__siResolutionInit) { return; }
    window.__siResolutionInit = true;

    function openPanelForHash() {
        var hash = window.location.hash || '';
        if (hash.indexOf('#si-section-') !== 0) { return; }
        var body = document.getElementById('serviceIntelligenceBody');
        var target = document.getElementById(hash.slice(1));
        if (!body || !target || !body.contains(target)) { return; }
        body.classList.add('show');
        var toggle = document.querySelector('[data-bs-target="#serviceIntelligenceBody"]');
        if (toggle) {
            toggle.classList.remove('collapsed');
            toggle.setAttribute('aria-expanded', 'true');
        }
        target.scrollIntoView({block: 'start'});
    }

    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (!form || !form.hasAttribute || !form.hasAttribute('data-si-resolution-form')) { return; }
        var button = form.querySelector('button[type="submit"]');
        if (button) {
            button.disabled = true;
            button.setAttribute('aria-busy', 'true');
        }
    });

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', openPanelForHash);
    } else {
        openPanelForHash();
    }
})();
