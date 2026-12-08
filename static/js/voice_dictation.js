/*
 * Phase 21.10: dictate a reply or a new ticket with the browser's speech
 * recognition (Web Speech API). A button [data-dictate="<textarea id>"] appends
 * what is said to that field; [data-dictate-meta="<textarea id>"] (a hidden input)
 * carries {dictated, confidence, language, duration_s, segments} so the server
 * can record the entry as dictated. Browsers without speech recognition keep the
 * button hidden and the field is typed as usual; the text can always be edited
 * before it is posted.
 */
(function () {
    'use strict';
    var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    var buttons = document.querySelectorAll('[data-dictate]');
    if (!buttons.length || !Recognition) return;

    buttons.forEach(function (btn) {
        var target = document.getElementById(btn.getAttribute('data-dictate'));
        if (!target) return;
        var meta = document.querySelector('[data-dictate-meta="' + target.id + '"]');
        var status = document.querySelector('[data-dictate-status="' + target.id + '"]');
        var label = btn.querySelector('[data-dictate-label]');
        var rec = null, listening = false, started = 0;
        var totals = { confidence: 0, segments: 0, duration: 0 };
        btn.hidden = false;

        function say(t) { if (status) status.textContent = t; }
        function setListening(on) {
            listening = on;
            btn.classList.toggle('btn-danger', on);
            btn.classList.toggle('btn-outline-secondary', !on);
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
            if (label) label.textContent = on ? 'Stop dictation' : 'Dictate';
        }
        function writeMeta() {
            if (!meta || !totals.segments) return;
            meta.value = JSON.stringify({
                dictated: true,
                confidence: totals.confidence / totals.segments,
                language: (rec && rec.lang) || document.documentElement.lang || navigator.language || '',
                duration_s: Math.round(totals.duration * 10) / 10,
                segments: totals.segments
            });
        }

        btn.addEventListener('click', function () {
            if (listening && rec) { rec.stop(); return; }
            rec = new Recognition();
            rec.lang = document.documentElement.lang && document.documentElement.lang.length > 1
                ? document.documentElement.lang : (navigator.language || 'en-US');
            rec.continuous = true;
            rec.interimResults = false;
            rec.onstart = function () { started = Date.now(); setListening(true); say('Listening… speak now.'); };
            rec.onresult = function (ev) {
                for (var i = ev.resultIndex; i < ev.results.length; i++) {
                    if (!ev.results[i].isFinal) continue;
                    var alt = ev.results[i][0];
                    var text = (alt.transcript || '').trim();
                    if (!text) continue;
                    var cur = target.value;
                    target.value = cur + (cur && !/\s$/.test(cur) ? ' ' : '') + text;
                    target.dispatchEvent(new Event('input', { bubbles: true }));
                    totals.confidence += (typeof alt.confidence === 'number' && alt.confidence > 0) ? alt.confidence : 0;
                    totals.segments += 1;
                }
                writeMeta();
            };
            rec.onerror = function (ev) {
                say(ev.error === 'not-allowed' || ev.error === 'service-not-allowed'
                    ? 'Microphone permission was refused. Type instead.'
                    : 'Dictation stopped (' + ev.error + '). Type, or try again.');
            };
            rec.onend = function () {
                if (started) totals.duration += (Date.now() - started) / 1000;
                started = 0;
                setListening(false);
                writeMeta();
                if (status && /Listening/.test(status.textContent)) say('Dictation finished. Check the text before posting.');
            };
            try { rec.start(); } catch (e) { say('Dictation could not start. Type instead.'); }
        });
    });
})();
