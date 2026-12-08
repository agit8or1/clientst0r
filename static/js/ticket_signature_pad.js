/*
 * Phase 21.7: completion signature pad on the ticket page (psa/_ticket_signature.html).
 * Draws with pointer events (finger, pen, mouse); posts a PNG data URI that the
 * server checks and re-encodes. Location is asked for only when the box is ticked.
 */
(function () {
    'use strict';
    var form = document.querySelector('[data-signature-pad]');
    if (!form) return;
    var pad = form.querySelector('[data-pad]');
    var data = form.querySelector('[data-pad-data]');
    var err = form.querySelector('[data-pad-error]');
    var locBox = form.querySelector('[data-pad-location]');
    var lat = form.querySelector('[data-pad-lat]');
    var lng = form.querySelector('[data-pad-lng]');
    var ctx = pad.getContext('2d');
    var drawing = false, inked = false, last = null;
    if (!('geolocation' in navigator) && locBox) locBox.closest('.form-check').hidden = true;

    function size() {
        var ratio = Math.max(window.devicePixelRatio || 1, 1);
        var w = pad.clientWidth || 300, h = pad.clientHeight || 160;
        if (pad.width === Math.round(w * ratio) && pad.height === Math.round(h * ratio)) return;
        var keep = inked ? pad.toDataURL('image/png') : null;
        pad.width = Math.round(w * ratio); pad.height = Math.round(h * ratio);
        ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        ctx.lineWidth = 2.2; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.strokeStyle = '#111';
        if (keep) { var img = new Image(); img.onload = function () { ctx.drawImage(img, 0, 0, w, h); }; img.src = keep; }
    }
    function pos(ev) { var r = pad.getBoundingClientRect(); return { x: ev.clientX - r.left, y: ev.clientY - r.top }; }
    pad.addEventListener('pointerdown', function (ev) {
        ev.preventDefault(); size();
        drawing = true; last = pos(ev);
        try { pad.setPointerCapture(ev.pointerId); } catch (e) { /* older browsers */ }
        ctx.beginPath(); ctx.arc(last.x, last.y, 1.1, 0, Math.PI * 2); ctx.fillStyle = '#111'; ctx.fill();
        inked = true;
    });
    pad.addEventListener('pointermove', function (ev) {
        if (!drawing) return;
        var p = pos(ev);
        ctx.beginPath(); ctx.moveTo(last.x, last.y); ctx.lineTo(p.x, p.y); ctx.stroke();
        last = p;
    });
    function end() { drawing = false; }
    pad.addEventListener('pointerup', end);
    pad.addEventListener('pointercancel', end);
    window.addEventListener('resize', size);
    form.querySelector('[data-pad-clear]').addEventListener('click', function () {
        ctx.clearRect(0, 0, pad.width, pad.height); inked = false; data.value = '';
    });
    if (locBox) locBox.addEventListener('change', function () {
        if (!locBox.checked) { lat.value = ''; lng.value = ''; return; }
        navigator.geolocation.getCurrentPosition(function (p) {
            lat.value = p.coords.latitude.toFixed(7); lng.value = p.coords.longitude.toFixed(7);
        }, function () {
            locBox.checked = false; lat.value = ''; lng.value = '';
            if (err) err.textContent = 'Location was not available; the signature is saved without it.';
        }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
    });
    form.addEventListener('submit', function (ev) {
        if (!inked) {
            ev.preventDefault();
            if (err) err.textContent = 'Draw the signature in the box first.';
            return;
        }
        data.value = pad.toDataURL('image/png');
        var btn = form.querySelector('button[type="submit"]');
        if (btn) { btn.disabled = true; btn.textContent = 'Saving…'; }
    });
    size();
})();
