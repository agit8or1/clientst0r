// Clientst0r Service Worker
// Provides offline support and caching for PWA

const CACHE_NAME = 'clientst0r-v4';
const OFFLINE_URL = '/offline/';

// Assets to cache immediately on install.
// Only include public, unauthenticated URLs — cache.addAll() fails atomically
// if any URL returns non-200, so never include login-protected pages here.
const PRECACHE_ASSETS = [
    '/static/css/custom.css',
    '/static/css/mobile.css',
    '/static/css/themes.css',
    '/static/images/logo-light.svg',
    '/static/images/favicon.svg',
    OFFLINE_URL
];

// Install event - precache essential assets
self.addEventListener('install', (event) => {
    console.log('[Service Worker] Installing...');
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then((cache) => {
                console.log('[Service Worker] Precaching assets');
                // Use allSettled so one failed asset never aborts the whole install
                return Promise.allSettled(
                    PRECACHE_ASSETS.map(url => cache.add(url).catch(err => {
                        console.warn('[Service Worker] Failed to cache:', url, err);
                    }))
                );
            })
            .then(() => self.skipWaiting())
    );
});

// Activate event - clean up old caches
self.addEventListener('activate', (event) => {
    console.log('[Service Worker] Activating...');
    event.waitUntil(
        caches.keys().then((cacheNames) => {
            return Promise.all(
                cacheNames.map((cacheName) => {
                    if (cacheName !== CACHE_NAME) {
                        console.log('[Service Worker] Deleting old cache:', cacheName);
                        return caches.delete(cacheName);
                    }
                })
            );
        }).then(() => self.clients.claim())
    );
});

// Fetch event - network first, fallback to cache
self.addEventListener('fetch', (event) => {
    // Skip non-GET requests
    if (event.request.method !== 'GET') {
        return;
    }

    // Skip cross-origin requests
    if (!event.request.url.startsWith(self.location.origin)) {
        return;
    }

    event.respondWith(
        fetch(event.request)
            .then((response) => {
                // Don't cache if not a valid response
                if (!response || response.status !== 200 || response.type !== 'basic') {
                    return response;
                }

                // Only cache static assets - never cache server-rendered HTML pages
                // or API endpoints, as they contain dynamic version/session data
                const url = event.request.url;
                const isStaticAsset = url.includes('/static/') &&
                    !url.includes('/static/manifest.json');
                const isHtmlNavigation = event.request.mode === 'navigate' ||
                    event.request.headers.get('accept').includes('text/html');

                if (isStaticAsset && !isHtmlNavigation) {
                    // Clone the response and cache only static assets
                    const responseToCache = response.clone();
                    caches.open(CACHE_NAME).then((cache) => {
                        cache.put(event.request, responseToCache);
                    });
                }

                return response;
            })
            .catch(() => {
                // Network failed, try cache
                return caches.match(event.request).then((response) => {
                    if (response) {
                        return response;
                    }

                    // If it's a navigation request, show offline page
                    if (event.request.mode === 'navigate') {
                        return caches.match(OFFLINE_URL);
                    }

                    // Otherwise return a generic offline response
                    return new Response('Offline', {
                        status: 503,
                        statusText: 'Service Unavailable',
                        headers: new Headers({
                            'Content-Type': 'text/plain'
                        })
                    });
                });
            })
    );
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
    console.log('[Service Worker] Message received:', event.data);

    if (event.data.type === 'SKIP_WAITING') {
        self.skipWaiting();
    }

    if (event.data.type === 'CACHE_URLS') {
        event.waitUntil(
            caches.open(CACHE_NAME).then((cache) => {
                return cache.addAll(event.data.urls);
            })
        );
    }
});
