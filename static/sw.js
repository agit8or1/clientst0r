// Clientst0r Service Worker
// Served at /sw.js (core/offline_pages.py) so its scope is the whole site.
// Provides offline support: static assets, the offline fallback page, and
// read-only copies of the technician pages the user already opened
// (roadmap 21.1 — Field Mode, My Work, ticket pages).

const CACHE_NAME = 'clientst0r-v6';
const PAGE_CACHE_PREFIX = 'clientst0r-pages-';
const OFFLINE_URL = '/offline/';
const MAX_STATIC = 300;

// Written in by core/offline_pages.py when served at /sw.js. The static copy
// (/static/sw.js) keeps the empty policy below and therefore keeps no pages.
const OFFLINE_POLICY = /*@@OFFLINE_POLICY@@*/{"allow": [], "deny": [], "max_pages": 0, "key_header": "X-Offline-Key", "user_header": "X-Offline-User", "retention_header": "X-Offline-Retention", "cache_header": "X-Offline-Cache", "copy_header": "X-Offline-Copy", "copy_for_header": "X-Offline-Copy-For", "retention_max_hours": 0};
const ALLOW_RE = OFFLINE_POLICY.allow.map((p) => new RegExp(p));
const DENY_RE = OFFLINE_POLICY.deny.map((p) => new RegExp(p));

function pathAllowed(path) {
    if (!path || path[0] !== '/') return false;
    if (DENY_RE.some((r) => r.test(path))) return false;
    return ALLOW_RE.some((r) => r.test(path));
}

// Assets to cache immediately on install.
// Only include public, unauthenticated URLs — never login-protected pages.
const PRECACHE_ASSETS = [
    '/static/css/custom.css',
    '/static/css/mobile.css',
    '/static/css/themes.css',
    '/static/images/logo-light.svg',
    '/static/images/favicon.svg',
    OFFLINE_URL
];

self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then((cache) => Promise.allSettled(
                PRECACHE_ASSETS.map((url) => cache.add(url).catch(() => {}))))
            .then(() => self.skipWaiting())
    );
});

// Activate: drop old static caches (page caches are handled by key).
self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys().then((names) => Promise.all(names.map((name) => {
            if (name !== CACHE_NAME && !name.startsWith(PAGE_CACHE_PREFIX)) {
                return caches.delete(name);
            }
            return null;
        }))).then(() => dropExpiredPages()).then(() => self.clients.claim())
    );
});

/* ---------------- saved pages (21.1) ----------------
 * One cache per page key (X-Offline-Key: an opaque value the server sends on
 * every HTML response, derived from the signed-in session and the current
 * organization; "anon" when signed out or when offline access is not on for
 * this browser). Whenever a response carries a different key than the saved
 * pages, every saved page is deleted first: signing out, signing in again,
 * another user signing in, switching organization or offline access being
 * turned off clears them, and one user's copy is never shown to another.
 * Every copy expires after the retention period (X-Offline-Retention,
 * seconds) and is then deleted instead of shown. A ticket page is never kept
 * as rendered: its response names a reduced field copy (X-Offline-Copy),
 * which is fetched and kept in its place. A page the server no longer
 * serves (403/404/410) loses its copy. */
async function currentPageCache() {
    const names = await caches.keys();
    return names.find((n) => n.startsWith(PAGE_CACHE_PREFIX)) || null;
}

async function clearPages(exceptName) {
    const names = await caches.keys();
    await Promise.all(names.filter((n) => n.startsWith(PAGE_CACHE_PREFIX) && n !== exceptName)
        .map((n) => caches.delete(n)));
}

function cacheable(response) {
    const cacheControl = (response.headers.get('Cache-Control') || '').toLowerCase();
    return response.status === 200 && response.type === 'basic' && !response.redirected
        && response.headers.get(OFFLINE_POLICY.cache_header) === '1'
        && cacheControl.indexOf('no-store') === -1;
}

async function keepPage(cache, path, response, retentionSeconds) {
    const body = await response.arrayBuffer();
    const headers = new Headers(response.headers);
    const now = Date.now();
    headers.set('X-Offline-Saved-At', new Date(now).toISOString());
    headers.set('X-Offline-Expires-At', String(now + retentionSeconds * 1000));
    await cache.put(path, new Response(body, { status: 200, headers }));
    const keys = await cache.keys();
    if (keys.length > OFFLINE_POLICY.max_pages) {
        // Cache keys come back in insertion order: drop the oldest copies.
        await Promise.all(keys.slice(0, keys.length - OFFLINE_POLICY.max_pages).map((k) => cache.delete(k)));
    }
}

async function notePageResponse(request, response) {
    const key = response.headers.get(OFFLINE_POLICY.key_header);
    if (!key) return;
    const name = PAGE_CACHE_PREFIX + key;
    await clearPages(name);
    if (key === 'anon') return;
    const url = new URL(request.url);
    if (url.search || !pathAllowed(url.pathname) || OFFLINE_POLICY.max_pages <= 0) return;
    const cache = await caches.open(name);
    if ([401, 403, 404, 410].indexOf(response.status) !== -1) {
        await cache.delete(url.pathname);
        return;
    }
    const retention = Math.min(parseInt(response.headers.get(OFFLINE_POLICY.retention_header) || '0', 10) || 0,
                               OFFLINE_POLICY.retention_max_hours * 3600);
    if (retention <= 0 || response.status !== 200 || response.type !== 'basic' || response.redirected) return;
    const copyUrl = response.headers.get(OFFLINE_POLICY.copy_header);
    if (copyUrl) {
        if (copyUrl[0] !== '/' || copyUrl[1] === '/') return;
        const copy = await fetch(copyUrl, { credentials: 'same-origin', cache: 'no-store' });
        if (cacheable(copy) && copy.headers.get(OFFLINE_POLICY.copy_for_header) === url.pathname
                && copy.headers.get(OFFLINE_POLICY.key_header) === key) {
            await keepPage(cache, url.pathname, copy, retention);
        } else {
            await cache.delete(url.pathname);
        }
        return;
    }
    if (cacheable(response)) {
        await keepPage(cache, url.pathname, response, retention);
    } else {
        await cache.delete(url.pathname);
    }
}

function expired(hit) {
    const at = parseInt(hit.headers.get('X-Offline-Expires-At') || '0', 10);
    return !at || Date.now() > at;
}

async function dropExpiredPages() {
    const name = await currentPageCache();
    if (!name) return;
    const cache = await caches.open(name);
    const keys = await cache.keys();
    for (const k of keys) {
        const hit = await cache.match(k);
        if (!hit || expired(hit)) await cache.delete(k);
    }
}

function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

async function savedPage(request) {
    const url = new URL(request.url);
    if (!pathAllowed(url.pathname)) return null;
    const name = await currentPageCache();
    if (!name || name === PAGE_CACHE_PREFIX + 'anon') return null;
    const cache = await caches.open(name);
    const hit = await cache.match(url.pathname);
    if (!hit) return null;
    if (expired(hit)) {
        await cache.delete(url.pathname);
        return null;
    }
    const savedAt = hit.headers.get('X-Offline-Saved-At') || '';
    let when = savedAt;
    try { when = new Date(savedAt).toLocaleString(); } catch (e) { /* keep ISO */ }
    const banner = '<div class="alert alert-warning rounded-0 mb-0 text-center small" role="status" '
        + 'data-offline-banner data-offline-saved-at="' + escapeHtml(savedAt) + '">'
        + '<strong>Offline</strong> — this is a saved copy, last updated ' + escapeHtml(when)
        + '. Replies, notes and field actions you make now are kept on this device and sent when you reconnect.</div>';
    const html = await hit.text();
    const out = html.replace(/<body([^>]*)>/i, (m) => m + banner);
    const headers = new Headers(hit.headers);
    headers.delete('Content-Length');
    return new Response(out, { status: 200, headers });
}

async function navigationFallback(request) {
    const saved = await savedPage(request);
    if (saved) return saved;
    const offline = await caches.match(OFFLINE_URL);
    return offline || new Response('Offline', { status: 503, headers: { 'Content-Type': 'text/plain' } });
}

// Options for re-sending a navigation. A Request rebuilt with options gets
// the worker as its referrer (Fetch spec: a non-empty init resets referrer to
// "client"), so every page request reached the server with Referer /sw.js and
// "stay on page" after a customer or Global View switch sent the browser to
// the worker's source (117.163). The page's own referrer and policy are kept.
function navigationInit(request) {
    const init = { cache: 'no-cache', referrerPolicy: request.referrerPolicy };
    if (request.referrer && request.referrer !== 'about:client') init.referrer = request.referrer;
    return init;
}

function handleNavigation(event) {
    // The copy is taken as soon as the response arrives, before the page
    // reads the body; saving it is kept alive with waitUntil (called while
    // the event is still being dispatched).
    // cache: 'no-cache' — never answer from the browser's HTTP cache without
    // asking the server, so an offline page always comes from the saved
    // copy (with its banner) and never passes as current.
    const net = (self.navigator && self.navigator.onLine === false)
        ? Promise.reject(new Error('offline'))
        : fetch(event.request, navigationInit(event.request)).then((response) => ({ response, copy: response.clone() }));
    event.respondWith(net.then((x) => x.response).catch(() => navigationFallback(event.request)));
    event.waitUntil(net.then((x) => notePageResponse(event.request, x.copy)).catch(() => {}));
}

async function keepStatic(request, response) {
    if (!response || response.status !== 200 || response.type !== 'basic'
            || request.url.includes('/static/manifest.json')) {
        return;
    }
    const cache = await caches.open(CACHE_NAME);
    await cache.put(request, response);
    const keys = await cache.keys();
    if (keys.length > MAX_STATIC) {
        await Promise.all(keys.slice(0, keys.length - MAX_STATIC).map((k) => cache.delete(k)));
    }
}

function handleStatic(event) {
    const net = fetch(event.request).then((response) => ({ response, copy: response.clone() }));
    event.respondWith(net.then((x) => x.response).catch(async () => {
        const hit = await caches.match(event.request);
        return hit || new Response('Offline', { status: 503, headers: { 'Content-Type': 'text/plain' } });
    }));
    event.waitUntil(net.then((x) => keepStatic(event.request, x.copy)).catch(() => {}));
}

self.addEventListener('fetch', (event) => {
    const request = event.request;
    if (!request.url.startsWith(self.location.origin)) return;
    const url = new URL(request.url);
    if (request.method !== 'GET') {
        // Signing out drops every saved page straight away.
        if (/^\/(account\/|portal\/)?logout\/?$/.test(url.pathname)) {
            event.waitUntil(clearPages(null));
        }
        return;
    }
    if (request.mode === 'navigate') {
        handleNavigation(event);
        return;
    }
    if (url.pathname.startsWith('/static/')) {
        handleStatic(event);
    }
    // Everything else (APIs, JSON, media) goes straight to the network.
});

// Background sync for offline actions
self.addEventListener('sync', (event) => {
    console.log('[Service Worker] Background sync:', event.tag);
    if (event.tag === 'sync-data') {
        event.waitUntil(syncData());
    }
});

// Push notifications
self.addEventListener('push', (event) => {
    console.log('[Service Worker] Push received');
    const data = event.data ? event.data.json() : {};

    const title = data.title || 'Clientst0r Notification';
    const options = {
        body: data.body || 'You have a new notification',
        icon: '/static/icons/icon-192x192.png',
        badge: '/static/icons/icon-96x96.png',
        tag: data.tag || undefined,
        vibrate: [200, 100, 200],
        data: data,
        actions: [
            {
                action: 'view',
                title: 'View'
            },
            {
                action: 'dismiss',
                title: 'Dismiss'
            }
        ]
    };

    event.waitUntil(
        self.registration.showNotification(title, options)
    );
});

// Notification click handler
self.addEventListener('notificationclick', (event) => {
    console.log('[Service Worker] Notification clicked');
    event.notification.close();

    // 21.9: a click on the notification (or its View action) opens the
    // ticket; only same-origin paths are opened.
    if (event.action !== 'dismiss') {
        let urlToOpen = event.notification.data?.url || '/';
        if (typeof urlToOpen !== 'string' || !urlToOpen.startsWith('/') || urlToOpen.startsWith('//')) {
            urlToOpen = '/';
        }
        event.waitUntil(
            clients.openWindow(urlToOpen)
        );
    }
});

// Helper function for background sync
async function syncData() {
    try {
        // 21.1: the Field Mode offline queue lives in the page
        // (static/js/field_mode.js, IndexedDB); ask open pages to replay it.
        const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
        all.forEach((client) => client.postMessage({ type: 'FIELD_SYNC' }));
        return Promise.resolve();
    } catch (error) {
        console.error('[Service Worker] Sync failed:', error);
        throw error;
    }
}

// Message handler for communication with the main thread
self.addEventListener('message', (event) => {
    if (!event.data) return;

    if (event.data.type === 'SKIP_WAITING') {
        self.skipWaiting();
    }

    if (event.data.type === 'CLEAR_OFFLINE_PAGES') {
        event.waitUntil(clearPages(null));
    }

    if (event.data.type === 'DROP_EXPIRED_PAGES') {
        event.waitUntil(dropExpiredPages());
    }

    if (event.data.type === 'CACHE_URLS') {
        // Static assets only: pages are kept only from responses the user received.
        const urls = (event.data.urls || []).filter((u) => typeof u === 'string' && u.startsWith('/static/'));
        event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(urls)));
    }
});
