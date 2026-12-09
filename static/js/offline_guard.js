/* What offline access keeps on this device, kept in bounds (roadmap 21.1;
 * core/offline_pages.py, static/sw.js, static/js/field_mode.js).
 *
 * Runs on every signed-in page (templates/base.html) and reads
 * <meta name="clientst0r-offline">:
 *
 * - Account switch: queued items of any other user (another user key) are
 *   deleted, and saved pages of any other page key (another user, an
 *   earlier sign-in, another organization) are deleted.
 * - Offline access off for this browser (setting, revoked or unapproved
 *   browser, customer user): every saved page is deleted.
 * - Retention: saved pages and queued items older than the retention period
 *   are deleted, and the technician is told how many queued items went.
 * - Reconnect (page load while online, and the "online" event): the device
 *   posts the paths of its saved pages to the server, which answers which of
 *   them this user may still open, whether offline access is still on, and
 *   a fresh binding token for new queued items; the rest is deleted.
 * - Sign-out: every saved page and this user's queued items are deleted;
 *   when items are still waiting to be sent, the technician confirms first.
 */
(function () {
  'use strict';
  var meta = document.querySelector('meta[name="clientst0r-offline"]');
  if (!meta) return;
  var PREFIX = 'clientst0r-pages-';
  var DB_NAME = 'clientst0r-field';
  var STORE = 'queue';
  var HARD_MAX = 72 * 3600;

  function attr(n) { return meta.getAttribute('data-' + n) || ''; }
  function enabled() { return attr('enabled') === '1'; }
  function retention() {
    var r = parseInt(attr('retention'), 10);
    return (r > 0 ? Math.min(r, HARD_MAX) : HARD_MAX) * 1000;
  }
  function ownerOf(item) { return item.owner || item.user || ''; }

  function withStore(mode, fn) {
    return new Promise(function (resolve) {
      if (!window.indexedDB) { resolve(null); return; }
      var req;
      try { req = indexedDB.open(DB_NAME, 1); } catch (e) { resolve(null); return; }
      req.onupgradeneeded = function () { req.result.createObjectStore(STORE, { keyPath: 'id' }); };
      req.onerror = function () { resolve(null); };
      req.onsuccess = function () {
        var db = req.result, out;
        try {
          var t = db.transaction(STORE, mode);
          out = fn(t.objectStore(STORE));
          t.oncomplete = function () { db.close(); resolve(out && out.result !== undefined ? out.result : out); };
          t.onerror = function () { db.close(); resolve(null); };
        } catch (e) { db.close(); resolve(null); }
      };
    });
  }
  function allItems() { return withStore('readonly', function (s) { return s.getAll(); }).then(function (x) { return x || []; }); }
  function deleteItems(ids) {
    if (!ids.length) return Promise.resolve();
    return withStore('readwrite', function (s) { ids.forEach(function (id) { s.delete(id); }); });
  }

  function pageCaches() {
    if (!window.caches) return Promise.resolve([]);
    return caches.keys().then(function (names) {
      return names.filter(function (n) { return n.indexOf(PREFIX) === 0; });
    }).catch(function () { return []; });
  }
  function dropPages(keepName) {
    return pageCaches().then(function (names) {
      return Promise.all(names.filter(function (n) { return n !== keepName; })
        .map(function (n) { return caches.delete(n); }));
    });
  }

  function notice(text) {
    var main = document.querySelector('main') || document.body;
    if (!main) return;
    var el = document.createElement('div');
    el.className = 'alert alert-info small mb-2';
    el.setAttribute('role', 'status');
    el.setAttribute('data-offline-notice', '');
    el.textContent = text;
    main.insertBefore(el, main.firstChild);
  }

  /* Account switch + retention for the queue. */
  function sweepQueue() {
    var me = attr('user-key');
    if (!me) return Promise.resolve();
    var limit = Date.now() - retention();
    return allItems().then(function (items) {
      var foreign = [], old = [];
      items.forEach(function (it) {
        var owner = ownerOf(it);
        if (owner && owner !== me) foreign.push(it.id);
        else if (owner === me && Date.parse(it.queued_at || '') < limit) old.push(it.id);
      });
      return deleteItems(foreign.concat(old)).then(function () {
        if (old.length) {
          notice(old.length + ' offline item' + (old.length === 1 ? ' was' : 's were') +
                 ' older than the retention period and ' + (old.length === 1 ? 'was' : 'were') +
                 ' deleted from this device without being sent.');
        }
        if (foreign.length || old.length) document.dispatchEvent(new CustomEvent('fieldqueue:purged'));
      });
    });
  }

  /* Saved pages: wrong key, disabled, expired. */
  function sweepPages() {
    if (!enabled()) return dropPages(null);
    var keep = PREFIX + attr('page-key');
    return dropPages(keep).then(function () {
      if (!window.caches) return null;
      return caches.has(keep).then(function (has) {
        if (!has) return null;
        return caches.open(keep).then(function (cache) {
          return cache.keys().then(function (reqs) {
            return Promise.all(reqs.map(function (r) {
              return cache.match(r).then(function (hit) {
                var at = hit ? parseInt(hit.headers.get('X-Offline-Expires-At') || '0', 10) : 0;
                if (!hit || !at || Date.now() > at) return cache.delete(r);
                return null;
              });
            }));
          });
        });
      });
    }).catch(function () {});
  }

  /* Reconnect check: the server says what may stay. */
  var checking = false;
  function revalidate() {
    var url = attr('check-url');
    if (!url || checking || navigator.onLine === false || !window.fetch) return Promise.resolve();
    checking = true;
    var keep = PREFIX + attr('page-key');
    var cacheP = window.caches ? caches.has(keep).then(function (has) { return has ? caches.open(keep) : null; }) : Promise.resolve(null);
    return cacheP.then(function (cache) {
      var keysP = cache ? cache.keys() : Promise.resolve([]);
      return keysP.then(function (reqs) {
        var paths = reqs.map(function (r) { return new URL(r.url).pathname; });
        var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
        return fetch(url, {
          method: 'POST', credentials: 'same-origin', body: JSON.stringify({ paths: paths }),
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrf }
        }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
          if (!d) return null;
          meta.setAttribute('data-enabled', d.enabled ? '1' : '0');
          meta.setAttribute('data-reason', d.reason || '');
          meta.setAttribute('data-page-key', d.page_key || 'anon');
          meta.setAttribute('data-session-key', d.session_key || '');
          meta.setAttribute('data-binding', d.binding || '');
          meta.setAttribute('data-retention', String(d.retention || 0));
          if (!d.enabled || !cache || PREFIX + d.page_key !== keep) return dropPages(d.enabled ? PREFIX + d.page_key : null);
          var allowed = d.allowed || [];
          return Promise.all(reqs.map(function (r) {
            return allowed.indexOf(new URL(r.url).pathname) === -1 ? cache.delete(r) : null;
          }));
        });
      });
    }).catch(function () {}).then(function () {
      checking = false;
      document.dispatchEvent(new CustomEvent('offline:checked'));
    });
  }

  /* Sign-out: confirm when items wait, then delete pages and this user's items. */
  function isSignOut(form) {
    if (!form || !form.getAttribute) return false;
    if (form.hasAttribute('data-offline-signout')) return true;
    var action = form.getAttribute('action') || '';
    return /\/logout\/?$/.test(action.split('?')[0]);
  }
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!isSignOut(form) || form.__offlineCleared) return;
    e.preventDefault();
    var me = attr('user-key');
    allItems().then(function (items) {
      var mine = items.filter(function (it) { return !ownerOf(it) || ownerOf(it) === me; });
      var waiting = mine.length;
      if (waiting && !window.confirm(waiting + ' offline item' + (waiting === 1 ? ' is' : 's are') +
          ' on this device and not sent yet. Signing out deletes ' + (waiting === 1 ? 'it' : 'them') +
          '. Sign out anyway?')) {
        return false;
      }
      return deleteItems(mine.map(function (it) { return it.id; })).then(function () {
        if (navigator.serviceWorker && navigator.serviceWorker.controller) {
          navigator.serviceWorker.controller.postMessage({ type: 'CLEAR_OFFLINE_PAGES' });
        }
        return dropPages(null);
      }).then(function () { return true; });
    }).catch(function () { return true; }).then(function (go) {
      if (go) { form.__offlineCleared = true; form.submit(); }
    });
  }, true);

  window.OfflineGuard = { revalidate: revalidate, sweep: function () { return Promise.all([sweepQueue(), sweepPages()]); },
                          enabled: enabled, meta: meta };
  Promise.all([sweepQueue(), sweepPages()]).then(function () {
    if (navigator.onLine !== false) return revalidate();
    return null;
  });
  window.addEventListener('online', function () { revalidate(); });
})();
