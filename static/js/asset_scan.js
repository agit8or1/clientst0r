/*
 * Phase 21.3–21.5: scan an asset label (barcode, QR code or NFC tag) on the phone.
 *
 * Camera: the browser's BarcodeDetector when it has one, otherwise the bundled
 * html5-qrcode decoder, otherwise typed entry only. NFC: Web NFC (NDEFReader,
 * Chrome on Android) reads text / URL records and the tag's serial number.
 * Every code goes to the server (data-resolve-url), which answers only with
 * assets of customers the technician may view.
 */
(function () {
    'use strict';
    var root = document.getElementById('asset-scan');
    if (!root) return;
    var resolveUrl = root.getAttribute('data-resolve-url');
    var results = root.querySelector('[data-scan-results]');
    var lastLine = root.querySelector('[data-scan-last]');
    var support = root.querySelector('[data-scan-support]');
    var startBtn = root.querySelector('[data-scan-camera]');
    var stopBtn = root.querySelector('[data-scan-stop]');
    var nfcBtn = root.querySelector('[data-scan-nfc]');
    var nfcNote = root.querySelector('[data-nfc-note]');
    var view = root.querySelector('[data-scan-view]');
    var video = root.querySelector('[data-scan-video]');
    var fallbackEl = root.querySelector('[data-scan-fallback]');
    var manual = root.querySelector('[data-scan-manual]');
    var manualInput = document.getElementById('asset-scan-code');

    var stream = null, detector = null, timer = null, fallback = null;
    var lastCode = '', lastAt = 0;

    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text !== undefined) n.textContent = text;
        return n;
    }
    function say(text) { if (support) support.textContent = text; }

    function render(data) {
        results.textContent = '';
        if (!data.results || !data.results.length) {
            results.appendChild(el('div', 'list-group-item text-muted',
                'No asset you can view matches ' + (data.codes || []).join(', ') + '.'));
            return;
        }
        data.results.forEach(function (r) {
            var item = el('div', 'list-group-item');
            var head = el('div', 'd-flex flex-wrap justify-content-between gap-2');
            var a = el('a', 'fw-semibold', r.name);
            a.href = r.url;
            head.appendChild(a);
            head.appendChild(el('span', 'badge text-bg-light border', 'matched ' + r.matched_on));
            item.appendChild(head);
            var meta = [r.customer, r.asset_type];
            if (r.asset_tag) meta.push('Tag ' + r.asset_tag);
            if (r.serial_number) meta.push('S/N ' + r.serial_number);
            item.appendChild(el('div', 'small text-muted', meta.join(' · ')));
            var actions = el('div', 'd-flex flex-wrap gap-2 mt-2');
            var open = el('a', 'btn btn-sm btn-outline-primary', 'Open asset'); open.href = r.url;
            actions.appendChild(open);
            if (r.workspace_url) {
                var ws = el('a', 'btn btn-sm btn-outline-secondary', 'Device workspace'); ws.href = r.workspace_url;
                actions.appendChild(ws);
            }
            var nt = el('a', 'btn btn-sm btn-outline-secondary', 'New ticket for this asset'); nt.href = r.new_ticket_url;
            actions.appendChild(nt);
            item.appendChild(actions);
            results.appendChild(item);
        });
    }

    function resolve(codes, source) {
        codes = codes.filter(function (c) { return c && c.trim(); });
        if (!codes.length) return;
        var qs = new URLSearchParams();
        codes.forEach(function (c) { qs.append('code', c.trim()); });
        qs.set('source', source);
        if (lastLine) lastLine.textContent = 'Looking up ' + codes.join(', ') + '…';
        fetch(resolveUrl + '?' + qs.toString(), { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (lastLine) lastLine.textContent = 'Last ' + source + ' read: ' + codes.join(', ');
                if (data.ok === false) { results.textContent = ''; results.appendChild(el('div', 'list-group-item text-danger', data.error || 'Lookup failed.')); return; }
                render(data);
            })
            .catch(function () {
                if (lastLine) lastLine.textContent = 'Lookup failed — check the connection and try again.';
            });
    }

    function onCode(code, source) {
        var now = Date.now();
        if (code === lastCode && now - lastAt < 4000) return;   // same label still in view
        lastCode = code; lastAt = now;
        if (navigator.vibrate) { try { navigator.vibrate(60); } catch (e) { /* ignore */ } }
        resolve([code], source);
    }

    // --- camera --------------------------------------------------------------
    function stopCamera() {
        if (timer) { clearInterval(timer); timer = null; }
        if (stream) { stream.getTracks().forEach(function (t) { t.stop(); }); stream = null; }
        if (fallback) { try { fallback.stop().catch(function () {}); } catch (e) { /* not running */ } fallback = null; }
        if (view) view.hidden = true;
        if (stopBtn) stopBtn.hidden = true;
        if (startBtn) startBtn.hidden = false;
    }

    function startNative() {
        return window.BarcodeDetector.getSupportedFormats().then(function (formats) {
            detector = new window.BarcodeDetector({ formats: formats });
            return navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false });
        }).then(function (s) {
            stream = s;
            video.hidden = false; fallbackEl.hidden = true;
            video.srcObject = s;
            return video.play();
        }).then(function () {
            timer = setInterval(function () {
                if (!detector || video.readyState < 2) return;
                detector.detect(video).then(function (codes) {
                    if (codes && codes.length) onCode(codes[0].rawValue, 'camera');
                }).catch(function () { /* frame not ready */ });
            }, 300);
        });
    }

    function startFallback() {
        video.hidden = true; fallbackEl.hidden = false;
        fallback = new window.Html5Qrcode('asset-scan-fallback-reader');
        return fallback.start({ facingMode: 'environment' }, { fps: 10, qrbox: 250 },
            function (text) { onCode(text, 'camera'); }, function () { /* nothing in view */ });
    }

    var hasCamera = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
    var hasNative = hasCamera && 'BarcodeDetector' in window;
    if (!hasCamera) {
        if (startBtn) startBtn.hidden = true;
        say('This browser cannot open the camera here. Type the code, or use a hand-held scanner.');
    }
    if (startBtn) startBtn.addEventListener('click', function () {
        if (view) view.hidden = false;
        startBtn.hidden = true;
        if (stopBtn) stopBtn.hidden = false;
        var go = hasNative ? startNative() : (window.Html5Qrcode ? startFallback() : Promise.reject(new Error('no decoder')));
        go.then(function () { say('Hold the label steady inside the frame.'); })
          .catch(function () {
              stopCamera();
              say('The camera could not be opened (permission refused or no decoder). Type the code instead.');
          });
    });
    if (stopBtn) stopBtn.addEventListener('click', stopCamera);
    window.addEventListener('pagehide', stopCamera);

    // --- NFC -------------------------------------------------------------------
    function ndefText(record) {
        try {
            if (record.recordType === 'text') {
                return new TextDecoder(record.encoding || 'utf-8').decode(record.data);
            }
            if (record.recordType === 'url' || record.recordType === 'absolute-url') {
                return new TextDecoder().decode(record.data);
            }
        } catch (e) { /* unreadable record */ }
        return '';
    }
    if ('NDEFReader' in window) {
        if (nfcBtn) nfcBtn.hidden = false;
        nfcBtn.addEventListener('click', function () {
            var reader = new window.NDEFReader();
            reader.scan().then(function () {
                say('Hold the phone to the NFC tag.');
                reader.onreadingerror = function () { say('The tag could not be read. Try again, or type the code.'); };
                reader.onreading = function (event) {
                    var codes = [];
                    (event.message && event.message.records || []).forEach(function (r) {
                        var t = ndefText(r);
                        if (t) codes.push(t);
                    });
                    if (event.serialNumber) codes.push(event.serialNumber);
                    resolve(codes.slice(0, 5), 'nfc');
                };
            }).catch(function () {
                say('NFC permission was refused or NFC is off. Type the code instead.');
            });
        });
    } else if (nfcNote) {
        nfcNote.hidden = false;
    }

    // --- typed / hand-held scanner ---------------------------------------------------
    if (manual) manual.addEventListener('submit', function (ev) {
        ev.preventDefault();
        var v = (manualInput.value || '').trim();
        if (v) resolve([v], 'typed');
    });
})();
