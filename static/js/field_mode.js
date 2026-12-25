/* Field Mode (roadmap 21.1, 21.6, 21.9, 21.13, 21.14).
 *
 * FieldGeo     — one location fix, only when the technician opted in
 *                (data-field-geo-consent="1"); never blocks an action.
 * FieldQueue   — offline queue in IndexedDB. Forms marked data-field-action
 *                (and the inline ticket timer) post through it: with no
 *                connection the action is kept on the device with a random
 *                client_id and the time it happened, and replayed when the
 *                device reconnects (online event, page load, service worker
 *                sync). The server de-duplicates by client_id. Ticket
 *                replies / internal notes typed offline join the same
 *                queue (static/js/ticket_offline_reply.js), and so do
 *                photos and files captured offline (an item with a `blob`,
 *                sent as multipart; static/js/ticket_offline_evidence.js).
 *                A failed delivery (no connection, server error) is retried
 *                with backoff while the device is online. Only when
 *                offline access is on for this browser
 *                (<meta name="clientst0r-offline">, core/offline_pages.py).
 *                Each item carries its owner (user key), the sign-in it
 *                was queued in (session key) and a server-issued binding
 *                token; only items of the signed-in user and session are
 *                replayed automatically (one tab at a time, Web Locks).
 *                Items from an earlier sign-in wait for the technician to
 *                press Send; items with no binding (queued before this
 *                check existed) are never sent — only copied or
 *                dismissed. Anything the
 *                server refuses (closed ticket, lost access, new activity,
 *                a communication rule) stays in the queue marked as a
 *                conflict, with the reason, until the technician dismisses
 *                it — never dropped silently.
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
  // The cookie first: a page kept open (or a saved copy) across a new
  // sign-in holds an outdated form token.
  function csrfFrom(form) {
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (m) return decodeURIComponent(m[1]);
    var i = (form || document).querySelector('input[name=csrfmiddlewaretoken]');
    return i ? i.value : '';
  }
  function offlineAttr(name) {
    var m = document.querySelector('meta[name="clientst0r-offline"]');
    return m ? (m.getAttribute('data-' + name) || '') : '';
  }
  function offlineOn() { return offlineAttr('enabled') === '1'; }
  function currentKey() { return offlineAttr('user-key'); }
  function ownerOf(item) { return item.owner || item.user || ''; }
  // Items of another user are never shown (offline_guard.js deletes them).
  function mine(item) { var o = ownerOf(item); return !o || o === currentKey(); }
  // ready: this user and sign-in, binding present; earlier: same user, an
  // earlier sign-in (Send by hand); legacy: no binding (copy / dismiss only).
  function kindOf(item) {
    if (!item.binding) return 'legacy';
    if (!offlineAttr('session-key') || item.session !== offlineAttr('session-key')) return 'earlier';
    return 'ready';
  }
  function retentionMs() {
    var r = parseInt(offlineAttr('retention'), 10);
    return (r > 0 ? Math.min(r, 72 * 3600) : 72 * 3600) * 1000;
  }
  function expiredItem(item) { return Date.parse(item.queued_at || '') < Date.now() - retentionMs(); }
  var OFF_MESSAGE = 'You are offline and offline saving is not turned on for this browser, so nothing was kept. ' +
                    'Try again when you are back online.';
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
  // Backoff for deliveries that failed for lack of a connection or a server
  // error: 15 s, 30 s, 1 min … up to 10 min, while the device is online.
  var RETRY_BASE_MS = 15000, RETRY_MAX_MS = 600000;
  function retryDelay(attempts) {
    return Math.min(RETRY_MAX_MS, RETRY_BASE_MS * Math.pow(2, Math.max(0, (attempts || 1) - 1)));
  }
  var retryAttempt = 0, retryTimer = null;
  function scheduleRetry() {
    if (retryTimer || navigator.onLine === false) return;
    retryAttempt += 1;
    retryTimer = setTimeout(function () { retryTimer = null; FieldQueue.flush(); }, retryDelay(retryAttempt));
  }
  var FieldQueue = {
    list: function () { return tx('readonly', function (s) { return s.getAll(); }).catch(function () { return []; }); },
    add: function (item) { return tx('readwrite', function (s) { s.put(item); }); },
    remove: function (id) { return tx('readwrite', function (s) { s.delete(id); }); },

    /* POST now; on a network failure keep it for later. Resolves
       {ok, queued, data}. */
    submit: function (url, params, label, form, extra) {
      params.set('client_id', params.get('client_id') || newId());
      if (!params.get('occurred_at')) params.set('occurred_at', new Date().toISOString());
      var item = { id: params.get('client_id'), url: url, body: params.toString(), csrf: csrfFrom(form),
                   label: label || 'Field action', queued_at: new Date().toISOString(), owner: currentKey(),
                   session: offlineAttr('session-key'), binding: offlineAttr('binding') };
      if (extra) Object.keys(extra).forEach(function (k) { item[k] = extra[k]; });
      if (navigator.onLine === false || (extra && extra.queueOnly)) return FieldQueue._keep(item);
      return FieldQueue._send(item).then(function (r) {
        if (r.network) return FieldQueue._keep(item);
        return r;
      });
    },
    enabled: offlineOn,
    _keep: function (item) {
      delete item.queueOnly;
      if (!offlineOn() || !item.binding || !item.owner) {
        return Promise.resolve({ ok: false, queued: false, data: { message: OFF_MESSAGE } });
      }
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
    _send: function (item, replay) {
      var params = new URLSearchParams(item.body);
      if (replay) {
        params.set('offline_replay', '1');
        params.set('offline_binding', item.binding || '');
        if (replay === 'confirm') params.set('offline_confirm', '1');
      }
      var headers = { 'Accept': 'application/json', 'X-Requested-With': 'fetch',
                      'X-CSRFToken': csrfFrom() || item.csrf };
      var body;
      if (item.blob) {
        // A photo or file captured offline: multipart, the browser sets the boundary.
        body = new FormData();
        params.forEach(function (v, k) { body.append(k, v); });
        body.append('file', item.blob, item.filename || 'photo.jpg');
      } else {
        body = params.toString();
        headers['Content-Type'] = 'application/x-www-form-urlencoded';
      }
      return fetch(item.url, {
        method: 'POST', credentials: 'same-origin', body: body, headers: headers
      }).then(function (resp) {
        if (resp.status >= 500) return { network: true };
        // An answer that is not the endpoint's JSON (an expired CSRF token,
        // the sign-in page after the session ended) says nothing about the
        // item: keep it and try again later.
        var ctype = (resp.headers.get('Content-Type') || '').toLowerCase();
        if (resp.redirected || ctype.indexOf('application/json') === -1) return { network: true };
        return resp.json().catch(function () { return {}; }).then(function (data) {
          return { ok: resp.ok, status: resp.status, data: data || {} };
        });
      }, function () { return { network: true }; });
    },
    /* Replay this user's items of this sign-in. Two tabs: the Web Lock lets
       one tab sync at a time, and the server's receipts (client_id) answer
       "already synced" to a second delivery either way. */
    flush: function () {
      if (flushing || navigator.onLine === false || !offlineOn()) return Promise.resolve(0);
      if (navigator.locks && navigator.locks.request) {
        return navigator.locks.request('clientst0r-field-sync', function () { return FieldQueue._flush(); })
          .catch(function () { return 0; });
      }
      return FieldQueue._flush();
    },
    /* Send one item from an earlier sign-in after the technician pressed Send. */
    sendReviewed: function (id) {
      return FieldQueue.list().then(function (items) {
        var item = items.filter(function (x) { return x.id === id; })[0];
        if (!item || kindOf(item) === 'legacy' || !mine(item)) return null;
        return FieldQueue._send(item, 'confirm').then(function (r) {
          if (r.network) { say('Still offline; try again when connected.'); return null; }
          if (!r.ok) {
            item.conflict = { message: (r.data && r.data.message) || ('The server answered ' + r.status + '.'),
                              status: r.status, at: new Date().toISOString() };
            return FieldQueue.add(item);
          }
          say((r.data && r.data.message) || 'Sent.');
          return FieldQueue.remove(item.id);
        });
      }).then(renderQueue);
    },
    _flush: function () {
      if (flushing) return Promise.resolve(0);
      flushing = true;
      var sent = 0;
      return FieldQueue.list().then(function (items) {
        items = items.filter(function (it) {
          return !it.conflict && mine(it) && ownerOf(it) && kindOf(it) === 'ready' && !expiredItem(it);
        });
        items.sort(function (a, b) { return a.queued_at < b.queued_at ? -1 : 1; });
        var chain = Promise.resolve();
        items.forEach(function (item) {
          chain = chain.then(function () {
            return FieldQueue._send(item, true).then(function (r) {
              if (r.network) {
                item.attempts = (item.attempts || 0) + 1;
                item.next_try_at = new Date(Date.now() + retryDelay(item.attempts)).toISOString();
                return FieldQueue.add(item).then(function () { throw new Error('offline'); });
              }
              var msg = (r.data && r.data.message) || '';
              // Signed in again since this page loaded: the item waits for
              // Send by hand (it shows as from an earlier sign-in).
              if (!r.ok && r.data && r.data.code === 'earlier_session') return null;
              sent += 1;
              if (!r.ok) {
                // Refused: keep it, with the reason, until dismissed.
                item.conflict = { message: msg || ('The server answered ' + r.status + '.'), status: r.status,
                                  at: new Date().toISOString() };
                say(item.label + ' was not synced: ' + item.conflict.message);
                return FieldQueue.add(item);
              }
              if (r.data && r.data.outcome === 'held') say(msg);
              return FieldQueue.remove(item.id);
            });
          });
        });
        return chain.then(function () { retryAttempt = 0; }, function () { scheduleRetry(); });
      }).then(function () {
        flushing = false;
        renderQueue();
        if (sent) say(sent + ' offline action' + (sent === 1 ? '' : 's') + ' synced.');
        return sent;
      });
    }
  };

  function queueEntry(it) {
    var li = document.createElement('li');
    li.className = 'mb-1';
    li.setAttribute('data-field-queue-item', it.id);
    var head = document.createElement('span');
    head.textContent = it.label + ' — ' + new Date(it.queued_at).toLocaleString();
    li.appendChild(head);
    var kind = kindOf(it);
    var review = !it.conflict && kind !== 'ready';
    li.setAttribute('data-field-queue-kind', it.conflict ? 'conflict' : kind);
    var badge = document.createElement('span');
    badge.className = 'badge ms-1 ' + (it.conflict ? 'bg-danger' : (review ? 'bg-warning text-dark' : 'bg-secondary'));
    badge.textContent = it.conflict ? 'Not synced' : (review ? 'Needs review' : 'Queued');
    li.appendChild(badge);
    if (it.preview) {
      var q = document.createElement('div');
      q.className = 'text-muted text-break';
      q.textContent = it.preview;
      li.appendChild(q);
    }
    if (!it.conflict && it.attempts && it.next_try_at) {
      var retry = document.createElement('div');
      retry.className = 'text-muted';
      retry.textContent = 'Not delivered yet; trying again after ' + new Date(it.next_try_at).toLocaleTimeString() + '.';
      li.appendChild(retry);
    }
    if (it.kind === 'evidence' && !it.conflict && !review) {
      // A queued photo or file can be discarded before it is sent.
      var discard = document.createElement('button');
      discard.type = 'button';
      discard.className = 'btn btn-sm btn-outline-danger py-0 ms-1';
      discard.setAttribute('data-field-queue-dismiss', it.id);
      discard.setAttribute('aria-label', 'Discard ' + (it.filename || 'this file') + ' from this device');
      discard.textContent = 'Discard';
      li.appendChild(discard);
    }
    if (it.conflict || review) {
      var why = document.createElement('div');
      why.className = it.conflict ? 'text-danger' : 'text-body';
      why.textContent = it.conflict ? it.conflict.message : (kind === 'legacy'
        ? 'Saved before this device checked who queued it, so it is never sent automatically. Copy the text and post it from the ticket, then dismiss it.'
        : 'Queued in an earlier sign-in. Check it is still right, then send it, or copy and dismiss it.');
      li.appendChild(why);
      var actions = document.createElement('div');
      actions.className = 'd-flex flex-wrap gap-2 mt-1';
      if (it.ticketUrl) {
        var a = document.createElement('a');
        a.href = it.ticketUrl;
        a.className = 'btn btn-sm btn-outline-secondary py-0';
        a.textContent = 'Open ticket';
        actions.appendChild(a);
      }
      if (review && kind === 'earlier' && offlineOn()) {
        var send = document.createElement('button');
        send.type = 'button';
        send.className = 'btn btn-sm btn-outline-primary py-0';
        send.setAttribute('data-field-queue-send', it.id);
        send.textContent = 'Send';
        actions.appendChild(send);
      }
      if (it.text && navigator.clipboard) {
        var copy = document.createElement('button');
        copy.type = 'button';
        copy.className = 'btn btn-sm btn-outline-secondary py-0';
        copy.setAttribute('data-field-queue-copy', it.id);
        copy.textContent = 'Copy text';
        actions.appendChild(copy);
      }
      var dismiss = document.createElement('button');
      dismiss.type = 'button';
      dismiss.className = 'btn btn-sm btn-outline-danger py-0';
      dismiss.setAttribute('data-field-queue-dismiss', it.id);
      dismiss.textContent = 'Dismiss';
      actions.appendChild(dismiss);
      li.appendChild(actions);
    }
    return li;
  }

  function renderQueue() {
    var summaries = document.querySelectorAll('[data-field-queue-summary]');
    var lists = document.querySelectorAll('[data-field-queue-list]');
    FieldQueue.list().then(function (all) {
      var items = all.filter(mine);
      var filter = function (list) {
        var only = list.getAttribute('data-field-queue-list');
        var shown = only ? items.filter(function (it) { return it.ticket === only; }) : items;
        // data-field-queue-kind="evidence" lists only that kind, "!evidence" all but it.
        var kind = list.getAttribute('data-field-queue-kind') || '';
        if (kind.charAt(0) === '!') return shown.filter(function (it) { return it.kind !== kind.slice(1); });
        return kind ? shown.filter(function (it) { return it.kind === kind; }) : shown;
      };
      summaries.forEach(function (summary) {
        var only = summary.getAttribute('data-field-queue-summary');
        var shown = only ? items.filter(function (it) { return it.ticket === only; }) : items;
        var bad = shown.filter(function (it) { return it.conflict; }).length;
        var check = shown.filter(function (it) { return !it.conflict && kindOf(it) !== 'ready'; }).length;
        var waiting = shown.length - bad - check;
        var parts = [];
        if (waiting) parts.push(waiting + ' item' + (waiting === 1 ? '' : 's') + ' waiting to sync on this device');
        if (check) parts.push(check + ' need' + (check === 1 ? 's' : '') + ' your review');
        if (bad) parts.push(bad + ' not synced — see the reason below');
        summary.textContent = parts.length ? parts.join('; ') + '.' : 'Nothing waiting on this device.';
      });
      lists.forEach(function (list) {
        list.textContent = '';
        filter(list).forEach(function (it) { list.appendChild(queueEntry(it)); });
      });
      if (items.length && !summaries.length) say(items.length + ' offline item' + (items.length === 1 ? '' : 's') + ' waiting to sync.');
      document.dispatchEvent(new CustomEvent('fieldqueue:change', { detail: { count: items.length } }));
    });
  }

  document.addEventListener('click', function (e) {
    var t = e.target;
    if (!t || !t.closest) return;
    var snd = t.closest('[data-field-queue-send]');
    if (snd) {
      snd.disabled = true;
      FieldQueue.sendReviewed(snd.getAttribute('data-field-queue-send'));
      return;
    }
    var d = t.closest('[data-field-queue-dismiss]');
    if (d) {
      FieldQueue.remove(d.getAttribute('data-field-queue-dismiss')).then(renderQueue);
      return;
    }
    var c = t.closest('[data-field-queue-copy]');
    if (c) {
      var id = c.getAttribute('data-field-queue-copy');
      FieldQueue.list().then(function (items) {
        var it = items.filter(function (x) { return x.id === id; })[0];
        if (it && it.text) navigator.clipboard.writeText(it.text).then(function () { c.textContent = 'Copied'; });
      });
    }
  });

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
  FieldQueue.render = renderQueue;
  window.FieldQueue = FieldQueue;

  var sync = document.querySelector('[data-field-sync-now]');
  if (sync) sync.addEventListener('click', function () { FieldQueue.flush(); });
  window.addEventListener('online', function () { FieldQueue.flush(); });
  // offline_guard.js refreshes the binding / state on reconnect and deletes
  // other users' or expired items: show the result, then sync.
  document.addEventListener('offline:checked', function () { renderQueue(); FieldQueue.flush(); });
  document.addEventListener('fieldqueue:purged', function () { renderQueue(); });
  if (navigator.serviceWorker) {
    navigator.serviceWorker.addEventListener('message', function (e) {
      if (e.data && e.data.type === 'FIELD_SYNC') FieldQueue.flush();
    });
  }
  initPush();
  renderQueue();
  FieldQueue.flush();
})();
