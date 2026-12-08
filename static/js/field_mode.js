/* Field Mode (roadmap 21.1, 21.6, 21.9, 21.13, 21.14).
 *
 * FieldGeo     — one location fix, only when the technician opted in
 *                (data-field-geo-consent="1"); never blocks an action.
 * FieldQueue   — offline queue in IndexedDB. Forms marked data-field-action
 *                (and the inline ticket timer) post through it: with no
 *                connection the action is kept on the device with a random
 *                client_id and the time it happened, and replayed when the
 *                device reconnects (online event, page load, service worker
 *                sync). The server de-duplicates by client_id.
 * Push         — subscribe this browser to Web Push (psa/webpush.py).
 */
(function () {
  'use strict';
  var DB_NAME = 'clientst0r-field';
  var STORE = 'queue';

  function consent() {
    return !!document.querySelector('[data-field-geo-consent="1"]');
  }
  function statusEls() { return document.querySelectorAll('[data-field-status]'); }
  function say(msg) {
    statusEls().forEach(function (el) { el.textContent = msg; });
  }
  function csrfFrom(form) {
    var i = (form || document).querySelector('input[name=csrfmiddlewaretoken]');
    if (i) return i.value;
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }
  function newId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID().replace(/-/g, '');
    var a = new Uint8Array(16);
    (window.crypto || window.msCrypto).getRandomValues(a);
    return Array.prototype.map.call(a, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }

  /* ---------------- location (21.6) ---------------- */
  var FieldGeo = {
    capture: function () {
      if (!consent() || !navigator.geolocation) return Promise.resolve(null);
      return new Promise(function (resolve) {
        var done = false;
        var t = setTimeout(function () { if (!done) { done = true; resolve(null); } }, 9000);
        navigator.geolocation.getCurrentPosition(function (pos) {
          if (done) return; done = true; clearTimeout(t);
          resolve({ lat: pos.coords.latitude.toFixed(7), lng: pos.coords.longitude.toFixed(7),
                    accuracy: Math.round(pos.coords.accuracy || 0) });
        }, function () {
          if (done) return; done = true; clearTimeout(t); resolve(null);
        }, { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 });
      });
    },
    addTo: function (params, fix) {
      if (!fix) return params;
      params.set('lat', fix.lat); params.set('lng', fix.lng); params.set('accuracy', String(fix.accuracy));
      return params;
    }
  };

  /* ---------------- offline queue (21.1) ---------------- */
  function openDb() {
    return new Promise(function (resolve, reject) {
      if (!window.indexedDB) { reject(new Error('no indexedDB')); return; }
      var req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = function () { req.result.createObjectStore(STORE, { keyPath: 'id' }); };
      req.onsuccess = function () { resolve(req.result); };
      req.onerror = function () { reject(req.error); };
    });
  }
  function tx(mode, fn) {
    return openDb().then(function (db) {
      return new Promise(function (resolve, reject) {
        var t = db.transaction(STORE, mode);
        var out = fn(t.objectStore(STORE));
        t.oncomplete = function () { resolve(out && out.result !== undefined ? out.result : out); };
        t.onerror = function () { reject(t.error); };
      });
    });
  }
  var flushing = false;
  var FieldQueue = {
    list: function () { return tx('readonly', function (s) { return s.getAll(); }).catch(function () { return []; }); },
    add: function (item) { return tx('readwrite', function (s) { s.put(item); }); },
    remove: function (id) { return tx('readwrite', function (s) { s.delete(id); }); },

    /* POST now; on a network failure keep it for later. Resolves
       {ok, queued, data}. */
    submit: function (url, params, label, form) {
      params.set('client_id', params.get('client_id') || newId());
      if (!params.get('occurred_at')) params.set('occurred_at', new Date().toISOString());
      var item = { id: params.get('client_id'), url: url, body: params.toString(), csrf: csrfFrom(form),
                   label: label || 'Field action', queued_at: new Date().toISOString() };
      if (navigator.onLine === false) return FieldQueue._keep(item);
      return FieldQueue._send(item).then(function (r) {
        if (r.network) return FieldQueue._keep(item);
        return r;
      });
    },
    _keep: function (item) {
      return FieldQueue.add(item).then(function () {
        if (navigator.serviceWorker && navigator.serviceWorker.ready) {
          navigator.serviceWorker.ready.then(function (reg) {
            if (reg.sync && reg.sync.register) reg.sync.register('sync-data').catch(function () {});
          });
        }
        renderQueue();
        return { ok: true, queued: true,
                 data: { message: item.label + ' saved on this device; it will sync when you reconnect.' } };
      }, function () {
        return { ok: false, queued: false, data: { message: 'You are offline and this browser cannot store the action.' } };
      });
    },
    _send: function (item) {
      return fetch(item.url, {
        method: 'POST', credentials: 'same-origin', body: item.body,
        headers: { 'Accept': 'application/json', 'X-Requested-With': 'fetch',
                   'Content-Type': 'application/x-www-form-urlencoded',
                   'X-CSRFToken': csrfFrom() || item.csrf }
      }).then(function (resp) {
        if (resp.status >= 500) return { network: true };
        return resp.json().catch(function () { return {}; }).then(function (data) {
          return { ok: resp.ok, status: resp.status, data: data || {} };
        });
      }, function () { return { network: true }; });
    },
    flush: function () {
      if (flushing || navigator.onLine === false) return Promise.resolve(0);
      flushing = true;
      var sent = 0;
      return FieldQueue.list().then(function (items) {
        items.sort(function (a, b) { return a.queued_at < b.queued_at ? -1 : 1; });
        var chain = Promise.resolve();
        items.forEach(function (item) {
          chain = chain.then(function () {
            return FieldQueue._send(item).then(function (r) {
              if (r.network) throw new Error('offline');
              sent += 1;
              if (!r.ok) say(item.label + ' could not be synced: ' + ((r.data && r.data.message) || ('error ' + r.status)));
              return FieldQueue.remove(item.id);
            });
          });
        });
        return chain.catch(function () {});
      }).then(function () {
        flushing = false;
        renderQueue();
        if (sent) say(sent + ' offline action' + (sent === 1 ? '' : 's') + ' synced.');
        return sent;
      });
    }
  };

  function renderQueue() {
    var summary = document.querySelector('[data-field-queue-summary]');
    var list = document.querySelector('[data-field-queue-list]');
    FieldQueue.list().then(function (items) {
      if (summary) summary.textContent = items.length ? items.length + ' action' + (items.length === 1 ? '' : 's') + ' waiting to sync on this device.' : 'Nothing waiting on this device.';
      if (list) {
        list.textContent = '';
        items.forEach(function (it) {
          var li = document.createElement('li');
          li.textContent = it.label + ' — ' + new Date(it.queued_at).toLocaleString();
          list.appendChild(li);
        });
      }
      if (items.length && !summary) say(items.length + ' offline action' + (items.length === 1 ? '' : 's') + ' waiting to sync.');
    });
  }

  /* ---------------- forms (check-in / out, trips) ---------------- */
  var LABELS = { check_in: 'Check-in', check_out: 'Check-out', mileage_add: 'Trip' };
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form.matches || !form.matches('form[data-field-action]') || !window.fetch) return;
    e.preventDefault();
    var btn = form.querySelector('[type=submit]');
    if (btn) btn.disabled = true;
    var action = form.getAttribute('data-field-action');
    var params = new URLSearchParams(new FormData(form));
    params.delete('csrfmiddlewaretoken');
    var geo = (action === 'mileage_add') ? Promise.resolve(null) : FieldGeo.capture();
    geo.then(function (fix) {
      FieldGeo.addTo(params, fix);
      return FieldQueue.submit(form.action, params, LABELS[action] || 'Field action', form);
    }).then(function (r) {
      say((r.data && r.data.message) || (r.ok ? 'Saved.' : 'That did not work.'));
      if (btn) btn.disabled = false;
      if (r.ok && !r.queued) setTimeout(function () { window.location.reload(); }, 600);
    });
  });

  /* ---------------- push (21.9) ---------------- */
  function urlB64ToUint8(b64) {
    var pad = '='.repeat((4 - b64.length % 4) % 4);
    var raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }
  function initPush() {
    var root = document.querySelector('[data-push-key-url]');
    var btn = document.querySelector('[data-push-enable]');
    var note = document.querySelector('[data-push-support]');
    if (!root || !btn) return;
    if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
      btn.disabled = true;
      if (note) note.textContent = 'This browser does not support notifications (on iPhone, add the app to the home screen first).';
      return;
    }
    if (note && Notification.permission === 'denied') note.textContent = 'Notifications are blocked for this site in the browser settings.';
    btn.addEventListener('click', function () {
      btn.disabled = true;
      Notification.requestPermission().then(function (perm) {
        if (perm !== 'granted') throw new Error('Notifications were not allowed.');
        return fetch(root.getAttribute('data-push-key-url'), { credentials: 'same-origin', headers: { 'Accept': 'application/json' } });
      }).then(function (r) { return r.json(); }).then(function (d) {
        if (!d.ok) throw new Error(d.error || 'Notifications are not available.');
        return navigator.serviceWorker.ready.then(function (reg) {
          return reg.pushManager.getSubscription().then(function (existing) {
            return existing || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64ToUint8(d.public_key) });
          });
        });
      }).then(function (sub) {
        return fetch(root.getAttribute('data-push-subscribe-url'), {
          method: 'POST', credentials: 'same-origin', body: JSON.stringify(sub.toJSON()),
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrfFrom() }
        });
      }).then(function (r) { return r.json(); }).then(function (d) {
        if (!d.ok) throw new Error(d.error || 'The subscription was refused.');
        say('Notifications are on for this device.');
        setTimeout(function () { window.location.reload(); }, 800);
      }).catch(function (err) {
        say(err.message || 'Notifications could not be turned on.');
        btn.disabled = false;
      });
    });
  }

  window.FieldGeo = FieldGeo;
  window.FieldQueue = FieldQueue;

  var sync = document.querySelector('[data-field-sync-now]');
  if (sync) sync.addEventListener('click', function () { FieldQueue.flush(); });
  window.addEventListener('online', function () { FieldQueue.flush(); });
  if (navigator.serviceWorker) {
    navigator.serviceWorker.addEventListener('message', function (e) {
      if (e.data && e.data.type === 'FIELD_SYNC') FieldQueue.flush();
    });
  }
  initPush();
  renderQueue();
  FieldQueue.flush();
})();
